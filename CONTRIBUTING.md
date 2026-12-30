# Contributing

Contributions, bug reports, and improvements are welcome!

## Scope

- **`ai-call/`**: Zero-dependency Python 3.9+ connection pooling & circuit-breaker runner for `codex`, `claude`, and `agy`.
- **`flowlens/`**: Native macOS menu-bar monitor (Swift AppKit/WebKit + Python `psutil` collector) for proxied AI connections and call-graph attribution.
- **`scripts/`**: Safe, backup-first automation for global agent rules, background telemetry opt-outs, and Clash/Mihomo TUN DNS diagnostics.
- **`skills/ai-call-flowlens/`**: Agent Skill for Claude Code, Codex CLI, Antigravity, and compatible agents.

## Guidelines

1. **Preserve privacy & zero external telemetry**: Never add outbound network requests, analytics, or prompt logging.
2. **Keep `ai-call` dependency-free**: `ai-call/` and `scripts/` must stay pure Python 3.9+ standard library.
3. **Never silently throttle concurrency**: Protections should trip on real failures (circuit breakers, reconnect-storm detection), not artificially cap healthy batches.
4. **Verify static checks before opening a PR**:
   ```bash
   python3 -m py_compile ai-call/*.py scripts/*.py flowlens/monitor.py
   bash -n install.sh flowlens/build.sh scripts/clash-dns-check.sh
   swiftc -typecheck flowlens/Main.swift flowlens/icon.swift  # on macOS
   ```
5. **No personal paths or credentials**: Avoid hardcoding `/Users/<name>`, private MCP server names, proxy subscriptions, or tokens.
