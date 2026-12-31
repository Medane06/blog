# 安全修复部署说明（v2.9.0）

本次渗透测试发现的漏洞及对应修复，分「代码已修」和「服务器上必须手动做」两部分。

## 一、代码已修复（拉取仓库 + 重启后端即生效）

| 漏洞 | 修复位置 |
|---|---|
| 登录接口无限频，可在线暴力破解 | `server.py`：新增 `login_attempt_allowed / login_record_fail / login_record_success`，按「同一 IP」「同一 IP+用户名」「同一用户名」三个维度统计 15 分钟窗口内的失败次数，超限返回 429 + `Retry-After` |
| 新注册密码允许 4 位，强度太弱 | `server.py` 注册分支要求至少 8 位（登录保持 4 位起兼容老账号）；`index.html` 登录弹窗按模式切换提示与校验 |
| `X-Real-IP` / `X-Forwarded-For` 可伪造，绕过所有 IP 限频 | `server.py` `_client_ip()`：X-Forwarded-For 改取**最后一个**值并校验 IP 格式；**同时必须配合 Nginx 覆盖请求头（见下文第二节）** |
| 会话 Cookie 缺 `Secure` | `server.py` `_set_session_cookie()` 增加 `Secure` |
| 响应缺 HSTS | `server.py` `_send_json()` 增加 `Strict-Transport-Security`；静态页面在 Nginx 加 |
| 排行榜游客昵称存储型 HTML 注入 | `server.py` 禁止 guestName 含 `< > & " ' \` \ /`；`index.html` 两处排行榜渲染统一 `lbEsc()` 转义 |
| 敏感文件可被公网下载（最严重） | 代码无法阻止，**必须在 Nginx 配置**，见下文 |

## 二、服务器上必须手动做（按顺序）

### 1. 应用 Nginx 加固配置（最高优先级）
参考 `deploy/nginx-hardening.conf`，合并进站点现有 server 块：
- 禁止访问隐藏文件（`.git`）与 `.db/.py/.md/.txt/...` 等文件；
- 在 `location /api/` 中加上 `proxy_set_header X-Real-IP $remote_addr;` 和 `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`；
- 补安全响应头、`server_tokens off;`。

```bash
nginx -t && nginx -s reload

# 验证（都应返回 404，不再是 200）：
curl -sI https://medane06.go.altare.global/auth.db   | head -1
curl -sI https://medane06.go.altare.global/server.py | head -1
curl -sI https://medane06.go.altare.global/.git/HEAD | head -1
```

### 2. 泄露处置（auth.db 曾被公网可下载）
```bash
# 清空全部会话，强制所有人（含管理员）重新登录
sqlite3 /var/www/blog/auth.db "DELETE FROM sessions;"

# 收紧权限
chmod 600 /var/www/blog/auth.db
```
- 管理员和其他用户尽快**修改密码**（密码哈希是 scrypt 加盐的，弱密码仍有离线破解风险）；
- 检查 Nginx 访问日志中是否出现过 `/auth.db`、`/server.py`、`/.git` 的 200 请求，判断是否已被他人下载；
- 私聊消息、反馈数据可能在泄露范围内，酌情告知用户。

### 3. 建议：把数据库移出 web 根目录（根治）
```bash
mkdir -p /opt/blog-auth
mv /var/www/blog/auth.db /opt/blog-auth/auth.db
mv /var/www/blog/chat_uploads /opt/blog-auth/chat_uploads 2>/dev/null
chmod 700 /opt/blog-auth && chmod 600 /opt/blog-auth/auth.db
```
然后让守护脚本（`blog-auth-daemon`）启动 server.py 时带上环境变量：
```
AUTH_DB=/opt/blog-auth/auth.db
CHAT_UPLOAD_DIR=/opt/blog-auth/chat_uploads
```
这样即使 Nginx 规则写漏，数据库也不在 web 根目录下。

### 4. 拉取代码并重启后端
```bash
git -C /var/www/blog pull && pkill -f "python3 /var/www/blog/server.py"
```
（守护脚本会在 3 秒内自动重启 server.py）

### 5. 上线后回归验证
```bash
# 登录限频：连续多次错误密码，第 6 次左右应返回 429
for i in $(seq 1 8); do curl -s -o /dev/null -w "%{http_code} " -X POST \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"wrongpass123"}' \
  https://medane06.go.altare.global/api/login; done; echo
# 反馈限频伪造头：应同样返回 429（被 Nginx 覆盖后与真实 IP 共用配额）
```
