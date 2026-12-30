#!/usr/bin/env python3
"""Target CLI workers for ai-call: Claude stream-json + /clear and Antigravity ACP."""
import asyncio as A
import json
import os
import signal
import sys
import time
from pathlib import Path
from codex_batch import Server


async def spawn(*args):
    # Claude --restricted ignores user settings. Scope the opt-out to this child.
    env = None
    if args[0] == "claude":
        env = dict(os.environ, DISABLE_TELEMETRY="1", DISABLE_ERROR_REPORTING="1")
    return await A.create_subprocess_exec(
        *args,
        env=env,
        stdin=A.subprocess.PIPE,
        stdout=A.subprocess.PIPE,
        start_new_session=True,
        limit=32 * 1024**2,
    )


async def shutdown(p):
    if p is None:
        return
    p.stdin.close()
    try:
        await A.wait_for(p.wait(), 4)
    except A.TimeoutError:
        pass
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
        except ProcessLookupError:
            break
        await A.sleep(0.4)
    await p.wait()


class Claude:
    def __init__(self, model, effort=None, web_search="disabled"):
        self.model = model
        self.effort = effort
        self.web_search = web_search
        self.proc = None
        self.previous = None

    async def read_result(self, prompt):
        p = self.proc
        p.stdin.write(
            (
                json.dumps(
                    {"type": "user", "message": {"role": "user", "content": prompt}}
                )
                + "\n"
            ).encode()
        )
        await p.stdin.drain()
        reset = False
        while True:
            l = await p.stdout.readline()
            if not l:
                raise RuntimeError("Claude exited without a result")
            d = json.loads(l)
            if d.get("type") == "conversation_reset":
                reset = True
            if d.get("type") != "result":
                continue
            if d.get("is_error") or d.get("subtype") != "success":
                raise RuntimeError(str(d.get("result") or d.get("subtype"))[:400])
            return d, reset

    async def run(self, j):
        expected = None
        if not self.proc:
            tool_args = (
                ["--tools", "WebSearch,WebFetch", "--allowedTools", "WebSearch,WebFetch"]
                if self.web_search != "disabled"
                else ["--tools", ""]
            )
            self.proc = await spawn(
                "claude",
                "-p",
                "--verbose",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--no-session-persistence",
                "--restricted",
                "--strict-mcp-config",
                *tool_args,
                "--model",
                self.model,
                *(["--effort", self.effort] if self.effort else []),
            )
        else:
            d, reset = await self.read_result("/clear")
            expected = d.get("session_id")
            if not reset or not expected or expected == self.previous:
                raise RuntimeError("Unverified Claude reset. No sample sent")
        started = time.time()
        d, reset = await self.read_result(j["prompt"])
        sid = d.get("session_id")
        if reset or not sid or sid == self.previous or (expected and sid != expected):
            raise RuntimeError("Unexpected Claude session ID")
        self.previous = sid
        return dict(
            thread_id=sid,
            text=d["result"],
            usage=d.get("usage"),
            started=started,
            finished=time.time(),
        )

    async def close(self):
        await shutdown(self.proc)
        self.proc = self.previous = None


class Ag(Server):
    def __init__(self, model, effort=None):
        super().__init__()
        self.model = model
        self.effort = effort
        self.texts = {}

    async def open(self):
        self.proc = await spawn("agy", "acp", "--sandbox")
        self.reader = A.create_task(self.receive())
        r = await A.wait_for(
            self.request(
                "initialize",
                dict(
                    protocolVersion=1,
                    clientCapabilities={},
                    clientInfo=dict(name="ai_call_local", version="1.0"),
                ),
            ),
            40,
        )
        if r.get("protocolVersion") != 1:
            raise RuntimeError("Expected ACP 1")
        self.canclose = "close" in r["agentCapabilities"].get("sessionCapabilities", {})

    def send(self, obj):
        super().send(dict(jsonrpc="2.0", **obj))

    async def receive(self):
        try:
            while True:
                l = await self.proc.stdout.readline()
                if not l:
                    raise RuntimeError("Antigravity ACP stopped")
                d = json.loads(l)
                key = d.get("id")
                m = d.get("method")
                data = d.get("params", {})
                if m and key is not None:
                    if m == "session/request_permission":
                        self.send(
                            dict(id=key, result=dict(outcome=dict(outcome="cancelled")))
                        )
                    else:
                        self.send(
                            dict(
                                id=key,
                                error=dict(
                                    code=-32601,
                                    message="Interactive request unsupported",
                                ),
                            )
                        )
                elif m == "session/update":
                    u = data.get("update", {})
                    sid = data.get("sessionId")
                    part = u.get("content", {})
                    if (
                        sid in self.texts
                        and u.get("sessionUpdate") == "agent_message_chunk"
                        and part.get("type") == "text"
                    ):
                        self.texts[sid].append(part["text"])
                elif key is not None:
                    f = self.pending.get(key)
                    if not f or f.done():
                        continue
                    if "error" in d:
                        f.set_exception(RuntimeError(str(d["error"])[:350]))
                    else:
                        f.set_result(d.get("result", {}))
        except Exception as e:
            self.fatal = str(e) or "ACP failed"
            for f in self.pending.values():
                if not f.done():
                    f.set_exception(RuntimeError(self.fatal))

    async def run(self, j):
        r = await self.request("session/new", dict(cwd=str(Path.cwd()), mcpServers=[]))
        sid = r["sessionId"]
        if not sid or sid in self.ids:
            raise RuntimeError("ACP reused a session")
        self.ids.add(sid)
        self.texts[sid] = []
        try:
            models = r["models"]
            if self.model not in [i["modelId"] for i in models["availableModels"]]:
                raise RuntimeError("Unavailable model ID: " + self.model)
            if models.get("currentModelId") != self.model:
                await self.request(
                    "session/set_model", dict(sessionId=sid, modelId=self.model)
                )
            started = time.time()
            result = await self.request(
                "session/prompt",
                dict(sessionId=sid, prompt=[dict(type="text", text=j["prompt"])]),
            )
            if result.get("stopReason") != "end_turn":
                raise RuntimeError(str(result.get("stopReason")))
            return dict(
                thread_id=sid,
                text="".join(self.texts[sid]),
                started=started,
                finished=time.time(),
                usage=result.get("usage"),
            )
        finally:
            del self.texts[sid]
            if self.canclose:
                try:
                    await A.wait_for(
                        self.request("session/close", dict(sessionId=sid)), 8
                    )
                except Exception as e:
                    print("Session close warning:", e, file=sys.stderr)
