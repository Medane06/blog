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
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
PORT = int(os.environ.get("AUTH_PORT", "3000"))
DB_PATH = os.environ.get("AUTH_DB", os.path.join(os.path.dirname(__file__), "auth.db"))
SESSION_TTL = 7 * 24 * 3600  # 7 天
COOKIE_NAME = "lab_session"


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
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
            pw_hash = hash_password(password)
            try:
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute(
                        "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                        (username, pw_hash, now),
                    )
                    token = secrets.token_urlsafe(32)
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
