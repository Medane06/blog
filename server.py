#!/usr/bin/env python3
"""极简博客后端认证服务（零第三方依赖，Python 标准库 + SQLite）。
监听 127.0.0.1:3000，配合 Nginx /api/ 反向代理使用。
"""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
PORT = int(os.environ.get("AUTH_PORT", "3000"))
DB_PATH = os.environ.get("AUTH_DB", os.path.join(os.path.dirname(__file__), "auth.db"))
SESSION_TTL = 7 * 24 * 3600  # 7 天
COOKIE_NAME = "lab_session"

# ===== 注册限制（防止同一人批量注册多个账号）=====
# 同一 IP 在窗口期内最多注册数（默认 24 小时内 1 个）
REG_MAX_PER_IP = int(os.environ.get("AUTH_REG_MAX_PER_IP", "1"))
# 同一 IP 累计最多注册数（0 = 不限；默认 2 个）
REG_MAX_TOTAL_PER_IP = int(os.environ.get("AUTH_REG_MAX_TOTAL_PER_IP", "2"))
# 窗口时长（小时，默认 24）
REG_WINDOW_HOURS = int(os.environ.get("AUTH_REG_WINDOW_HOURS", "24"))
# 同一 IP 每小时最多提交注册请求次数（防止脚本狂刷）
REG_MAX_ATTEMPTS = int(os.environ.get("AUTH_REG_MAX_ATTEMPTS", "10"))
# 全站 24 小时最多注册数（0 = 不限；默认 30）
REG_DAILY_LIMIT = int(os.environ.get("AUTH_REG_DAILY_LIMIT", "30"))

# 写库加锁，避免多线程并发时绕过"先查后插"的限制
DB_LOCK = threading.Lock()

# 注册尝试频率限制（内存记录，服务重启后重置）
_attempt_lock = threading.Lock()
_attempt_log = {}  # ip -> [时间戳]


def register_attempt_allowed(ip: str) -> bool:
    """检查并记录一次注册尝试：同一 IP 每小时超过 REG_MAX_ATTEMPTS 次则拒绝。"""
    now = time.time()
    with _attempt_lock:
        arr = [t for t in _attempt_log.get(ip, []) if now - t < 3600]
        if len(arr) >= REG_MAX_ATTEMPTS:
            _attempt_log[ip] = arr
            return False
        arr.append(now)
        _attempt_log[ip] = arr
        # 清理过期记录，防止内存无限增长
        if len(_attempt_log) > 10000:
            for k in [k for k, v in _attempt_log.items() if not v or now - v[-1] > 3600]:
                del _attempt_log[k]
        return True


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                ip TEXT NOT NULL DEFAULT ''
            )
            """
        )
        # 旧库迁移：补上 ip 列（记录注册来源 IP，用于注册数量限制）
        cols = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        if "ip" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN ip TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            )
            """
        )
        conn.commit()


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, hex_dk = stored.split("$", 1)
    except ValueError:
        return False
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1)
    return hmac.compare_digest(dk.hex(), hex_dk)


class AuthHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # 精简日志输出
        pass

    def _send_json(self, status: int, payload: dict, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0 or length > 8192:
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return None

    def _client_ip(self) -> str:
        """获取客户端真实 IP：优先取 Nginx 传入的 X-Real-IP / X-Forwarded-For。"""
        ip = (self.headers.get("X-Real-IP") or "").strip()
        if not ip:
            xff = self.headers.get("X-Forwarded-For", "")
            if xff:
                ip = xff.split(",")[0].strip()
        if not ip:
            ip = self.client_address[0]
        return ip[:64]

    def _get_session_token(self) -> str:
        raw = self.headers.get("Cookie", "")
        if not raw:
            return ""
        c = cookies.SimpleCookie()
        c.load(raw)
        morsel = c.get(COOKIE_NAME)
        return morsel.value if morsel else ""

    def _set_session_cookie(self, token: str, max_age: int):
        return (
            "Set-Cookie",
            f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}",
        )

    def do_GET(self):
        if self.path != "/api/me":
            return self._send_json(404, {"error": "Not found"})
        token = self._get_session_token()
        if not token:
            return self._send_json(200, {"loggedIn": False})
        now = int(time.time())
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute(
                "SELECT username, expires_at FROM sessions WHERE token = ?", (token,)
            ).fetchone()
            if not row or row[1] < now:
                if row:
                    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                    conn.commit()
                return self._send_json(200, {"loggedIn": False})
            return self._send_json(200, {"loggedIn": True, "username": row[0]})

    def do_POST(self):
        if self.path == "/api/logout":
            token = self._get_session_token()
            if token:
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                    conn.commit()
            return self._send_json(200, {"ok": True}, [self._set_session_cookie("", 0)])

        data = self._read_json()
        if not isinstance(data, dict):
            return self._send_json(400, {"error": "请求格式错误"})
        username = str(data.get("username", "")).strip()
        password = str(data.get("password", ""))
        if not (2 <= len(username) <= 24) or not (4 <= len(password) <= 64):
            return self._send_json(400, {"error": "用户名需 2-24 位，密码需 4-64 位"})

        now = int(time.time())
        if self.path == "/api/register":
            ip = self._client_ip()
            # 频率限制：同一 IP 每小时最多尝试若干次
            if not register_attempt_allowed(ip):
                return self._send_json(429, {"error": "操作过于频繁，请稍后再试"})
            pw_hash = hash_password(password)
            token = secrets.token_urlsafe(32)
            # 查限制 + 写入放在同一把锁里，避免并发请求绕过限制
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                # 全站 24 小时总量限制（防分布式批量注册）
                if REG_DAILY_LIMIT > 0:
                    cnt = conn.execute(
                        "SELECT COUNT(*) FROM users WHERE created_at >= ?", (now - 86400,)
                    ).fetchone()[0]
                    if cnt >= REG_DAILY_LIMIT:
                        return self._send_json(429, {"error": "今日注册名额已满，请明天再试"})
                # 同一 IP 窗口期内数量限制
                if REG_MAX_PER_IP > 0:
                    cnt = conn.execute(
                        "SELECT COUNT(*) FROM users WHERE ip = ? AND created_at >= ?",
                        (ip, now - REG_WINDOW_HOURS * 3600),
                    ).fetchone()[0]
                    if cnt >= REG_MAX_PER_IP:
                        return self._send_json(
                            429,
                            {
                                "error": f"同一网络 {REG_WINDOW_HOURS} 小时内最多注册 "
                                f"{REG_MAX_PER_IP} 个账号，请稍后再试"
                            },
                        )
                # 同一 IP 累计数量上限
                if REG_MAX_TOTAL_PER_IP > 0:
                    cnt = conn.execute(
                        "SELECT COUNT(*) FROM users WHERE ip = ?", (ip,)
                    ).fetchone()[0]
                    if cnt >= REG_MAX_TOTAL_PER_IP:
                        return self._send_json(
                            429,
                            {"error": f"当前网络注册的账号数已达上限（{REG_MAX_TOTAL_PER_IP} 个）"},
                        )
                try:
                    conn.execute(
                        "INSERT INTO users (username, password_hash, created_at, ip) VALUES (?, ?, ?, ?)",
                        (username, pw_hash, now, ip),
                    )
                    conn.execute(
                        "INSERT INTO sessions (token, username, expires_at) VALUES (?, ?, ?)",
                        (token, username, now + SESSION_TTL),
                    )
                    conn.commit()
                except sqlite3.IntegrityError:
                    return self._send_json(409, {"error": "用户名已存在"})
            return self._send_json(
                200,
                {"ok": True, "username": username},
                [self._set_session_cookie(token, SESSION_TTL)],
            )

        if self.path == "/api/login":
            with sqlite3.connect(DB_PATH) as conn:
                row = conn.execute(
                    "SELECT password_hash FROM users WHERE username = ?", (username,)
                ).fetchone()
                if not row or not verify_password(password, row[0]):
                    return self._send_json(401, {"error": "用户名或密码错误"})
                token = secrets.token_urlsafe(32)
                conn.execute(
                    "INSERT INTO sessions (token, username, expires_at) VALUES (?, ?, ?)",
                    (token, username, now + SESSION_TTL),
                )
                conn.commit()
            return self._send_json(
                200,
                {"ok": True, "username": username},
                [self._set_session_cookie(token, SESSION_TTL)],
            )

        return self._send_json(404, {"error": "Not found"})


if __name__ == "__main__":
    init_db()
    print(f"Auth server listening on http://{HOST}:{PORT} (db: {DB_PATH})")
    ThreadingHTTPServer((HOST, PORT), AuthHandler).serve_forever()
