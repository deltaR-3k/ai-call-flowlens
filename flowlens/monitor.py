"""Local connection attribution. No TCP listeners, command payloads or proxy writes."""

import os, sys, site, time, datetime, pathlib, re, json, sqlite3, fcntl, collections, signal
import socket, http.client, threading, queue, stat, contextlib

sys.path.append(site.getusersitepackages())
import psutil

P = pathlib.Path
HOME = P.home()
base = P(os.getenv("FLOWLENS_DATA_DIR") or (HOME / "Library/Application Support/FlowLens"))
if "--check" in sys.argv:
    base = P(__file__).resolve().parents[3] / "test-data"
logs = P(os.getenv("FLOWLENS_CLASH_LOG_DIR") or (HOME / "Library/Application Support/mihomo-party/logs"))
brands = ["Codex", "Claude", "Antigravity"]
names = {
    "codex": 0,
    "claude": 1,
    "claude.exe": 1,
    "agy": 2,
    "antigravity": 2,
    "chatgpt": 0,
}


def family(name):
    n = name.lower()
    if n.startswith(("codex (", "chatgpt dot")):
        return 0
    if n.startswith("claude helper"):
        return 1
    if n.startswith("antigravity helper"):
        return 2
    return names.get(n)


def hostgroup(h):
    for i, domains in enumerate(
        [
            ("chatgpt.com", "openai.com", "oaistatic.com", "oaiusercontent.com"),
            ("claude.ai", "anthropic.com", "claude.com"),
            (
                "antigravity.google",
                "antigravity.google.com",
                "aicode.googleapis.com",
                "jetski-webchannel.googleapis.com",
                "gemini.google.com",
                "aistudio.google.com",
                "cloudcode-pa.googleapis.com",
                "daily-cloudcode-pa.googleapis.com",
                "generativelanguage.googleapis.com",
            ),
        ]
    ):
        if any(h == d or h.endswith("." + d) for d in domains):
            return i
    return -1


class Local(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(0.8)
        self.sock.connect(self.path)


def clash():
    url = os.getenv("FLOWLENS_CLASH_URL", "").strip()
    if url:
        import urllib.parse
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname or "127.0.0.1"
        if host in ("127.0.0.1", "localhost", "::1"):
            port = parsed.port or (443 if parsed.scheme == "https" else 9090)
            c = http.client.HTTPConnection(host, port, timeout=0.8)
            headers = {}
            secret = os.getenv("FLOWLENS_CLASH_SECRET", "").strip()
            if secret:
                headers["Authorization"] = "Bearer " + secret
            try:
                c.request("GET", "/connections", headers=headers)
                r = c.getresponse()
                if r.status == 200:
                    return json.loads(r.read(24 * 1024 * 1024))["connections"] or []
            except (OSError, ValueError, KeyError, http.client.HTTPException):
                pass
            finally:
                c.close()
        return None
    custom_sock = os.getenv("FLOWLENS_CLASH_SOCKET", "").strip()
    candidates = [P(custom_sock)] if custom_sock else sorted(
        P("/tmp").glob("mihomo-party-%s-*.sock" % os.getuid()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:3]
    for path in candidates:
        try:
            st = path.lstat()
        except OSError:
            continue
        if not stat.S_ISSOCK(st.st_mode) or st.st_uid not in [0, os.getuid()]:
            continue
        c = Local("localhost")
        c.path = str(path)
        try:
            c.request("GET", "/connections")
            r = c.getresponse()
            if r.status == 200:
                return json.loads(r.read(24 * 1024 * 1024))["connections"] or []
        except (OSError, ValueError, KeyError, http.client.HTTPException):
            pass
        finally:
            c.close()
    return None


def ancestor(pid, procs):
    seen = set()
    while pid > 1 and pid not in seen and pid in procs:
        seen.add(pid)
        n, parent = procs[pid]
        g = family(n)
        if g is not None:
            return g, pid, n
        pid = parent
    return -1, 0, ""


def process_scan():
    proc = {}
    helpers = {}
    clients = {}
    ports = collections.defaultdict(set)
    rows = {}
    edges = []
    for p in psutil.process_iter(["name", "ppid"]):
        proc[p.pid] = (p.info["name"] or "", p.info["ppid"] or 0)
    for pid, (name, ppid) in proc.items():
        if not name.lower().startswith("python"):
            continue
        try:
            q = psutil.Process(pid)
            args = q.cmdline()[:20]
            idx = next(i for i, x in enumerate(args[:6]) if x.endswith("/ai_call.py"))
            opts = args[idx + 1 :]
            if (
                not opts
                or opts[0] not in ["claude", "codex", "agy"]
                or "--model" not in opts
            ):
                continue
            dest = brands[["codex", "claude", "agy"].index(opts[0])]
            mod = opts[opts.index("--model") + 1][:60]
            flags = opts[: opts.index("--prompt")] if "--prompt" in opts else opts
            effort = flags[flags.index("--effort") + 1] if "--effort" in flags else ""
            spec = (dest, mod, effort, q.cwd())
            if "--serve" in flags:
                helpers[pid] = spec
            elif not set(flags) & {"--start", "--stop", "--status"}:
                par, src, _ = ancestor(ppid, proc)
                jobs = flags[flags.index("--jobs") + 1] if "--jobs" in flags else ""
                clients[pid] = (
                    spec,
                    brands[par] if par >= 0 else "本机进程",
                    src or ppid,
                    jobs if jobs.isdigit() else "",
                )
                edges.append(
                    dict(
                        src=brands[par] if par >= 0 else "本机进程",
                        dst=dest,
                        sp=src or ppid,
                        wp=0,
                        client=pid,
                        kind="调用进程",
                        start=int(q.create_time()),
                        state="进程存活",
                        model=mod,
                    )
                )
        except (psutil.Error, OSError, IndexError, StopIteration):
            continue
    for pid, (name, ppid) in proc.items():
        g = family(name)
        n = name.lower()
        if g is None:
            if n not in [
                "language_server",
                "language_server_macos_arm",
                "language_server_macos_x64",
                "node",
                "bun",
            ]:
                continue
            try:
                if n.startswith("language_server"):
                    if "antigravity" not in psutil.Process(pid).exe().lower():
                        continue
                    g = 2
                else:
                    a = psutil.Process(pid).cmdline()[:3]
                    if not any(x.endswith("/ai_call.py") for x in a) and not any(
                        x.endswith("/codex.js") or x.endswith("/claude-code/cli.js")
                        for x in a
                    ):
                        continue
                    if any(x.endswith("/ai_call.py") for x in a):
                        continue
                    g = 0 if any(x.endswith("/codex.js") for x in a) else 1
            except (OSError, psutil.Error):
                continue
        try:
            q = psutil.Process(pid)
            born = int(q.create_time())
            nc = q.net_connections(kind="inet")
        except (psutil.Error, OSError):
            continue
        par, src, sname = ancestor(ppid, proc)
        cli = name in ("codex", "agy", "claude", "claude.exe")
        pooled = ppid in helpers and helpers[ppid][0] == brands[g]
        args = []
        native = False
        if cli:
            with contextlib.suppress(psutil.Error, OSError):
                args = q.cmdline()[:16]
                native = any(k in args for k in ["exec", "-p", "--print", "--prompt"])
        # Native subprocess evidence is distinct from a GUI hosting its own engine.
        if pooled:
            pass
        elif (
            par >= 0
            and cli
            and (g != par or native)
            and not (sname.lower() in ["node", "bun"])
        ):
            if not (sname.lower() == n and not native):
                edges.append(
                    dict(
                        src=brands[par],
                        dst=brands[g],
                        sp=src,
                        wp=pid,
                        kind="进程树",
                        start=born,
                        state="进程存活",
                        model="",
                    )
                )
        elif (
            (cli or n.startswith("language_server"))
            and par >= 0
            and not native
            and sname.lower() != n
        ):
            edges.append(
                dict(
                    src=["ChatGPT", "Claude Desktop", "Antigravity"][par],
                    dst=["Codex", "Claude CLI", "语言服务"][g],
                    sp=src,
                    wp=pid,
                    kind="应用托管",
                    start=born,
                    state="进程存活",
                    model="",
                )
            )
        elif cli and par < 0 and native:
            edges.append(
                dict(
                    src="本机进程",
                    dst=brands[g],
                    sp=ppid,
                    wp=pid,
                    kind="进程树",
                    start=born,
                    state="进程存活",
                    model="",
                )
            )
        role = (
            "复用进程"
            if pooled
            else (
                "CLI"
                if cli
                else ("语言服务" if n.startswith("language_server") else "桌面端")
            )
        )
        rows[pid] = dict(
            g=g,
            pid=pid,
            ppid=ppid,
            name=name[:43],
            role=role,
            active=0,
            up=0,
            down=0,
            born=born,
        )
        if pooled:
            target, mod, effort, _ = helpers[ppid]
            candidates = (
                []
                if list(helpers.values()).count(helpers[ppid]) != 1
                else [
                    dict(pid=i, src=src, sp=sp, jobs=jobs)
                    for i, (key, src, sp, jobs) in clients.items()
                    if key == helpers[ppid]
                ]
            )
            rows[pid].update(
                model=mod,
                effort=effort,
                clients=candidates,
                server=(
                    "App Server"
                    if (g == 0 and "app-server" in args)
                    else ("ACP" if g == 2 else "CLI")
                ),
            )
        for c in nc:
            if not c.laddr:
                continue
            net = "tcp" if c.type == socket.SOCK_STREAM else "udp"
            if net == "tcp" and (not c.raddr or c.status == "LISTEN"):
                continue
            ports[(net, c.laddr.port)].add(
                (pid, c.laddr.ip, c.raddr.port if c.raddr else 0)
            )
    return proc, rows, ports, edges


def match(m, ports):
    net = m["network"].lower()
    typ = m.get("type", "").lower()
    if typ == "inner":
        return 0
    src = m.get("sourceIP", "")
    dest = int(m.get("destinationPort") or 0)
    inbound = int(m.get("inboundPort") or 0)
    hits = set()
    for pid, ip, port in ports.get((net, int(m.get("sourcePort") or 0)), ()):
        if (
            ip != src
            and ip not in ("0.0.0.0", "::")
            and ip.removeprefix("::ffff:") != src
        ):
            continue
        if port and (port != dest if typ == "tun" else port != inbound):
            continue
        hits.add(pid)
    return next(iter(hits)) if len(hits) == 1 else 0


def getcaller(pid):
    try:
        for q in [psutil.Process(pid)] + psutil.Process(pid).parents():
            n = q.name()
            g = family(n)
            if g is not None:
                return brands[g], q.pid
    except (psutil.Error, OSError):
        pass
    return "本机进程", pid


def listen(s, events):
    while True:
        try:
            raw = s.recv(2048)
            x = json.loads(raw)
            if not isinstance(x, list) or len(x) != 8:
                continue
            key, pid, ppid, dest, model, stage, worker, stamp = x
            if dest not in ["codex", "claude", "agy"] or stage not in [
                "start",
                "ok",
                "error",
                "circuit",
            ]:
                continue
            if not re.fullmatch("[a-f0-9]{16}", key) or not all(
                type(k) == int for k in [pid, ppid, worker, stamp]
            ):
                continue
            if abs(time.time() - stamp) > 60:
                continue
            caller = getcaller(ppid) if stage == "start" else ("本机进程", ppid)
            model = re.sub("[^a-zA-Z0-9_. /:-]", "", str(model))[:60]
            events.put_nowait(
                (
                    key,
                    pid,
                    caller,
                    brands[["codex", "claude", "agy"].index(dest)],
                    model,
                    stage,
                    worker,
                    stamp,
                )
            )
        except (ValueError, TypeError, queue.Full, psutil.Error):
            continue
        except OSError:
            return


def group(h, rule):
    g = hostgroup(h.lower().rstrip("."))
    if g >= 0:
        return g
    r = rule.lower()
    if r == "openai":
        return 0
    if r == "anthropic":
        return 1
    if r in ("gemini", "google-gemini", "google-deepmind"):
        return 2
    if r.startswith("category-ai-chat"):
        return 3
    return -1


def proxied(n):
    return bool(n) and n.upper() not in (
        "DIRECT",
        "REJECT",
        "REJECT-DROP",
        "PASS",
        "COMPATIBLE",
        "BLOCK",
        "DROP",
        "GLOBAL",
    )


def hour(t):
    return (
        int(t) // 3600 * 3600
        if time.timezone % 3600 == 0
        else int(t)
        - (
            int(t)
            + int(
                datetime.datetime.fromtimestamp(t)
                .astimezone()
                .utcoffset()
                .total_seconds()
            )
        )
        % 3600
    )


def timestamp(value):
    # RFC 3339 in Clash can have 0..9 fractional digits; Python 3.9 accepts
    # only certain lengths. Retain the numeric zone, even after travel.
    stamp = value[:19]
    if value.endswith("Z"):
        stamp += "+00:00"
    elif len(value) >= 25 and value[-6] in "+-" and value[-3] == ":":
        stamp += value[-6:]
    return int(datetime.datetime.fromisoformat(stamp).timestamp())


def logstamp(line):
    if line.startswith(b'time="'):
        with contextlib.suppress(ValueError, UnicodeError, IndexError, OverflowError):
            value = line.split(b'"', 2)[1].decode("ascii")
            frac = re.match(r"[.,]([0-9]+)", value[19:])
            nanos = (frac[1][:9] if frac else "").ljust(9, "0")
            return timestamp(value) * 1000000000 + int(nanos)
    return None


def event(l):
    if b" --> " not in l or b" using " not in l or not l.startswith(b'time="'):
        return
    head, tail = l.rsplit(b" using ", 1)
    node = tail.rstrip(b'\r\n" ').split(b"[")[-1].rstrip(b"]").decode("utf8", "ignore")
    if not proxied(node):
        return
    left, right = head.split(b" --> ", 1)
    if b"[TCP]" not in left and b"[UDP]" not in left:
        return
    if b" dial " in left or left.endswith(b":0") or b"[Inner]" in left:
        return
    x = right.split(b" ", 1)[0].rsplit(b":", 1)[0].decode("utf8", "ignore")
    r = re.search(rb"RuleSet\(([^)]+)\)", right)
    g = group(x, r[1].decode("utf8", "ignore") if r else "")
    if g < 0:
        return
    stamp = logstamp(l)
    if stamp is not None:
        return (stamp // 1000000000, g)


class Ledger:
    def __init__(self, db):
        self.db = db
        db.executescript(
            """
  create table if not exists minutes(t integer primary key,a integer,b integer,c integer,d integer);
  create table if not exists tails(file text primary key,pos integer,anchor blob,first integer);
  create table if not exists calls(k text primary key,t integer,data text);
  create table if not exists live(t integer primary key,a integer,b integer,c integer,d integer);
  """
        )
        self.ok = False
        self.first = self.oldest = self.source = None

    def ingest(self, now):
        self.ok = False
        self.first = self.oldest = self.source = None
        files = []
        for path in logs.glob("core-????-??-??.log"):
            try:
                st = path.lstat()
                if stat.S_ISREG(st.st_mode) and st.st_mtime >= now - 90000:
                    files.append((st.st_mtime_ns, path))
            except OSError:
                continue
        # Filenames can keep the previous time zone after a system clock
        # change. Follow all recently modified files, including across midnight.
        for _, path in sorted(files):
            try:
                with path.open("rb") as f:
                    first, last = self._read(path, f, now)
            except OSError:
                continue
            if first is not None:
                self.oldest = min(self.oldest,first) if self.oldest is not None else first
            if last is not None and now - 900 <= last <= now + 3:
                self.ok = True
                self.first = first
                self.source = path.name

    def _read(self, path, f, now):
        import hashlib
        row = self.db.execute(
            "select pos,anchor,first from tails where file=?", (path.name,)
        ).fetchone()
        pos, anchor, first = row or (0, b"", None)
        key = "tail-" + path.name
        old = self.db.execute("select data from calls where k=?", (key,)).fetchone()
        last = None
        if old:
            last = int(old[0]) if old[0].isdigit() else logstamp(
                b'time="' + old[0].encode("ascii") + b'"'
            )

        def digest(p):
            f.seek(max(0, p - 240))
            return hashlib.sha256(f.read(min(p, 240))).digest()

        rotated = pos and digest(pos) != anchor
        if rotated:
            pos = 0
        f.seek(pos)
        data = f.read(32 * 1024 * 1024)
        data = data[:data.rfind(b"\n") + 1]
        if data:
            lines = data.splitlines()
            agg = collections.defaultdict(lambda: [0] * 4)
            for line in lines:
                if rotated or first is None:
                    stamp = logstamp(line)
                    if stamp is None or (rotated and last is not None and stamp <= last):
                        continue
                    if first is None:
                        first = stamp // 1000000000
                e = event(line)
                if e and now - 90000 < e[0] <= now + 3:
                    agg[e[0] // 60 * 60][e[1]] += 1
            self.db.executemany(
                "insert into minutes values(?,?,?,?,?) on conflict(t) do update set a=a+excluded.a,b=b+excluded.b,c=c+excluded.c,d=d+excluded.d",
                [(k, *v) for k, v in agg.items()],
            )
            pos += len(data)
            self.db.execute("insert or replace into tails values(?,?,?,?)",
                            (path.name, pos, digest(pos), first))
            for line in reversed(lines):
                stamp = logstamp(line)
                if stamp is not None:
                    last = max(stamp, last or 0)
                    self.db.execute("insert or replace into calls values(?,?,?)",
                                    (key, now, str(last)))
                    break
        return first, last // 1000000000 if last else None

    def rolling_day(self, now):
        # 1,440 minute buckets including the current, partly elapsed minute.
        return list(self.db.execute(
            "select coalesce(sum(a),0),coalesce(sum(b),0),"
            "coalesce(sum(c),0),coalesce(sum(d),0) from minutes where t>? and t<=?",
            (now - 86400, now),
        ).fetchone())

    def summary(self, now):
        h = hour(now)
        buckets = [[h - 3600 * i, 0, 0, 0, 0] for i in range(24)]
        mins = [[h + i * 60, 0, 0, 0, 0] for i in range(60)]
        for row in self.db.execute(
            "select * from minutes where t>=?", (buckets[-1][0],)
        ):
            t = row[0]
            idx = (h - hour(t)) // 3600
            if 0 <= idx < 24:
                for i in range(1, 5):
                    buckets[idx][i] += row[i]
            if h <= t < h + 3600:
                mins[(t - h) // 60] = list(row)
        return buckets, mins


def sample(a, rows, ports):
    counts = [0] * 4
    conns = []
    verified = 0
    for v in a or []:
        m = v["metadata"]
        chain = v.get("chains") or []
        if m.get("type", "").lower() == "inner" or not chain or not proxied(chain[0]):
            continue
        host = (m.get("host") or m.get("sniffHost") or "").lower()
        g = group(host, v.get("rulePayload") if v.get("rule") == "RuleSet" else "")
        if g < 0:
            continue
        pid = match(m, ports)
        counts[g] += 1
        if pid:
            verified += 1
            r = rows[pid]
            r["active"] += 1
            r["up"] += v["upload"]
            r["down"] += v["download"]
        try:
            t = timestamp(v["start"])
        except (KeyError, ValueError):
            t = 0
        conns.append(
            [
                g,
                pid,
                host[:128] or "仅规则匹配",
                m["network"].upper(),
                int(m["sourcePort"]),
                v["upload"],
                v["download"],
                t,
            ]
        )
    return counts, verified, sorted(conns, key=lambda v: -v[-1])


def main():
    os.umask(0o077)
    base.mkdir(exist_ok=True, parents=True, mode=0o700)
    if base.is_symlink() or base.stat().st_uid != os.getuid():
        raise RuntimeError()
    lock = (base / "monitor.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    db = sqlite3.connect(base / "metrics.sqlite")
    db.execute("pragma journal_mode=WAL")
    store = Ledger(db)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    dst = base / "calls.sock"
    if dst.is_socket():
        dst.unlink()
    sock.bind(str(dst))
    queue0 = queue.Queue(10000)
    threading.Thread(target=listen, args=(sock, queue0), daemon=True).start()
    active = {}
    native = {}
    if "--check" not in sys.argv:
        with contextlib.suppress(OSError, KeyError, ValueError):
            previous = json.loads((base / "latest.json").read_text())
            if abs(time.time() - previous["t"]) < 15:
                for e in previous["edges"]:
                    if e.get("trace") and e["kind"] == "ai-call":
                        active[e["trace"]] = e
    lastclean = 0

    def save(k, rec):
        db.execute(
            "insert or replace into calls values(?,?,?)",
            (k, rec["start"], json.dumps(rec, ensure_ascii=False)),
        )

    def quit(*_):
        raise SystemExit

    signal.signal(signal.SIGTERM, quit)
    try:
        while True:
            start = time.monotonic()
            time.tzset()
            now = int(time.time())
            try:
                try:
                    a = clash()
                except OSError:
                    a = None
                proc, rows, ports, edges = process_scan()
                counts, verified, conns = sample(a, rows, ports)
                with db:
                    store.ingest(now)
                    if a is not None:
                        db.execute(
                            "insert or replace into live values(?,?,?,?,?)",
                            (now, *counts),
                        )
                    if now - lastclean >= 60:
                        for table in ["minutes", "live"]:
                            db.execute("delete from " + table + " where t<?", (now - 86400,))
                        db.execute("delete from calls where t<? and k not like 'tail-%'", (now - 86400,))
                        db.execute("delete from calls where k like 'tail-%' and t<?", (now - 93600,))
                        db.execute("delete from tails where not exists (select 1 from calls where k='tail-'||tails.file)")
                        lastclean = now
                    while not queue0.empty():
                        key, pid, caller, dest, model, stage, worker, stamp = (
                            queue0.get_nowait()
                        )
                        rec = active.get(key) or dict(
                            src=caller[0],
                            sp=caller[1],
                            dst=dest,
                            wp=0,
                            kind="ai-call",
                            client=pid,
                            start=stamp,
                            model=model,
                        )
                        rec["trace"] = key
                        if stage == "start":
                            active[key] = rec
                            rec["state"] = "进行中"
                        else:
                            active.pop(key, None)
                            rec.update(
                                wp=worker,
                                end=stamp,
                                state={
                                    "ok": "完成",
                                    "error": "失败",
                                    "circuit": "熔断",
                                }[stage],
                            )
                            save(key, rec)
                    for k, v in list(active.items()):
                        if v["client"] not in proc and now - v["start"] > 3:
                            v.update(end=now, state="未见回执")
                            save(k, v)
                            active.pop(k)
                    for e in active.values():
                        matches = [
                            r
                            for r in rows.values()
                            if any(
                                c["pid"] == e["client"] for c in r.get("clients", [])
                            )
                        ]
                        if len(matches) == 1:
                            e["poolPid"] = matches[0]["pid"]
                    known = {v["client"] for v in active.values()}
                    edges = [e for e in edges if e.get("client") not in known]
                    current = {
                        str(e["wp"]) + "-" + str(e["start"]): e
                        for e in edges
                        if e["kind"] == "进程树"
                    }
                    for k, v in native.items():
                        if k not in current:
                            v.update(state="进程退出", end=now)
                            save(k, v)
                    native = current
                history = [
                    json.loads(r[0])
                    for r in db.execute(
                        "select data from calls where k not like 'tail-%' order by t desc,rowid desc limit 200"
                    )
                ]
                buckets, mins = store.summary(now)
                live = list(
                    db.execute("select * from live where t>=? order by t", (now - 300,))
                )
                receipts = collections.Counter()
                for (payload,) in db.execute(
                    "select data from calls where t>=? and k not like 'tail-%'",
                    (hour(now),),
                ):
                    e = json.loads(payload)
                    if (
                        e.get("kind") == "ai-call"
                        and e.get("state") == "完成"
                        and e.get("wp") in rows
                        and e["start"] >= rows[e["wp"]]["born"] - 3
                    ):
                        receipts[e["wp"]] += 1
                for pid, r in rows.items():
                    if r.get("server"):
                        r["completed"] = receipts[pid]
                apps = sorted(
                    [
                        r
                        for r in rows.values()
                        if r["active"] or r["role"] in ("CLI", "语言服务", "复用进程")
                    ],
                    key=lambda r: -r["active"],
                )
                data = dict(
                    t=now,
                    oldest=store.oldest,
                    logSource=store.source,
                    online=a is not None,
                    log=store.ok,
                    first=store.first,
                    totals=counts,
                    verified=verified,
                    conns=conns,
                    procs=apps,
                    edges=list(active.values())
                    + sorted(edges, key=lambda e: e["kind"] == "应用托管"),
                    history=history,
                    hours=buckets,
                    dayTotals=store.rolling_day(now),
                    mins=mins,
                    live=live,
                )
                out = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                tmp = base / "latest.tmp"
                tmp.write_text(out)
                tmp.replace(base / "latest.json")
                print(out, flush=True)
            except BrokenPipeError:
                break
            except Exception as exc:
                import traceback

                traceback.print_exc(file=sys.stderr)
                print(json.dumps(dict(fault=type(exc).__name__)), flush=True)
            if os.getppid() == 1:
                break
            time.sleep(max(0.1, 2 - (time.monotonic() - start)))
    finally:
        sock.close()
        dst.unlink(missing_ok=True)
        db.close()


if __name__ == "__main__":
    main()
