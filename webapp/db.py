# -*- coding: utf-8 -*-
"""数据层：三种可切换后端，对上层接口完全一致

- json       : 数据存 webapp/data/ 下的 JSON 文件（零依赖，最原始的默认行为）
- sqlite     : 数据存 webapp/data/career_assistant.db（本地与云端沙箱都可用，零安装）
- remote_api : 通过 HTTP 调用别处的 /api/db/rpc 接口（云端回连本机用）

切换方式：改 webapp/config.json 的 DB.mode（或环境变量 DB_MODE），无需改业务代码。
"""
import json
import os
import datetime
from datetime import datetime as dt

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
USERS_DIR = os.path.join(DATA_DIR, "users")
USERS_FILE = os.path.join(DATA_DIR, "users.json")
SQLITE_DEFAULT_PATH = os.path.join(DATA_DIR, "career_assistant.db")

DEFAULT_DB_CFG = {
    "mode": "json",
    "sqlite": {
        # 空字符串 = 使用默认路径 webapp/data/career_assistant.db
        "path": "",
    },
    "api": {
        "url": "",
        "token": "",
        "timeout": 8,
    },
}

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id            TEXT PRIMARY KEY,
  username      TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profile (
  user_id    TEXT PRIMARY KEY,
  data       TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS history (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id    TEXT NOT NULL,
  rec_id     INTEGER NOT NULL,
  rec_type   TEXT NOT NULL DEFAULT '',
  params     TEXT,
  content    TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_user ON history (user_id);
CREATE INDEX IF NOT EXISTS idx_history_user_rec ON history (user_id, rec_id);

CREATE TABLE IF NOT EXISTS chat_message (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id    TEXT NOT NULL,
  seq        INTEGER NOT NULL,
  role       TEXT NOT NULL,
  content    TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_user ON chat_message (user_id, seq);
"""

TS_FMT = "%Y-%m-%d %H:%M:%S"


def _now():
    return dt.now().strftime(TS_FMT)


def _dt(v):
    """把 datetime/date 统一成字符串（字符串原样返回）"""
    if v is None:
        return ""
    if isinstance(v, (dt, datetime.date)):
        return v.strftime(TS_FMT)
    return str(v)


def _j(v, default=None):
    """JSON 文本列统一反序列化"""
    if v is None:
        return {} if default is None else default
    if isinstance(v, (bytes, bytearray)):
        v = v.decode("utf-8", "ignore")
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return {} if default is None else default
    return v


# ==================== JSON 后端（原有行为） ====================

class JsonStore:
    """保持原来的文件存储，不引入任何新依赖"""

    name = "json"

    def __init__(self, cfg=None):
        self.cfg = cfg or {}

    # ---- 内部 ----
    def _udir(self, uid):
        return os.path.join(USERS_DIR, str(uid))

    def _ufile(self, uid, fname):
        return os.path.join(self._udir(uid), fname)

    def _load(self, path, default):
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return default
        return default

    def _save(self, path, data):
        if not path:
            return False
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            print(f"[db] 保存失败 {path}: {e}")
            return False

    def _users(self):
        return self._load(USERS_FILE, {})

    def _save_users(self, users):
        return self._save(USERS_FILE, users)

    @staticmethod
    def _profile_flags(profile):
        profile = profile or {}
        plan = (profile.get("career_plan") or "")
        return bool(profile.get("major") or profile.get("skills") or profile.get("intention")), plan[:60]

    # ---- 用户 ----
    def get_user_by_username(self, username):
        for u in self._users().values():
            if (u.get("username") or "").lower() == (username or "").lower():
                return dict(u)
        return None

    def get_user_by_id(self, uid):
        u = self._users().get(str(uid))
        return dict(u) if u else None

    def create_user(self, uid, username, password_hash, created_at=None):
        users = self._users()
        users[str(uid)] = {
            "id": str(uid),
            "username": username,
            "password_hash": password_hash,
            "created_at": created_at or _now(),
        }
        self._save_users(users)
        os.makedirs(self._udir(uid), exist_ok=True)
        return True

    def list_users_with_stats(self):
        out = []
        for uid, u in self._users().items():
            profile = self._load(self._ufile(uid, "user_data.json"), {})
            history = self._load(self._ufile(uid, "history_data.json"), [])
            chat = self._load(self._ufile(uid, "chat_history.json"), [])
            has_profile, last_plan = self._profile_flags(profile)
            out.append({
                "id": uid,
                "username": u.get("username"),
                "created_at": u.get("created_at"),
                "history_count": len(history),
                "chat_count": len(chat),
                "has_profile": has_profile,
                "last_plan": last_plan,
            })
        out.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        return out

    def delete_user(self, uid):
        import shutil
        users = self._users()
        users.pop(str(uid), None)
        self._save_users(users)
        d = self._udir(uid)
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
        return True

    def set_password(self, uid, password_hash):
        users = self._users()
        if str(uid) not in users:
            return False
        users[str(uid)]["password_hash"] = password_hash
        self._save_users(users)
        return True

    # ---- 业务数据 ----
    def get_profile(self, uid):
        return self._load(self._ufile(uid, "user_data.json"), {})

    def save_profile(self, uid, data):
        return self._save(self._ufile(uid, "user_data.json"), data or {})

    def get_history(self, uid):
        return self._load(self._ufile(uid, "history_data.json"), [])

    def add_history(self, uid, rec_type, params, content):
        path = self._ufile(uid, "history_data.json")
        history = self._load(path, [])
        record = {
            "id": len(history) + 1,
            "type": rec_type,
            "time": _now(),
            "params": params or {},
            "content": content,
        }
        history.append(record)
        self._save(path, history)
        return record

    def delete_history(self, uid, rec_id):
        path = self._ufile(uid, "history_data.json")
        history = [r for r in self._load(path, []) if r.get("id") != rec_id]
        for i, r in enumerate(history):
            r["id"] = i + 1
        self._save(path, history)
        return True

    def clear_history(self, uid):
        return self._save(self._ufile(uid, "history_data.json"), [])

    def get_chat(self, uid):
        return self._load(self._ufile(uid, "chat_history.json"), [])

    def set_chat(self, uid, messages):
        return self._save(self._ufile(uid, "chat_history.json"), list(messages or []))

    def clear_user_data(self, uid):
        for name in ("user_data.json", "history_data.json", "chat_history.json"):
            p = self._ufile(uid, name)
            if os.path.exists(p):
                os.remove(p)
        return True

    def get_user_detail(self, uid):
        u = self.get_user_by_id(uid)
        if not u:
            return None
        profile = self.get_profile(uid)
        has_profile, last_plan = self._profile_flags(profile)
        return {
            "user": {
                "id": uid,
                "username": u.get("username"),
                "created_at": u.get("created_at"),
                "history_count": len(self.get_history(uid)),
                "chat_count": len(self.get_chat(uid)),
                "has_profile": has_profile,
                "last_plan": last_plan,
            },
            "profile": profile,
            "history": self.get_history(uid),
            "chat": self.get_chat(uid),
        }


# ==================== SQLite 后端（本地 / 云端沙箱通用，零安装） ====================

class SqliteStore:
    """嵌入式 SQLite：无需服务、无需安装，沙箱里也能直接跑

    - 数据库就是一个文件（默认 webapp/data/career_assistant.db）
    - 单连接 + 互斥锁：SQLite 写入本就串行，避免多连接并发打开时的只读竞态
    - WAL 模式 + busy_timeout，Flask 多线程下稳定读写
    """

    name = "sqlite"

    def __init__(self, cfg=None):
        self.cfg = dict(DEFAULT_DB_CFG["sqlite"])
        self.cfg.update(cfg or {})
        self._ready = False
        self._conn = None
        import threading
        self._lock = threading.Lock()

    def _path(self):
        return self.cfg.get("path") or SQLITE_DEFAULT_PATH

    def _get_conn(self):
        """惰性创建并复用唯一连接（须在 _lock 内使用）"""
        if self._conn is None:
            import sqlite3
            path = self._path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self._conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA busy_timeout=5000")
        return self._conn

    def ensure_schema(self):
        if self._ready:
            return True
        with self._lock:
            if self._ready:
                return True
            conn = self._get_conn()
            # 某些托管沙箱的文件系统不支持 WAL 共享内存；失败就退回默认日志模式，不影响使用
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except Exception as e:
                print(f"[db] WAL 不可用，使用默认日志模式：{e}")
            conn.executescript(SQLITE_SCHEMA)
            conn.commit()
            self._ready = True
            return True

    def _q(self, sql, args=None, fetch=True):
        self.ensure_schema()
        with self._lock:
            cur = self._get_conn().execute(sql, args or ())
            if not fetch:
                cur.connection.commit()
                return cur.lastrowid or max(cur.rowcount, 0)
            return [dict(r) for r in cur.fetchall()]

    def _exec(self, sql, args=None):
        return self._q(sql, args, fetch=False)

    # ---- 用户 ----
    def get_user_by_username(self, username):
        rows = self._q(
            "SELECT id, username, password_hash, created_at FROM users WHERE username=? LIMIT 1",
            (username,))
        if not rows:
            return None
        r = rows[0]
        return {"id": r["id"], "username": r["username"],
                "password_hash": r["password_hash"], "created_at": _dt(r["created_at"])}

    def get_user_by_id(self, uid):
        rows = self._q(
            "SELECT id, username, password_hash, created_at FROM users WHERE id=? LIMIT 1", (uid,))
        if not rows:
            return None
        r = rows[0]
        return {"id": r["id"], "username": r["username"],
                "password_hash": r["password_hash"], "created_at": _dt(r["created_at"])}

    def create_user(self, uid, username, password_hash, created_at=None):
        self._exec(
            "INSERT INTO users (id, username, password_hash, created_at) VALUES (?,?,?,?)",
            (str(uid), username, password_hash, created_at or _now()))
        return True

    def list_users_with_stats(self):
        rows = self._q(
            "SELECT u.id, u.username, u.created_at, p.data AS profile_data, "
            "  (SELECT COUNT(*) FROM history h WHERE h.user_id=u.id)      AS history_count, "
            "  (SELECT COUNT(*) FROM chat_message c WHERE c.user_id=u.id) AS chat_count "
            "FROM users u LEFT JOIN user_profile p ON p.user_id=u.id "
            "ORDER BY u.created_at DESC")
        out = []
        for r in rows:
            profile = _j(r.get("profile_data"), {})
            has_profile, last_plan = JsonStore._profile_flags(profile)
            out.append({
                "id": r["id"],
                "username": r["username"],
                "created_at": _dt(r["created_at"]),
                "history_count": int(r.get("history_count") or 0),
                "chat_count": int(r.get("chat_count") or 0),
                "has_profile": has_profile,
                "last_plan": last_plan,
            })
        return out

    def delete_user(self, uid):
        for tbl in ("user_profile", "history", "chat_message"):
            self._exec(f"DELETE FROM {tbl} WHERE user_id=?", (uid,))
        self._exec("DELETE FROM users WHERE id=?", (uid,))
        return True

    def set_password(self, uid, password_hash):
        n = self._exec("UPDATE users SET password_hash=? WHERE id=?", (password_hash, uid))
        return bool(n)

    # ---- 业务数据 ----
    def get_profile(self, uid):
        rows = self._q("SELECT data FROM user_profile WHERE user_id=? LIMIT 1", (uid,))
        return _j(rows[0]["data"], {}) if rows else {}

    def save_profile(self, uid, data):
        payload = json.dumps(data or {}, ensure_ascii=False)
        self._exec(
            "INSERT INTO user_profile (user_id, data, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
            (uid, payload, _now()))
        return True

    def get_history(self, uid):
        rows = self._q(
            "SELECT rec_id, rec_type, params, content, created_at FROM history "
            "WHERE user_id=? ORDER BY rec_id", (uid,))
        return [{"id": r["rec_id"], "type": r["rec_type"], "time": _dt(r["created_at"]),
                 "params": _j(r.get("params"), {}), "content": r.get("content") or ""}
                for r in rows]

    def add_history(self, uid, rec_type, params, content):
        self.ensure_schema()
        with self._lock:
            conn = self._get_conn()
            cur = conn.execute(
                "SELECT COALESCE(MAX(rec_id),0)+1 AS nid FROM history WHERE user_id=?", (uid,))
            nid = cur.fetchone()["nid"]
            now = _now()
            conn.execute(
                "INSERT INTO history (user_id, rec_id, rec_type, params, content, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (uid, nid, rec_type, json.dumps(params or {}, ensure_ascii=False), content, now))
            conn.commit()
            return {"id": nid, "type": rec_type, "time": now,
                    "params": params or {}, "content": content}

    def delete_history(self, uid, rec_id):
        self.ensure_schema()
        with self._lock:
            conn = self._get_conn()
            conn.execute("DELETE FROM history WHERE user_id=? AND rec_id=?", (uid, rec_id))
            # 与 JSON 后端保持一致：删除后重新编号
            conn.execute("UPDATE history SET rec_id = rec_id - 1 "
                         "WHERE user_id=? AND rec_id > ?", (uid, rec_id))
            conn.commit()
            return True

    def clear_history(self, uid):
        self._exec("DELETE FROM history WHERE user_id=?", (uid,))
        return True

    def get_chat(self, uid):
        rows = self._q(
            "SELECT role, content FROM chat_message WHERE user_id=? ORDER BY seq, id", (uid,))
        return [{"role": r["role"], "content": r.get("content") or ""} for r in rows]

    def set_chat(self, uid, messages):
        self.ensure_schema()
        with self._lock:
            conn = self._get_conn()
            conn.execute("DELETE FROM chat_message WHERE user_id=?", (uid,))
            now = _now()
            for i, m in enumerate(messages or []):
                conn.execute(
                    "INSERT INTO chat_message (user_id, seq, role, content, created_at) "
                    "VALUES (?,?,?,?,?)",
                    (uid, i, m.get("role", "user"), m.get("content", ""), now))
            conn.commit()
            return True

    def clear_user_data(self, uid):
        for tbl in ("user_profile", "history", "chat_message"):
            self._exec(f"DELETE FROM {tbl} WHERE user_id=?", (uid,))
        return True

    def get_user_detail(self, uid):
        u = self.get_user_by_id(uid)
        if not u:
            return None
        profile = self.get_profile(uid)
        has_profile, last_plan = JsonStore._profile_flags(profile)
        stats = self._q(
            "SELECT (SELECT COUNT(*) FROM history h WHERE h.user_id=?) AS history_count, "
            "       (SELECT COUNT(*) FROM chat_message c WHERE c.user_id=?) AS chat_count",
            (uid, uid))[0]
        return {
            "user": {
                "id": uid,
                "username": u.get("username"),
                "created_at": u.get("created_at"),
                "history_count": int(stats.get("history_count") or 0),
                "chat_count": int(stats.get("chat_count") or 0),
                "has_profile": has_profile,
                "last_plan": last_plan,
            },
            "profile": profile,
            "history": self.get_history(uid),
            "chat": self.get_chat(uid),
        }


# ==================== 远程 API 后端（云端沙箱 → 本机） ====================

class RemoteApiStore:
    """云端沙箱用：把数据操作转成 HTTP 请求发回本机的数据接口"""

    name = "remote_api"

    def __init__(self, cfg=None):
        self.cfg = dict(DEFAULT_DB_CFG["api"])
        self.cfg.update(cfg or {})

    def _call(self, op, **args):
        import urllib.request
        url = (self.cfg.get("url") or "").rstrip("/") + "/api/db/rpc"
        if not self.cfg.get("url"):
            raise RuntimeError("未配置 DB.api.url，无法连接本机数据接口")
        body = json.dumps({"token": self.cfg.get("token", ""), "op": op, "args": args}).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        timeout = float(self.cfg.get("timeout") or 8)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        if not res.get("ok"):
            raise RuntimeError(res.get("error") or "本机数据接口返回失败")
        return res.get("data")

    # 以下每个方法都只是一次 RPC 转发
    def get_user_by_username(self, username):
        return self._call("get_user_by_username", username=username)

    def get_user_by_id(self, uid):
        return self._call("get_user_by_id", uid=uid)

    def create_user(self, uid, username, password_hash, created_at=None):
        return self._call("create_user", uid=uid, username=username,
                          password_hash=password_hash, created_at=created_at)

    def list_users_with_stats(self):
        return self._call("list_users_with_stats")

    def delete_user(self, uid):
        return self._call("delete_user", uid=uid)

    def set_password(self, uid, password_hash):
        return self._call("set_password", uid=uid, password_hash=password_hash)

    def get_profile(self, uid):
        return self._call("get_profile", uid=uid)

    def save_profile(self, uid, data):
        return self._call("save_profile", uid=uid, data=data)

    def get_history(self, uid):
        return self._call("get_history", uid=uid)

    def add_history(self, uid, rec_type, params, content):
        return self._call("add_history", uid=uid, rec_type=rec_type, params=params, content=content)

    def delete_history(self, uid, rec_id):
        return self._call("delete_history", uid=uid, rec_id=rec_id)

    def clear_history(self, uid):
        return self._call("clear_history", uid=uid)

    def get_chat(self, uid):
        return self._call("get_chat", uid=uid)

    def set_chat(self, uid, messages):
        return self._call("set_chat", uid=uid, messages=messages)

    def clear_user_data(self, uid):
        return self._call("clear_user_data", uid=uid)

    def get_user_detail(self, uid):
        return self._call("get_user_detail", uid=uid)


# ==================== 工厂 ====================

_STORE = None


def get_store(db_cfg=None):
    """按配置返回后端实例（进程内缓存）"""
    global _STORE
    if _STORE is not None:
        return _STORE
    cfg = dict(DEFAULT_DB_CFG)
    cfg.update(db_cfg or {})
    mode = (cfg.get("mode") or "json").lower()
    if mode == "sqlite":
        _STORE = SqliteStore(cfg.get("sqlite"))
    elif mode in ("remote_api", "api", "remote"):
        _STORE = RemoteApiStore(cfg.get("api"))
    else:
        _STORE = JsonStore(cfg.get("json"))
    return _STORE


def reset_store():
    global _STORE
    _STORE = None


# RPC 操作白名单（只暴露这些方法，不允许任意调用）
RPC_OPS = [
    "get_user_by_username", "get_user_by_id", "create_user", "list_users_with_stats",
    "delete_user", "set_password", "get_profile", "save_profile", "get_history",
    "add_history", "delete_history", "clear_history", "get_chat", "set_chat",
    "clear_user_data", "get_user_detail",
]
