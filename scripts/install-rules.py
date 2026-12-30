#!/usr/bin/env python3
"""Idempotently install or remove the ai-call agent rule block in global CLI instruction files.

Supported targets:
  - claude: ~/.claude/CLAUDE.md
  - codex:  ~/.codex/AGENTS.md
  - agy:    ~/.gemini/GEMINI.md
"""

import argparse
import datetime
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

BEGIN = "<!-- ai-call:begin -->"
END = "<!-- ai-call:end -->"

RULE_EN = """<!-- ai-call:begin -->
## CLI Invocation & Connection Pooling (`ai-call`)

- When the user authorizes independent text consultation, code/paper review, or read-only batch evaluation across CLIs (whether calling the same CLI/model or another CLI), prefer the local pooled entry point `{bin_path}`. Running from the same working directory automatically reuses a warm background pool per `(provider, model, effort, cwd)` while creating an isolated session for every task. Preserve the user's requested provider, model, reasoning effort, and concurrency — never silently throttle or switch accounts.
- Single task: `{bin_path} <provider> --model <model> [--effort <level>] --id <task_id> --prompt '<prompt>'` where `<provider>` is `codex`, `claude`, or `agy` (`codex` requires `--effort`; `claude` optional; `agy` encodes effort inside the full ACP `modelId`). Pass long or sensitive prompts via stdin instead of argv.
- Batch tasks: prefer `--jsonl` over `--id`/`--prompt`, feeding JSONL lines with string fields `{{"id": "...", "prompt": "..."}}` on stdin. Preserve original IDs programmatically, join results by `id`, and check `error` on every line. Default concurrency matches the submitted batch size; pass `--jobs N` to set an explicit cap. Never spawn one CLI process per sample in a loop, never use `resume` to mix independent samples, and never stop a pool that other tasks may be using (pools auto-exit on idle).
- Only send content necessary and authorized for the task. `ai-call` isolates conversation context, not filesystem visibility. Keep file-editing, interactive approvals, and specialized tool workflows on native CLIs. Never recursively invoke `ai-call` from inside a pooled worker.
- On `circuit_open` or widespread network reconnects, preserve already-succeeded items and failed/missing IDs, stop dispatching new work to the failing pool, and do not restart or loop-retry via native CLIs. After network recovery, probe with a single pending item before resuming the remaining authorized batch. Never treat connection failures or empty outputs as valid model answers.
<!-- ai-call:end -->
"""

RULE_ZH = """<!-- ai-call:begin -->
## CLI 调用与连接复用（`ai-call`）

- 当用户授权主会话发起独立文本咨询、评审或只读批量评测时，无论目标是同一家 CLI（包括相同模型）还是其他 CLI，都优先使用本机全局命令 `{bin_path}`。同一项目在同一工作目录调用，工具会自动复用对应服务并为每条任务建立独立会话。保留用户指定的目标、模型、推理强度和并发，不要私自限流或改用其他账号。
- 单条命令格式为 `{bin_path} 目标 --model 模型 --id 任务名 --prompt '任务内容'`。目标取 `codex`、`claude` 或 `agy`。Codex 需加 `--effort 强度`，Claude 可选，Antigravity 使用包含强度的完整模型 ID。敏感或较长的输入用标准输入，避免出现在命令行。
- 同组多条优先一次用 `--jsonl` 替代 `--id` 和 `--prompt`，从标准输入读取每行只含字符串 `id` 和 `prompt` 的 JSON。已有任务清单时用程序保留原 `id`，按 `id` 归并并检查 `error`。工具默认不设并发上限，指定并发时用 `--jobs N` 原样传递。不要逐样本重启 CLI，不要用 `resume` 混入上个样本的对话。服务自动闲置退出，不要停止其他任务在用的服务。
- 只发送任务所需且获准分享的内容。工具用于可信文本任务，不能替代文件隔离。需要写文件、交互授权或专用工具时沿用原生流程。作为被调用的文本工作进程时不要递归转调。上述规则不扩大原有执行权限或实验授权。
- 遇到 `circuit_open` 或成片网络重连时，保留已成功项和失败、未返回的 ID，停止向故障服务派新任务。不要重启服务或改走原生命令循环重试。恢复后先用一条待办任务验证，再按原并发继续已获准的剩余任务。原生 CLI 批量调用也要检查退出码、空输出和超时。连接失败或未完成的结果不得当成模型答案或写入成功缓存。
<!-- ai-call:end -->
"""

TARGETS = {
    "claude": lambda: Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "CLAUDE.md",
    "codex": lambda: Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "AGENTS.md",
    "agy": lambda: Path(os.environ.get("GEMINI_CLI_HOME") or Path.home() / ".gemini") / "GEMINI.md",
}


def _atomic_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, prefix=".ai-call-rule-") as tmp:
        tmp.write(text.encode("utf-8"))
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp_path = Path(tmp.name)
    try:
        if existed:
            shutil.copystat(path, tmp_path)
            os.utime(tmp_path, None)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _upsert_block(existing: str, block: str) -> str:
    pattern = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", re.DOTALL)
    if pattern.search(existing):
        return pattern.sub(block, existing, count=1)
    if not existing.strip():
        return block
    sep = "\n\n" if not existing.endswith("\n\n") else ""
    if existing.endswith("\n") and not existing.endswith("\n\n"):
        sep = "\n"
    return existing + sep + block


def _remove_block(existing: str) -> str:
    pattern = re.compile(r"\n*" + re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n*", re.DOTALL)
    cleaned = pattern.sub("\n\n", existing).strip()
    return (cleaned + "\n") if cleaned else ""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--targets", default="all", help="Comma-separated: claude,codex,agy or all")
    p.add_argument("--lang", choices=["en", "zh"], default="en", help="Language of injected rules")
    p.add_argument("--bin-path", default="~/.local/bin/ai-call", help="Path to ai-call referenced in rules")
    p.add_argument("--uninstall", action="store_true", help="Remove ai-call rule blocks instead of installing")
    p.add_argument("--dry-run", action="store_true", help="Show planned changes without writing files")
    args = p.parse_args()

    selected = list(TARGETS) if args.targets == "all" else [t.strip() for t in args.targets.split(",") if t.strip()]
    for t in selected:
        if t not in TARGETS:
            p.error(f"Unknown target: {t}")

    template = RULE_ZH if args.lang == "zh" else RULE_EN
    block = template.format(bin_path=args.bin_path)

    backup_dir = None
    for name in selected:
        path = TARGETS[name]()
        if path.is_symlink():
            print(f"  [SKIP] {name}: refusing to modify symlink {path}")
            continue
        if not path.parent.exists() and not args.uninstall:
            print(f"  [SKIP] {name}: parent directory {path.parent} does not exist (CLI not initialized)")
            continue
        if args.uninstall and not path.exists():
            print(f"  [SKIP] {name}: {path} does not exist")
            continue

        old = path.read_text(encoding="utf-8") if path.exists() else ""
        new = _remove_block(old) if args.uninstall else _upsert_block(old, block)
        if old == new:
            print(f"  [UNCHANGED] {name}: {path}")
            continue
        if args.dry_run:
            action = "REMOVE BLOCK" if args.uninstall else "UPSERT BLOCK"
            print(f"  [DRY-RUN] {name}: would {action} in {path}")
            continue

        if path.exists():
            if backup_dir is None:
                ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                backup_dir = Path.home() / ".local/state/ai-call-backups" / f"rules-{ts}"
                backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copy2(path, backup_dir / f"{name}-{path.name}")
        _atomic_write(path, new)
        print(f"  [UPDATED] {name}: {path}")

    if backup_dir:
        print(f"Rule backups saved to: {backup_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
