# -*- coding: utf-8 -*-
"""
auth.py —— 用户库与会话（MySQL / SQLite 双后端）
================================================================
11-06 组会：老师要求上 MySQL。这份代码同时支持两种数据库，靠 gui/db.json 切换：

  1. 默认使用本地 SQLite；如需 MySQL，可在 gui/db.json 中提供本机配置
  2. MySQL 连不上（没启动 / 没装 / 密码不对）→ 自动退回 SQLite（gui/data/users.db）
     并打印一行提示，系统照常能用，不会因为数据库没起来就打不开
  3. 想强制用 SQLite：设环境变量 SIMGEN_DB=sqlite，或把 db.json 的 backend 改成 sqlite

上层（app.py / 网页）只调本文件的函数，不关心底下是哪种库。

表结构：
  users     账号、密码哈希、角色、单位、创建时间、最后登录
  sessions  登录令牌（cookie 里的那个字符串），带过期时间

密码不存明文：每个用户一个随机盐，PBKDF2-HMAC-SHA256 迭代 12 万次。
所以换库不会让人“看到密码”——哈希和盐原样搬过去，密码照样不可还原。
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from datetime import datetime

try:                                  # MySQL 驱动（没装就走 SQLite，不影响启动）
    import pymysql
    import pymysql.cursors
except Exception:                     # pragma: no cover
    pymysql = None

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "users.db")      # SQLite 兜底文件
CFG_PATH = os.path.join(HERE, "db.json")              # MySQL 连接配置

DEFAULT_CFG = {
    # A fresh checkout must run without a local database server or credentials.
    # Set SIMGEN_DB=mysql and provide gui/db.json for a MySQL deployment.
    "backend": "sqlite",
    "host": "127.0.0.1",
    "port": 3306,
    "user": "root",
    "password": "",
    "database": "simgen",
}

# 用户类型：以后要加一类用户，只在这里加一项即可（前端下拉、账号前缀、
# 界面布局都会自动跟着变，不用改 login.html / register.html）。
#   cn     显示名称
#   prefix 自动分配账号的前缀
#   ui     该角色使用哪套操作界面（police=警务处置版 / internal=仿真研发版）
#   desc   登录页下拉里的一句说明
ROLE_META = {
    "police":   {"cn": "公安用户", "prefix": "GA", "ui": "police",
                 "desc": "预警处置 · 设备布防"},
    "internal": {"cn": "内部用户", "prefix": "NK", "ui": "internal",
                 "desc": "仿真推演 · 算法验证"},
}
ROLES = {k: v["cn"] for k, v in ROLE_META.items()}
PREFIX = {k: v["prefix"] for k, v in ROLE_META.items()}

PBKDF2_ROUNDS = 120000
SESSION_DAYS = 7


# ---------------------------------------------------------------- 配置与选库
def load_cfg() -> dict:
    cfg = dict(DEFAULT_CFG)
    if os.path.isfile(CFG_PATH):
        try:
            with open(CFG_PATH, encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
        except Exception as e:
            print("[账号库] db.json 读取失败（%s），用默认配置" % e)
    return cfg


_BACKEND = None          # "mysql" / "sqlite"，第一次用的时候决定
_LAST_ERROR = ""


def _mysql_connect(cfg: dict):
    return pymysql.connect(host=cfg["host"], port=int(cfg["port"]),
                           user=cfg["user"], password=cfg["password"],
                           database=cfg["database"], charset="utf8mb4",
                           autocommit=False, connect_timeout=3)


def backend() -> str:
    """决定这次用哪个库：能连上 MySQL 就用 MySQL，否则退回 SQLite。"""
    global _BACKEND, _LAST_ERROR
    if _BACKEND:
        return _BACKEND
    cfg = load_cfg()
    want = (os.environ.get("SIMGEN_DB") or cfg.get("backend") or "").lower()
    if want == "mysql" and pymysql is None:
        # 装了 MySQL 但 Python 里没有驱动，是最容易被忽略的一种"假 MySQL"，
        # 这里必须喊出来，否则程序会静悄悄的写回 SQLite。
        _LAST_ERROR = "未安装 pymysql 驱动（pip install pymysql cryptography）"
        print("[账号库] %s" % _LAST_ERROR)
        print("[账号库] 已自动退回 SQLite：%s" % DB_PATH)
    if want == "mysql" and pymysql is not None:
        try:
            _mysql_connect(cfg).close()
            _BACKEND = "mysql"
            print("[账号库] 使用 MySQL：%s@%s:%s/%s" %
                  (cfg["user"], cfg["host"], cfg["port"], cfg["database"]))
            return _BACKEND
        except Exception as e:
            _LAST_ERROR = str(e)
            print("[账号库] MySQL 连不上（%s）" % e)
            print("[账号库] 已自动退回 SQLite：%s" % DB_PATH)
    _BACKEND = "sqlite"
    return _BACKEND


def db_info() -> dict:
    cfg = load_cfg()
    b = backend()
    if b == "mysql":
        return {"backend": "mysql", "label": "MySQL",
                "detail": "%s:%s/%s" % (cfg["host"], cfg["port"], cfg["database"])}
    return {"backend": "sqlite", "label": "SQLite", "detail": DB_PATH,
            "note": ("MySQL 未连接：" + _LAST_ERROR) if _LAST_ERROR else ""}


# ---------------------------------------------------------------- 连接封装
class _Q:
    """把 SQLite 的 ? 占位符和 MySQL 的 %s 统一起来，上层只写 ?。"""

    def __init__(self, cur, is_mysql: bool):
        self._cur = cur
        self._mysql = is_mysql

    def execute(self, sql: str, params=()):
        if self._mysql:
            sql = sql.replace("?", "%s")
        self._cur.execute(sql, tuple(params or ()))
        return self

    def executemany(self, sql: str, seq):
        if self._mysql:
            sql = sql.replace("?", "%s")
        self._cur.executemany(sql, seq)
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def lastrowid(self):
        return self._cur.lastrowid


class _Conn:
    """with 用法和 sqlite3 一样：正常退出提交，出错回滚，最后关闭。"""

    def __init__(self):
        self.backend = backend()
        if self.backend == "mysql":
            self._raw = _mysql_connect(load_cfg())
            self._cur = self._raw.cursor(pymysql.cursors.DictCursor)
        else:
            os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
            self._raw = sqlite3.connect(DB_PATH, timeout=5)
            self._raw.row_factory = sqlite3.Row
            self._cur = self._raw.cursor()

    def __enter__(self) -> _Q:
        return _Q(self._cur, self.backend == "mysql")

    def __exit__(self, et, ev, tb):
        try:
            if et is None:
                self._raw.commit()
            else:
                self._raw.rollback()
        finally:
            self._cur.close()
            self._raw.close()
        return False


def _conn() -> _Conn:
    return _Conn()


# ---------------------------------------------------------------- 建表
_DDL_MYSQL = [
    """CREATE TABLE IF NOT EXISTS users(
        id           INT PRIMARY KEY AUTO_INCREMENT,
        username     VARCHAR(64) UNIQUE NOT NULL,
        pwd_hash     VARCHAR(128) NOT NULL,
        salt         VARCHAR(64) NOT NULL,
        role         VARCHAR(32) NOT NULL,
        display_name VARCHAR(64) DEFAULT '',
        unit         VARCHAR(128) DEFAULT '',
        created_at   VARCHAR(32),
        last_login   VARCHAR(32),
        INDEX idx_users_role (role)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sessions(
        token      VARCHAR(96) PRIMARY KEY,
        user_id    INT NOT NULL,
        created_at VARCHAR(32),
        expires_at DOUBLE,
        INDEX idx_sessions_user (user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
]

_DDL_SQLITE = [
    """CREATE TABLE IF NOT EXISTS users(
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        username     TEXT UNIQUE NOT NULL,
        pwd_hash     TEXT NOT NULL,
        salt         TEXT NOT NULL,
        role         TEXT NOT NULL,
        display_name TEXT DEFAULT '',
        unit         TEXT DEFAULT '',
        created_at   TEXT,
        last_login   TEXT)""",
    """CREATE TABLE IF NOT EXISTS sessions(
        token      TEXT PRIMARY KEY,
        user_id    INTEGER NOT NULL,
        created_at TEXT,
        expires_at REAL)""",
    "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)",
]


def init_db() -> None:
    ddl = _DDL_MYSQL if backend() == "mysql" else _DDL_SQLITE
    with _conn() as c:
        for stmt in ddl:
            c.execute(stmt)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 密码
def _hash(pwd: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"),
                               bytes.fromhex(salt), PBKDF2_ROUNDS).hex()


# ---------------------------------------------------------------- 账号
def gen_username(role: str) -> str:
    """分配一个纯数字账号：100001、100002 …（老师：别带横杠，一串数字最好念）。"""
    with _conn() as c:
        rows = c.execute("SELECT username FROM users").fetchall()
    nums = []
    for r in rows:                                   # MySQL 返回 dict，SQLite 返回元组
        v = r["username"] if isinstance(r, dict) else r[0]
        if v and str(v).isdigit():
            nums.append(int(v))
    return str(100001 if not nums else max(max(nums) + 1, 100001))


def create_user(username: str, pwd: str, role: str,
                display_name: str = "", unit: str = "") -> dict:
    if role not in ROLES:
        return {"ok": False, "msg": "用户类型不正确"}
    if len(pwd) < 6:
        return {"ok": False, "msg": "密码至少 6 位"}
    username = (username or "").strip() or gen_username(role)
    if not username:
        return {"ok": False, "msg": "账号不能为空"}
    if len(username) > 64:
        return {"ok": False, "msg": "账号太长（上限 64 字符）"}
    salt = secrets.token_hex(16)
    try:
        with _conn() as c:
            c.execute("""INSERT INTO users(username, pwd_hash, salt, role,
                                           display_name, unit, created_at)
                         VALUES(?,?,?,?,?,?,?)""",
                      (username, _hash(pwd, salt), salt, role,
                       display_name or "", unit or "", _now()))
    except Exception as e:
        if "Duplicate" in str(e) or "UNIQUE" in str(e).upper() or "1062" in str(e):
            return {"ok": False, "msg": "该账号已存在，请换一个"}
        return {"ok": False, "msg": "写入账号库失败：%s" % e}
    return {"ok": True, "username": username}


def verify(username: str, pwd: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM users WHERE username=?", ((username or "").strip(),)).fetchone()
        if not row:
            return None
        if not secrets.compare_digest(row["pwd_hash"], _hash(pwd, row["salt"])):
            return None
        c.execute("UPDATE users SET last_login=? WHERE id=?", (_now(), row["id"]))
        return _public(row)


def _public(row) -> dict:
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "role_cn": ROLES.get(row["role"], row["role"]),
            "role_ui": ROLE_META.get(row["role"], {}).get("ui", row["role"]),
            "display_name": row["display_name"] or row["username"],
            "unit": row["unit"] or "", "last_login": row["last_login"] or ""}


def get_user(uid: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        return _public(row) if row else None


def list_users() -> list:
    with _conn() as c:
        rows = c.execute("SELECT * FROM users ORDER BY id").fetchall()
        return [_public(r) for r in rows]


def set_password(username: str, pwd: str) -> bool:
    """重置密码（密码忘了只能走这条路，没法“查回来”）。"""
    if len(pwd) < 6:
        return False
    salt = secrets.token_hex(16)
    with _conn() as c:
        cur = c.execute("UPDATE users SET pwd_hash=?, salt=? WHERE username=?",
                        (_hash(pwd, salt), salt, username))
        return cur._cur.rowcount > 0


def delete_user(username: str) -> bool:
    with _conn() as c:
        cur = c.execute("DELETE FROM users WHERE username=?", (username,))
        return cur._cur.rowcount > 0


# ---------------------------------------------------------------- 会话
def new_session(uid: int) -> str:
    token = secrets.token_urlsafe(32)
    exp = time.time() + SESSION_DAYS * 86400
    with _conn() as c:
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
        c.execute("INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES(?,?,?,?)",
                  (token, uid, _now(), exp))
    return token


def get_session(token: str) -> dict | None:
    if not token:
        return None
    with _conn() as c:
        row = c.execute("""SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
                           WHERE s.token=? AND s.expires_at > ?""",
                        (token, time.time())).fetchone()
        return _public(row) if row else None


def drop_session(token: str) -> None:
    if token:
        with _conn() as c:
            c.execute("DELETE FROM sessions WHERE token=?", (token,))


def count_users() -> int:
    with _conn() as c:
        row = c.execute("SELECT COUNT(*) n FROM users").fetchone()
        return int(row["n"])


# ---------------------------------------------------------------- 演示账号
def seed_demo() -> list:
    """首次运行时建两个可登录的演示账号，方便直接演示；正式部署前请改密码。"""
    if count_users():
        return []
    made = []
    for role, pwd, name, unit in (
        ("police", "police123", "指挥席", "北京市公安局"),
        ("internal", "internal123", "仿真席", "实验室"),
    ):
        u = gen_username(role)
        r = create_user(u, pwd, role, name, unit)
        if r.get("ok"):
            made.append({"username": u, "pwd": pwd, "role": role})
    return made


if __name__ == "__main__":
    init_db()
    info = db_info()
    made = seed_demo()
    print("账号库：", info["label"], info["detail"])
    print("账号数：", count_users())
    for m in made:
        print("新建演示账号 %s / %s（%s）" % (m["username"], m["pwd"], ROLES[m["role"]]))
