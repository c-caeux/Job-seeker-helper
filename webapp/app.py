# -*- coding: utf-8 -*-
"""
精准就业辅助系统 - 网页版后端（Flask + DeepSeek）
支持多用户注册登录，各用户数据完全隔离。
数据层可切换：json（默认）/ sqlite（本地与云端沙箱通用，零安装）/ remote_api（云端调本机接口）
桌面端（test4.py，PyQt5）保持独立，不受影响。
"""
import copy
import json
import os
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from functools import wraps

from flask import (Flask, request, jsonify, Response, render_template, session,
                   stream_with_context, send_from_directory)
from werkzeug.security import generate_password_hash, check_password_hash

from db import get_store, DEFAULT_DB_CFG, RPC_OPS

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
DESKTOP_CONFIG_FILE = os.path.join(os.path.dirname(BASE_DIR), "config.json")
SECRET_FILE = os.path.join(DATA_DIR, "secret.key")

os.makedirs(DATA_DIR, exist_ok=True)

# 可选：本地开发时从 webapp/.env 读取环境变量（未安装 python-dotenv 时静默跳过）。
# 线上部署由平台直接注入环境变量，不依赖本文件。
try:
    from dotenv import load_dotenv

    load_dotenv(os.path.join(BASE_DIR, ".env"))
except ImportError:
    pass

app = Flask(__name__)


def init_secret_key():
    """会话密钥优先级：环境变量 > config.json(SESSION_SECRET) > data/secret.key > 随机生成。

    云端沙箱重启会清空 data/ 目录；把固定密钥放进随源码一起发布的 config.json，
    才能保证重建后旧会话 cookie 的签名仍然有效，不会全员「登录已过期」。
    """
    env_key = (os.environ.get("SESSION_SECRET") or "").strip()
    if env_key:
        return env_key
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg_key = (json.load(f).get("SESSION_SECRET") or "").strip()
            if cfg_key:
                return cfg_key
    except Exception as e:
        print(f"[warn] 读取 SESSION_SECRET 失败：{e}")
    if os.path.exists(SECRET_FILE):
        with open(SECRET_FILE, "r", encoding="utf-8") as f:
            key = f.read().strip()
            if key:
                return key
    key = secrets.token_hex(32)
    with open(SECRET_FILE, "w", encoding="utf-8") as f:
        f.write(key)
    return key


app.secret_key = init_secret_key()
# 让 session cookie 带 Max-Age，关闭浏览器后仍保持登录（默认会话级 cookie 一关就掉线）
app.permanent_session_lifetime = timedelta(days=30)
# ---- Cookie / 请求体安全基线 ----
# HttpOnly：禁止 JS 读取会话 cookie（防 XSS 窃取）
# SameSite=Lax：阻断绝大多数跨站 CSRF 写操作
# Secure：仅在 HTTPS 环境开启（本地 http 调试时不能开，否则登录态写不进去）
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "").strip().lower()
    in ("1", "true", "yes", "on"),
    MAX_CONTENT_LENGTH=1 * 1024 * 1024,  # 单次请求体上限 1MB，防止超大简历/JD 打爆内存
)

# ---- AI 就业助手系统提示词（与桌面端保持一致） ----
AGENT_SYSTEM_PROMPT = """你是一位资深的AI就业顾问，名叫"小智"。你拥有以下专业能力：

1. **职业规划**：根据用户专业、技能、经验，制定短期/中期/长期职业发展路径
2. **简历优化**：分析简历中的问题，提供"职责+成果+数据"的STAR法则优化建议
3. **岗位匹配**：对比用户简历与目标岗位，计算匹配度并给出提升方案
4. **面试辅导**：提供常见面试题解析、模拟面试、行为面试技巧
5. **行业洞察**：分析当前就业行业趋势、热门技术栈、薪资水平
6. **技能提升**：推荐学习路径、认证考试、实战项目

**交互规则**：
- 回复风格：专业、温暖、务实，用中文，适当使用emoji增加亲和力
- 先了解用户情况再给建议，不要一上来就长篇大论
- 回答要具体可执行，避免空洞的理论
- 如果用户描述不清，主动追问关键信息
- 对于复杂问题（如职业规划），分阶段给出建议
- 在适当时候引导用户使用"职业规划"、"简历优化"、"岗位匹配"等功能页面获取更详细的AI分析报告
- 每次回答控制在合理长度，避免信息过载

**用户画像**（如果用户已填写则参考）：
{user_profile}

请以"小智"的身份开始对话。"""


# ==================== 通用工具 ====================

# 配置缓存：按「文件 mtime + 相关环境变量」做键，命中就不再读盘。
# 一次请求里 load_config() 会被调用多次（store()、鉴权、状态接口……），
# 缓存后能明显减少磁盘 IO，同时改配置文件后依然自动生效。
_CONFIG_CACHE = {"key": None, "value": None}
_CONFIG_ENV_KEYS = (
    "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL", "DEEPSEEK_PROXY_URL",
    "ADMIN_USERNAME", "ADMIN_PASSWORD", "ADMIN_PASSWORD_HASH",
    "DB_MODE", "DB_SQLITE_PATH", "DB_API_URL", "DB_API_TOKEN",
)


def _config_cache_key():
    parts = []
    for path in (CONFIG_FILE, DESKTOP_CONFIG_FILE):
        try:
            st = os.stat(path)
            parts.append((st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append((0, 0))
    parts.append(tuple(os.environ.get(k, "") for k in _CONFIG_ENV_KEYS))
    return tuple(parts)


def load_config():
    """读取网页版配置。

    优先级：环境变量 > webapp/config.json > 桌面端 config.json > 内置默认值。
    所有敏感项（API Key / 管理员口令 / 会话密钥 / 数据接口 token）都支持环境变量，
    这样公开仓库里只需要提交 config.example.json，真实密钥由部署平台注入。
    """
    cache_key = _config_cache_key()
    if _CONFIG_CACHE["key"] == cache_key and _CONFIG_CACHE["value"] is not None:
        return copy.deepcopy(_CONFIG_CACHE["value"])

    config = {
        "DEEPSEEK_API_KEY": "",
        "BASE_URL": "https://api.deepseek.com",
        "PROXY_URL": "",
        "MODEL": "deepseek-chat",
        # 管理员账号：不设默认口令。未配置 ADMIN_PASSWORD / ADMIN_PASSWORD_HASH 时，
        # 管理员登录会被拒绝（避免把弱口令带进公开仓库）。
        "ADMIN_USERNAME": "admin",
        "ADMIN_PASSWORD": "",
        "ADMIN_PASSWORD_HASH": "",
        # 数据层：json / sqlite / remote_api
        "DB": {
            "mode": "json",
            "sqlite": dict(DEFAULT_DB_CFG["sqlite"]),
            "api": dict(DEFAULT_DB_CFG["api"]),
        },
    }
    for path in (CONFIG_FILE, DESKTOP_CONFIG_FILE):
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    user_cfg = json.load(f)
                    for k in config:
                        if k == "DB":
                            continue
                        if user_cfg.get(k):
                            config[k] = user_cfg[k]
                    udb = user_cfg.get("DB") or {}
                    if isinstance(udb, dict):
                        if udb.get("mode"):
                            config["DB"]["mode"] = udb["mode"]
                        for sub in ("sqlite", "api"):
                            if isinstance(udb.get(sub), dict):
                                config["DB"][sub].update(udb[sub])
            except Exception as e:
                print(f"读取配置失败 {path}: {e}")

    # ---- 环境变量覆盖（部署平台注入密钥的唯一入口）----
    for env_key, cfg_key in (
        ("DEEPSEEK_API_KEY", "DEEPSEEK_API_KEY"),
        ("DEEPSEEK_BASE_URL", "BASE_URL"),
        ("DEEPSEEK_MODEL", "MODEL"),
        ("DEEPSEEK_PROXY_URL", "PROXY_URL"),
        ("ADMIN_USERNAME", "ADMIN_USERNAME"),
        ("ADMIN_PASSWORD", "ADMIN_PASSWORD"),
        ("ADMIN_PASSWORD_HASH", "ADMIN_PASSWORD_HASH"),
    ):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            config[cfg_key] = val

    if os.environ.get("DB_MODE"):
        config["DB"]["mode"] = os.environ["DB_MODE"].strip()
    env_map = {
        "DB_SQLITE_PATH": ("sqlite", "path"),
        "DB_API_URL": ("api", "url"), "DB_API_TOKEN": ("api", "token"),
    }
    for env_key, (sub, field) in env_map.items():
        val = os.environ.get(env_key)
        if val:
            config["DB"][sub][field] = int(val) if field == "port" else val

    _CONFIG_CACHE["key"] = cache_key
    _CONFIG_CACHE["value"] = copy.deepcopy(config)
    return config



def store():
    """当前数据后端（进程内缓存）"""
    return get_store(load_config().get("DB"))


def get_deepseek_client():
    config = load_config()
    api_key = config.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        return None
    from openai import OpenAI
    kwargs = {"api_key": api_key, "base_url": config.get("BASE_URL", "https://api.deepseek.com")}
    proxy_url = config.get("PROXY_URL", "").strip()
    if proxy_url:
        try:
            import httpx
            try:
                http_client = httpx.Client(proxy=proxy_url, timeout=60.0)
            except TypeError:
                http_client = httpx.Client(proxies=proxy_url, timeout=60.0)
            kwargs["http_client"] = http_client
        except Exception:
            pass
    return OpenAI(**kwargs)


def sse_pack(event_data):
    return f"data: {json.dumps(event_data, ensure_ascii=False)}\n\n"


def deepseek_chat(messages, max_tokens=1200, temperature=0.7):
    client = get_deepseek_client()
    if client is None:
        raise RuntimeError("API Key未配置，请联系管理员在服务端配置 DEEPSEEK_API_KEY")
    config = load_config()
    response = client.chat.completions.create(
        model=config.get("MODEL", "deepseek-chat"),
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return response.choices[0].message.content


# ==================== 用户体系与鉴权 ====================

USERNAME_RE = re.compile(r"^[\w\u4e00-\u9fa5]{2,20}$")

ADMIN_ID = "__admin__"


def admin_name():
    return load_config().get("ADMIN_USERNAME", "admin")


def current_user():
    """返回当前登录用户；管理员返回带 role=admin 的虚拟用户"""
    if session.get("role") == "admin":
        return {"id": ADMIN_ID, "username": admin_name(), "role": "admin"}
    uid = session.get("user_id")
    if not uid:
        return None
    u = store().get_user_by_id(uid)
    if u:
        u = dict(u)
        u["role"] = "user"
    return u


def is_admin():
    return session.get("role") == "admin"


def check_admin_password(password):
    """校验管理员口令；未配置任何口令时直接拒绝（不提供弱口令兜底）。"""
    cfg = load_config()
    pw_hash = (cfg.get("ADMIN_PASSWORD_HASH") or "").strip()
    plain = (cfg.get("ADMIN_PASSWORD") or "").strip()
    if pw_hash:
        return check_password_hash(pw_hash, password)
    if not plain:
        return False
    return secrets.compare_digest(password, plain)


def uid_of():
    return session.get("user_id")


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user():
            # 会话里还有 user_id 但库里查不到：云端沙箱数据被重置了。
            # 这种情况要提示重新注册，别再误报成「登录已过期」。
            if session.get("user_id") and session.get("role") != "admin":
                return jsonify({"error": "账号数据已重置，请重新注册",
                                "need_login": True, "reason": "account_missing"}), 401
            return jsonify({"error": "请先登录", "need_login": True}), 401
        return f(*args, **kwargs)

    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not is_admin():
            return jsonify({"error": "需要管理员权限", "need_login": True}), 403
        return f(*args, **kwargs)

    return wrapper


def get_user_profile_text():
    data = store().get_profile(uid_of()) or {}
    parts = []
    if data.get("major"):
        parts.append(f"- 专业：{data['major']}")
    if data.get("skills"):
        parts.append(f"- 核心技能：{data['skills']}")
    if data.get("intention"):
        parts.append(f"- 求职意向：{data['intention']}")
    if data.get("experience"):
        parts.append(f"- 工作经验：{data['experience']}年")
    return "\n".join(parts) if parts else "用户尚未填写个人资料"


# ==================== 安全防护 ====================

_WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


@app.before_request
def csrf_guard():
    """轻量 CSRF 防护：写操作若带 Origin/Referer 且与本站不同源，直接拒绝。

    前端 fetch 发起的同源请求 Origin 与 Host 一致；跨站页面发起的请求 Origin 必然不同。
    没有 Origin/Referer 的请求（curl、老式客户端）放行，不影响接口调试。
    反向代理会保留 Host；若被改写，可用 X-Forwarded-Host 兜底。
    设置环境变量 CSRF_PROTECTION=0 可关闭（仅用于本地排错）。
    """
    if request.method not in _WRITE_METHODS:
        return None
    if os.environ.get("CSRF_PROTECTION", "1").strip().lower() in ("0", "false", "off"):
        return None
    origin = (request.headers.get("Origin") or "").strip()
    if not origin:
        origin = (request.headers.get("Referer") or "").strip()
    if not origin:
        return None
    from urllib.parse import urlparse
    src_host = urlparse(origin).netloc
    allowed = {request.host, (request.headers.get("X-Forwarded-Host") or "").strip()}
    if src_host and src_host not in {h for h in allowed if h}:
        return jsonify({"error": "跨站请求被拒绝"}), 403
    return None


class RateLimiter:
    """进程内滑动窗口限流。单实例部署足够；多实例横向扩容时需要换成 Redis。"""

    def __init__(self, limit, window):
        self.limit, self.window = limit, window
        self.buckets = {}
        self.lock = threading.Lock()

    def allow(self, key):
        now = time.time()
        with self.lock:
            dq = self.buckets.get(key)
            if dq is None:
                dq = self.buckets[key] = deque()
            while dq and now - dq[0] > self.window:
                dq.popleft()
            if len(dq) >= self.limit:
                return False
            dq.append(now)
            if len(self.buckets) > 5000:  # 防止 key 无限增长
                stale = [k for k, v in self.buckets.items() if not v or now - v[-1] > self.window]
                for k in stale:
                    self.buckets.pop(k, None)
            return True


AUTH_LIMITER = RateLimiter(30, 60)   # 登录 / 注册：每 IP 每分钟 30 次
AI_LIMITER = RateLimiter(12, 60)     # AI 生成类接口：每用户每分钟 12 次


def _rate_enabled():
    """环境变量 RATE_LIMIT=0 可关闭限流（仅用于自动化测试 / 本地压测）。"""
    return os.environ.get("RATE_LIMIT", "1").strip().lower() not in ("0", "false", "off")


def rate_ok(limiter, key):
    return (not _rate_enabled()) or limiter.allow(key)


def client_ip():
    forwarded = (request.headers.get("X-Forwarded-For") or "").strip()
    return forwarded.split(",")[0].strip() if forwarded else (request.remote_addr or "unknown")


def limit_error():
    return jsonify({"error": "操作太频繁，请稍后再试"}), 429


# 输入长度上限：防止超长文本把大模型 token 额度刷爆
MAX_CHAT_LEN = 2000
MAX_TEXT_LEN = 8000
MAX_FIELD_LEN = 200


def too_long(field, limit):
    return jsonify({"error": f"{field}长度不能超过 {limit} 字"}), 400


# ==================== 页面 ====================

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/favicon.ico")
def favicon():
    """浏览器默认会请求根目录的 favicon.ico"""
    return send_from_directory(
        os.path.join(BASE_DIR, "static"), "favicon.ico", mimetype="image/vnd.microsoft.icon"
    )


@app.route("/sw.js")
def service_worker():
    """Service Worker 必须从根路径提供，才能控制整个站点（放 /static 下只能管 /static）。"""
    return send_from_directory(
        os.path.join(BASE_DIR, "static"), "sw.js",
        mimetype="application/javascript",
        max_age=0,
    )


# ==================== 账号接口 ====================

@app.route("/api/me", methods=["GET"])
def api_me():
    user = current_user()
    if not user:
        return jsonify({"logged_in": False})
    cfg = load_config()
    return jsonify({
        "logged_in": True,
        "username": user.get("username"),
        "created_at": user.get("created_at"),
        "role": user.get("role", "user"),
        "model": cfg.get("MODEL", "deepseek-chat"),
        "db_mode": cfg.get("DB", {}).get("mode", "json"),
    })


@app.route("/api/register", methods=["POST"])
def api_register():
    data = request.get_json(force=True, silent=True) or {}
    username = (data.get("username") or "").strip()
    password = (data.get("password") or "").strip()

    if not username or not password:
        return jsonify({"error": "用户名和密码不能为空"}), 400
    if not rate_ok(AUTH_LIMITER, client_ip()):
        return limit_error()
    if not USERNAME_RE.match(username):
        return jsonify({"error": "用户名需为 2-20 位中英文、数字或下划线"}), 400
    if len(password) < 6:
        return jsonify({"error": "密码长度不能少于 6 位"}), 400
    if len(password) > 64:
        return jsonify({"error": "密码长度不能超过 64 位"}), 400
    if username.lower() == admin_name().lower():
        return jsonify({"error": "该用户名为系统保留，请更换"}), 400

    db = store()
    if db.get_user_by_username(username):
        return jsonify({"error": "该用户名已被注册"}), 400

    uid = secrets.token_hex(12)
    db.create_user(uid, username, generate_password_hash(password),
                   datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    session.clear()
    session.permanent = True
    session["role"] = "user"
    session["user_id"] = uid
    return jsonify({"ok": True, "username": username, "role": "user"})


@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json(force=True, silent=True) or {}
    username = (data.get("username") or "").strip()
    password = (data.get("password") or "").strip()

    if not username or not password:
        return jsonify({"error": "请输入用户名和密码"}), 400
    if not rate_ok(AUTH_LIMITER, client_ip()):
        return limit_error()

    # 管理员优先校验
    if username.lower() == admin_name().lower():
        if check_admin_password(password):
            session.clear()
            session.permanent = True
            session["role"] = "admin"
            session["user_id"] = ADMIN_ID
            return jsonify({"ok": True, "username": admin_name(), "role": "admin"})
        return jsonify({"error": "密码错误"}), 401

    u = store().get_user_by_username(username)
    if not u:
        return jsonify({"error": "用户不存在，请先注册"}), 404
    if not check_password_hash(u.get("password_hash", ""), password):
        return jsonify({"error": "密码错误"}), 401

    session.clear()
    session.permanent = True
    session["role"] = "user"
    session["user_id"] = u["id"]
    return jsonify({"ok": True, "username": u["username"], "role": "user"})


@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})


# ==================== 状态 ====================

@app.route("/api/status")
def api_status():
    cfg = load_config()
    mode = cfg.get("DB", {}).get("mode", "json")
    db_ok, db_err = True, ""
    if mode != "json":
        try:
            store().list_users_with_stats()
        except Exception as e:
            db_ok, db_err = False, str(e)
    return jsonify({
        "api_configured": bool(cfg.get("DEEPSEEK_API_KEY", "").strip()),
        "model": cfg.get("MODEL", "deepseek-chat"),
        "db_mode": mode,
        "db_ok": db_ok,
        "db_error": db_err,
    })


# ==================== 资料 / 数据管理 ====================

@app.route("/api/profile", methods=["GET", "POST"])
@login_required
def api_profile():
    db, uid = store(), uid_of()
    if request.method == "GET":
        return jsonify(db.get_profile(uid) or {})
    data = request.get_json(force=True, silent=True) or {}
    for key in ("resume", "resume_opt", "career_plan"):
        val = data.get(key)
        if isinstance(val, str) and len(val) > MAX_TEXT_LEN * 4:
            return too_long(key, MAX_TEXT_LEN * 4)
    user_data = db.get_profile(uid) or {}
    for key in ("major", "skills", "intention", "experience", "resume", "resume_opt", "career_plan"):
        if key in data:
            user_data[key] = data[key]
    db.save_profile(uid, user_data)
    return jsonify({"ok": True})


@app.route("/api/data/clear", methods=["POST"])
@login_required
def api_data_clear():
    store().clear_user_data(uid_of())
    return jsonify({"ok": True})


# ==================== AI 智能就业助手（SSE 流式对话） ====================

@app.route("/api/chat", methods=["GET"])
@login_required
def api_chat_get():
    return jsonify(store().get_chat(uid_of()) or [])


@app.route("/api/chat", methods=["POST"])
@login_required
def api_chat():
    payload = request.get_json(force=True, silent=True) or {}
    message = (payload.get("message") or "").strip()
    if not message:
        return jsonify({"error": "消息不能为空"}), 400
    if len(message) > MAX_CHAT_LEN:
        return too_long("消息", MAX_CHAT_LEN)
    if not rate_ok(AI_LIMITER, uid_of() or client_ip()):
        return limit_error()

    db, uid = store(), uid_of()
    history = db.get_chat(uid) or []
    history.append({"role": "user", "content": message})
    history = history[-50:]
    db.set_chat(uid, history)

    system_prompt = AGENT_SYSTEM_PROMPT.format(user_profile=get_user_profile_text())
    cfg = load_config()
    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(history[-20:])

    def generate():
        full_text = ""
        try:
            client = get_deepseek_client()
            if client is None:
                yield sse_pack({"type": "error", "message": "API Key未配置，请联系管理员"})
                return
            stream = client.chat.completions.create(
                model=cfg.get("MODEL", "deepseek-chat"),
                messages=messages,
                temperature=0.7,
                max_tokens=2000,
                stream=True,
            )
            for chunk in stream:
                if chunk.choices and chunk.choices[0].delta.content:
                    token = chunk.choices[0].delta.content
                    full_text += token
                    yield sse_pack({"type": "token", "content": token})
            # 复用内存里的 history，省掉一次回读（remote_api 模式下少一次网络往返）
            history.append({"role": "assistant", "content": full_text})
            db.set_chat(uid, history[-50:])
            yield sse_pack({"type": "done", "content": full_text})
        except Exception as e:
            yield sse_pack({"type": "error", "message": str(e)})

    return Response(stream_with_context(generate()), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/api/chat/clear", methods=["POST"])
@login_required
def api_chat_clear():
    store().set_chat(uid_of(), [])
    return jsonify({"ok": True})


# ==================== 职业规划 ====================

@app.route("/api/career_plan", methods=["POST"])
@login_required
def api_career_plan():
    data = request.get_json(force=True, silent=True) or {}
    major = (data.get("major") or "").strip()
    skills = (data.get("skills") or "").strip()
    intention = (data.get("intention") or "").strip()
    experience = (data.get("experience") or "0").strip()

    if not major or not skills or not intention:
        return jsonify({"error": "请完善所有基础信息！"}), 400
    for name, val in (("专业", major), ("核心技能", skills), ("求职意向", intention)):
        if len(val) > MAX_FIELD_LEN:
            return too_long(name, MAX_FIELD_LEN)
    if not rate_ok(AI_LIMITER, uid_of() or client_ip()):
        return limit_error()

    skill_list = [s.strip() for s in skills.split(",") if s.strip()]
    prompt = f"""
    你是一位资深职业规划师，基于以下信息为用户生成精准的个性化职业规划：
    - 专业：{major}
    - 核心技能：{', '.join(skill_list)}
    - 求职意向：{intention}
    - 工作经验：{experience}年

    要求：
    1. 分短期（1-3个月）、中期（3-6个月）、长期（6-12个月）给出可执行路径；
    2. 结合当前就业市场趋势，推荐3个高匹配的岗位方向；
    3. 输出格式清晰，分点列出，语言专业简洁，适配国内就业环境；
    4. 整体风格贴合科技行业求职者的需求，突出技能提升和岗位适配性。
    """
    try:
        plan = deepseek_chat([
            {"role": "system", "content": "你是专业的职业规划顾问，专注于科技行业就业指导，输出内容仅包含规划建议，无多余客套话"},
            {"role": "user", "content": prompt},
        ], max_tokens=1200)

        db, uid = store(), uid_of()
        user_data = db.get_profile(uid) or {}
        user_data.update({
            "career_plan": plan, "major": major, "skills": skills,
            "intention": intention, "experience": experience,
        })
        db.save_profile(uid, user_data)
        db.add_history(uid, "个性化职业规划", {
            "专业": major, "核心技能": skills, "求职意向": intention, "工作经验": experience,
        }, plan)
        return jsonify({"plan": plan})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/resume_template", methods=["POST"])
@login_required
def api_resume_template():
    data = request.get_json(force=True, silent=True) or {}
    major = (data.get("major") or "").strip()
    skills = (data.get("skills") or "").strip()
    intention = (data.get("intention") or "").strip()
    experience = (data.get("experience") or "0").strip()
    career_plan = (data.get("career_plan") or "").strip()

    if not major or not skills or not intention:
        return jsonify({"error": "请先完善专业 / 技能 / 求职意向！"}), 400

    first_skill = skills.split(",")[0].strip() if "," in skills else skills
    summary = (career_plan or "").strip().replace("\n", " ")[:300]
    # 输出 Markdown：手机窄屏上不会像 ASCII 框线那样错位，前端也能直接渲染
    template = f"""# 个人简历

## 基本信息

- **专业**：{major}
- **求职意向**：{intention}
- **工作经验**：{experience} 年
- **核心技能**：{skills}

## AI 职业规划摘要

{summary}{'…' if summary else '（可先在「职业规划」页生成规划，再回来生成模板）'}

## 专业技能

{chr(10).join(f'- {s.strip()}' for s in skills.split(',') if s.strip())}

## 项目经历

- （请按 STAR 法则补充：背景 / 任务 / 行动 / 结果，尽量带数据）

## 自我评价

本人具备 {first_skill} 等相关技能，专业方向为 {major}，意向岗位为 {intention}，
具备良好的学习能力、团队协作精神与岗位适配度。
"""

    db, uid = store(), uid_of()
    user_data = db.get_profile(uid) or {}
    user_data["resume"] = template.strip()
    db.save_profile(uid, user_data)
    return jsonify({"template": template.strip()})


# ==================== 简历优化 ====================

@app.route("/api/resume_optimize", methods=["POST"])
@login_required
def api_resume_optimize():
    data = request.get_json(force=True, silent=True) or {}
    resume = (data.get("resume") or "").strip()
    if not resume:
        return jsonify({"error": "请输入简历内容！"}), 400
    if len(resume) > MAX_TEXT_LEN:
        return too_long("简历内容", MAX_TEXT_LEN)
    if not rate_ok(AI_LIMITER, uid_of() or client_ip()):
        return limit_error()

    db, uid = store(), uid_of()
    user_data = db.get_profile(uid) or {}
    intention = user_data.get("intention", "目标岗位")
    prompt = f"""
    你是资深简历优化专家，基于以下简历内容和求职意向，提供专业的优化建议：
    求职意向：{intention}
    简历内容：
    {resume}

    优化要求：
    1. 分析简历中缺失的核心关键词（适配{intention}岗位）；
    2. 给出具体的格式优化建议（采用「职责+成果+数据」结构）；
    3. 指出冗余内容并建议删减；
    4. 突出与求职意向匹配的技能和经验；
    5. 输出格式清晰，分点列出，语言简洁，可直接落地修改。
    """
    try:
        suggestion = deepseek_chat([
            {"role": "system", "content": "你是简历优化专家，专注于科技行业简历优化，建议实用、具体、可落地"},
            {"role": "user", "content": prompt},
        ], max_tokens=1200)
        user_data["resume_opt"] = suggestion
        db.save_profile(uid, user_data)
        db.add_history(uid, "简历优化", {
            "求职意向": intention,
            "简历内容摘要": resume[:100] + "..." if len(resume) > 100 else resume,
        }, suggestion)
        return jsonify({"suggestion": suggestion})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ==================== 岗位匹配 ====================

@app.route("/api/job_match", methods=["POST"])
@login_required
def api_job_match():
    data = request.get_json(force=True, silent=True) or {}
    resume = (data.get("resume") or "").strip()
    job_desc = (data.get("job_desc") or "").strip()
    if not resume or not job_desc:
        return jsonify({"error": "请完善简历和岗位描述！"}), 400
    if len(resume) > MAX_TEXT_LEN:
        return too_long("简历内容", MAX_TEXT_LEN)
    if len(job_desc) > MAX_TEXT_LEN:
        return too_long("岗位描述", MAX_TEXT_LEN)
    if not rate_ok(AI_LIMITER, uid_of() or client_ip()):
        return limit_error()

    prompt = f"""
    你是岗位匹配分析专家，请基于用户简历和岗位描述，分析匹配度并给出提升建议：
    简历内容：
    {resume}

    岗位描述：
    {job_desc}

    分析要求：
    1. 计算精准的匹配度百分比；
    2. 列出匹配的核心关键词和缺失的关键要求；
    3. 根据匹配度给出针对性的提升建议；
    4. 输出格式清晰，分点列出，语言专业简洁。
    """
    try:
        result = deepseek_chat([
            {"role": "system", "content": "你是岗位匹配分析专家，专注于行业岗位匹配，分析结果客观、精准"},
            {"role": "user", "content": prompt},
        ], max_tokens=1200)
        store().add_history(uid_of(), "岗位匹配分析", {
            "简历内容摘要": resume[:100] + "..." if len(resume) > 100 else resume,
            "岗位描述摘要": job_desc[:100] + "..." if len(job_desc) > 100 else job_desc,
        }, result)
        return jsonify({"result": result})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ==================== 历史记录 ====================

@app.route("/api/history", methods=["GET"])
@login_required
def api_history_get():
    return jsonify(store().get_history(uid_of()) or [])


@app.route("/api/history/<int:record_id>", methods=["DELETE"])
@login_required
def api_history_delete(record_id):
    store().delete_history(uid_of(), record_id)
    return jsonify({"ok": True})


@app.route("/api/history", methods=["DELETE"])
@login_required
def api_history_clear():
    store().clear_history(uid_of())
    return jsonify({"ok": True})


# ==================== 管理员后台 ====================

@app.route("/api/admin/overview")
@admin_required
def api_admin_overview():
    users = store().list_users_with_stats()
    return jsonify({
        "user_count": len(users),
        "total_history": sum(u.get("history_count", 0) for u in users),
        "total_chat": sum(u.get("chat_count", 0) for u in users),
        "admin": admin_name(),
        "db_mode": load_config().get("DB", {}).get("mode", "json"),
    })


@app.route("/api/admin/users")
@admin_required
def api_admin_users():
    return jsonify(store().list_users_with_stats())


@app.route("/api/admin/users/<uid>", methods=["GET"])
@admin_required
def api_admin_user_detail(uid):
    detail = store().get_user_detail(uid)
    if not detail:
        return jsonify({"error": "用户不存在"}), 404
    return jsonify(detail)


@app.route("/api/admin/users/<uid>", methods=["DELETE"])
@admin_required
def api_admin_user_delete(uid):
    u = store().get_user_by_id(uid)
    if not u:
        return jsonify({"error": "用户不存在"}), 404
    store().delete_user(uid)
    return jsonify({"ok": True, "deleted": u.get("username")})


@app.route("/api/admin/users/<uid>/reset_password", methods=["POST"])
@admin_required
def api_admin_reset_password(uid):
    data = request.get_json(force=True, silent=True) or {}
    new_password = (data.get("password") or "").strip()
    if len(new_password) < 6:
        return jsonify({"error": "密码长度不能少于 6 位"}), 400
    u = store().get_user_by_id(uid)
    if not u:
        return jsonify({"error": "用户不存在"}), 404
    store().set_password(uid, generate_password_hash(new_password))
    return jsonify({"ok": True, "username": u.get("username")})


@app.route("/api/admin/users/<uid>/data", methods=["DELETE"])
@admin_required
def api_admin_clear_user_data(uid):
    """清空某用户的业务数据（保留账号）"""
    if not store().get_user_by_id(uid):
        return jsonify({"error": "用户不存在"}), 404
    store().clear_user_data(uid)
    return jsonify({"ok": True})


# ==================== 本机数据接口（供云端沙箱调用） ====================

@app.route("/api/db/rpc", methods=["GET", "POST"])
def api_db_rpc():
    """把数据操作转发给本机后端。云端沙箱把 DB.mode 设为 remote_api 后走这里。

    GET  ：自检（不泄露 token）
    POST ：{"token": "...", "op": "xxx", "args": {...}}
           → {"ok": true, "data": ...} / {"ok": false, "error": "..."}
    """
    cfg = load_config().get("DB", {})
    api_cfg = cfg.get("api") or {}
    token = (api_cfg.get("token") or "").strip()

    if request.method == "GET":
        if not token:
            return jsonify({"ok": False, "error": "本机未配置 DB.api.token，数据接口未启用"}), 503
        return jsonify({"ok": True, "service": "career-db-api",
                        "mode": cfg.get("mode", "json"), "ops": len(RPC_OPS)})

    payload = request.get_json(force=True, silent=True) or {}
    if not token or (payload.get("token") or "") != token:
        return jsonify({"ok": False, "error": "token 无效"}), 401

    op = payload.get("op")
    if op not in RPC_OPS:
        return jsonify({"ok": False, "error": f"不支持的操作: {op}"}), 400

    db = store()
    if getattr(db, "name", "") == "remote_api":
        return jsonify({"ok": False, "error": "本机也是 remote_api 模式，拒绝转发（会形成死循环）"}), 500

    args = payload.get("args") or {}
    try:
        return jsonify({"ok": True, "data": getattr(db, op)(**args)})
    except TypeError as e:
        return jsonify({"ok": False, "error": f"参数错误: {e}"}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


# ==================== 启动 ====================

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8686))
    cfg = load_config()
    print(f"* 精准就业辅助系统（网页版）启动于 http://0.0.0.0:{port}")
    print(f"* 数据层：{cfg.get('DB', {}).get('mode', 'json')}")
    if cfg.get("DB", {}).get("mode") == "sqlite":
        try:
            store().ensure_schema()
            print(f"* SQLite 就绪：{store()._path()}")
        except Exception as e:
            print(f"* [警告] SQLite 初始化失败：{e}")
    app.run(host="0.0.0.0", port=port, threaded=True)
