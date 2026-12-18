#!/usr/bin/env python3
"""极简博客后端认证服务（零第三方依赖，Python 标准库 + SQLite）。
监听 127.0.0.1:3000，配合 Nginx /api/ 反向代理使用。
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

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

# ===== 在线聊天室（/api/chat/*）参数 =====
CHAT_CODE_RE = re.compile(r"^[A-Z0-9]{4,12}$")          # 房间码：4-12 位大写字母 / 数字
CHAT_MAX_TEXT = 2000                                     # 单条消息最长字数
CHAT_MAX_NAME = 30                                       # 群名最长字数
CHAT_MAX_AVATAR_EMOJI = 16                               # 文本头像（emoji）最大长度
CHAT_MAX_AVATAR_IMAGE = 40000                            # 图片头像 data URL 最大长度
CHAT_ONLINE_SECONDS = 20                                 # 多久没心跳算离线
CHAT_BODY_MAX = 65536                                    # chat 接口请求体上限（头像图片用）
AVATAR_DATA_RE = re.compile(r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$")


def normalize_avatar(value):
    """校验 / 规整头像字段。返回 (是否合法, 规整后的值)：
    · 空字符串 → 清空头像（前端回退为首字母头像）
    · data:image/(png|jpeg|webp);base64,... 且长度受限 → 图片头像
    · 其他短文本（emoji 等，≤16 字符）→ 文本头像"""
    if not isinstance(value, str):
        return False, ""
    v = value.strip()
    if v == "":
        return True, ""
    if v.startswith("data:"):
        if len(v) > CHAT_MAX_AVATAR_IMAGE or not AVATAR_DATA_RE.match(v):
            return False, ""
        return True, v
    if len(v) > CHAT_MAX_AVATAR_EMOJI:
        return False, ""
    # 不允许换行 / 控制字符
    if any(ord(ch) < 32 for ch in v):
        return False, ""
    return True, v


def normalize_room_code(value) -> str:
    """房间码规整：去空白并转大写（不合法返回空串）"""
    code = re.sub(r"\s+", "", str(value or "")).upper()
    return code if CHAT_CODE_RE.match(code) else ""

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
        # 旧库迁移：补上头像列（聊天室用；emoji 短文本或 data URL）
        if "avatar" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN avatar TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            )
            """
        )
        # ===== 在线聊天室数据表 =====
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_rooms (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                avatar TEXT NOT NULL DEFAULT '💬',
                owner TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_members (
                code TEXT NOT NULL,
                username TEXT NOT NULL,
                joined_at INTEGER NOT NULL,
                last_seen INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (code, username)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL,
                username TEXT NOT NULL,
                text TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'text',
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_code_id ON chat_messages (code, id)"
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

    def _read_json(self, max_len=8192):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0 or length > max_len:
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

    def _current_user(self) -> str:
        """根据会话 Cookie 取当前登录用户名；未登录 / 过期返回空串。"""
        token = self._get_session_token()
        if not token:
            return ""
        now = int(time.time())
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute(
                "SELECT username, expires_at FROM sessions WHERE token = ?", (token,)
            ).fetchone()
            if not row or row[1] < now:
                if row:
                    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                    conn.commit()
                return ""
            return row[0]

    # ========== 在线聊天室（/api/chat/*） ==========
    def _chat_room_dict(self, conn, code: str):
        """读取房间信息（含成员数）"""
        row = conn.execute(
            "SELECT code, name, avatar, owner, created_at FROM chat_rooms WHERE code = ?",
            (code,),
        ).fetchone()
        if not row:
            return None
        cnt = conn.execute(
            "SELECT COUNT(*) FROM chat_members WHERE code = ?", (code,)
        ).fetchone()[0]
        return {
            "code": row[0], "name": row[1], "avatar": row[2],
            "owner": row[3], "createdAt": row[4], "memberCount": cnt,
        }

    def _chat_is_member(self, conn, code: str, username: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM chat_members WHERE code = ? AND username = ?", (code, username)
        ).fetchone() is not None

    def _chat_system_msg(self, conn, code: str, actor: str, text: str, now: int):
        conn.execute(
            "INSERT INTO chat_messages (code, username, text, kind, created_at) VALUES (?, ?, ?, 'system', ?)",
            (code, actor, text, now),
        )

    def _handle_chat_get(self, parsed):
        """聊天室 GET 接口：/api/chat/rooms、/api/chat/sync"""
        username = self._current_user()
        if not username:
            return self._send_json(401, {"error": "请先登录"})
        now = int(time.time())
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/chat/rooms":
            with sqlite3.connect(DB_PATH) as conn:
                avatar = conn.execute(
                    "SELECT avatar FROM users WHERE username = ?", (username,)
                ).fetchone()
                rows = conn.execute(
                    """
                    SELECT r.code, r.name, r.avatar, r.owner, r.created_at,
                           (SELECT COUNT(*) FROM chat_members m WHERE m.code = r.code) AS cnt,
                           (SELECT text FROM chat_messages g WHERE g.code = r.code ORDER BY g.id DESC LIMIT 1) AS last_text,
                           (SELECT kind FROM chat_messages g WHERE g.code = r.code ORDER BY g.id DESC LIMIT 1) AS last_kind,
                           (SELECT created_at FROM chat_messages g WHERE g.code = r.code ORDER BY g.id DESC LIMIT 1) AS last_at,
                           (SELECT MAX(g.id) FROM chat_messages g WHERE g.code = r.code) AS last_id
                    FROM chat_rooms r
                    JOIN chat_members m ON m.code = r.code AND m.username = ?
                    ORDER BY COALESCE(last_at, r.created_at) DESC, r.created_at DESC
                    """,
                    (username,),
                ).fetchall()
            rooms = [
                {
                    "code": r[0], "name": r[1], "avatar": r[2], "owner": r[3],
                    "createdAt": r[4], "memberCount": r[5],
                    "lastText": (r[6] or ""), "lastKind": (r[7] or ""),
                    "lastAt": r[8] or 0, "lastId": r[9] or 0,
                }
                for r in rows
            ]
            return self._send_json(200, {
                "ok": True, "username": username,
                "avatar": avatar[0] if avatar else "", "rooms": rooms,
            })

        if path == "/api/chat/sync":
            code = normalize_room_code((qs.get("code") or [""])[0])
            if not code:
                return self._send_json(400, {"error": "房间码格式不正确"})
            try:
                after = int((qs.get("after") or ["0"])[0])
            except ValueError:
                after = 0
            after = max(0, after)
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                if not self._chat_is_member(conn, code, username):
                    return self._send_json(403, {"error": "你不在该群聊中"})
                conn.execute(
                    "UPDATE chat_members SET last_seen = ? WHERE code = ? AND username = ?",
                    (now, code, username),
                )
                room = self._chat_room_dict(conn, code)
                if not room:
                    return self._send_json(404, {"error": "群聊不存在"})
                mem_rows = conn.execute(
                    """SELECT m.username, m.joined_at, m.last_seen, COALESCE(u.avatar, '')
                       FROM chat_members m LEFT JOIN users u ON u.username = m.username
                       WHERE m.code = ? ORDER BY m.joined_at ASC, m.username ASC""",
                    (code,),
                ).fetchall()
                members = [
                    {
                        "username": r[0], "joinedAt": r[1],
                        "online": (now - r[2]) <= CHAT_ONLINE_SECONDS,
                        "avatar": r[3] or "",
                        "isOwner": r[0] == room["owner"],
                    }
                    for r in mem_rows
                ]
                avatar_map = {m["username"]: m["avatar"] for m in members}
                if after > 0:
                    msg_rows = conn.execute(
                        """SELECT id, username, text, kind, created_at FROM chat_messages
                           WHERE code = ? AND id > ? ORDER BY id ASC LIMIT 300""",
                        (code, after),
                    ).fetchall()
                else:
                    msg_rows = conn.execute(
                        """SELECT id, username, text, kind, created_at FROM chat_messages
                           WHERE code = ? ORDER BY id DESC LIMIT 80""",
                        (code,),
                    ).fetchall()
                    msg_rows = list(reversed(msg_rows))
                conn.commit()
                me_avatar = avatar_map.get(username, "")
                if username not in avatar_map:
                    r = conn.execute(
                        "SELECT avatar FROM users WHERE username = ?", (username,)
                    ).fetchone()
                    me_avatar = (r[0] or "") if r else ""
                messages = [
                    {
                        "id": r[0], "username": r[1], "text": r[2], "kind": r[3],
                        "createdAt": r[4],
                        "avatar": avatar_map.get(r[1], "") if r[3] == "text" else "",
                    }
                    for r in msg_rows
                ]
            return self._send_json(200, {
                "ok": True, "room": room, "members": members, "messages": messages,
                "me": {"username": username, "avatar": me_avatar},
                "serverTime": now,
            })

        return self._send_json(404, {"error": "Not found"})

    def _handle_chat_post(self, path):
        """聊天室 POST 接口：join / leave / send / room / me"""
        username = self._current_user()
        if not username:
            return self._send_json(401, {"error": "请先登录"})
        data = self._read_json(max_len=CHAT_BODY_MAX)
        if not isinstance(data, dict):
            return self._send_json(400, {"error": "请求格式错误"})
        now = int(time.time())

        if path == "/api/chat/me":
            ok, avatar = normalize_avatar(data.get("avatar", ""))
            if not ok:
                return self._send_json(400, {"error": "头像格式不支持或图片过大"})
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                conn.execute(
                    "UPDATE users SET avatar = ? WHERE username = ?", (avatar, username)
                )
                conn.commit()
            return self._send_json(200, {"ok": True, "avatar": avatar})

        # 以下接口都需要房间码
        code = normalize_room_code(data.get("code", ""))
        if not code:
            return self._send_json(400, {"error": "房间码需为 4-12 位字母或数字"})

        if path == "/api/chat/join":
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                room = self._chat_room_dict(conn, code)
                if not room:
                    # 房间不存在 → 自动创建并加入
                    default_name = "群聊 " + code
                    conn.execute(
                        "INSERT INTO chat_rooms (code, name, avatar, owner, created_at) VALUES (?, ?, '💬', ?, ?)",
                        (code, default_name, username, now),
                    )
                    conn.execute(
                        "INSERT INTO chat_members (code, username, joined_at, last_seen) VALUES (?, ?, ?, ?)",
                        (code, username, now, now),
                    )
                    self._chat_system_msg(conn, code, username, f"{username} 创建了群聊", now)
                elif not self._chat_is_member(conn, code, username):
                    conn.execute(
                        "INSERT INTO chat_members (code, username, joined_at, last_seen) VALUES (?, ?, ?, ?)",
                        (code, username, now, now),
                    )
                    self._chat_system_msg(conn, code, username, f"{username} 加入了群聊", now)
                else:
                    conn.execute(
                        "UPDATE chat_members SET last_seen = ? WHERE code = ? AND username = ?",
                        (now, code, username),
                    )
                room = self._chat_room_dict(conn, code)
                conn.commit()
            return self._send_json(200, {"ok": True, "room": room})

        if path == "/api/chat/leave":
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                if not self._chat_is_member(conn, code, username):
                    return self._send_json(403, {"error": "你不在该群聊中"})
                conn.execute(
                    "DELETE FROM chat_members WHERE code = ? AND username = ?", (code, username)
                )
                remain = conn.execute(
                    "SELECT username FROM chat_members WHERE code = ? ORDER BY joined_at ASC, username ASC",
                    (code,),
                ).fetchall()
                if not remain:
                    # 最后一人离开：清掉房间与全部消息
                    conn.execute("DELETE FROM chat_rooms WHERE code = ?", (code,))
                    conn.execute("DELETE FROM chat_messages WHERE code = ?", (code,))
                else:
                    self._chat_system_msg(conn, code, username, f"{username} 退出了群聊", now)
                    room = self._chat_room_dict(conn, code)
                    if room and room["owner"] == username:
                        conn.execute(
                            "UPDATE chat_rooms SET owner = ? WHERE code = ?",
                            (remain[0][0], code),
                        )
                conn.commit()
            return self._send_json(200, {"ok": True})

        if path == "/api/chat/room":
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                if not self._chat_is_member(conn, code, username):
                    return self._send_json(403, {"error": "你不在该群聊中"})
                room = self._chat_room_dict(conn, code)
                if not room:
                    return self._send_json(404, {"error": "群聊不存在"})
                changed = []
                if "name" in data:
                    name = str(data.get("name", "")).strip()
                    name = re.sub(r"[\r\n\t]+", " ", name)
                    if not (1 <= len(name) <= CHAT_MAX_NAME):
                        return self._send_json(400, {"error": f"群名需为 1-{CHAT_MAX_NAME} 个字符"})
                    if name != room["name"]:
                        conn.execute(
                            "UPDATE chat_rooms SET name = ? WHERE code = ?", (name, code)
                        )
                        self._chat_system_msg(
                            conn, code, username, f"{username} 将群名修改为「{name}」", now
                        )
                        changed.append("name")
                if "avatar" in data:
                    ok, avatar = normalize_avatar(data.get("avatar", ""))
                    if not ok:
                        return self._send_json(400, {"error": "头像格式不支持或图片过大"})
                    if avatar == "":
                        avatar = "💬"  # 群头像清空时回退默认
                    if avatar != room["avatar"]:
                        conn.execute(
                            "UPDATE chat_rooms SET avatar = ? WHERE code = ?", (avatar, code)
                        )
                        self._chat_system_msg(
                            conn, code, username, f"{username} 更换了群头像", now
                        )
                        changed.append("avatar")
                room = self._chat_room_dict(conn, code)
                conn.commit()
            return self._send_json(200, {"ok": True, "room": room, "changed": changed})

        if path == "/api/chat/send":
            text = str(data.get("text", "")).strip()
            if not text:
                return self._send_json(400, {"error": "消息不能为空"})
            if len(text) > CHAT_MAX_TEXT:
                return self._send_json(400, {"error": f"消息最长 {CHAT_MAX_TEXT} 字"})
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                if not self._chat_is_member(conn, code, username):
                    return self._send_json(403, {"error": "你不在该群聊中"})
                conn.execute(
                    "UPDATE chat_members SET last_seen = ? WHERE code = ? AND username = ?",
                    (now, code, username),
                )
                cur = conn.execute(
                    "INSERT INTO chat_messages (code, username, text, kind, created_at) VALUES (?, ?, ?, 'text', ?)",
                    (code, username, text, now),
                )
                msg_id = cur.lastrowid
                av = conn.execute(
                    "SELECT avatar FROM users WHERE username = ?", (username,)
                ).fetchone()
                conn.commit()
            return self._send_json(200, {
                "ok": True,
                "message": {
                    "id": msg_id, "username": username, "text": text, "kind": "text",
                    "createdAt": now, "avatar": (av[0] or "") if av else "",
                },
            })

        return self._send_json(404, {"error": "Not found"})

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/me":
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
        if parsed.path.startswith("/api/chat/"):
            return self._handle_chat_get(parsed)
        return self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/logout":
            token = self._get_session_token()
            if token:
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                    conn.commit()
            return self._send_json(200, {"ok": True}, [self._set_session_cookie("", 0)])
        if parsed.path.startswith("/api/chat/"):
            return self._handle_chat_post(parsed.path)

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
