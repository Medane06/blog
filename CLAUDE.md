# 项目约定（CLAUDE.md）

## 这是什么
单文件静态博客：整个网站只有一个 `index.html`（HTML/CSS/JS 全部内联，另配 `server.py`），
代码仓库托管在 GitHub（`main` 分支），**实际部署在 altare 服务器上**（服务器路径 `/var/www/blog`，由服务器拉取仓库运行，不再是纯 GitHub Pages 静态站）。
- 不用构建工具，不用任何外链资源（无 CDN、无外链字体/图片，图标用内联 SVG 或 emoji）。
- 代码里有中文注释，保持这个风格。

## 项目机制（新增项目，其他代码一律不动）
小项目（源码直接内联）：
1. 在 `PROJECTS` 注册表（`<!-- ===== PROJECT REGISTRY ===== -->` 注释处）追加一项：
   `{ slug, title, emoji, cover(CSS渐变), summary, description, howToPlay, tags[], category, date }`
   （`category` 是主页分类筛选用，如 游戏 / 工具 / 视觉；新分类会自动出现在筛选栏）
2. 在 `PROJECT TEMPLATES` 区（`<!-- ===== PROJECT TEMPLATES ===== -->` 注释处）追加一个
   `<template id="project-<slug>">`，内容是一份完整可独立运行的 HTML 文档（含自己的 `<style>` 和 `<script>`）。
- 两处的 **slug 必须完全一致**，template id 必须是 `project-` + slug。

大文件项目（源码独立存放，不塞进 index.html）：
1. 注册表项里加一个 **`src: '文件名.html'`** 字段（与 index.html 同目录部署，相对路径），
   该项目的 `<template>` **不用写**；
2. `renderPlay()` 会按 `src` fetch 外部文件，走和 template 完全相同的注入管线
   （桥接脚本 + localStorage 垫片 + sandboxed iframe srcdoc），带加载提示和失败重试 UI。

- 追加后，首页卡片列表、简介页、路由全部自动生成，不要改任何渲染代码。

纯外链项目（不在本站运行，只挂链接 + 简介）：
注册表项里写一个 **`link: 'https://...'`** 字段即可（不需要 template、不需要 src）：
简介页的启动按钮变成「🔗 打开网站」（新标签页打开），误入 `#/play/<slug>` 会自动退回简介页。

## 沙箱限制
项目运行在 `sandbox="allow-scripts"` 的 iframe 里（**没有** `allow-same-origin`），项目代码中：
- ✅ **localStorage 可以用**（直接写 `localStorage.getItem/setItem/removeItem/clear` 即可，项目代码不用改）：
  主站注入 srcdoc 时会自动拼一段 localStorage 垫片脚本（`index.html` 里
  `#shim-localstorage` 模板块 + `renderPlay()` 的 `storageShimScript()`，改动 A）：
  垫片接管 iframe 里的 `window.localStorage`，实际数据由**主站**代为保存，
  键名自动加 `lab-<slug>-` 前缀（`storagePrefix()`，改动 A），各项目互不干扰；
  启动时拉快照、运行中写入经 postMessage 回主站（改动 B），离开运行页时
  `destroyProjectIframe()` 发 finalFlush 收尾（改动 D）。
  注意：垫片只接管 `localStorage` 全局对象；项目里直接碰
  `document.cookie / window.top` 仍会抛错，不要用。
- ❌ 不能 alert / confirm（被拦截，改用页面内提示）
- ❌ 不能用任何外链资源（CDN / 字体 / 图片）
- ⚠️ 需要自动播放音频时，把 `renderPlay()` 里 iframe 的 `sandbox` 改为 `sandbox="allow-scripts" allow="autoplay"`（一行改动）
- 运行页已自动注入一段 Esc 桥接脚本（`parent.postMessage({lab:"esc"},"*")`），项目代码无需自己处理返回

## 路由（hash 路由，不用 History API）
- `#/` 主页
- `#/p/<slug>` 项目简介页（必须先看简介页，`introSeen` 机制强制；直接打开 `#/play/xxx` 会被重定向到简介页）
- `#/play/<slug>` 项目运行页（全屏 sandboxed iframe）
- `#/changelog` 更新日志页（数据源是 index.html 里的 `CHANGELOG` 数组，新 → 旧）
- 其他 hash → 404 页；Esc 逐级回退（运行页 → 简介页 → 主页）

## 更新日志规则（重要，每次更新都遵守）
1. **任何实质性更新**（新增/修改项目、功能、修复）完成后，都要往 `index.html` 的
   `const CHANGELOG = [...]` 数组**顶部**追加一条：
   `{ version, date, notes: [...] }`（版本号与 git tag / GitHub Release 一致；
   纯文案微调可合并进最近一条）。
   **`date` 格式固定为 `YYYY-MM-DD HH:MM`**（24 小时制，记录实际发布/推送的时刻，
   例如 `2026-11-29 14:35`），方便知道每个版本具体什么时候上的。
2. 更新完成后，**主动问用户：是否推送到 GitHub 新版本**（commit + push +
   打新 tag + 建 Release）；用户同意才执行，不同意就先留在本地。
3. **推送完新版本后必须提醒用户**：到 altare 服务器上 pull 一下仓库才能生效，
   并输出下面这条命令让用户直接复制到服务器执行：
   ```
   git -C /var/www/blog pull && pkill -f "python3 /var/www/blog/server.py"
   ```
   （服务器是 proot 容器、没有 systemd；`server.py` 由 `/usr/local/bin/blog-auth-daemon`
   守护脚本托管——登录 shell 的 `~/.bashrc` 会自动拉起它，杀掉 `server.py` 后 3 秒内自动重启，
   所以这条命令同时完成拉取代码 + 重启后端。）

## 以后我发新项目给你时，你要做
1. 把它整理成"注册表一项 + template 一块"，直接写进 `index.html`（用追加方式，不改动其他代码）。
   **如果项目文件很大（经验值 >200KB 左右），改用 `src: '文件名.html'` 方式**：
   注册表项加 `src` 字段、不写 template、源码留在独立 HTML 文件里（和 index.html 同目录），
   主站 `renderPlay()` 会 fetch 它——避免主文件臃肿。
2. 检查该项目代码在 sandbox iframe 里会不会踩坑（localStorage、alert、window.top、剪贴板、外链资源等），有问题告诉我并给出修改建议。
3. 按上面「更新日志规则」：把改动记进 `CHANGELOG`，然后**询问是否推送到 GitHub 新版本**。
4. 除非我明确要求，**不要重写整个文件**。
5. 回复中简要说明：加了什么、沙箱检查结果、日志记录情况、是否已推送（推送了要附上服务器更新命令 `git -C /var/www/blog pull && pkill -f "python3 /var/www/blog/server.py"`）。
