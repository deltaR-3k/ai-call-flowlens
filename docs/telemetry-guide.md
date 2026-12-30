# Background Telemetry Opt-Out & Proxy Stability Guide

Even after pooling CLI invocations with `ai-call`, desktop apps and interactive CLIs can still emit **thousands of short-lived proxy connections per hour** via background analytics/telemetry endpoints. This guide documents every opt-out we verified, its exact effect, its trade-offs, and the Clash/Mihomo TUN DNS pitfall that can turn connection bursts into full machine network lockups.

---

## Quick Automation

Preview what would change on your machine (dry-run by default):

```bash
python3 scripts/disable-telemetry.py --all
```

Apply with automatic timestamped backups (`~/.local/state/ai-call-backups/`):

```bash
python3 scripts/disable-telemetry.py --all --apply
```

> **Note**: Even if you skip global config changes, `ai-call` **already disables telemetry per pooled worker process** (`-c analytics.enabled=false --disable apps` for Codex, and `DISABLE_TELEMETRY=1 DISABLE_ERROR_REPORTING=1` for Claude).

---

## 1. Codex CLI & Codex Desktop (Biggest Win: −92.5% Desktop Connections)

**What happens by default**: Codex Desktop's background App Server posts telemetry events to `/backend-api/codex/analytics-events/events` roughly once per second during use (~53 proxy TCP connections/min, ~2,940/hr).

**Official opt-out** (`~/.codex/config.toml`):

```toml
[analytics]
enabled = false
```

**Important**:
- **Restart required**: Codex creates its analytics event queue at process startup (`codex-rs/analytics/src/client.rs`). Editing `config.toml` has **zero effect** on an already-running Codex Desktop until you restart it (verified in `benchmarks/codex-telemetry-restart-comparison.csv`: 53/min before → 55/min before restart → **4/min after restart**, analytics responses `46 → 0`).
- **Additional `ai-call` optimization**: For pure-text pooled workers, `ai-call` also passes `--disable apps`, `notify=[]`, `project_doc_max_bytes=0`, and disables non-`required` `[mcp_servers.*]` entries per child process (leaving your interactive Codex Desktop and CLI untouched). Set `AI_CALL_KEEP_MCP_SERVERS=name1,name2` or `AI_CALL_KEEP_ALL_MCP=1` if you ever need specific MCP servers inside pooled workers.

---

## 2. Claude Code CLI & Desktop

**Official opt-out** (`~/.claude/settings.json`):

```json
{
  "env": {
    "DISABLE_TELEMETRY": "1",
    "DISABLE_ERROR_REPORTING": "1"
  }
}
```

And in `ai-call`, because `claude --restricted` ignores user `settings.json`, `ai_batch.py` explicitly passes `DISABLE_TELEMETRY=1` and `DISABLE_ERROR_REPORTING=1` in the child environment.

### Trade-Offs (Per Official Anthropic Documentation)

Please review before applying globally to `~/.claude/settings.json`:
- **Unaffected**: Normal chat, coding, reasoning, concurrency, connection pooling, auto-updates.
- **Affected**:
  - Disabling telemetry also disables certain feature-flag / GrowthBook fetches.
  - **Claude Remote Control** (mobile remote control) may stop working.
  - **Claude Auto Mode** may require extra confirmations or reject some actions.
  - Automatic crash diagnostics sent to Anthropic are reduced.
- **Separate setting**: Telemetry opt-out is **independent** of model-training data preferences in your Claude account settings.
- **Claude Desktop**: Analytics cookies can be disabled in Desktop settings; personal plans may not expose a global switch for native crash reporting.

---

## 3. Antigravity IDE / Desktop / CLI

**Editor telemetry** (`~/Library/Application Support/Antigravity IDE/User/settings.json` on macOS, or `~/.config/Antigravity IDE/User/settings.json` on Linux):

```json
{
  "telemetry.telemetryLevel": "off"
}
```

For Antigravity Desktop and `agy` CLI, verify that telemetry is disabled in Antigravity Settings as well. No noticeable impact on normal agent usage.

---

## 4. Bonus: Clash / Mihomo TUN + DNS Pitfall Checklist (macOS)

During high-concurrency multi-agent runs, a subtle Clash/Mihomo TUN DNS misconfiguration can trigger a cascading lockup where your Mac loses all connectivity while phones on the same Wi-Fi stay online:

```text
macOS sends DNS to LAN router (bypasses TUN)
  → resolves poisoned / wrong real IP for chatgpt.com
  → Clash sniffs domain but doesn't override destination IP
  → TLS certificate mismatch / connection reset
  → Concurrent AI CLIs retry hundreds of times
  → Clash TUN floods with warnings & 503/504 → entire Mac loses network
```

### Recommended Hardening (Without Touching Your Proxy Rules or Concurrency)

1. **TUN settings**:
   - Enable **Auto Set System DNS** and **Auto Route**.
   - Set **DNS Hijack** explicitly to both UDP and TCP: `any:53,tcp://any:53`.
2. **Sniffer override**:
   - Enable **Sniffing**, **Override Destination (`override-destination: true`)**, and sniff for both unmapped and real-IP-mapped traffic.
3. **Decouple DNS from subscription profiles**:
   - In Clash Party / Mihomo Party, if `controlDns` is off, switching to a subscription without a `dns:` block can silently clear TUN DNS hijack rules. Keep a clean, independent Fake-IP (`198.18.0.1/16`) DNS override with 2–3 fast upstream DoH resolvers instead of 20+ redundant servers.
4. **Verify read-only anytime** with the bundled script:
   ```bash
   ./scripts/clash-dns-check.sh
   ```
   Healthy output shows DNS routing via `utun*`, `198.18.x.x` Fake-IP answers on both UDP & TCP, and `HTTP 200` on both `TUN` and `local` proxy paths.
