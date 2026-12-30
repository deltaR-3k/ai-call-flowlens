#!/usr/bin/env python3
"""Safely disable background telemetry for Codex, Claude Code, and Antigravity IDE.

Defaults to --dry-run. Pass --apply to write changes (with automatic timestamped backups).
Never touches proxy settings, auth tokens, or model-training preferences.
"""

import argparse
import datetime
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path


def _backup_dir():
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    d = Path.home() / ".local/state/ai-call-backups" / f"telemetry-{ts}"
    return d


def _atomic_write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, prefix=".telemetry-") as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp_path = Path(tmp.name)
    try:
        if existed:
            shutil.copystat(path, tmp_path)
            os.utime(tmp_path, None)
        else:
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _check_safe_target(path: Path):
    if path.is_symlink():
        raise RuntimeError(f"Refusing to modify symlink: {path}")
    if path.exists() and path.stat().st_uid != os.getuid():
        raise RuntimeError(f"Refusing to modify file not owned by current user: {path}")


def plan_codex():
    codex_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    cfg = codex_home / "config.toml"
    if not codex_home.exists() and not cfg.exists():
        return {"target": "codex", "path": cfg, "status": "skip", "reason": "Codex home not found"}
    _check_safe_target(cfg)
    raw = cfg.read_text(encoding="utf-8") if cfg.exists() else ""

    # Check if [analytics] already exists
    match = re.search(r"(?ms)^\[analytics\]\s*\n(.*?)(?=^\[|\Z)", raw)
    if match:
        body = match.group(1)
        if re.search(r"(?m)^\s*enabled\s*=\s*false\b", body):
            return {"target": "codex", "path": cfg, "status": "already_set", "reason": "[analytics] enabled = false already configured"}
        if re.search(r"(?m)^\s*enabled\s*=\s*true\b", body):
            new_body = re.sub(r"(?m)^(\s*enabled\s*=\s*)true\b", r"\1false", body, count=1)
            updated = raw[: match.start(1)] + new_body + raw[match.end(1) :]
        else:
            updated = raw[: match.start(1)] + "enabled = false\n" + body + raw[match.end(1) :]
    else:
        sep = "" if (not raw or raw.endswith("\n\n")) else ("\n" if raw.endswith("\n") else "\n\n")
        updated = raw + sep + "[analytics]\nenabled = false\n"

    # Validate TOML syntax on Python 3.11+
    try:
        import tomllib
        parsed = tomllib.loads(updated)
        if parsed.get("analytics", {}).get("enabled") is not False:
            raise RuntimeError("TOML verification failed: analytics.enabled is not false")
    except ImportError:
        pass

    return {
        "target": "codex",
        "path": cfg,
        "status": "update",
        "old": raw.encode("utf-8"),
        "new": updated.encode("utf-8"),
        "note": "Restart Codex Desktop / running Codex App Servers for this change to take effect.",
    }


def plan_claude():
    claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    cfg = claude_dir / "settings.json"
    if not claude_dir.exists() and not cfg.exists():
        return {"target": "claude", "path": cfg, "status": "skip", "reason": "Claude config directory not found"}
    _check_safe_target(cfg)
    raw = cfg.read_text(encoding="utf-8") if cfg.exists() else "{}\n"
    data = json.loads(raw) if raw.strip() else {}
    if not isinstance(data, dict):
        raise RuntimeError(f"Expected JSON object in {cfg}")
    env = dict(data.get("env") or {})
    desired = {"DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1"}
    if all(env.get(k) == v for k, v in desired.items()):
        return {"target": "claude", "path": cfg, "status": "already_set", "reason": "Claude telemetry env flags already configured"}
    env.update(desired)
    data["env"] = env
    updated = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    return {
        "target": "claude",
        "path": cfg,
        "status": "update",
        "old": raw.encode("utf-8"),
        "new": updated.encode("utf-8"),
        "note": "Trade-off: Disabling Claude Code telemetry may also disable Remote Control and some Auto Mode feature flags (per Anthropic docs). Restart running Claude sessions to apply.",
    }


def _antigravity_settings_paths():
    home = Path.home()
    candidates = [
        home / "Library/Application Support/Antigravity IDE/User/settings.json",
        home / ".config/Antigravity IDE/User/settings.json",
    ]
    return [p for p in candidates if p.parent.exists()]


def plan_antigravity():
    paths = _antigravity_settings_paths()
    if not paths:
        return {
            "target": "antigravity",
            "path": None,
            "status": "skip",
            "reason": "Antigravity IDE settings directory not found",
        }
    cfg = paths[0]
    _check_safe_target(cfg)
    raw = cfg.read_text(encoding="utf-8") if cfg.exists() else "{}\n"
    data = json.loads(raw) if raw.strip() else {}
    if not isinstance(data, dict):
        raise RuntimeError(f"Expected JSON object in {cfg}")
    if data.get("telemetry.telemetryLevel") == "off":
        return {
            "target": "antigravity",
            "path": cfg,
            "status": "already_set",
            "reason": "Antigravity IDE telemetry.telemetryLevel is already 'off'",
        }
    data["telemetry.telemetryLevel"] = "off"
    updated = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    return {
        "target": "antigravity",
        "path": cfg,
        "status": "update",
        "old": raw.encode("utf-8"),
        "new": updated.encode("utf-8"),
        "note": "Antigravity Desktop / CLI telemetry can also be verified in Antigravity settings.",
    }


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--codex", action="store_true", help="Disable Codex CLI / Desktop analytics")
    p.add_argument("--claude", action="store_true", help="Disable Claude Code CLI telemetry & error reporting")
    p.add_argument("--antigravity", action="store_true", help="Disable Antigravity IDE editor telemetry")
    p.add_argument("--all", action="store_true", help="Check all supported tools (Codex, Claude, Antigravity)")
    p.add_argument("--apply", action="store_true", help="Apply changes (default is dry-run)")
    args = p.parse_args()

    if not (args.codex or args.claude or args.antigravity or args.all):
        args.all = True

    plans = []
    if args.all or args.codex:
        plans.append(plan_codex())
    if args.all or args.claude:
        plans.append(plan_claude())
    if args.all or args.antigravity:
        plans.append(plan_antigravity())

    to_apply = [x for x in plans if x["status"] == "update"]
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] Telemetry opt-out summary:")
    for item in plans:
        path_str = str(item["path"]) if item["path"] else "n/a"
        if item["status"] == "update":
            print(f"  - {item['target']}: WOULD UPDATE {path_str}")
            if item.get("note"):
                print(f"      Note: {item['note']}")
        else:
            print(f"  - {item['target']}: {item['status'].upper()} ({item['reason']})")

    if not args.apply:
        if to_apply:
            print("\nNo files were modified. Re-run with --apply to write changes (backups created automatically).")
        return 0

    if not to_apply:
        print("\nNothing to update.")
        return 0

    bdir = _backup_dir()
    bdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    for item in to_apply:
        path = item["path"]
        if path.exists():
            backup_file = bdir / f"{item['target']}-{path.name}"
            shutil.copy2(path, backup_file)
        _atomic_write(path, item["new"])
        mode_str = oct(stat.S_IMODE(path.stat().st_mode))
        print(f"  [UPDATED] {path} (mode {mode_str})")

    print(f"\nBackups saved to: {bdir}")
    print("Note: ai-call pooled workers already isolate telemetry per child process even without global edits.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        sys.exit(f"disable-telemetry: {exc}")
