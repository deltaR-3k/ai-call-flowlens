# Security & Privacy Policy

## Trust Model & Boundaries

`ai-call` and `FlowLens` are designed for **local single-user workflows** with trusted inputs:

- **No network listeners**: Neither `ai-call` nor `FlowLens` opens any TCP or UDP network port.
  - `ai-call` uses per-user Unix domain sockets under `~/.local/state/ai-call/` with directory permissions `0700` and socket permissions `0600`.
  - `FlowLens` listens on a local Unix datagram socket (`~/Library/Application Support/FlowLens/calls.sock`) inside a `0700` directory and reads Clash/Mihomo controller data read-only over a local Unix socket (or localhost-only HTTP if explicitly configured).
- **Context isolation != filesystem isolation**:
  - `ai-call` guarantees a fresh conversation/thread/session ID per job (verified against reuse) and runs Codex in `read-only` sandbox, Claude in `--restricted --tools ""` (or `WebSearch,WebFetch` when `--web-search` is passed), and Antigravity in `acp --sandbox` while rejecting interactive permission requests.
  - Pooled workers still share the caller's working directory and OS user permissions. Do **not** place secret answer keys in the working directory during strict blind evaluations, and do not feed untrusted prompts without external OS/container isolation.
- **No prompt or secret logging**:
  - Optional `ai-call -> FlowLens` datagrams contain only an ephemeral random trace key, PID/PPID, provider name, model string (truncated to 60 chars), stage (`start`/`ok`/`error`/`circuit`), worker PID, and Unix timestamp. They **never** include prompts, responses, task IDs, file paths, API keys, or proxy node names.
  - Diagnostic JSON snapshots exported from the FlowLens UI redact destination hostnames (`[hidden]`).
- **Config safety**:
  - `scripts/disable-telemetry.py` and `scripts/install-rules.py` refuse to follow symlinks, verify file ownership, create `0700` timestamped backups before any write, and use atomic temp-file replacement (`os.replace`).

## Reporting a Vulnerability

If you discover a security issue (such as socket permission bypass, command injection, or unintended data leakage), please report it privately via [GitHub Security Advisories](https://github.com/deltaR-3k/ai-call-flowlens/security/advisories/new) instead of opening a public issue.
