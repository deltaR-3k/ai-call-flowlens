---
name: ai-call-flowlens
description: Set up and operate ai-call (cross-CLI connection pooling for Codex, Claude Code, and Antigravity), background telemetry opt-outs, and FlowLens (macOS live AI proxy monitor). Use when the user wants to install or configure ai-call / FlowLens, reduce AI CLI proxy TCP connections without lowering concurrency, prevent proxy/TUN crashes or IP reputation issues during batch multi-agent runs, or invoke pooled read-only text tasks across CLIs.
---

# ai-call & FlowLens Setup and Usage Skill

This skill lets an AI coding agent (Claude Code, Codex CLI, Antigravity, etc.) automatically configure and use the `ai-call` + `FlowLens` toolkit safely, without modifying proxy routing rules, lowering concurrency, or exposing credentials.

## When to Use

1. **Automated setup**: The user asks to install `ai-call`, inject global multi-CLI pooling rules, disable noisy background telemetry, or build `FlowLens.app` on macOS.
2. **Pooled cross-CLI / batch invocation**: The user authorizes independent text consultation, code/paper review, or read-only batch evaluation across `codex`, `claude`, or `agy`.
3. **Network / connection-spike mitigation**: High hourly proxy connection counts, reconnect storms, or Clash/Mihomo TUN DNS stalls during batch AI runs.

## Automated Setup Procedure

Always inspect read-only first, back up before editing any config file, and confirm opt-in trade-offs with the user before mutating global settings.

### Step 1: Preflight Check (Read-Only)

Check OS, Python 3.9+, installed CLIs, and existing configs:

```bash
uname -s
python3 --version
for cmd in codex claude agy swiftc; do command -v "$cmd" || echo "missing: $cmd"; done
ls -la ~/.local/bin/ai-call ~/.claude/CLAUDE.md ~/.codex/AGENTS.md ~/.gemini/GEMINI.md 2>/dev/null || true
```

### Step 2: Obtain the Repository

If not already inside a local clone of `ai-call-flowlens`:

```bash
git clone https://github.com/deltaR-3k/ai-call-flowlens.git /tmp/ai-call-flowlens
cd /tmp/ai-call-flowlens
```

### Step 3: Dry-Run Preview & Confirm Options with User

Run a dry-run first and show the user what will change:

```bash
./install.sh --all --dry-run
```

Before running with `--apply` / installing optional components, confirm with the user which options they want:
- **Core `ai-call`** (`~/.local/bin/ai-call` + `~/.local/share/ai-call/`): zero dependencies beyond Python 3.9 stdlib; pooled workers automatically disable telemetry per child process.
- **Global agent rules (`--with-rules`)**: idempotently appends a `<!-- ai-call:begin --> ... <!-- ai-call:end -->` block to `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, and `~/.gemini/GEMINI.md` (with automatic backups under `~/.local/state/ai-call-backups/`). Ask preferred rule language (`--lang en` or `--lang zh`).
- **Background telemetry opt-out (`--disable-telemetry`)**:
  - **Codex** (`~/.codex/config.toml`): sets `[analytics] enabled = false` (measured **92.5%** drop in idle/background `chatgpt.com` proxy TCP connections after restarting Codex Desktop).
  - **Claude Code** (`~/.claude/settings.json`): sets `DISABLE_TELEMETRY=1` and `DISABLE_ERROR_REPORTING=1`. **Disclose trade-off**: per Anthropic docs, disabling telemetry can also disable Claude Remote Control and some Auto Mode feature flags.
  - **Antigravity IDE** (`User/settings.json`): sets `"telemetry.telemetryLevel": "off"`.
- **FlowLens (`--build-flowlens`, macOS only)**: compiles native Swift/AppKit/WebKit `FlowLens.app` into `~/Applications/FlowLens.app`. Requires Xcode Command Line Tools (`swiftc`) and `psutil` for `/usr/bin/python3` (or `FLOWLENS_PYTHON`).

### Step 4: Execute Approved Installation

Run only the flags approved by the user, for example:

```bash
./install.sh --with-rules --lang en --disable-telemetry --build-flowlens
```

### Step 5: Verify Installation (No Live Quota Spend Required)

Verify CLI installation without making paid model calls:

```bash
~/.local/bin/ai-call --help
python3 -m py_compile ~/.local/share/ai-call/ai_call.py ~/.local/share/ai-call/ai_batch.py ~/.local/share/ai-call/codex_batch.py
```

Remind the user:
- Restart **Codex Desktop** / running **Claude Code** sessions if telemetry opt-outs were applied.
- Existing proxy rules, accounts, and concurrency limits were not modified.

---

## Operating Rules When Invoking `ai-call`

Follow these rules whenever delegating authorized independent text tasks:

1. **Single task**:
   ```bash
   ~/.local/bin/ai-call codex --model <model> --effort low --id task-1 --prompt 'Question here'
   ~/.local/bin/ai-call claude --model haiku --id task-1 --prompt 'Question here'
   ~/.local/bin/ai-call agy --model <full-acp-model-id> --id task-1 --prompt 'Question here'
   ```
   Use stdin (`--jsonl`) for long or sensitive prompts so they do not appear in process `argv` or shell history.

2. **Batch tasks (preferred)**:
   Write one JSON object per line with exactly `{"id": "<string>", "prompt": "<string>"}`:
   ```bash
   ~/.local/bin/ai-call codex --model <model> --effort medium --jobs 5 --jsonl < jobs.jsonl > results.jsonl
   ```
   - Match results by `id`, never by output line order.
   - Check every output line for `error` and `circuit_open`.
   - Do **not** spawn `codex exec` / `claude -p` / `agy` per sample in a loop.
   - Do **not** use `resume` across independent samples (`ai-call` guarantees fresh isolated sessions per job).
   - Enable web search only when explicitly needed via `--web-search` (uses an isolated pool so offline pools stay clean).

3. **Circuit-breaker & network-failure discipline**:
   - If any result contains `"circuit_open": true` or widespread reconnect errors occur:
     - Keep all already-succeeded items and collect failed/missing `id`s.
     - Stop sending new jobs to the failing pool.
     - Do **not** kill/restart the pool or fall back to a native CLI retry loop.
     - Once connectivity recovers, probe with 1 pending item first, then resume the remaining authorized batch at the original concurrency.
   - Never treat network errors, timeouts, or empty outputs as valid model answers.

4. **Boundaries**:
   - `ai-call` is for trusted read-only text tasks. Context is isolated, not the filesystem.
   - Keep file-editing, interactive tool approvals, and custom sandboxes on native CLI workflows.
   - Never recursively invoke `ai-call` from inside a pooled worker (`AI_CALL_CHILD=1` enforces this).
