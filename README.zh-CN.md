# ai-call & FlowLens（流迹）

**在不降低并发、不破坏会话隔离的前提下，将 AI 编程 CLI 的代理连接数降低 54%–92%，防止重连风暴拖垮网络工具与出口 IP。**

[English](README.md) | [简体中文](README.zh-CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9+-green.svg)](ai-call/ai_call.py)
[![macOS Swift 5](https://img.shields.io/badge/FlowLens-macOS%20Native-orange.svg)](flowlens/)
[![LINUX DO](https://img.shields.io/badge/Community-LINUX%20DO-1f2328.svg)](https://linux.do)

---

## 为什么做这个项目

当你让 AI 编程助手（`Claude Code`、`Codex CLI`、`Antigravity CLI`）互相调用、或者并行跑批量评测时，常规做法是每个样本单独启动一次 CLI 进程（`codex exec`、`claude -p`、`agy --no-server`）。

在一次真实事故中，Claude Code 通过 `xargs -P 14` 批量启动 `codex exec`，**短短 1 小时内打出了 20,230 次代理 TCP 连接**（仅 `chatgpt.com` 就占 13,821 次，平均**每条无工具短任务产生约 24 条代理连接**）。随后遇到一次短暂的 DNS/TUN 波动，无保护的并发重试在 20 分钟内制造了 **773 次 `/responses` 失败重试**，TUN 单分钟爆出 **37,284 条警告**，Clash 控制器返回 503/504，直接把整台 Mac 的网络干瘫痪。

高频短连接风暴会带来三个实际痛点：
1. **防止 IP 变脏 / 触发风控**：单出口 IP 每小时数万次高频短 TCP/TLS 握手，极易触发 Cloudflare 验证、供应商 429 限流或被判定为异常流量。
2. **防止代理工具和 VPS 挂掉**：Clash/Mihomo TUN 或 VPS 面板连接数上限很容易被无熔断的并发重连风暴打爆，拖死整机网络。
3. **消除冷启动耗时**：反复初始化模型列表、MCP 服务和遥测队列会浪费 **37%–62%** 的端到端耗时。

**`ai-call` + `FlowLens` + 关闭后台遥测** 三管齐下：**不降并发**、**保持每条样本完全独立的上下文**、**继续沿用现有 CLI 订阅登录**。

---

## 实测数据对比（真实账号与本机代理日志）

以下数据均来自 2026 年 12 月 macOS 真实网络环境下的对照实测（原始 CSV 见 [`benchmarks/`](benchmarks/)，完整口径与说明见 [`docs/benchmarks.md`](docs/benchmarks.md)）：

### 1. 三家 CLI 连接复用实测（5 并发，100% 独立会话，零上下文泄漏）

| 被调用 CLI | 官方复用机制 | 上下文隔离方式 | 逐条启动连接数 | `ai-call` 复用后 | 连接数降幅 | 耗时降幅 |
|---|---|---|---:|---:|---:|---:|
| **Codex**（`gpt-6.1-terra low`，20 条） | Codex App Server（`--stdio`） | 每条新建临时 `thread` | 574（28.7/条） | 169（8.45/条） | **−70.6%** | **−61.8%** |
| **Claude Code**（`haiku`，10 条） | `stream-json` 常驻进程池 | 发送 `/clear` 并校验新 `session_id` | 76（7.6/条） | 35（3.5/条） | **−53.9%** | **−38.9%** |
| **Antigravity**（`gemini-4-neon-low`，10 条） | `agy acp --sandbox` | 每条新建 ACP `session` | 110（11.0/条） | 20（2.0/条） | **−81.8%** | **−36.6%** |

```text
每个独立样本平均产生的代理 TCP 连接数（5 并发实测）：

Codex        逐条启动  █████████████████████████████  28.70
             ai-call   ████████▌                       8.45  (-70.6%)

Claude       逐条启动  ███████▋                        7.60
             ai-call   ███▌                            3.50  (-53.9%)

Antigravity  逐条启动  ███████████                    11.00
             ai-call   ██                              2.00  (-81.8%)
```

> **口径说明**：上述 54%–82% 是**固定任务量**的降幅；由于复用后执行速度快了 1.58–2.62 倍，如果持续 100% 满负荷运行，每小时连接速率的降幅会小于单任务降幅，但同时间内完成的任务量大幅提升。

### 2. 关闭后台遥测的 Trick（Codex 桌面端直降 **92.5%**）

通过 FlowLens 排查发现，即使在非批量时段，**78%** 的 `chatgpt.com` 新增代理连接来自 **Codex 桌面端自己的 App Server**——几乎每秒向 `/backend-api/codex/analytics-events/events` 发一次小于 5 KB 的短连接。

在 `~/.codex/config.toml` 中写入 `[analytics]` / `enabled = false` 并**重启 Codex 桌面端**后（60 秒窗口实测）：

| 60 秒采样阶段 | 桌面端新增 `chatgpt.com` 代理 TCP | 其中下载 < 5 KB | 日志可见遥测响应 |
|---|---:|---:|---:|
| 关闭前 | 53 次/分 | 52 次/分 | 46 次/分 |
| 写入配置 20 秒后（**未重启**） | 55 次/分 | 55 次/分 | 49 次/分 |
| **重启 Codex 桌面端后** | **4 次/分（−92.5%）** | **1 次/分（−98.1%）** | **0 次/分（−100%）** |

仅此一项，按当时速率估算**每小时可减少约 2,940 条无意义代理连接**！

完整遥测关闭清单（涵盖 **Codex**、**Claude Code**、**Antigravity IDE**，包含 Claude 关闭遥测对 Remote Control / Auto Mode 的官方影响说明，以及 Clash/Mihomo TUN DNS 避坑指南）见 [`docs/telemetry-guide.md`](docs/telemetry-guide.md)。

---

## 整体架构

```text
  Claude Code        Codex CLI        Antigravity CLI        自定义脚本
       │                 │                   │                   │
       └─────────────────┴─────────┬─────────┴───────────────────┘
                                   ▼
                         ~/.local/bin/ai-call
            （按 目录/模型/强度 自动复用私有 Unix Socket 进程池，
                 内置重连风暴检测与指数退避熔断器）
                  ┌────────────────┼────────────────┐
                  ▼                ▼                ▼
           Codex Pool         Claude Pool       AGY Pool
           App Server       stream-json 池      ACP Server
          （独立 Thread）   （校验 /clear）    （独立 Session）
                  │                │                │
                  └────────────────┼────────────────┘
                                   │ 可选本机 Unix 数据报（不含提示词/任务ID）
                                   ▼
                         FlowLens.app（流迹，macOS）
                  菜单栏实时连接数 + 自然小时/24h 归因面板
```

---

## FlowLens（流迹）— macOS 实时 AI 代理监控面板

原生 macOS 菜单栏应用（Swift AppKit/WebKit + Python `psutil`），只读接入 Clash Party / Mihomo，只统计**走代理的 AI 连接**（GPT/Codex、Claude、Antigravity、其他 AI）：

- **菜单栏常驻读数**：实时显示 `当前连接 / 本自然小时新增`，关窗后后台继续采集，`⌘Q` 退出。
- **24 小时滚动 + 自然小时柱状图**：支持跨时区、跨午夜自动追踪正在写入的 Clash core 日志。
- **调用链归因**：清楚显示 `Claude → Codex`、`Codex → Codex` 等调用路径、发起方、模型、`--jobs` 并发、工作 PID 与本小时完成数。
- **原生体验与隐私**：支持深色/浅色/跟随系统切换，自动读取本机官方应用图标；不记录提示词、回答、任务 ID 或代理节点，导出快照自动隐去域名。

| 深色模式总览 | 浅色模式总览 |
|---|---|
| ![流迹深色模式](assets/flowlens-dark.png) | ![流迹浅色模式](assets/flowlens-light.png) |

| 调用链归因 | 24 小时自然小时统计 |
|---|---|
| ![流迹调用路径](assets/flowlens-calls.png) | ![流迹小时统计](assets/flowlens-hourly.png) |

---

## 快速开始（两种自动化配置方式）

### 方式 A：交给你的 AI Agent 自动配置（内置 Agent Skill）

仓库自带标准 Agent Skill：[`skills/ai-call-flowlens/SKILL.md`](skills/ai-call-flowlens/SKILL.md)。

**通过 `skills` CLI 安装：**
```bash
npx skills add deltaR-3k/ai-call-flowlens
```

**或者直接把仓库链接发给 Claude Code / Codex / Antigravity：**
> 请阅读 `https://github.com/deltaR-3k/ai-call-flowlens`（重点看 `skills/ai-call-flowlens/SKILL.md`），帮我自动安装 `ai-call`、注入全局调用规则、检查遥测关闭项，并在 macOS 上编译安装 `FlowLens.app`。先 dry-run 预览改动，征得我同意再写入全局配置。

### 方式 B：一键脚本自动配置

```bash
git clone https://github.com/deltaR-3k/ai-call-flowlens.git
cd ai-call-flowlens

# 1. 先预览全部改动（不修改任何文件）
./install.sh --all --dry-run

# 2. 仅安装 ai-call（零第三方依赖，仅需 Python 3.9+ 标准库）
./install.sh

# 3. 全套安装：ai-call + 注入三家全局规则 + 关闭后台遥测 + 编译 FlowLens.app（macOS）
./install.sh --all --lang zh
```

所有全局配置文件在修改前都会自动备份到 `~/.local/state/ai-call-backups/`。卸载命令：
```bash
./install.sh --uninstall
```

---

## 日常使用 `ai-call`

`ai-call` 按 `(provider, model, effort, web_search, cwd, 认证环境)` 自动按需启动并复用后台服务，默认空闲 120 秒自动退出（`--idle`）。三家 CLI 互调（6 个方向）+ 自调用（3 个方向）共 **9 种组合全部实测通过**。

### 批量 JSONL 调用（推荐）

准备 `jobs.jsonl`，每行仅含字符串字段 `id` 和 `prompt`：
```jsonl
{"id":"sample-001","prompt":"只返回 A01，不要使用工具。"}
{"id":"sample-002","prompt":"只返回 A02，不要使用工具。"}
```

按需调用任一目标（将模型名替换为你账号可用的模型 ID）：
```bash
ai-call codex  --model <codex-model>  --effort low --jobs 5 --jsonl < jobs.jsonl > codex-results.jsonl
ai-call claude --model haiku          --jobs 5 --jsonl < jobs.jsonl > claude-results.jsonl
ai-call agy    --model <acp-model-id> --jobs 5 --jsonl < jobs.jsonl > agy-results.jsonl
```

### 单条调用与服务管理

```bash
ai-call codex --model <codex-model> --effort low --id check-1 --prompt "用三句话总结这段逻辑"
ai-call codex --model <codex-model> --effort low --status
ai-call codex --model <codex-model> --effort low --stop
```

### 核心保护特性

- **不限正常并发**：不传 `--jobs` 时按本批任务数全并发提交；传 `--jobs N` 精确控制并发。
- **按需联网隔离（`--web-search`）**：默认关闭联网；传 `--web-search` 会自动路由到独立服务池，不污染离线文本池。
- **防重连风暴与自动熔断**：
  - 单条 turn 超过 `AI_CALL_MAX_RETRIES=3` 次可重试网络错误或卡死 30 秒无进展时主动中断。
  - 连续 3 次网络故障或成片并发重连时触发熔断（默认 30s 冷却、指数退避至 120s），立刻中止失效后端并对剩余任务原样保留 `id` 返回 `circuit_open: true`；恢复时先放行单条试探。
  - 调用方断开连接时自动取消对应后台任务，不留僵尸进程。
  - 纯文本 Codex 工作进程自动关闭 `analytics`、应用连接器与非 `required` 的 MCP 服务（可用 `AI_CALL_KEEP_MCP_SERVERS` 或 `AI_CALL_KEEP_ALL_MCP=1` 覆盖）。

---

## FlowLens 适配其他 Clash / Mihomo 客户端

FlowLens 默认即开即用适配 **Clash Party / Mihomo Party**（`/tmp/mihomo-party-<uid>-*.sock` 与 `~/Library/Application Support/mihomo-party/logs`）。

如果你使用 Clash Verge、ClashX Meta 或独立 Mihomo，启动前设置对应环境变量即可：
- `FLOWLENS_CLASH_SOCKET`：自定义 Mihomo Unix 控制器 socket 路径
- `FLOWLENS_CLASH_URL`（及可选 `FLOWLENS_CLASH_SECRET`）：本机 HTTP 控制器地址（如 `http://127.0.0.1:9090`）
- `FLOWLENS_CLASH_LOG_DIR`：`core-YYYY-MM-DD.log` 日志目录
- `FLOWLENS_PYTHON`：已安装 `psutil` 的 Python 3.9+ 路径（默认 `/usr/bin/python3`）

手动编译安装：
```bash
/usr/bin/python3 -m pip install --user psutil
bash flowlens/build.sh ~/Applications/FlowLens.app
open ~/Applications/FlowLens.app
```

---

## 安全与隐私边界

详见 [`SECURITY.md`](SECURITY.md)：零网络监听端口、`0700`/`0600` 私有本机套接字、零提示词与密钥记录。`ai-call` 提供的是**会话上下文隔离**，不能替代操作系统级文件隔离。

## 社区

本项目认可并致谢 [LINUX DO](https://linux.do) 社区，欢迎在 [LINUX DO](https://linux.do) 或 GitHub Issues 交流使用体验与改进建议。

## 开源协议

[MIT License](LICENSE) © 2026 deltaR-3k
