# -*- coding: utf-8 -*-
"""
show_users.py —— 查看与管理账号库（MySQL / SQLite 自适应）

用法（在项目根目录 F:\\sim_gen 下）：
    .venv\\Scripts\\python tools\\show_users.py                  列出全部账号
    .venv\\Scripts\\python tools\\show_users.py --reset GA-311083 重置该账号密码（随机生成）
    .venv\\Scripts\\python tools\\show_users.py --del   GA-311083 删除该账号

也可以直接双击 scripts\\查看账号.bat。

走哪个库由 gui/db.json 决定：MySQL 连得上就用 MySQL（F:\\mysql 里那个 simgen 库），
连不上自动退回 gui/data/users.db。顶部会打印实际用的库。

说明：密码不存明文，库里只有 PBKDF2 哈希 + 盐，所以「查看密码」是做不到的，
      只能重置。这是有意为之：数据库文件泄露也拿不到密码。
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "gui"))

import auth  # noqa: E402


# ---------------------------------------------------------------- 表格对齐
def _w(s: str) -> int:
    """显示宽度：中文算 2 格。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def _pad(s: str, width: int) -> str:
    s = str(s)
    return s + " " * max(0, width - _w(s))


def _table(rows, headers, widths):
    line = "  ".join(_pad(h, w) for h, w in zip(headers, widths))
    print(line)
    print("-" * _w(line))
    for r in rows:
        print("  ".join(_pad(v, w) for v, w in zip(r, widths)))


# ---------------------------------------------------------------- 主流程
def cmd_list():
    users = auth.list_users()
    data = [(u["username"], u["role_cn"], u["display_name"] or "-", u["unit"] or "-",
             (u["last_login"] or "从未登录")) for u in users]

    info = auth.db_info()
    print()
    print("账号库：", info["label"], "—", info["detail"])
    if info.get("note"):
        print("        （%s）" % info["note"])
    print("账号数：%d" % len(data))
    print()
    if data:
        _table(data, ["账号", "角色", "姓名", "单位", "最后登录"], [14, 10, 10, 16, 21])
    print()
    print("密码是 PBKDF2 哈希，不可还原；忘记密码用 --reset 重置。")
    print()


def cmd_reset(username, pwd=None):
    users = {u["username"] for u in auth.list_users()}
    if username not in users:
        print("没有这个账号：", username)
        sys.exit(2)
    pwd = pwd or secrets.token_urlsafe(6)
    if not auth.set_password(username, pwd):
        print("重置失败（密码至少 6 位）")
        sys.exit(2)
    print("已重置 %s 的密码：%s" % (username, pwd))
    print("（旧密码立即失效；该账号已登录的会话仍然有效，直到过期或退出）")


def cmd_del(username):
    users = auth.list_users()
    if username not in {u["username"] for u in users}:
        print("没有这个账号：", username)
        sys.exit(2)
    if len(users) <= 1:
        print("这是最后一个账号，删掉就没人能登录了，已取消。")
        sys.exit(3)
    auth.delete_user(username)
    print("已删除账号：", username)


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--reset", metavar="账号", help="重置该账号密码")
    ap.add_argument("--pwd", metavar="新密码", help="配合 --reset 指定新密码，省略则随机生成")
    ap.add_argument("--del", dest="delete", metavar="账号", help="删除该账号")
    a = ap.parse_args()

    auth.init_db()
    if a.reset:
        cmd_reset(a.reset, a.pwd)
    elif a.delete:
        cmd_del(a.delete)
    else:
        cmd_list()


if __name__ == "__main__":
    main()
