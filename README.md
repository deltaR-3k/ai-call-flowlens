# ai-call & FlowLens

**Cut AI coding CLI proxy connections by 54–92% and stop reconnect storms — without lowering concurrency or breaking session isolation.**

[English](README.md) | [简体中文](README.zh-CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9+-green.svg)](ai-call/ai_call.py)
[![macOS Swift 5](https://img.shields.io/badge/FlowLens-macOS%20Native-orange.svg)](flowlens/)
[![LINUX DO](https://img.shields.io/badge/Community-LINUX%20DO-1f2328.svg)](https://linux.do)

---

## Why This Exists

When AI coding agents (`Claude Code`, `Codex CLI`, `Antigravity CLI`) call each other or run parallel batch evaluations, the naive approach spawns a fresh CLI process per sample (`codex exec`, `claude -p`, `agy --no-server`).

In a real production incident, spawning parallel `codex exec` jobs generated **20,230 proxied TCP connections in a single hour** (~**24 proxy connections per single short prompt**), and a brief DNS/TUN hiccup escalated into **773 failed retries** and **37,284 TUN warnings/min**, knocking out the proxy core and freezing macOS networking.

High-frequency short-lived connection bursts cause three real problems:
1. **Exit IP reputation degradation**: Tens of thousands of rapid TLS/TCP handshakes per hour from one proxy IP trigger Cloudflare challenges, provider `429` rate limits, and "dirty IP" flags.
2. **Proxy / VPS connection-cap exhaustion & crashes**: Mihomo/Clash TUN and VPS panels choke when dozens of concurrent CLIs enter unguarded retry loops.
3. **Wasted latency**: Repeatedly cold-starting CLI runtimes (model catalogs, MCP servers, telemetry queues) wastes **37–62%** of wall-clock time.

**`ai-call` + `FlowLens` + telemetry opt-outs** solve all three **without reducing your concurrency**, **without leaking context between samples**, and **using your existing CLI subscriptions**.

---

## Measured Results (Real Accounts & Live Proxy Logs)

All data below comes from real Dec 2026 measurements (raw CSVs in [`benchmarks/`](benchmarks/), full methodology in [`docs/benchmarks.md`](docs/benchmarks.md)):

### 1. Three-CLI Connection Pooling (`5-way concurrency`, `100%` isolated sessions)

| Target CLI | Official Reuse Mechanism | Context Isolation | Separate CLI TCP | Pooled `ai-call` TCP | Connection Drop | Wall-Time Drop |
|---|---|---|---:|---:|---:|---:|
| **Codex** (`gpt-6.1-terra low`, 20 jobs) | Codex App Server (`--stdio`) | New ephemeral `thread` per job | 574 (28.7/job) | 169 (8.45/job) | **−70.6%** | **−61.8%** |
| **Claude Code** (`haiku`, 10 jobs) | `stream-json` worker pool | Verified `/clear` + new `session_id` | 76 (7.6/job) | 35 (3.5/job) | **−53.9%** | **−38.9%** |
| **Antigravity** (`gemini-4-neon-low`, 10 jobs) | `agy acp --sandbox` | New ACP `session` per job | 110 (11.0/job) | 20 (2.0/job) | **−81.8%** | **−36.6%** |

```text
Average proxied TCP connections per independent job (5-way concurrency):

Codex        Separate  █████████████████████████████  28.70
             ai-call   ████████▌                       8.45  (-70.6%)

Claude       Separate  ███████▋                        7.60
             ai-call   ███▌                            3.50  (-53.9%)

Antigravity  Separate  ███████████                    11.00
             ai-call   ██                              2.00  (-81.8%)
```

> **Honest note**: The 54–82% reduction is for a **fixed workload** (same number of tasks). Under continuous 100% saturation, pooled jobs finish 1.58–2.62× faster, so per-hour connection rates drop by a smaller factor while completing significantly more work.

### 2. The Telemetry Opt-Out Trick (Codex Desktop: **−92.5%** Idle/Background Connections)

FlowLens revealed that **78%** of background `chatgpt.com` proxy connections came from Codex Desktop's own App Server firing ~1 `< 5 KB` telemetry POST per second to `/backend-api/codex/analytics-events/events`.

Adding `[analytics] enabled = false` to `~/.codex/config.toml` and restarting Codex Desktop:

| 60-Second Measurement Window | Desktop `chatgpt.com` Proxy TCP | Small Downloads (< 5 KB) | Logged Analytics Responses |
|---|---:|---:|---:|
| Before setting | 53 / min | 52 / min | 46 / min |
| 20s after edit (**before restart**) | 55 / min | 55 / min | 49 / min |
| **After restarting Codex Desktop** | **4 / min (−92.5%)** | **1 / min (−98.1%)** | **0 / min (−100%)** |

That single change eliminates **~2,940 unnecessary proxy connections/hour**. See [`docs/telemetry-guide.md`](docs/telemetry-guide.md) for Codex, Claude Code, and Antigravity opt-outs (including Claude Remote Control / Auto Mode trade-offs) plus our Clash/Mihomo TUN DNS pitfall checklist.

---

## Architecture Overview

```text
  Claude Code        Codex CLI        Antigravity CLI       Your Scripts
       │                 │                   │                   │
       └─────────────────┴─────────┬─────────┴───────────────────┘
                                   ▼
                         ~/.local/bin/ai-call
              (per-cwd/model/effort private Unix socket pool,
               reconnect-storm guard & exponential circuit breaker)
                  ┌────────────────┼────────────────┐
                  ▼                ▼                ▼
           Codex Pool         Claude Pool       AGY Pool
           App Server       stream-json pool    ACP Server
          (new Thread)     (verified /clear)   (new Session)
                  │                │                │
                  └────────────────┼────────────────┘
                                   │ optional local Unix DGRAM (no prompts/IDs)
                                   ▼
                           FlowLens.app (macOS)
            Real-time menu-bar monitor + 24h hourly proxy attribution
```

---

## FlowLens (流迹) — Live macOS Proxy Monitor

A lightweight, native macOS menu-bar app (Swift AppKit/WebKit + Python `psutil`) that monitors **only proxied AI connections** (GPT/Codex, Claude, Antigravity, Other AI) via Clash Party / Mihomo's read-only local socket and logs:

- Live menu-bar counter (`active / this-hour new`)
- Natural-hour bar chart + rolling 24-hour totals (timezone-change safe)
- Call-graph attribution (`Claude → Codex`, `Codex → Codex`, worker PIDs, `--jobs` concurrency, completed receipts)
- Native Dark / Light / System appearance + official local app icons (read from `/Applications` without launching apps)
- Zero prompt, answer, task-ID, or external logging; exported snapshots redact hostnames

| Dark Mode Overview | Light Mode Overview |
|---|---|
| ![FlowLens Dark Mode](assets/flowlens-dark.png) | ![FlowLens Light Mode](assets/flowlens-light.png) |

| Call-Graph Attribution | 24-Hour Natural-Hour Breakdown |
|---|---|
| ![FlowLens Calls](assets/flowlens-calls.png) | ![FlowLens Hourly](assets/flowlens-hourly.png) |

---

## Quick Start

### Option A: Let Your AI Agent Set Everything Up (Agent Skill)

This repository ships a ready-to-use Agent Skill at [`skills/ai-call-flowlens/SKILL.md`](skills/ai-call-flowlens/SKILL.md).

**Install the skill via `skills` CLI:**
```bash
npx skills add deltaR-3k/ai-call-flowlens
```

**Or simply paste this prompt into Claude Code, Codex, or Antigravity:**
> Read `https://github.com/deltaR-3k/ai-call-flowlens` (especially `skills/ai-call-flowlens/SKILL.md`) and help me install `ai-call`, configure global rules, review telemetry opt-outs, and (on macOS) build `FlowLens.app`. Run a dry-run first and ask before changing global configs.

### Option B: One-Command Automated Install

```bash
git clone https://github.com/deltaR-3k/ai-call-flowlens.git
cd ai-call-flowlens

# 1. Preview everything first (modifies nothing)
./install.sh --all --dry-run

# 2. Install ai-call only (zero dependencies beyond Python 3.9 stdlib)
./install.sh

# 3. Full setup: ai-call + global agent rules + telemetry opt-out + FlowLens.app (macOS)
./install.sh --all --lang en   # use --lang zh for Chinese agent rules
```

All config edits create automatic timestamped backups in `~/.local/state/ai-call-backups/`. To cleanly uninstall:
```bash
./install.sh --uninstall
```

---

## Using `ai-call`

`ai-call` automatically spawns and reuses a background pool keyed by `(provider, model, effort, web_search, cwd, auth_env)` and auto-exits after 120s idle (`--idle`). All 9 combinations (`Claude`/`Codex`/`Antigravity` calling themselves or each other) are verified.

### Batch JSONL (Recommended)

Prepare `jobs.jsonl` with strictly `{"id": "...", "prompt": "..."}` per line:
```jsonl
{"id":"sample-001","prompt":"Return only A01. Do not use tools."}
{"id":"sample-002","prompt":"Return only A02. Do not use tools."}
```

Run against any target CLI (replace model IDs with ones available in your account):
```bash
ai-call codex  --model <codex-model>  --effort low --jobs 5 --jsonl < jobs.jsonl > codex-results.jsonl
ai-call claude --model haiku          --jobs 5 --jsonl < jobs.jsonl > claude-results.jsonl
ai-call agy    --model <acp-model-id> --jobs 5 --jsonl < jobs.jsonl > agy-results.jsonl
```

### Single Short Prompt & Pool Control

```bash
ai-call codex --model <codex-model> --effort low --id check-1 --prompt "Summarize X in 3 bullets"
ai-call codex --model <codex-model> --effort low --status
ai-call codex --model <codex-model> --effort low --stop
```

### On-Demand Web Search & Protection Flags

- **`--web-search`** (`--web-search-mode live|cached|disabled`, default `disabled`): Runs in a separate pool so offline pools stay clean (`codex` uses `-c web_search="live"`; `claude` enables only `WebSearch,WebFetch`).
- **No artificial concurrency cap**: Omitting `--jobs` submits all lines concurrently; `--jobs N` caps per-submission concurrency.
- **Built-in resilience**:
  - Per-turn retry limit (`AI_CALL_MAX_RETRIES=3`) + 30s stalled-reconnect interrupt.
  - Pool-wide reconnect-storm detection & circuit breaker (`AI_CALL_BREAKER_THRESHOLD=3`, `AI_CALL_BREAKER_COOLDOWN=30`s exponential backoff up to 120s) — fast-fails remaining jobs with `circuit_open: true` while preserving every `id`.
  - Caller-disconnect cancellation (prevents orphan background work).
  - Pure-text Codex workers automatically disable non-`required` MCP servers (`AI_CALL_KEEP_MCP_SERVERS` / `AI_CALL_KEEP_ALL_MCP=1` to override).

---

## Configuring FlowLens (macOS)

FlowLens works out of the box with **Clash Party / Mihomo Party** (`/tmp/mihomo-party-<uid>-*.sock` and `~/Library/Application Support/mihomo-party/logs`).

To use it with other Clash / Mihomo frontends (e.g., Clash Verge, ClashX Meta, standalone Mihomo), set environment variables before launching:
- `FLOWLENS_CLASH_SOCKET`: Path to a local Mihomo Unix controller socket.
- `FLOWLENS_CLASH_URL` (+ optional `FLOWLENS_CLASH_SECRET`): Localhost HTTP controller URL (e.g., `http://127.0.0.1:9090`).
- `FLOWLENS_CLASH_LOG_DIR`: Directory containing `core-YYYY-MM-DD.log` routing logs.
- `FLOWLENS_PYTHON`: Path to a Python 3.9+ executable with `psutil` installed (defaults to `/usr/bin/python3`).

Build manually anytime:
```bash
/usr/bin/python3 -m pip install --user psutil   # if not already installed
bash flowlens/build.sh ~/Applications/FlowLens.app
open ~/Applications/FlowLens.app
```

---

## Repository Layout

```text
ai-call-flowlens/
├── ai-call/                  # Zero-dependency Python 3.9+ pooled CLI & daemon
│   ├── ai-call               # POSIX shell wrapper
│   ├── ai_call.py            # Pool manager, Unix socket server, circuit breaker
│   ├── ai_batch.py           # Claude stream-json + /clear & Antigravity ACP workers
│   └── codex_batch.py        # Codex App Server worker & reconnect-storm detector
├── flowlens/                 # Native macOS menu-bar AI proxy monitor
│   ├── Main.swift            # AppKit + WKWebView shell & appearance switcher
│   ├── monitor.py            # Read-only Clash/Mihomo + psutil collector + SQLite ledger
│   ├── index.html            # Self-contained dashboard UI (strict CSP, zero external deps)
│   ├── icon.swift            # Vector app icon generator
│   └── build.sh              # One-step Swift compiler + ad-hoc codesign script
├── scripts/
│   ├── disable-telemetry.py  # Safe backup-first telemetry opt-out tool (dry-run default)
│   ├── install-rules.py      # Idempotent CLAUDE.md / AGENTS.md / GEMINI.md rule injector
│   └── clash-dns-check.sh    # Read-only macOS Clash TUN + Fake-IP DNS health check
├── skills/ai-call-flowlens/
│   └── SKILL.md              # Agent Skill for automated setup & pooled invocation
├── benchmarks/               # Raw Dec 2026 CSV benchmark records
├── docs/
│   ├── benchmarks.md         # Full benchmark data, incident analysis & caveats
│   └── telemetry-guide.md    # Telemetry opt-out tricks, trade-offs & Clash DNS checklist
├── assets/                   # FlowLens dark/light/calls/hourly screenshots
├── install.sh                # Automated installer & uninstaller
├── SECURITY.md               # Trust boundaries & privacy guarantees
└── LICENSE                   # MIT
```

## Security & Privacy

See [`SECURITY.md`](SECURITY.md). In short: zero network listeners, `0700`/`0600` private Unix sockets, zero prompt/response/secret logging, and `ai-call` provides **context isolation**, not OS/filesystem sandboxing.

## Community

This project is shared with and recognizes the [LINUX DO](https://linux.do) community — welcome to discuss, report issues, and share feedback there or via GitHub Issues.

## License

[MIT](LICENSE) © 2026 deltaR-3k
