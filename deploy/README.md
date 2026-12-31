# 安全修复部署说明（v2.9.0）

本次渗透测试发现的漏洞及对应修复，分「代码已修」和「服务器上必须手动做」两部分。

## 一、代码已修复（拉取仓库 + 重启后端即生效）

| 漏洞 | 修复位置 |
|---|---|
| 登录接口无限频，可在线暴力破解 | `server.py`：新增 `login_attempt_allowed / login_record_fail / login_record_success`，按「同一 IP」「同一 IP+用户名」「同一用户名」三个维度统计 15 分钟窗口内的失败次数，超限返回 429 + `Retry-After` |
| 新注册密码允许 4 位，强度太弱 | `server.py` 注册分支要求至少 8 位（登录保持 4 位起兼容老账号）；`index.html` 登录弹窗按模式切换提示与校验 |
| 客户端 IP 取值问题 | `server.py` `_client_ip()`：优先信任 Nginx 传入的 X-Real-IP（需配合下方 Nginx realip 配置），X-Forwarded-For 改取**最后一个**值并校验 IP 格式 |
| 会话 Cookie 缺 `Secure` | `server.py` `_set_session_cookie()` 增加 `Secure` |
| 响应缺 HSTS | `server.py` `_send_json()` 增加 `Strict-Transport-Security`；静态页面在 Nginx 加 |
| 排行榜游客昵称存储型 HTML 注入 | `server.py` 禁止 guestName 含 `< > & " ' \` \ /`；`index.html` 两处排行榜渲染统一 `lbEsc()` 转义 |
| 敏感文件可被公网下载（最严重） | 代码无法阻止，**必须在 Nginx 配置**，见下文 |

## 二、服务器上必须手动做（按顺序）

### 1. 应用 Nginx 加固配置（最高优先级）
用 `deploy/nginx-hardening.conf` 整份替换 `/etc/nginx/sites-available/default`（`sites-enabled/default` 是符号链接，不用动）：
- 禁止访问隐藏文件（`.git`）与 `.db/.py/.md/.txt/...` 等文件；
- **Cloudflare 真实 IP 还原**：站点在 Cloudflare 后面，`$remote_addr` 默认是 CF 回源节点 IP
  （104.x / 172.6x 等），会让后端按 IP 的限频错乱。用 realip 模块只信任 Cloudflare 网段，
  从 `CF-Connecting-IP` 还原真实访客 IP，再通过 `X-Real-IP` 透传给后端；
- 补安全响应头、`server_tokens off;`。

> 前端有 Cloudflare 时，以上 realip 网段取自 https://www.cloudflare.com/ips/ 。
> 如果直连源站的入口是公开的，建议额外用防火墙只放行 Cloudflare 网段访问 80 端口。

```bash
cp /etc/nginx/sites-available/default /etc/nginx/sites-available/default.bak
# 写入 deploy/nginx-hardening.conf 的内容
nginx -t && nginx -s reload

# 验证（都应返回 404，不再是 200）：
curl -sI https://medane06.go.altare.global/auth.db   | head -1
curl -sI https://medane06.go.altare.global/server.py | head -1
curl -sI https://medane06.go.altare.global/.git/HEAD | head -1
# 验证 realip：发起一条请求后看 access.log 第一列，应是访客真实 IP 而非 104.x/172.6x
curl -s -o /dev/null https://medane06.go.altare.global/ && tail -1 /var/log/nginx/access.log | awk '{print $1}'
```

### 2. 泄露处置（auth.db 曾被公网可下载）
```bash
# 清空全部会话，强制所有人（含管理员）重新登录
python3 -c "import sqlite3;c=sqlite3.connect('/var/www/blog/auth.db');c.execute('DELETE FROM sessions');c.commit();print('sessions cleared')"

# 收紧权限
chmod 600 /var/www/blog/auth.db
```
- 管理员和其他用户尽快**修改密码**（密码哈希是 scrypt 加盐的，弱密码仍有离线破解风险）；
- 检查 Nginx 访问日志中是否出现过 `/auth.db`、`/server.py`、`/.git` 的 200 请求，判断是否已被他人下载：
  ```bash
  grep -hE 'GET /(auth\.db|server\.py|\.git/)' /var/log/nginx/access.log* | grep -v ' 404 ' | awk '{print $1,$4,$6,$7,$9}'
  ```
  （渗透测试自测时段 2026-12-31 12:56–13:03 UTC、UA `curl/7.87.0` 的记录除外）；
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
# 登录限频：用不存在的用户名，第 6 次起应返回 429（401 401 401 401 401 429 429 429）
for i in $(seq 1 8); do curl -s -o /dev/null -w "%{http_code} " -X POST \
  -H "Content-Type: application/json" \
  -d '{"username":"nobody_test","password":"wrongpass123"}' \
  https://medane06.go.altare.global/api/login; done; echo
```
