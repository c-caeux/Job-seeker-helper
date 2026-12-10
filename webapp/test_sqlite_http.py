# -*- coding: utf-8 -*-
"""SQLite 模式下的 HTTP 端到端测试（不调用收费的 AI 接口）"""
import json
import os
import sqlite3
import urllib.request
import urllib.error
import http.cookiejar
import sys

BASE = os.environ.get("TEST_BASE", "http://127.0.0.1:8691")
# 管理员口令从环境变量读取，不要把真实口令写进源码
ADMIN_PWD = os.environ.get("TEST_ADMIN_PWD", "")


def client():
    cj = http.cookiejar.CookieJar()
    # ProxyHandler({}) 强制绕过系统代理，避免 127.0.0.1 被转发成 502
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(cj))


def call(c, path, method="GET", body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with c.open(req, timeout=15) as r:
            return r.getcode(), json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (f"   {extra}" if extra and not cond else ""))


# ---------- 1. 状态 ----------
c0 = client()
code, st = call(c0, "/api/status")
check("状态接口显示 sqlite 且可用", st.get("db_mode") == "sqlite" and st.get("db_ok") is True, str(st))

# ---------- 2. 注册 / 登录 / 鉴权 ----------
ca, cb = client(), client()
code, r = call(ca, "/api/register", "POST", {"username": "sqlite_test_a", "password": "pass123"})
check("注册 A", code == 200 and r.get("ok") is True, str(r))
code, r = call(cb, "/api/register", "POST", {"username": "sqlite_test_b", "password": "pass456"})
check("注册 B", code == 200 and r.get("ok") is True, str(r))
code, r = call(client(), "/api/register", "POST", {"username": "sqlite_test_a", "password": "pass123"})
check("重复用户名被拒绝", code == 400, str(r))
code, r = call(ca, "/api/me")
check("会话有效", r.get("logged_in") is True and r.get("username") == "sqlite_test_a", str(r))
c_anon = client()
code, r = call(c_anon, "/api/profile")
check("未登录访问业务接口被拦截(401)", code == 401, str(code))
code, r = call(client(), "/api/login", "POST", {"username": "sqlite_test_b", "password": "pass456"})
check("B 重新登录", code == 200 and r.get("ok") is True, str(r))
code, r = call(client(), "/api/login", "POST", {"username": "sqlite_test_b", "password": "wrongpwd"})
check("错误密码被拒绝", code == 401, str(r))

# ---------- 3. 资料读写与用户隔离 ----------
code, r = call(ca, "/api/profile", "POST",
               {"major": "软件工程", "skills": "Python,Flask", "intention": "后端开发"})
check("A 写入资料", code == 200 and r.get("ok") is True, str(r))
code, r = call(ca, "/api/profile")
check("A 读回资料", r.get("major") == "软件工程" and r.get("skills") == "Python,Flask", str(r))
code, r = call(cb, "/api/profile")
check("B 看不到 A 的资料（数据隔离）", r.get("major") is None, str(r))

# ---------- 4. 历史 / 对话 接口可用 ----------
code, r = call(ca, "/api/history")
check("历史记录接口", code == 200 and isinstance(r, list), str(r))
code, r = call(ca, "/api/chat")
check("对话记录接口", code == 200 and isinstance(r, list), str(r))
code, r = call(ca, "/api/chat/clear", "POST")
check("清空对话接口", code == 200 and r.get("ok") is True, str(r))

# ---------- 5. 管理员后台 ----------
if not ADMIN_PWD:
    print("SKIP 管理员后台相关用例（未设置环境变量 TEST_ADMIN_PWD）")
    failed = [n for n, ok in results if not ok]
    print(f"{len(results) - len(failed)}/{len(results)} 通过" + (f"   失败项：{failed}" if failed else ""))
    sys.exit(1 if failed else 0)

cadm = client()
code, r = call(cadm, "/api/login", "POST", {"username": "admin", "password": ADMIN_PWD})
check("管理员登录", code == 200 and r.get("role") == "admin", str(r))
code, users = call(cadm, "/api/admin/users")
names = [u["username"] for u in users]
check("管理员可见两个测试用户", "sqlite_test_a" in names and "sqlite_test_b" in names, str(names))
code, ov = call(cadm, "/api/admin/overview")
check("概览 db_mode=sqlite", ov.get("db_mode") == "sqlite", str(ov))
uid_a = next((u["id"] for u in users if u["username"] == "sqlite_test_a"), None)
code, detail = call(cadm, f"/api/admin/users/{uid_a}")
check("管理员查看明细含资料", detail.get("profile", {}).get("major") == "软件工程", str(detail)[:200])

# ---------- 6. 管理员操作：重置密码 / 清空数据 ----------
code, r = call(cadm, f"/api/admin/users/{uid_a}/reset_password", "POST", {"password": "newpass123"})
check("管理员重置密码", code == 200 and r.get("ok") is True, str(r))
code, r = call(client(), "/api/login", "POST", {"username": "sqlite_test_a", "password": "pass123"})
check("旧密码失效", code == 401, str(r))
code, r = call(client(), "/api/login", "POST", {"username": "sqlite_test_a", "password": "newpass123"})
check("新密码可登录", code == 200 and r.get("ok") is True, str(r))
code, r = call(cadm, f"/api/admin/users/{uid_a}/data", "DELETE")
check("管理员清空用户数据", code == 200 and r.get("ok") is True, str(r))
code, detail = call(cadm, f"/api/admin/users/{uid_a}")
check("清空后资料为空", detail.get("profile") == {}, str(detail)[:200])
code, r = call(ca, "/api/data/clear", "POST")
check("用户自助一键清空", code == 200 and r.get("ok") is True, str(r))

# ---------- 7. 直查 SQLite 文件（确认真的落库） ----------
db_file = os.environ.get("TEST_DB_FILE", "")
if db_file and os.path.exists(db_file):
    conn = sqlite3.connect(db_file)
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    check("库里四张表齐全", set(tables) == {"users", "user_profile", "history", "chat_message"}, str(tables))
    row = conn.execute("SELECT password_hash FROM users WHERE username='sqlite_test_a'").fetchone()
    check("密码以哈希形式存储", bool(row) and row[0].startswith("scrypt:"), str(row)[:80])
    conn.close()
else:
    print("SKIP 直查 SQLite 文件（未设置 TEST_DB_FILE）")

# ---------- 8. 清理测试账号 ----------
code, users = call(cadm, "/api/admin/users")
for u in users:
    if u["username"] in ("sqlite_test_a", "sqlite_test_b"):
        call(cadm, f"/api/admin/users/{u['id']}", "DELETE")
code, users = call(cadm, "/api/admin/users")
check("测试账号已全部清理",
      all(u["username"] not in ("sqlite_test_a", "sqlite_test_b") for u in users), str(users))

failed = [n for n, ok in results if not ok]
print()
print(f"{len(results) - len(failed)}/{len(results)} 通过" + (f"   失败项：{failed}" if failed else ""))
sys.exit(1 if failed else 0)
