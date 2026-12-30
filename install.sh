#!/usr/bin/env bash
# Automated installer/uninstaller for ai-call, agent global rules, telemetry opt-out, and FlowLens (macOS).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
BIN_DIR="${AI_CALL_BIN_DIR:-$HOME/.local/bin}"
SHARE_DIR="${AI_CALL_HOME:-$HOME/.local/share/ai-call}"
APP_INSTALL_DIR="${FLOWLENS_INSTALL_DIR:-$HOME/Applications}"

WITH_RULES=0
RULE_LANG="en"
RULE_TARGETS="all"
DISABLE_TELEMETRY=0
BUILD_FLOWLENS=0
DRY_RUN=0
UNINSTALL=0

usage() {
    cat <<'EOF'
Usage: ./install.sh [options]

Default (no flags): installs ai-call to ~/.local/bin/ai-call and ~/.local/share/ai-call/.

Options:
  --with-rules            Inject idempotent ai-call rule blocks into ~/.claude/CLAUDE.md,
                          ~/.codex/AGENTS.md, and ~/.gemini/GEMINI.md (backs up existing files).
  --lang en|zh            Language for injected agent rules (default: en).
  --targets LIST          Comma-separated rule targets: claude,codex,agy or all (default: all).
  --disable-telemetry     Disable background telemetry for Codex, Claude Code, and Antigravity IDE
                          (backs up existing configs; see docs/telemetry-guide.md for trade-offs).
  --build-flowlens        [macOS] Compile and install FlowLens.app to ~/Applications/FlowLens.app.
  --all                   Install ai-call + --with-rules + --disable-telemetry (+ --build-flowlens on macOS).
  --dry-run               Preview actions without modifying files.
  --uninstall             Remove installed ai-call files and injected agent rule blocks (keeps backups).
  -h, --help              Show this help message.
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --with-rules) WITH_RULES=1 ;;
        --lang) shift; RULE_LANG="${1:-en}" ;;
        --targets) shift; RULE_TARGETS="${1:-all}" ;;
        --disable-telemetry) DISABLE_TELEMETRY=1 ;;
        --build-flowlens) BUILD_FLOWLENS=1 ;;
        --all)
            WITH_RULES=1
            DISABLE_TELEMETRY=1
            if [ "$(uname -s)" = "Darwin" ]; then BUILD_FLOWLENS=1; fi
            ;;
        --dry-run) DRY_RUN=1 ;;
        --uninstall) UNINSTALL=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage; exit 2 ;;
    esac
    shift
done

PYTHON="${AI_CALL_PYTHON:-$(command -v python3 || true)}"
if [ -z "$PYTHON" ]; then
    echo "Error: python3 (3.9+) is required." >&2
    exit 1
fi

"$PYTHON" -c 'import sys; assert sys.version_info >= (3, 9), "Python 3.9+ required"'

if [ "$UNINSTALL" = "1" ]; then
    echo "==> Uninstalling ai-call"
    if [ "$DRY_RUN" = "1" ]; then
        echo "  [DRY-RUN] Would remove $BIN_DIR/ai-call and $SHARE_DIR"
        "$PYTHON" "$REPO_DIR/scripts/install-rules.py" --uninstall --targets "$RULE_TARGETS" --dry-run
    else
        rm -f "$BIN_DIR/ai-call"
        rm -rf "$SHARE_DIR"
        "$PYTHON" "$REPO_DIR/scripts/install-rules.py" --uninstall --targets "$RULE_TARGETS"
        echo "Removed ai-call binary, modules, and rule blocks. Backups in ~/.local/state/ai-call-backups/ were preserved."
        if [ -d "$APP_INSTALL_DIR/FlowLens.app" ]; then
            echo "Note: $APP_INSTALL_DIR/FlowLens.app was left untouched; remove it manually if desired."
        fi
    fi
    exit 0
fi

echo "==> Installing ai-call to $BIN_DIR/ai-call and $SHARE_DIR/"
if [ "$DRY_RUN" = "1" ]; then
    echo "  [DRY-RUN] Would create $BIN_DIR and $SHARE_DIR (mode 700)"
    echo "  [DRY-RUN] Would copy ai_call.py, ai_batch.py, codex_batch.py -> $SHARE_DIR/"
    echo "  [DRY-RUN] Would install executable wrapper -> $BIN_DIR/ai-call"
else
    mkdir -p "$BIN_DIR"
    mkdir -p -m 700 "$SHARE_DIR"
    cp "$REPO_DIR/ai-call/ai_call.py" "$REPO_DIR/ai-call/ai_batch.py" "$REPO_DIR/ai-call/codex_batch.py" "$SHARE_DIR/"
    cp "$REPO_DIR/ai-call/ai-call" "$BIN_DIR/ai-call"
    chmod 755 "$BIN_DIR/ai-call"
    echo "  [OK] Installed $BIN_DIR/ai-call"
    case ":$PATH:" in
        *":$BIN_DIR:"*) ;;
        *) echo "  [TIP] Add $BIN_DIR to your PATH, or invoke $BIN_DIR/ai-call directly." ;;
    esac
fi

if [ "$WITH_RULES" = "1" ]; then
    echo "==> Configuring global agent rules (lang=$RULE_LANG, targets=$RULE_TARGETS)"
    rule_args=(--targets "$RULE_TARGETS" --lang "$RULE_LANG" --bin-path "$BIN_DIR/ai-call")
    if [ "$DRY_RUN" = "1" ]; then rule_args+=(--dry-run); fi
    "$PYTHON" "$REPO_DIR/scripts/install-rules.py" "${rule_args[@]}"
fi

if [ "$DISABLE_TELEMETRY" = "1" ]; then
    echo "==> Disabling background telemetry"
    tel_args=(--all)
    if [ "$DRY_RUN" = "0" ]; then tel_args+=(--apply); fi
    "$PYTHON" "$REPO_DIR/scripts/disable-telemetry.py" "${tel_args[@]}"
fi

if [ "$BUILD_FLOWLENS" = "1" ]; then
    echo "==> Building FlowLens.app (macOS)"
    if [ "$(uname -s)" != "Darwin" ]; then
        echo "  [SKIP] FlowLens is a native macOS app (AppKit/WebKit); skipping on $(uname -s)."
    elif [ "$DRY_RUN" = "1" ]; then
        echo "  [DRY-RUN] Would check swiftc + psutil, build $REPO_DIR/flowlens/FlowLens.app, and install to $APP_INSTALL_DIR/FlowLens.app"
    else
        if ! command -v swiftc >/dev/null 2>&1; then
            echo "  [ERROR] swiftc not found. Install Xcode Command Line Tools: xcode-select --install" >&2
            exit 1
        fi
        if ! /usr/bin/python3 -c "import psutil" 2>/dev/null; then
            echo "  [WARN] /usr/bin/python3 does not have psutil installed."
            echo "         Install with: /usr/bin/python3 -m pip install --user psutil"
            echo "         Or set FLOWLENS_PYTHON to a Python 3.9+ binary that has psutil."
        fi
        mkdir -p "$APP_INSTALL_DIR"
        bash "$REPO_DIR/flowlens/build.sh" "$APP_INSTALL_DIR/FlowLens.app"
        echo "  [OK] Installed $APP_INSTALL_DIR/FlowLens.app"
    fi
fi

echo "==> Done."
