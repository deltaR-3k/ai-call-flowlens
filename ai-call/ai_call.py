#!/usr/bin/env python3
"""One user-level CLI endpoint per working directory and model. macOS / Linux / Python 3.9+."""

import argparse
import asyncio as A
import contextlib
import fcntl
import hashlib
import json
import math
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from ai_batch import Ag, Claude, Server
from codex_batch import ReconnectStorm

BASE = Path(os.getenv("AI_CALL_STATE_DIR") or (Path.home() / ".local/state/ai-call"))
FLOWLENS_SOCK = Path(
    os.getenv("FLOWLENS_CALLS_SOCK")
    or (Path.home() / "Library/Application Support/FlowLens/calls.sock")
)
MAX = 32 * 1024 * 1024
DEFAULT_TIMEOUT = float(os.getenv("AI_CALL_TIMEOUT", "300") or "300")
DEFAULT_BREAKER_THRESHOLD = int(os.getenv("AI_CALL_BREAKER_THRESHOLD", "3") or "3")
DEFAULT_BREAKER_COOLDOWN = float(os.getenv("AI_CALL_BREAKER_COOLDOWN", "30") or "30")
MAX_BREAKER_COOLDOWN = 120.0

_NETWORK_ERROR_MARKERS = (
    "timeout",
    "timed out",
    "reconnecting",
    "retryable error",
    "stream disconnected",
    "connection reset",
    "econnreset",
    "econnrefused",
    "connection refused",
    "network is unreachable",
    "no route to host",
    "unexpected eof",
    "close_notify",
    "tls",
    "ssl",
    "certificate",
    "handshake",
    "enotfound",
    "getaddrinfo",
    "dns",
    "broken pipe",
    "socket hang up",
    "connect error",
    "502",
    "503",
    "504",
    "closed its output",
    "exited without a result",
    "acp stopped",
    "transport",
    "error sending request",
    "connection failed",
    "connection dropped",
    "network error",
    "network/turn error",
)


def is_network_error(exc_or_msg):
    if isinstance(exc_or_msg, (A.TimeoutError, TimeoutError, ConnectionError, OSError)):
        return True
    msg = (str(exc_or_msg) or type(exc_or_msg).__name__).lower()
    return any(m in msg for m in _NETWORK_ERROR_MARKERS)


class CircuitBreaker:
    def __init__(
        self,
        threshold=None,
        cooldown=None,
        max_cooldown=None,
    ):
        self.threshold = max(
            1, int(DEFAULT_BREAKER_THRESHOLD if threshold is None else threshold)
        )
        self.base_cooldown = max(
            0.05, float(DEFAULT_BREAKER_COOLDOWN if cooldown is None else cooldown)
        )
        self.max_cooldown = max(
            self.base_cooldown,
            float(MAX_BREAKER_COOLDOWN if max_cooldown is None else max_cooldown),
        )
        self.state = "closed"
        self.consecutive_failures = 0
        self.trip_count = 0
        self.open_until = 0.0
        self.last_error = None
        self.probe_in_flight = False
        self._probe_done = A.Event()
        self._probe_done.set()

    def _cooldown_remaining(self):
        if self.state != "open":
            return 0.0
        return max(0.0, self.open_until - time.monotonic())

    def status(self):
        return dict(
            state=self.state,
            consecutive_failures=self.consecutive_failures,
            threshold=self.threshold,
            cooldown_remaining=round(self._cooldown_remaining(), 1),
            trip_count=self.trip_count,
            last_error=self.last_error,
        )

    async def acquire(self, wait_timeout=None):
        while True:
            if self.state == "closed":
                return True, ""
            if self.state == "open":
                rem = self._cooldown_remaining()
                if rem > 0:
                    return (
                        False,
                        f"Circuit breaker open ({rem:.1f}s cooldown): {self.last_error or 'network failure'}",
                    )
                self.state = "half_open"
                self.probe_in_flight = True
                self._probe_done.clear()
                return True, ""
            if self.state == "half_open":
                if not self.probe_in_flight:
                    self.probe_in_flight = True
                    self._probe_done.clear()
                    return True, ""
                try:
                    await A.wait_for(
                        self._probe_done.wait(),
                        min(wait_timeout or DEFAULT_TIMEOUT, 60.0),
                    )
                except A.TimeoutError:
                    return False, "Circuit breaker half-open probe timed out"

    def record_success(self):
        self.state = "closed"
        self.consecutive_failures = 0
        self.trip_count = 0
        self.open_until = 0.0
        self.last_error = None
        if self.probe_in_flight:
            self.probe_in_flight = False
            self._probe_done.set()

    def record_failure(self, err_msg, network=True, force=False):
        if self.state == "open":
            return False
        was_half_open = self.state == "half_open"
        if not network:
            if was_half_open:
                self.state = "closed"
                self.consecutive_failures = 0
                self.probe_in_flight = False
                self._probe_done.set()
            return False
        self.consecutive_failures += 1
        self.last_error = (err_msg or "network error")[:240]
        if force or was_half_open or self.consecutive_failures >= self.threshold:
            self.trip_count += 1
            cd = min(
                self.base_cooldown * (2 ** min(20, self.trip_count - 1)),
                self.max_cooldown,
            )
            self.state = "open"
            self.open_until = time.monotonic() + cd
            if self.probe_in_flight:
                self.probe_in_flight = False
                self._probe_done.set()
            return True
        return False


def line(o):
    return (json.dumps(o, ensure_ascii=False) + "\n").encode()


def spec(a):
    d = dict(
        provider=a.provider, model=a.model, effort=a.effort, cwd=str(Path.cwd())
    )
    if getattr(a, "web_search_mode", "disabled") != "disabled":
        d["web_search"] = a.web_search_mode
    return d


def endpoint(a):
    homekey = {
        "codex": "CODEX_HOME",
        "claude": "CLAUDE_CONFIG_DIR",
        "agy": "GEMINI_CLI_HOME",
    }[a.provider]
    default = {"codex": ".codex", "claude": ".claude", "agy": ".gemini"}[a.provider]
    keys = {
        "claude": [
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "CLAUDE_CODE_OAUTH_TOKEN",
            "ANTHROPIC_BASE_URL",
        ],
        "codex": ["OPENAI_API_KEY", "OPENAI_BASE_URL"],
        "agy": ["GOOGLE_API_KEY", "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS"],
    }[a.provider]
    info = [
        spec(a),
        str(Path(os.environ.get(homekey) or Path.home() / default).resolve()),
        [os.getenv(k) for k in keys],
    ]
    return BASE / (hashlib.sha256(line(info)).hexdigest()[:28] + ".sock")


def validate(j):
    if (
        not isinstance(j, dict)
        or set(j) != {"id", "prompt"}
        or any(not isinstance(v, str) or not v.strip() for v in j.values())
    ):
        raise ValueError("Expected nonempty string fields id and prompt")
    if j["prompt"].lstrip().startswith("/") or len(line(j)) >= MAX:
        raise ValueError("Unsupported slash command or oversized input")


async def service(a, path):
    os.environ["AI_CALL_CHILD"] = "1"
    loop = A.get_running_loop()
    stop = A.Event()
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        loop.add_signal_handler(sig, stop.set)
    is_shared_backend = a.provider in ("codex", "agy")

    def make_backend():
        return {
            "codex": lambda: Server(web_search=a.web_search_mode),
            "agy": lambda: Ag(a.model),
        }[a.provider]()

    backend = make_backend() if is_shared_backend else None
    backend_lock = A.Lock()
    breaker = CircuitBreaker()
    idle = []
    seen = set()
    tasks = set()
    inflight = set()
    workers = set()
    last = time.monotonic()
    identity = secrets.token_hex(8)
    started = finished = peak = active = 0

    async def ensure_backend():
        nonlocal backend
        if not is_shared_backend:
            return None
        async with backend_lock:
            if backend is not None and not getattr(backend, "fatal", None):
                return backend
            if backend is not None:
                old = backend
                backend = None
                workers.discard(old)
                with contextlib.suppress(Exception):
                    await old.close()
            b = make_backend()
            workers.add(b)
            try:
                await b.open()
            except BaseException:
                workers.discard(b)
                with contextlib.suppress(Exception):
                    await b.close()
                raise
            backend = b
            return backend

    async def reset_backend(expected):
        nonlocal backend
        if not is_shared_backend:
            return
        async with backend_lock:
            if backend is None or backend is not expected:
                return
            old = backend
            backend = None
            workers.discard(old)
        with contextlib.suppress(Exception):
            await old.close()

    def report():
        return {
            **spec(a),
            "web_search": a.web_search_mode,
            "pool_id": identity,
            "pid": os.getpid(),
            "workers": sorted(
                c.proc.pid
                for c in workers
                if getattr(c, "proc", None) and c.proc.returncode is None
            ),
            "started": started,
            "completed": finished,
            "peak": peak,
            "active": active,
            "idle_seconds": a.idle,
            "default_timeout": DEFAULT_TIMEOUT,
            "circuit": breaker.status(),
        }

    async def run(j, timeout):
        nonlocal started, finished, peak, active
        eff_timeout = DEFAULT_TIMEOUT if timeout is None else timeout
        ok, reason = await breaker.acquire(wait_timeout=eff_timeout)
        if not ok:
            return dict(id=j["id"], pool_id=identity, error=reason, circuit_open=True)
        c = None
        cur = A.current_task()
        inflight.add(cur)
        active += 1
        peak = max(active, peak)
        started += 1
        seq = started
        try:
            c = (
                (await ensure_backend())
                if is_shared_backend
                else (
                    idle.pop()
                    if idle
                    else Claude(a.model, a.effort, web_search=a.web_search_mode)
                )
            )
            workers.add(c)
            job = dict(j, model=a.model, effort=a.effort)
            operation = A.create_task(c.run(job))
            try:
                done, _ = await A.wait((operation,), timeout=eff_timeout)
                if not done:
                    raise A.TimeoutError()
                result = operation.result()
            finally:
                if not operation.done():
                    operation.cancel()
                await A.gather(operation, return_exceptions=True)
            sid = result["thread_id"]
            if not result["text"].strip() or not sid or sid in seen:
                raise RuntimeError("Empty response or repeated session ID")
            seen.add(sid)
            finished += 1
            if breaker.state != "open":
                breaker.record_success()
            if not is_shared_backend:
                idle.append(c)
            return dict(
                id=j["id"],
                pool_id=identity,
                sequence=seq,
                worker_pid=c.proc.pid,
                **result,
            )
        except A.CancelledError:
            if is_shared_backend and c is not None and getattr(c, "fatal", None):
                await reset_backend(c)
            if not is_shared_backend and c is not None:
                workers.discard(c)
                with contextlib.suppress(Exception):
                    await c.close()
            if breaker.probe_in_flight and breaker.state == "half_open":
                breaker.record_failure("Probe cancelled", network=True)
            return dict(
                id=j["id"],
                pool_id=identity,
                error=f"Aborted due to circuit breaker: {breaker.last_error or 'network failure'}",
                circuit_open=True,
            )
        except Exception as exc:
            err_msg = (
                f"Job timed out after {eff_timeout}s"
                if isinstance(exc, A.TimeoutError)
                else (str(exc) or type(exc).__name__)
            )
            net = is_network_error(exc) or is_network_error(err_msg)
            tripped = breaker.record_failure(
                err_msg, network=net, force=isinstance(exc, ReconnectStorm)
            )
            if tripped:
                for other in list(inflight):
                    if other is not cur and not other.done():
                        other.cancel()
            if not is_shared_backend and c is not None:
                workers.discard(c)
                with contextlib.suppress(Exception):
                    await c.close()
            elif is_shared_backend and (
                tripped or (c is not None and getattr(c, "fatal", None))
            ):
                await reset_backend(c)
            if tripped and not is_shared_backend:
                while idle:
                    w_idle = idle.pop()
                    workers.discard(w_idle)
                    with contextlib.suppress(Exception):
                        await w_idle.close()
            out = dict(id=j["id"], pool_id=identity, error=err_msg)
            if tripped or breaker.state == "open":
                out["circuit_open"] = True
            return out
        finally:
            inflight.discard(cur)
            active -= 1

    async def handle(r, w):
        nonlocal last
        t = A.current_task()
        tasks.add(t)
        try:
            data = json.loads(await A.wait_for(r.readline(), 15))
            if data == "stop":
                stop.set()
                answer = {"stopping": True, **report()}
            elif data == "status":
                answer = report()
            elif stop.is_set():
                answer = {"error": "Stopping"}
            else:
                validate(data["job"])
                timeout = data.get("timeout")
                if timeout is not None and not (math.isfinite(timeout) and timeout > 0):
                    raise ValueError("Expected a positive finite timeout")
                # Each client sends one request and waits for its response.
                # EOF before the reply means the caller is gone. Cancel only this job.
                job_task = A.create_task(run(data["job"], timeout))
                disconnected = A.create_task(r.read(1))
                try:
                    await A.wait(
                        (job_task, disconnected), return_when=A.FIRST_COMPLETED
                    )
                    if not job_task.done():
                        return
                    answer = job_task.result()
                finally:
                    disconnected.cancel()
                    if not job_task.done():
                        job_task.cancel()
                    await A.gather(disconnected, job_task, return_exceptions=True)
            w.write(line(answer))
            await w.drain()
        except Exception as e:
            with contextlib.suppress(Exception):
                w.write(line({"error": str(e) or type(e).__name__}))
                await w.drain()
        finally:
            w.close()
            tasks.discard(t)
            last = time.monotonic()

    inode = None
    try:
        if backend:
            workers.add(backend)
            await backend.open()
        server = await A.start_unix_server(
            handle, path=str(path), limit=MAX, backlog=1024
        )
        inode = path.stat().st_ino
        os.chmod(path, 0o600)
        last = time.monotonic()
        async with server:
            while not stop.is_set():
                try:
                    await A.wait_for(stop.wait(), 1)
                except A.TimeoutError:
                    pass
                if not tasks and time.monotonic() - last >= a.idle:
                    break
    finally:
        if inode is not None and path.exists() and path.stat().st_ino == inode:
            path.unlink()
        if tasks:
            _, left = await A.wait(list(tasks), timeout=30)
            for t in left:
                t.cancel()
            await A.gather(*left, return_exceptions=True)
        await A.gather(*(c.close() for c in workers))


def control(path, op):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(8)
        try:
            sock.connect(str(path))
        except (FileNotFoundError, ConnectionRefusedError):
            return None
        sock.sendall(line(op))
        with sock.makefile("rb") as f:
            return json.loads(f.readline())


def ensure(a, path):
    with open(path.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = control(path, "status")
        if state:
            return state
        if path.is_socket():
            path.unlink()
        cmd = [
            sys.executable,
            "-E",
            "-s",
            str(Path(__file__).resolve()),
            a.provider,
            "--model",
            a.model,
            "--idle",
            str(a.idle),
            "--serve",
        ]
        if a.effort:
            cmd += ["--effort", a.effort]
        if a.web_search_mode != "disabled":
            cmd += ["--web-search-mode", a.web_search_mode]
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(
                (
                    "CODEX_THREAD",
                    "CODEX_SESSION",
                    "CODEX_TOOL",
                    "CODEX_MCP_",
                    "CODEX_INTERNAL_",
                    "CODEX_APP_",
                    "CLAUDE_CODE_SESSION",
                    "CLAUDECODE",
                    "AI_POOL_CHILD",
                )
            )
        }
        env["PATH"] = (
            "/opt/homebrew/bin:/usr/local/bin:"
            + str(Path.home() / ".local/bin")
            + ":/usr/bin:/bin:/usr/sbin:/sbin:"
            + env.get("PATH", "")
        )
        p = subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        try:
            until = time.monotonic() + 65
            while time.monotonic() < until:
                state = control(path, "status")
                if state:
                    return state
                if p.poll() is not None:
                    raise RuntimeError(
                        "Pool failed to start. Check target CLI installation, login and sandbox permissions."
                    )
                time.sleep(0.07)
            raise TimeoutError("Pool startup timed out")
        except BaseException:
            if p.poll() is None:
                p.terminate()
            raise


def _flow_note(a, key, stage, worker=0):
    # Optional observation only. Never send task IDs, prompts, responses, or paths.
    with contextlib.suppress(Exception):
        if not FLOWLENS_SOCK.is_socket():
            return
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as obs:
            obs.setblocking(False)
            obs.sendto(
                line(
                    [
                        key,
                        os.getpid(),
                        os.getppid(),
                        a.provider,
                        a.model[:60],
                        stage,
                        worker,
                        int(time.time()),
                    ]
                ),
                str(FLOWLENS_SOCK),
            )


async def submit(a, path, jobs):
    todo = iter(jobs)
    aborted_reason = None
    consec_net_errs = 0
    threshold = max(1, DEFAULT_BREAKER_THRESHOLD)
    eff_timeout = DEFAULT_TIMEOUT if a.timeout is None else a.timeout

    async def worker():
        nonlocal aborted_reason, consec_net_errs
        errors = 0
        for job in todo:
            if aborted_reason:
                result = {
                    "id": job["id"],
                    "error": aborted_reason,
                    "circuit_open": True,
                }
                print(json.dumps(result, ensure_ascii=False), flush=True)
                errors += 1
                continue
            trace_key = secrets.token_hex(8)
            _flow_note(a, trace_key, "start")
            try:
                r, w = await A.open_unix_connection(str(path), limit=MAX)
                try:
                    w.write(line({"job": job, "timeout": eff_timeout}))
                    await w.drain()
                    raw = await A.wait_for(r.readline(), eff_timeout + 30)
                    if not raw:
                        raise RuntimeError("Pool closed connection")
                    result = json.loads(raw)
                    if result.get("id") != job["id"]:
                        raise RuntimeError(result.get("error", "Unexpected result"))
                finally:
                    w.close()
            except Exception as exc:
                err_msg = str(exc) or type(exc).__name__
                result = {"id": job["id"], "error": err_msg}
            _flow_note(
                a,
                trace_key,
                "circuit"
                if result.get("circuit_open")
                else ("error" if "error" in result else "ok"),
                result.get("worker_pid", 0),
            )
            if "error" in result:
                errors += 1
                if result.get("circuit_open"):
                    aborted_reason = result["error"]
                elif is_network_error(result["error"]):
                    consec_net_errs += 1
                    if consec_net_errs >= threshold:
                        aborted_reason = (
                            f"Circuit breaker tripped after {consec_net_errs} consecutive network errors: "
                            + str(result["error"])[:200]
                        )
            else:
                consec_net_errs = 0
            print(json.dumps(result, ensure_ascii=False), flush=True)
        return errors

    return int(
        any(
            await A.gather(
                *(worker() for _ in range(min(a.jobs or len(jobs), len(jobs))))
            )
        )
    )


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("provider", choices=["codex", "claude", "agy"])
    p.add_argument("--model", required=True)
    p.add_argument(
        "--effort",
        help="Required for codex, optional for claude. For agy include the level in the model ID.",
    )
    p.add_argument(
        "--jobs",
        type=int,
        help="Optional per-submission concurrency. Default: all submitted rows.",
    )
    p.add_argument(
        "--idle",
        type=int,
        default=120,
        help="Idle lifetime of a newly created service in seconds",
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"Timeout per job in seconds (default: {int(DEFAULT_TIMEOUT)}s)",
    )
    p.add_argument(
        "--web-search",
        action="store_true",
        help="Enable live web search for this call/pool (codex, claude). Default: disabled.",
    )
    p.add_argument(
        "--web-search-mode",
        choices=["disabled", "cached", "live"],
        default=None,
        help="Explicit web search mode (codex: disabled|cached|live; claude: disabled|live). Default: disabled.",
    )
    p.add_argument("--id", default="1")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--prompt")
    group.add_argument(
        "--jsonl", action="store_true", help="Read {id,prompt} lines from stdin"
    )
    for op in ["start", "status", "stop", "serve"]:
        group.add_argument(
            "--" + op,
            action="store_true",
            help=argparse.SUPPRESS if op == "serve" else op + " this model pool",
        )
    a = p.parse_args()
    if os.getenv("AI_CALL_CHILD"):
        p.error("A pooled text worker cannot delegate recursively")
    if (
        not a.model.strip()
        or a.idle < 1
        or (a.jobs is not None and a.jobs < 1)
        or not (math.isfinite(a.timeout) and a.timeout > 0)
    ):
        p.error("Check model, jobs, timeout and idle")
    if a.provider == "codex" and not a.effort:
        p.error("Codex needs --effort")
    if a.provider == "agy" and a.effort:
        p.error("Use an agy model ID including its effort")
    if a.web_search and a.web_search_mode == "disabled":
        p.error("Cannot combine --web-search with --web-search-mode disabled")
    if a.web_search_mode is None:
        a.web_search_mode = "live" if a.web_search else "disabled"
    if a.provider == "agy" and a.web_search_mode != "disabled":
        p.error("agy provider does not support isolated --web-search")
    if a.provider == "claude" and a.web_search_mode == "cached":
        p.error("claude supports --web-search-mode live or disabled (not cached)")
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        BASE.is_symlink()
        or BASE.stat().st_uid != os.getuid()
        or BASE.stat().st_mode & 0o077
    ):
        p.error("Service directory must be private")
    path = endpoint(a)
    if a.serve:
        return A.run(service(a, path))
    if a.status or a.stop or a.start:
        r = (
            ensure(a, path)
            if a.start
            else control(path, "stop" if a.stop else "status")
        )
        print(json.dumps(r or dict(running=False), ensure_ascii=False))
        return 0
    jobs = (
        [json.loads(l) for l in sys.stdin if l.strip()]
        if a.jsonl
        else [dict(id=a.id, prompt=a.prompt)]
    )
    for j in jobs:
        validate(j)
    if len({j["id"] for j in jobs}) != len(jobs):
        p.error("Duplicate job id")
    if not jobs:
        return 0
    try:
        ensure(a, path)
    except Exception as exc:
        for j in jobs:
            print(
                json.dumps(dict(id=j["id"], error="Pool startup failed: " + str(exc)))
            )
        return 1
    return A.run(submit(a, path, jobs))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        sys.exit("ai-call: " + (str(e) or type(e).__name__))
