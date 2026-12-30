# Benchmarks & Real-World Measurements

All numbers below come from controlled local measurements and real production logs captured in December 2026 on macOS (Apple Silicon) through Clash Party / Mihomo TUN, using real CLI subscriptions and real network paths (no synthetic stubs for the connection benchmarks). Raw CSV records are included in [`benchmarks/`](../benchmarks/).

---

## 1. The Incident That Motivated This Toolkit

During a multi-agent research batch where **Claude Code** dispatched `codex exec` via `xargs -P 14` (and overlapping batches peaked at 40 concurrent `codex exec` processes), local proxy logs recorded **20,230 proxied TCP connections in a single 60-minute window** (`09:49–10:49 HST`, vs. `1,404/hr` idle baseline after the run):

| Target Domain / Category | Proxied TCP Connections (1 hr) | Share |
|---|---:|---:|
| `chatgpt.com` | 13,821 | 68.3% |
| `github.com` | 1,801 | 8.9% |
| OpenAI static assets (`oaistatic.com`, etc.) | 753 | 3.7% |
| Debian / Ubuntu mirrors | 1,278 | 6.3% |
| `ab.chatgpt.com` | 537 | 2.7% |
| PyPI | 396 | 2.0% |
| Other | 1,644 | 8.1% |
| **Total** | **20,230** | **100%** |

In a clean, error-free control window (`09:49–09:52`), **94 newly launched `codex exec` jobs** (each making only a single model turn without tools) generated **2,250 `chatgpt.com` proxy connections** — an average of **~24 proxy TCP connections per short `codex exec` invocation** due to repeated CLI cold starts (model list sync, workspace discovery, MCP initialization, telemetry, and WebSocket handshakes).

### Reconnect Storm Failure Mode

In a subsequent run when macOS TUN/DNS temporarily glitched:
- Two pooled processes with 9 active jobs accumulated **773 failed `/responses` retries** over ~20 minutes before circuit breakers existed.
- The TUN interface logged **37,284 warnings in a single minute**, the Clash controller returned HTTP `503`/`504`, and macOS dropped Wi-Fi 7 times — locking up all local networking while a phone on the same router stayed online.

This led directly to `ai-call`'s **reconnect-storm detector**, **exponential-backoff circuit breaker**, **caller-disconnect cancellation**, and **FlowLens** live monitoring.

---

## 2. Three-CLI Connection Pooling Comparison (`three-cli.csv` & `codex-5way.csv`)

- **Setup**: 5-way concurrency (`--jobs 5`), 10 independent short no-tool prompts per run, real accounts and live network.
- **Tested versions**: Codex CLI `0.179.0` (`gpt-6.1-terra`, `low`, swapped-order `A1 / B1 / B2 / A2` = 20 jobs per variant), Claude Code `2.1.355` (`haiku`, `--restricted`), Antigravity CLI `1.6.2` (`gemini-4-neon-low`, `--no-server` vs `acp --sandbox`).
- **Isolation check**: 100% unique session/thread IDs (`80/80` jobs succeeded); separate secret-passphrase bleed tests confirmed zero cross-sample context leakage on all three CLIs.

| Target CLI | Model | Jobs (Peak=5) | Separate CLI TCP | Pooled `ai-call` TCP | Connection Drop | Separate Time | Pooled Time | Speedup |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Codex** (`codex exec` vs App Server) | `gpt-6.1-terra` (`low`) | 20 (2×10) | 574 (**28.70**/job) | 169 (**8.45**/job) | **−70.6%** | 66.23s | 25.30s | **−61.8%** (2.62×) |
| **Claude Code** (`-p` vs `stream-json` + `/clear`) | `haiku` | 10 | 76 (**7.60**/job) | 35 (**3.50**/job) | **−53.9%** | 8.94s | 5.46s | **−38.9%** (1.64×) |
| **Antigravity** (`--no-server` vs `acp`) | `gemini-4-neon-low` | 10 | 110 (**11.00**/job) | 20 (**2.00**/job) | **−81.8%** | 26.42s | 16.74s | **−36.6%** (1.58×) |

### Swapped-Order Codex Runs (`benchmarks/codex-5way.csv`)

| Run | Variant | Matched Proxy TCP | `chatgpt.com` TCP | Duration (s) | Unique Threads | Correct |
|---|---|---:|---:|---:|---:|---:|
| `A1` | Separate `codex exec` | 291 | 261 | 35.145 | 10/10 | 10/10 |
| `B1` | Pooled `ai-call` (App Server) | 88 | 83 | 12.020 | 10/10 | 10/10 |
| `B2` | Pooled `ai-call` (App Server) | 81 | 77 | 13.283 | 10/10 | 10/10 |
| `A2` | Separate `codex exec` | 283 | 253 | 31.088 | 10/10 | 10/10 |

> **Important methodological caveat**:
> - For a **fixed workload** (same number of samples), pooling cuts proxy TCP connections by **54–82%**.
> - Under **100% continuous saturation**, because pooled jobs complete 1.58–2.62× faster, connections *per unit time* drop by a smaller factor (e.g., ~23% for Codex on short prompts), while completing far more work per hour.
> - Connection attribution cross-matches local process trees, ephemeral TCP source ports, destination ports, and timestamps against Clash logs (~9–13 ms polling interval; ultra-short connections may be undercounted). Counts include startup/auxiliary proxy traffic, not solely inference requests.

---

## 3. Codex Desktop Background Telemetry Opt-Out (`codex-telemetry-restart-comparison.csv`)

Using FlowLens to inspect why `chatgpt.com` connections remained high even during quiet periods, source-port attribution revealed **78% of new `chatgpt.com` proxy connections** (`64 / 82` in a 64s window; `88 / 134` in a 90s window) came from **Codex Desktop's own App Server**, with `84 / 88` downloading `< 5 KB` at roughly ~1 request/second to `/backend-api/codex/analytics-events/events`.

Setting `[analytics]\nenabled = false` in `~/.codex/config.toml` and restarting Codex Desktop produced the following 60-second window measurements:

| Sampling Window (60s) | Desktop Worker PID | Desktop New `chatgpt.com` Proxy TCP | Small Downloads (< 5 KB) | Analytics Responses Logged |
|---|---:|---:|---:|---:|
| Before `[analytics] enabled = false` | 29991 | 53 | 52 | 46 |
| 20s after edit, **before restart** | 29991 | 55 | 55 | 49 |
| **After restarting Codex Desktop** | 690 | **4** (**−92.5%**) | **1** (**−98.1%**) | **0** (**−100%**) |

At the observed baseline rate, disabling Codex Desktop analytics saves roughly **~2,940 proxy TCP connections per hour** during active/idle desktop usage — without touching concurrency or proxy rules.

---

## 4. Cross-CLI Reuse Matrix & Hardening Verification

- **6-Direction Cross-CLI Matrix** (`benchmarks/ai-call-six-directions.csv`): `Claude ↔ Codex ↔ Antigravity` (12 real calls across all 6 cross-CLI directions) produced **12 unique session IDs** while reusing **3 shared worker processes** (2 callers sharing the same target worker PID).
- **3-Direction Self-Call Matrix** (`benchmarks/ai-call-self.csv`): `Claude → Claude`, `Codex → Codex`, `Antigravity → Antigravity` (6/6 passed, process reuse & unique session IDs verified).
- **Production Workload Observation**: In a real multi-batch research run, **559 independent Codex prompts** (`429 + 130` across two consecutive batches) reused a **single Codex App Server worker process** (`PID 57120`) at full requested concurrency.
- **Hardening Verification** (`benchmarks/ai-call-hardening-verified.csv`):
  - Large-input concurrent pipe-write `AssertionError` (Python 3.9 `drain()` contention): **1/9 → 9/9** after adding `write_lock`.
  - Scheduler concurrency test (local mock endpoint): **64/64** default concurrency, **40/40** with `--jobs 40`.
  - Simulated outage: circuit breaker tripped cleanly, aborted in-flight retries, returned `circuit_open: true` with original IDs preserved, and recovered via single-request half-open probe.
