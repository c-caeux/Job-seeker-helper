# -*- coding: utf-8 -*-
"""SqliteStore 全流程自测（隔离临时目录，模拟云端沙箱的全新环境）"""
import os
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import SqliteStore, JsonStore  # noqa: E402

passed, failed = [], []


def check(name, cond):
    (passed if cond else failed).append(name)
    print(("PASS " if cond else "FAIL ") + name)


tmp = tempfile.mkdtemp(prefix="sqlite_test_")
db_path = os.path.join(tmp, "sub", "test.db")
s = SqliteStore({"path": db_path})

# 1. 全新环境自动建表（路径的父目录都不存在时也能建）
check("ensure_schema 自动建库建表", s.ensure_schema() is True and os.path.exists(db_path))

# 2. WAL 模式
import sqlite3
conn = sqlite3.connect(db_path)
wal = conn.execute("PRAGMA journal_mode").fetchone()[0]
conn.close()
check("WAL 模式已开启", wal.lower() == "wal")

# 3. 用户
check("create_user", s.create_user("u1", "alice", "hash_a") is True)
check("create_user2", s.create_user("u2", "bob", "hash_b") is True)
check("get_user_by_username", (s.get_user_by_username("alice") or {}).get("id") == "u1")
check("get_user_by_id", (s.get_user_by_id("u2") or {}).get("username") == "bob")
try:
    s.create_user("uX", "alice", "hash_x")
    _dup_blocked = False
except Exception:
    _dup_blocked = True
check("用户名唯一约束拦截重复注册", _dup_blocked)
check("set_password", s.set_password("u1", "hash_a2") is True and
      s.get_user_by_id("u1")["password_hash"] == "hash_a2")

# 4. 资料 upsert
s.save_profile("u1", {"major": "计算机", "skills": "Python", "career_plan": "后端工程师方向……" * 30})
s.save_profile("u1", {"major": "软件工程", "skills": "Python,Flask"})
p = s.get_profile("u1")
check("save_profile upsert 覆盖", p.get("major") == "软件工程" and "career_plan" not in p)

# 5. 历史记录
r1 = s.add_history("u1", "职业规划", {"major": "软件工程"}, "规划内容甲" * 500)
r2 = s.add_history("u1", "简历优化", {}, "简历内容乙" * 500)
r3 = s.add_history("u1", "岗位匹配", {"job": "后端"}, "匹配内容丙")
check("add_history 自增 id", (r1["id"], r2["id"], r3["id"]) == (1, 2, 3))
check("delete_history 重新编号", s.delete_history("u1", 2) is True and
      [h["id"] for h in s.get_history("u1")] == [1, 2] and
      s.get_history("u1")[1]["type"] == "岗位匹配")
check("clear_history", s.clear_history("u1") is True and s.get_history("u1") == [])
s.add_history("u1", "职业规划", {}, "内容")
s.add_history("u2", "简历优化", {}, "内容")

# 6. 对话
check("set_chat", s.set_chat("u1", [{"role": "user", "content": "你好"}, {"role": "assistant", "content": "你好！我是小智"}]) is True)
check("get_chat", len(s.get_chat("u1")) == 2 and s.get_chat("u1")[1]["role"] == "assistant")

# 7. 统计与详情
stats = s.list_users_with_stats()
check("list_users_with_stats", len(stats) == 2)
d = s.get_user_detail("u1")
check("get_user_detail", d and d["user"]["chat_count"] == 2 and d["user"]["history_count"] == 1
      and d["profile"].get("major") == "软件工程")

# 8. 清空与删除
check("clear_user_data", s.clear_user_data("u1") is True and s.get_chat("u1") == [] and s.get_history("u1") == [])
check("delete_user", s.delete_user("u2") is True and s.get_user_by_id("u2") is None)
check("删除后统计", len(s.list_users_with_stats()) == 1)

# 9. 并发写（模拟沙箱 threaded Flask 多请求同时写同一用户）
s.clear_user_data("u1")
errs = []

def worker(i):
    try:
        for j in range(10):
            s.add_history("u1", f"并发类型{i}", {"i": i}, f"内容{i}-{j}")
    except Exception as e:  # noqa: BLE001
        errs.append(e)

threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
[t.start() for t in threads]
[t.join() for t in threads]
check("8线程并发写无异常", errs == [])
check("并发写后记录数=80", len(s.get_history("u1")) == 80)

print()
print(f"通过 {len(passed)} / {len(passed) + len(failed)}")
if failed:
    print("失败项：", failed)
    sys.exit(1)
import shutil
shutil.rmtree(tmp, ignore_errors=True)
print("临时目录已清理")
