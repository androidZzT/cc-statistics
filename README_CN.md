<div align="center">
  <img src="docs/desktop_now.png" width="480" alt="cc-statistics macOS App" style="border-radius: 16px;">
  <h1>cc-statistics</h1>
  <p><strong>在一个原生 macOS 应用中追踪 Claude Code、Gemini CLI、Codex CLI、Cursor 和 Antigravity CLI。</strong></p>
  <p><em>追踪你所有 AI 工具的每一个 Token、费用和会话。100% 本地。零依赖。</em></p>

  <p>
    <a href="https://pypi.org/project/cc-statistics/"><img src="https://img.shields.io/pypi/v/cc-statistics?color=blue&style=flat-square&logo=python" alt="PyPI"></a>
    <a href="https://pepy.tech/project/cc-statistics"><img src="https://static.pepy.tech/badge/cc-statistics/month" alt="Downloads"></a>
    <a href="https://github.com/androidZzT/cc-statistics/stargazers"><img src="https://img.shields.io/github/stars/androidZzT/cc-statistics?style=flat-square" alt="Stars"></a>
    <a href="LICENSE"><img src="https://img.shields.io/github/license/androidZzT/cc-statistics?style=flat-square" alt="License"></a>
    <img src="https://img.shields.io/badge/零依赖-纯标准库-orange?style=flat-square" alt="Zero Dependencies">
    <img src="https://img.shields.io/badge/平台-macOS%20%7C%20Linux%20%7C%20Windows-lightgrey?style=flat-square" alt="Platform">
  </p>

  <p>
    <a href="#-为什么选-cc-statistics">为什么？</a> &bull;
    <a href="#-功能特性">功能</a> &bull;
    <a href="#%EF%B8%8F-截图">截图</a> &bull;
    <a href="#-快速开始">快速开始</a> &bull;
    <a href="#-cli-参考">CLI</a> &bull;
    <a href="README.md">English</a> | 简体中文 | <a href="README_JA.md">日本語</a> | <a href="README_KO.md">한국어</a>
  </p>
</div>

---

## 🤔 为什么选 cc-statistics？

你正在使用多种 AI 编程工具，但你真的知道：

- 💸 **跨工具的综合花费是多少**？Claude Code、Gemini CLI、Codex、Cursor 加在一起？
- 🔧 **哪些 MCP 工具调用最频繁**，它们是否值得消耗这么多 Token？
- ⏱️ **Claude 真正在工作的时间有多少**，有多少时间是在等你？
- 📈 **哪些项目消耗最多**，用的是哪些模型？

大多数工具只回答 Claude Code 的问题，cc-statistics 把四个平台都覆盖了。

### 横向对比

| | cc-statistics | CCDash | claude-usage | ccflare |
|---|:---:|:---:|:---:|:---:|
| **Claude Code** | ✅ | ✅ | ✅ | ✅ |
| **Gemini CLI** | ✅ | ❌ | ❌ | ❌ |
| **Antigravity CLI** | ✅ | ❌ | ❌ | ❌ |
| **Codex CLI** | ✅ | ❌ | ❌ | ❌ |
| **Cursor** | ✅ | ❌ | ❌ | ❌ |
| **原生 macOS 应用** | ✅ | ❌ | ❌ | ❌ |
| **像素风 Clawd 吉祥物** | ✅ | ❌ | ❌ | ❌ |
| **会话搜索与恢复** | ✅ | ✅ | ❌ | ❌ |
| **周报 / 月报** | ✅ | ✅ | ❌ | ❌ |
| **Webhook**（飞书 / 钉钉 / Slack） | ✅ | ✅ Slack/Discord | ❌ | ❌ |
| **工具调用分析** | ✅ | ✅ | ❌ | ❌ |
| **按语言统计代码变更** | ✅ | ❌ | ❌ | ❌ |
| **AI 时长 vs 用户时长** | ✅ | ❌ | ❌ | ❌ |
| **用量预警** | ✅ | ✅ | ❌ | ❌ |
| **用量额度预测** | ✅ | ✅ | ❌ | ❌ |
| **分享会话消息** | ✅ | ❌ | ❌ | ❌ |
| **Web 仪表盘** | ✅ | ✅ | ✅ | ✅ |
| **CLI 工具** | ✅ | ✅ | ❌ | ✅ |
| **零依赖** | ✅ | ✅ | ❌ | ❌ |
| 缓存效率评级 | ⏳ 计划中 | ✅ | ❌ | ❌ |
| 实时流式更新 | ⏳ 计划中 | ✅ | ❌ | ❌ |

> cc-statistics 是社区项目，与 Anthropic、Google、OpenAI 无关。

---

## 🚀 功能特性

### 🌐 四平台统一视图
> Claude Code · Gemini CLI · Codex CLI · Cursor · Antigravity CLI — 可切换单个平台或将它们聚合为一份报告。所有数据源均从本地文件读取，无需 API Key、无需登录、不发起任何网络请求。

### 🖥️ 原生 macOS 状态栏应用
> 预编译 SwiftUI 二进制 — 运行 `cc-stats-app` 后常驻状态栏。一眼看到 Claude logo + 当日 Token 用量 + 预估费用。触达每日用量额度时变**红**预警。右键菜单切换显示模式。全局快捷键 `Cmd+Shift+C` 随时唤出完整面板。

### 🏝️ Claude 风格 Island 浮层
> 面向 macOS 刘海屏的 island 浮层，可用紧凑态和展开态展示 Claude Code 的工作状态与权限请求。无需频繁切回终端，也能在当前工作流中直接完成查看、确权和继续处理。

### 🐾 Clawd — 像素风状态栏吉祥物
> 像素风 Clawd 吉祥物实时感知 Claude Code 的 Agent 状态：空闲、思考、输入、开心、休眠、报错 — 每种状态对应独立动画精灵。基于 [clawd-on-desk](https://github.com/rullerzhou-afk/clawd-on-desk) hook 集成实现。

<img src="docs/clawd-states.png" width="600" alt="Clawd 动画状态">

### 📊 用量额度预测
> 基于当前消耗速率实时预测何时触达用量额度。显示剩余预计时间、预计重置时间及风险等级，帮你合理分配用量，避免意外限速。

### 🔍 会话搜索与恢复
> 跨平台关键词搜索全部历史会话。结果展示时间戳及可直接运行的恢复命令 — 一键复制，立刻回到上下文：
> ```bash
> claude --resume <session-id>
> ```

### 💬 分享会话消息
> 将单个会话对话导出为整洁格式的文本 — 适合记录 AI 辅助工作过程、与团队成员共享上下文，或归档重要会话。

### 📊 多维统计分析
> 指令数 · 工具调用 Top 10（Skill 和 MCP 工具按名称拆分展示）· AI 处理时长 vs 用户活跃时长 · 按语言统计代码变更（通过 `git log --numstat`）· 按模型拆分 Token · 内置主流模型定价估算（Opus / Sonnet / Haiku / Gemini 2.5 Pro / Flash / GPT-4o）

### 🔔 用量预警
> 设置单日和每周费用上限。超限时 macOS 状态栏图标变红，并触发原生系统通知 — 尊重专注模式，无需应用在前台。

### 📋 周报 / 月报
> 自动生成任意时间段的 Markdown 摘要：总 Token、按模型分类费用、最活跃项目、工具调用 Top、按语言代码变更。直接推送到团队频道：
> ```bash
> cc-stats --report week
> cc-stats --notify https://hooks.slack.com/services/xxx
> ```
> 支持飞书、钉钉、Slack Webhook。

### ⚡ 项目对比
> 并排查看各项目的资源消耗情况：
> ```bash
> cc-stats --compare --since 1w
> ```

### 🌐 Web 仪表盘
> 浏览器端暗色主题统计面板，支持所有平台 — 在 Linux/Windows 上或希望比状态栏面板更大视图时使用。

### 🔒 100% 本地 · 零依赖
> 所有数据读取自本地文件，不联网，不上传。纯 Python 标准库 — 无需 `pip install`，无需 npm，无需 Docker。

---

## 🖼️ 截图

<table>
  <tr>
    <td align="center"><strong>🖥️ macOS 应用 — 深色模式</strong></td>
    <td align="center"><strong>🖥️ macOS 应用 — 浅色模式</strong></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/cc-stat-dark.png" alt="macOS 深色" width="100%"></td>
    <td><img src="docs/screenshots/cc-stat-light.png" alt="macOS 浅色" width="100%"></td>
  </tr>
  <tr>
    <td align="center"><strong>📊 用量额度预测</strong></td>
    <td align="center"><strong>🔴 用量达到上限</strong></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/cc-stat-predict.png" alt="用量额度预测" width="100%"></td>
    <td><img src="docs/screenshots/cc-stat-max-usage.png" alt="用量上限" width="100%"></td>
  </tr>
  <tr>
    <td align="center"><strong>🔍 会话列表</strong></td>
    <td align="center"><strong>🔧 工具调用分析</strong></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/cc-stat-sessions.png" alt="会话列表" width="100%"></td>
    <td><img src="docs/screenshots/cc-stat-tools.png" alt="工具调用分析" width="100%"></td>
  </tr>
  <tr>
    <td align="center"><strong>⚡ Skill / MCP 分析</strong></td>
    <td align="center"><strong>💬 分享会话消息</strong></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/cc-stat-skill.png" alt="Skill 分析" width="100%"></td>
    <td><img src="docs/screenshots/cc-stat-share-msgs.png" alt="分享消息" width="100%"></td>
  </tr>
  <tr>
    <td align="center"><strong>🌐 四平台统一视图</strong></td>
    <td align="center"><strong>⚙️ 设置</strong></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/cc-stat-multiplatform.png" alt="多平台" width="100%"></td>
    <td><img src="docs/screenshots/cc-stat-settings.png" alt="设置" width="100%"></td>
  </tr>
  <tr>
    <td align="center"><strong>🔔 通知</strong></td>
    <td align="center"><strong>🌐 Web 仪表盘</strong></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/cc-stat-notification.png" alt="通知" width="100%"></td>
    <td><img src="docs/screenshots/cc-stat-web.png" alt="Web 仪表盘" width="100%"></td>
  </tr>
</table>

### CLI 演示

<img src="docs/screenshots/cc-stat-cli.png" width="680" alt="CC Stats CLI 演示">

---

## ⚡ 快速开始

### 前置条件

- Python 3.10+
- 已安装并使用过以下至少一种工具：Claude Code CLI、Gemini CLI、Codex CLI、Cursor 或 Antigravity CLI

### 3 步搞定

```bash
# 1. 安装
uv tool install cc-statistics   # 或：pipx install cc-statistics

# 2. 运行第一份报告（所有平台，最近 7 天）
cc-stats --all --since 7d
cc-stats --source agy --all   # 统计 Antigravity CLI 会话

# 3. 启动 macOS 状态栏应用（仅 macOS）
cc-stats-app
```

无需任何配置文件。

**其他安装方式：**

```bash
# pipx
pipx install cc-statistics

# Homebrew（macOS / Linux）
brew install androidZzT/tap/cc-statistics
```

### Windows 托盘开发预览

Windows 托盘 MVP 位于 `desktop/cc-stats-tauri/`。它是一个 Tauri 平台壳，启动 `python -m cc_stats_web --no-browser --json`，提供托盘菜单，并打开现有 Web 仪表盘。统计、数据源发现、解析、定价和 API 响应仍然由 Python 负责。

这个预览面向开发构建，不替代现有 macOS Swift 应用，也暂不包含 Python 打包、签名、自动更新或安装器打磨。

```bash
cd desktop/cc-stats-tauri
npm install
npm test
npm run build:web

cd src-tauri
cargo test
cargo check
```

---

## 📖 CLI 参考

```bash
cc-stats                      # 分析当前目录的会话
cc-stats --list               # 列出所有检测到的项目（全平台）
cc-stats --all --since 3d     # 最近 3 天，所有项目，所有平台
cc-stats --all --since 1w     # 最近一周
cc-stats myproject --last 3   # 某项目最近 3 个会话
cc-stats --report week        # 生成周报（Markdown）
cc-stats --report month       # 生成月报（Markdown）
cc-stats --compare --since 1w # 项目并排对比
cc-stats --notify <url>       # 推送报告到 Slack / 飞书 / 钉钉 Webhook
cc-stats-web                  # 浏览器打开 Web 仪表盘
cc-stats-app                  # 启动 macOS 状态栏应用
```

### 年度 Token 账单小票

```bash
cc-stats --receipt                    # 当年，存到当前目录 token-receipt-年份.html
cc-stats --receipt 2025               # 指定年份
cc-stats --receipt --source codex     # 只算一个工具：codex / claude / agy
cc-stats --receipt --output ~/Desktop # 换个位置（文件夹或文件名都行）
```

把这一年用 AI 的 token 打成 8 张小票，放在一个不联网的 HTML 文件里。用浏览器打开，可以单张存图，也可以一次全存，图片是 2160×2880 的 PNG。

- 统计 Codex（含归档和分叉出来的会话，不重复算）、Claude Code 和 Antigravity。Gemini CLI 和 Cursor 的本机记录里没有可靠的 token 数，没算进去。
- 金额是按官网 API 价折算的，不是实付。查不到官网价的模型只算 token，不算钱。
- Codex 会把旧会话压成 `.zst`，要用 Python 3.14+ 或装了 `zstd` 命令才能读；读不了就跳过，并在小票上写明。
- Claude Code 默认只留 30 天的记录。想留满一年，把它设置里的 `cleanupPeriodDays` 调大。

---

## 🗂️ 数据来源

所有数据读取自本地文件，不联网，不上传。

| 数据源 | 本地路径 |
|--------|---------|
| Claude Code | `~/.claude/projects/<project>/<session>.jsonl` |
| Gemini CLI | `~/.gemini/tmp/<project>/chats/<session>.json` |
| Antigravity CLI | `~/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript{,_full}.jsonl` |
| Codex CLI | `~/.codex/sessions/` 和 `~/.codex/archived_sessions/`，含 `.jsonl` 和 `.jsonl.zst`（压缩文件需要 Python 3.14+ 或 `zstd` 命令；Mac App 需要 `zstd`） |
| Cursor | `~/Library/Application Support/Cursor/User/globalStorage/state.vscdb` |
| Git 变更 | 项目目录的 `git log --numstat` |

Antigravity CLI 每个会话读取一份本地 JSONL，优先选用完整日志。项目按会话索引中的第一个本地工作区归属。Token 统计读取日志原值，Gemini 4 费用按 API 标准费率估算。未记录模型的步骤只计入 Token 总量。

### 路径覆盖（跨平台 / 测试）

设置以下环境变量可从自定义位置读取源数据。请使用运行 `cc-stats` 的 shell 或环境可访问的路径。

| 变量 | 作用 |
|------|------|
| `CC_STATS_CLAUDE_PROJECTS_DIR` | Claude Code 项目日志目录 |
| `CC_STATS_CODEX_HOME` | Codex home；读取其下的 `sessions/` 和 `archived_sessions/` |
| `CC_STATS_GEMINI_HOME` | Gemini home；读取其下的 `tmp/*/chats/` |
| `CC_STATS_AGY_HOME` | Antigravity CLI 数据目录，包含 `brain/` 和 `conversation_summaries.db` |

---

## 致谢

状态栏 Clawd 动画素材来自 [clawd-on-desk](https://github.com/rullerzhou-afk/clawd-on-desk) — 一个 Electron 桌面宠物应用，通过 hook 系统实时感知 AI coding agent 的工作状态并播放像素风动画。

特别感谢 [Farouq Aldori](https://github.com/farouqaldori) 和 [claude-island / vibe-notch](https://github.com/farouqaldori/vibe-notch) 项目，为 macOS 刘海 island 的交互模型、紧凑/展开动效语言，以及确权面板的设计方向提供了重要启发。

---

## 请 cc 吃 Token

如果这个工具帮你省了 AI 编程的钱，欢迎[赞助](https://github.com/sponsors/androidZzT)项目 :)

<img src="docs/donate.jpg" width="200" alt="微信赞赏码">
