# -*- coding: utf-8 -*-
"""
migrate_to_mysql.py —— 把旧 SQLite 账号库搬到 MySQL
================================================================
用法（在项目根目录）：
    .venv\\Scripts\\python.exe tools\\migrate_to_mysql.py

做什么：
  1. 读 gui/data/users.db（SQLite）里的全部账号
  2. 连 MySQL（配置见 gui/db.json），建表
  3. 逐条搬过去：账号、密码哈希、盐、角色、姓名、单位、创建时间、最后登录
     密码哈希和盐是原样搬的，所以原来能登录的账号，搬完照样能登录，密码不变
  4. 已存在的账号跳过，不会覆盖

加 --dry 只看会搬多少条，不写库。
"""
from __future__ import annotations

import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "gui"))

import auth  # noqa: E402


def main() -> int:
    dry = "--dry" in sys.argv
    if not os.path.isfile(auth.DB_PATH):
        print("没找到 SQLite 账号库：", auth.DB_PATH)
        print("（说明这台机器一直是 MySQL 在跑，不需要迁移）")
        return 0

    src = sqlite3.connect(auth.DB_PATH)
    src.row_factory = sqlite3.Row
    rows = src.execute("SELECT * FROM users ORDER BY id").fetchall()
    src.close()
    print("SQLite 里有 %d 个账号：%s" % (len(rows), [r["username"] for r in rows]))
    if dry:
        return 0

    # 强制走 MySQL（忽略 db.json 里的 backend，便于临时试）
    auth._BACKEND = "mysql"
    info = auth.db_info()
    print("目标库：", info["label"], info["detail"])
    auth.init_db()

    moved = skipped = 0
    with auth._conn() as c:
        for r in rows:
            if c.execute("SELECT 1 FROM users WHERE username=?", (r["username"],)).fetchone():
                skipped += 1
                continue
            c.execute("""INSERT INTO users(username, pwd_hash, salt, role,
                                           display_name, unit, created_at, last_login)
                         VALUES(?,?,?,?,?,?,?,?)""",
                      (r["username"], r["pwd_hash"], r["salt"], r["role"],
                       r["display_name"] or "", r["unit"] or "",
                       r["created_at"], r["last_login"]))
            moved += 1

    print("搬迁完成：新增 %d 个，跳过（已存在）%d 个，MySQL 现有 %d 个账号"
          % (moved, skipped, auth.count_users()))
    print("原 SQLite 文件没有动，作为备份留着：", auth.DB_PATH)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
