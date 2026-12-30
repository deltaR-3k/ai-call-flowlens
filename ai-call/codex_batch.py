#!/usr/bin/env python3
"""Run JSONL jobs on a single local Codex App Server. One ephemeral thread per job."""
import asyncio
import itertools
import json
import os
from pathlib import Path
import re
import signal
import sys
import time


DEFAULT_MAX_RETRY_ERRORS = int(os.getenv("AI_CALL_MAX_RETRIES", "3") or "3")
VALID_WEB_SEARCH = ("disabled", "cached", "live")


def _discover_optional_mcp_servers(config_text):
    """Return non-required MCP server names configured in Codex config.toml."""
    try:
        import tomllib  # Python 3.11+
    except ImportError:
        tomllib = None

    names = []
    if tomllib is not None:
        try:
            data = tomllib.loads(config_text)
        except Exception:
            data = {}
        servers = data.get("mcp_servers")
        if isinstance(servers, dict):
            for name, cfg in servers.items():
                if not isinstance(cfg, dict):
                    continue
                if cfg.get("required") is True or cfg.get("enabled") is False:
                    continue
                if re.fullmatch(r"[A-Za-z0-9_-]+", str(name)):
                    names.append(str(name))
        return names

    # Fallback parser for Python 3.9 / 3.10
    pattern = re.compile(
        r"(?ms)^\[mcp_servers\.([A-Za-z0-9_-]+)\][^\n]*\n(.*?)(?=^\[|\Z)"
    )
    for match in pattern.finditer(config_text):
        name, body = match.group(1), match.group(2)
        if re.search(r"(?m)^\s*required\s*=\s*true\b", body):
            continue
        if re.search(r"(?m)^\s*enabled\s*=\s*false\b", body):
            continue
        names.append(name)
    return names


def text_worker_options():
    """Disable non-required MCP servers for pure-text pooled workers (process-local only)."""
    if os.getenv("AI_CALL_KEEP_ALL_MCP") == "1":
        return []
    keep = {
        s.strip()
        for s in (os.getenv("AI_CALL_KEEP_MCP_SERVERS") or "").split(",")
        if s.strip()
    }
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        config = (home / "config.toml").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return []
    args = []
    for name in _discover_optional_mcp_servers(config):
        if name not in keep:
            args.extend(["-c", f"mcp_servers.{name}.enabled=false"])
    return args


class ReconnectStorm(ConnectionError):
    """Several turns in this backend are reconnecting together."""


class Server:
    def __init__(self, max_retry_errors=None, web_search="disabled"):
        if web_search not in VALID_WEB_SEARCH:
            raise ValueError(f"Unsupported web_search mode: {web_search}")
        self.web_search = web_search
        self.seq = itertools.count(1)
        # Python 3.9 allows only one waiter on a back-pressured subprocess pipe.
        self.write_lock = asyncio.Lock()
        self.retry_window = 30.0
        self.retrying = {}
        self.threshold = max(1, int(os.getenv("AI_CALL_BREAKER_THRESHOLD") or 3))
        self.pending, self.streams = {}, {}
        self.ids = set()
        self.fatal = None
        self.max_retry_errors = (
            DEFAULT_MAX_RETRY_ERRORS
            if max_retry_errors is None
            else max(1, int(max_retry_errors))
        )

    async def open(self):
        self.proc = await asyncio.create_subprocess_exec(
            "codex",
            "app-server",
            "--stdio",
            "-c",
            "notify=[]",
            "-c",
            "analytics.enabled=false",
            "--disable",
            "apps",
            *text_worker_options(),
            "-c",
            f'web_search="{self.web_search}"',
            "-c",
            "project_doc_max_bytes=0",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            start_new_session=True,
            limit=32 * 1024 * 1024,
        )
        self.reader = asyncio.create_task(self.receive())
        await asyncio.wait_for(
            self.request(
                "initialize",
                {
                    "clientInfo": {"name": "ai_call_local", "version": "1.0.0"},
                    "capabilities": {"experimentalApi": True},
                },
            ),
            45,
        )
        self.send({"method": "initialized", "params": {}})

    def send(self, obj):
        self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode())

    async def request(self, method, params):
        if self.fatal:
            raise RuntimeError(self.fatal)
        key = next(self.seq)
        reply = asyncio.get_running_loop().create_future()
        self.pending[key] = reply
        try:
            async with self.write_lock:
                if self.fatal:
                    raise RuntimeError(self.fatal)
                self.send({"id": key, "method": method, "params": params})
                await self.proc.stdin.drain()
            # Responses and model work remain concurrent.
            return await reply
        finally:
            self.pending.pop(key, None)

    async def receive(self):
        try:
            while True:
                line = await self.proc.stdout.readline()
                if not line:
                    raise RuntimeError("Codex App Server closed its output")
                msg = json.loads(line)
                method, key = msg.get("method"), msg.get("id")
                if method and "id" in msg:
                    # Never grant interactive privileges on behalf of a batch.
                    self.send(
                        {
                            "id": key,
                            "error": {
                                "code": -32601,
                                "message": "Interactive request unsupported",
                            },
                        }
                    )
                elif "id" in msg:
                    reply = self.pending.get(key)
                    if reply and not reply.done():
                        if "error" in msg:
                            reply.set_exception(RuntimeError(str(msg["error"])))
                        else:
                            reply.set_result(msg["result"])
                else:
                    data = msg.get("params") or {}
                    q = self.streams.get(data.get("threadId"))
                    if q and method in {
                        "turn/started",
                        "turn/completed",
                        "item/completed",
                        "item/agentMessage/delta",
                        "item/reasoning/summaryTextDelta",
                        "error",
                        "thread/tokenUsage/updated",
                    }:
                        q.put_nowait((method, data))
        except Exception as exc:
            self.fatal = str(exc) or "App Server reader failed"
            for f in self.pending.values():
                if not f.done():
                    f.set_exception(RuntimeError(self.fatal))
            for q in self.streams.values():
                q.put_nowait(("failed", self.fatal))

    async def run(self, job):
        params = {
            "cwd": str(Path(job.get("cwd", ".")).resolve(strict=True)),
            "model": job["model"],
            "sandbox": "read-only",
            "approvalPolicy": "never",
            "ephemeral": True,
            "config": {"model_reasoning_effort": job["effort"]},
        }
        thread = (await self.request("thread/start", params))["thread"]["id"]
        if thread in self.ids:
            raise RuntimeError("Thread ID reused by server")
        self.ids.add(thread)
        q = self.streams[thread] = asyncio.Queue()
        turn = None
        completed = False
        retry_errors = 0
        retry_deadline = None
        try:
            response = await self.request(
                "turn/start",
                {
                    "threadId": thread,
                    "input": [{"type": "text", "text": job["prompt"]}],
                    "effort": job["effort"],
                },
            )
            turn = response["turn"]["id"]
            text, usage, started = "", None, time.time()
            while True:
                if retry_deadline is None:
                    method, data = await q.get()
                else:
                    remaining = retry_deadline - time.monotonic()
                    try:
                        method, data = await asyncio.wait_for(
                            q.get(), max(0, remaining)
                        )
                    except asyncio.TimeoutError:
                        raise ConnectionError(
                            "Retryable error: reconnect stalled"
                        ) from None
                if method == "failed":
                    raise RuntimeError(data)
                if data.get("turnId", turn) != turn:
                    continue
                if method == "turn/started":
                    started = time.time()
                elif method in (
                    "item/agentMessage/delta",
                    "item/reasoning/summaryTextDelta",
                ):
                    retry_deadline = None
                    self.retrying.pop(thread, None)
                elif method == "error":
                    err_obj = data.get("error") if isinstance(data, dict) else data
                    if isinstance(err_obj, dict):
                        err_msg = str(
                            err_obj.get("message")
                            or err_obj.get("codexErrorInfo")
                            or err_obj
                        )[:300]
                    else:
                        err_msg = str(err_obj or data)[:300]
                    will_retry = (
                        data.get("willRetry") if isinstance(data, dict) else None
                    )
                    retry_errors += 1
                    if will_retry is False:
                        raise RuntimeError(f"Turn error: {err_msg}")
                    now = time.monotonic()
                    if retry_deadline is None:
                        retry_deadline = now + self.retry_window
                    if retry_errors >= 2:
                        self.retrying[thread] = now
                        if (
                            sum(now - t <= 20 for t in self.retrying.values())
                            >= self.threshold
                        ):
                            raise ReconnectStorm(
                                "Multiple concurrent turns repeatedly reconnecting"
                            )
                    if retry_errors > self.max_retry_errors:
                        raise RuntimeError(
                            f"Aborted after {retry_errors} retryable errors: {err_msg}"
                        )
                elif (
                    method == "item/completed"
                    and data["item"]["type"] == "agentMessage"
                ):
                    text = data["item"]["text"]
                elif method == "thread/tokenUsage/updated":
                    usage = data["tokenUsage"].get("total")
                elif method == "turn/completed" and data["turn"]["id"] == turn:
                    completed = True
                    if data["turn"]["status"] != "completed" or not text:
                        raise RuntimeError(
                            str(data["turn"].get("error") or "No final response")
                        )
                    return dict(
                        thread_id=thread,
                        text=text,
                        started=started,
                        finished=time.time(),
                        usage=usage,
                    )
        finally:
            self.retrying.pop(thread, None)
            self.streams.pop(thread, None)
            if not turn and not self.fatal:
                # A lost turn/start acknowledgment can leave a remote turn running.
                self.fatal = "Turn startup interrupted"
            if turn and not completed and not self.fatal:
                try:
                    await asyncio.wait_for(
                        self.request(
                            "turn/interrupt", {"threadId": thread, "turnId": turn}
                        ),
                        2,
                    )
                except Exception:
                    self.fatal = "Turn interrupt unacknowledged"
            if not self.fatal:
                try:
                    await asyncio.wait_for(
                        self.request("thread/unsubscribe", {"threadId": thread}), 5
                    )
                except Exception as exc:
                    print("Unsubscribe warning:", exc, file=sys.stderr)

    async def close(self):
        p = getattr(self, "proc", None)
        if not p:
            return
        p.stdin.close()
        try:
            await asyncio.wait_for(p.wait(), 5)
        except asyncio.TimeoutError:
            pass
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, sig)
            except ProcessLookupError:
                break
            await asyncio.sleep(0.35)
        await p.wait()
        if hasattr(self, "reader"):
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
