#!/usr/bin/python3
"""slot: make browsers, tests and builds take turns, so several agents can share one Mac.

  slot run -- CMD...   run a command when there is room for it
  slot light           green, yellow or red: is this a good moment to start something heavy?
  slot status          who is running, who is waiting, what was closed
  slot limit [GB]      show or set the most memory heavy jobs may use (default: half of this Mac)
  slot why             what slot closed lately, and what to do about it
  slot install         put slot in front of Playwright's browsers (safe to repeat)
  slot uninstall       put the browsers back
  slot hook            show Claude Code the light, and tell it when its browser was closed (see README)

Waiting is normal. Closing is an emergency. The agent is always told which one happened.

Settings: SLOT_GB does the same as slot limit, for one command. SLOT_NOTIFY=0 turns off the Mac notification about a job that keeps most cores busy.
"""
import ctypes, fcntl, hashlib, json, math, os, plistlib, re, shlex, signal, struct, subprocess, sys, time
from pathlib import Path

VERSION = "0.5.0"
if sys.platform != "darwin":
    sys.exit("slot works on macOS only.")

HOME = Path.home()
STATE = Path(os.environ.get("SLOT_STATE", HOME / ".local/state/slot"))
CACHE = Path(os.environ.get("SLOT_CACHE", HOME / "Library/Caches/ms-playwright"))
KEPT = Path(os.environ.get("SLOT_KEPT", HOME / ".local/share/slot/slot.py"))      # the copy that browsers start, wherever slot was installed from
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
MARK = "made by slot:"
AGENT = "slot.watch" + (".custom" if "SLOT_CACHE" in os.environ else "")

STRETCH = 1.5       # a job that has waited long enough may start up to this many times the limit
CEILING = 2.0       # above this many times the limit, the largest job is closed
PATIENCE = float(os.environ.get("SLOT_PATIENCE", 60))      # seconds a job waits before it may use the stretch
HOLD = float(os.environ.get("SLOT_HOLD", 180))             # seconds after which nobody may pass the first job in line
MAX_WAIT = {"browser": 170, "run": 1800}                   # Playwright itself stops waiting for a browser at 180
WARM = float(os.environ.get("SLOT_WARM", 15))              # seconds a job slot has never seen counts at a guessed size
HOT = float(os.environ.get("SLOT_HOT", 300))                # seconds a job may keep more than half the cores busy before slot says so
NORMAL, CRITICAL = 1, 4                                    # macOS memory pressure levels (2 is "warning", common in daily use)
AGENTS = {"claude", "codex", "cursor-agent", "gemini", "opencode", "aider"}       # light themselves, but what they start is not
TRY_AGAIN = 75      # exit code for "slot stopped this", so it never looks like a failed test

libc = ctypes.CDLL("/usr/lib/libSystem.dylib")


# ---- what macOS knows ----

def sysctl(name, kind=ctypes.c_uint32):
    v = kind(0)
    size = ctypes.c_size_t(ctypes.sizeof(v))
    return v.value if libc.sysctlbyname(name.encode(), ctypes.byref(v), ctypes.byref(size), None, 0) == 0 else 0


def pressure():
    fake = os.environ.get("SLOT_TEST_PRESSURE")
    if fake:
        return int(Path(fake).read_text())
    return sysctl("kern.memorystatus_vm_pressure_level") or NORMAL


def spare_mb():
    """Memory macOS could still hand out without trouble. Zero unless it reports normal memory."""
    free = os.environ.get("SLOT_TEST_FREE") or sysctl("kern.memorystatus_level")
    return memory_mb() * float(free) / 100 if pressure() == NORMAL else 0


def tick():
    """Seconds in one unit of the processor time macOS reports. It differs between Intel and Apple chips."""
    base = (ctypes.c_uint32 * 2)()
    return base[0] / base[1] / 1e9 if libc.mach_timebase_info(base) == 0 and base[1] else 1e-9


TICK, CORES = tick(), os.cpu_count() or 1


def look(pid):
    """(memory in MB, start time, processor seconds). The seconds include children that have ended, so a build's short programs count."""
    buf = ctypes.create_string_buffer(512)
    if libc.proc_pid_rusage(pid, 4, buf) != 0:
        return 0, 0, 0
    size, born = struct.unpack_from("<QQ", buf, 72)
    return size / 1048576, born, (sum(struct.unpack_from("<QQ", buf, 16)) + sum(struct.unpack_from("<QQ", buf, 96))) * TICK


def usage(pid):
    """(real memory in MB with graphics included, start time). (0, 0) when the process is gone."""
    return look(pid)[:2]


def memory_mb():
    return sysctl("hw.memsize", ctypes.c_uint64) / 1048576


def most_mb():
    """The most that all jobs together may use. Half of this Mac, unless its owner chose another number."""
    for read in (lambda: os.environ.get("SLOT_GB"), lambda: (STATE / "limit").read_text()):
        try:
            asked = float(read() or 0)
            if 0 < asked < 100_000:
                return asked * 1024
        except (OSError, ValueError):
            pass
    return memory_mb() / 2


# New jobs start freely up to half of the maximum, because jobs keep growing after they start.
LIMIT = most_mb() / CEILING


KIDS = (ctypes.c_int * 4096)()


class Family:
    """A process and everything it started, including children that were later handed to another parent."""

    def __init__(self, pid):
        self.root, self.seen, self.cpu = pid, {pid: usage(pid)[1]}, 0.0

    def measure(self):
        total, cpu, queue, live = 0.0, 0.0, list(self.seen), {}
        while queue:
            pid = queue.pop()
            if pid in live:
                continue
            size, born, secs = look(pid)
            if not born or self.seen.get(pid, born) != born:
                continue
            live[pid] = born
            total += size
            cpu += secs
            queue += KIDS[:max(0, libc.proc_listchildpids(pid, KIDS, ctypes.sizeof(KIDS)))]
        self.seen, self.cpu = live, cpu
        return total

    def send(self, sig):
        for pid, born in list(self.seen.items()):
            if usage(pid)[1] == born:
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass

    def close(self, grace=2.0):
        self.measure()
        self.send(signal.SIGTERM)
        end = time.time() + grace
        while time.time() < end and any(usage(p)[1] == b for p, b in self.seen.items()):
            time.sleep(0.05)
        self.send(signal.SIGKILL)


# ---- the two decisions, kept free of side effects so they are easy to test ----

def cost(job, now):
    """What a running job counts for. A size slot has learned stays reserved until the job ends, because slow jobs reach it late."""
    return max(job["mb"], job["want"]) if job.get("sure") or now - job["start"] < WARM else job["mb"]


def may_start(job, jobs, now, limit, level):
    """None to keep waiting, else "room" or "stretch"."""
    running = [j for j in jobs if j["start"] and j["pid"] != job["pid"]]
    ahead = [now - j["since"] for j in jobs if not j["start"] and j["since"] < job["since"] and j["pid"] != job["pid"]]
    if ahead and max(ahead) > HOLD:
        return None             # someone has waited too long already, so the room that comes free is theirs
    patient = now - job["since"] > PATIENCE
    after = sum(cost(j, now) for j in running) + job["want"]
    if level >= CRITICAL:
        return "stretch" if patient and not running else None
    if not ahead and (not running or after <= limit):
        return "room"
    if patient and after <= limit * STRETCH:
        return "stretch"
    return None


def emergency(jobs, limit, level):
    """The job to close and why, or None. A total inside the limit never closes anything."""
    running = [j for j in jobs if j["start"]]
    total = sum(j["mb"] for j in running)
    if not running or any(j.get("closing") for j in running):
        return None
    if total > limit * CEILING:
        why = "jobs together reached %d MB, over the %d MB ceiling" % (total, limit * CEILING)
    elif total > limit and level >= CRITICAL:
        why = "macOS reported critical memory while jobs held %d MB, over the %d MB limit" % (total, limit)
    else:
        return None
    return max(running, key=lambda j: (j["mb"], j["pid"])), why


def heat(looks):
    """(cores in use now, average since the first look, whether that is long and busy enough to mention).
    A look is (time, processor seconds so far). The average decides, so a short pause between two frames changes nothing."""
    def rate(a, b):
        return min(CORES, max(0.0, (b[1] - a[1]) / (b[0] - a[0]))) if b[0] > a[0] else 0.0
    now, average = rate(*looks[-2:]), rate(looks[0], looks[-1])
    return now, average, looks[-1][0] - looks[0][0] >= HOT and average > CORES / 2


def forecast(want, jobs, now, limit):
    """Seconds until a new job of this size could start, if everything takes as long as it usually does."""
    me = {"pid": -1, "since": now, "start": 0, "want": want, "mb": 0}
    line = [{**j, "mb": cost(j, now) if j["start"] else 0} for j in jobs] + [me]
    for j in line:
        usual, took = j.get("lasts") or 60, now - j["start"]
        j["ends"] = j["start"] + usual if took < usual else now + took      # overdue: expect as long again
    for t in range(600):
        line = [j for j in line if not j["start"] or j["ends"] > now + t]
        for j in line:
            if not j["start"] and may_start(j, line, now + t, limit, NORMAL):
                if j is me:
                    return t
                j.update(start=now + t, mb=j["want"], ends=now + t + (j.get("lasts") or 60))
    return 600


# ---- shared state ----

class Locked:
    def __enter__(self):
        (STATE / "jobs").mkdir(parents=True, exist_ok=True)
        if STATE.stat().st_mode & 0o077:
            STATE.chmod(0o700)      # what you run is nobody else's business
        self.f = open(STATE / "lock", "w")
        end = time.time() + 5       # a stuck slot must not hold up every other job
        while True:
            try:
                return fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if time.time() > end:
                    self.f.close()
                    raise OSError("another slot is stuck")
                time.sleep(0.02)

    def __exit__(self, *_):
        self.f.close()


def save(path, data):
    tmp = path.with_suffix(".tmp%d" % os.getpid())
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def load_jobs():
    """Live jobs, oldest first. Call with the lock held: it also clears up after a slot that was killed."""
    out = []
    for f in (STATE / "jobs").glob("*.json"):
        try:
            j = json.loads(f.read_text())
            if usage(j["pid"])[1] == j["born"]:
                float(j["mb"] + j["want"] + j["start"] + j["since"])
                out.append(j)
                continue
            if j.get("child") and usage(j["child"])[1] == j["child_born"]:
                Family(j["child"]).close(grace=0.2)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            f.unlink()
        except OSError:
            pass
    return sorted(out, key=lambda j: j["since"])


def record(job, what, why=""):
    row = {"at": time.time(), "what": what, "why": why, "waited": round((job["start"] or time.time()) - job["since"]),
           "ran": round(time.time() - job["start"]) if job["start"] else 0, "spare": round(job.get("spare", 0)),
           **{k: job[k] for k in ("name", "kind", "cwd", "session", "peak", "how", "max")}}
    try:
        log = STATE / "events.jsonl"
        if log.exists() and log.stat().st_size > 4_000_000:
            log.replace(STATE / "events.old.jsonl")
        with open(log, "a") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass


def events(tail=0):
    out = []
    try:
        with open(STATE / "events.jsonl", "rb") as f:
            if tail:
                f.seek(max(0, os.fstat(f.fileno()).st_size - tail))
            lines = f.read().decode(errors="replace").splitlines()
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        pass
    return out


def too_low():
    """Advice when jobs keep waiting although this Mac has memory to spare, else None. Starts over when the limit changes."""
    if os.environ.get("SLOT_GB"):
        return None
    try:
        since = (STATE / "limit").stat().st_mtime
    except OSError:
        since = 0
    since = max(since, time.time() - 7 * 86400)
    lately = [e for e in events(1_000_000) if e["at"] > since]
    wasted = sum(e.get("spare", 0) for e in lately)
    most, top = most_mb() / 1024, memory_mb() / 1024 * 0.75
    better = int(min(most * 4 / 3, top))
    if wasted < 600 or better <= most or any(e["what"] == "closed" for e in lately):
        return None
    return ("Slot's limit may be too low. In the last week, jobs waited %d minutes while this Mac had memory to spare. "
            "The limit is %g GB. To raise it, run: slot limit %d" % (wasted / 60, round(most, 1), better))


def nudge():
    """The same advice for an agent, at most once a day."""
    mark = STATE / "nudged"
    try:
        if time.time() - mark.stat().st_mtime < 86400:
            return None
    except OSError:
        pass
    text = too_low()
    if text:
        mark.touch()
        return text + " Ask the person you work for before you change it."


def middle(numbers):
    return sorted(numbers)[len(numbers) // 2]


def expected(known):
    """(MB to keep free, seconds, real MB) this job usually takes: the middle of its last five runs, so one odd run does not set it."""
    try:
        k = json.loads(known.read_text())
        size = middle(k["runs"])
        return min(size, LIMIT), middle(k["secs"]) if k.get("secs") else None, size
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return LIMIT * 0.375, None, 0


def learn(known, job, closed):
    try:
        k = json.loads(known.read_text())
        runs, secs = [] if closed else k["runs"], k.get("secs", [])
    except (OSError, ValueError, KeyError, TypeError):
        runs, secs = [], []
    if not closed:
        secs = (secs + [round(time.time() - job["start"], 1)])[-5:]
    save(known, {"runs": (runs + [job["peak"]])[-5:], "secs": secs})


# ---- running a job ----

def say(text):
    try:
        print("[slot] " + text, file=sys.stderr, flush=True)
    except OSError:
        pass


def span(secs):
    return "%ds" % secs if secs < 120 else "%d min" % (secs / 60)


def share(cores):
    return "%s of %d cores" % (max(1, round(cores)) if cores >= 0.5 else "under 1", CORES)


def hot_news(job):
    return "%s has kept about %d of this Mac's %d cores busy for the last %s, so the Mac may get hot and loud." % (job["name"], round(job["busy"]), CORES, span(HOT))


HOT_ADVICE = (" Nothing is wrong, and the job keeps running. Tell the person you work for. If the heat bothers them, "
              "offer to run it with fewer threads or workers. Don't stop it without asking.")


def notify(title, text):
    """A Mac notification, because the agent may be busy or may not pass the news on. It never holds up the job."""
    if os.environ.get("SLOT_NOTIFY") == "0":
        return
    tool = os.environ.get("SLOT_TEST_NOTIFY") or "/usr/bin/osascript"
    try:
        subprocess.Popen([tool, "-e", "on run a", "-e", "display notification (item 2 of a) with title (item 1 of a)", "-e", "end run", title, text],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def more_room(peak):
    gb = math.ceil(peak * 1.25 / 1024)
    ask = "If it really needs that much, ask the person you work for to run: slot limit %d. If not" % gb if gb <= memory_mb() / 1024 * 0.75 else "This Mac has no more to give"
    return ask + ", make it use less memory, for example with fewer workers."


def advice(e):
    if e["what"] == "gave up":
        return "slot did not start %s: %s. Your code did not fail. Try again in a few minutes." % (e["name"], e["why"])
    if e["peak"] > e.get("max", math.inf):
        return ("slot closed %s to protect this Mac. It used %.1f GB, and all heavy jobs together may use %.1f GB. Your code did not fail, "
                "but the same thing will happen if you run it again. %s" % (e["name"], e["peak"] / 1024, e["max"] / 1024, more_room(e["peak"])))
    return ("slot closed %s to protect this Mac: %s. This job was the largest (%d MB). Your code did not fail. "
            "Run it again. If it is closed twice, make it use less memory or ask the person you work for."
            % (e["name"], e["why"], e["peak"]))


def plain(words):
    """A short name for a command. It is stored and shown to agents, so it leaves out options, values and code."""
    out = [Path(words[0]).name] if words else []
    for w in words[1:]:
        if "=" in w:
            continue
        if not re.fullmatch(r"[\w@./:+-]{1,200}", w) or w.startswith("-") or len(out) == 3:
            break
        out.append(Path(w).name)
    return " ".join(re.sub(r"[^\w@.:+ -]", "", w)[:40] for w in out) or "job"


def identity(cmd, kind, owner):
    """What tells this job from others when slot learns its size. Only a hash of it is stored."""
    if kind == "run":
        return " ".join(cmd[:3])
    words = subprocess.run(["/bin/ps", "-ww", "-o", "command=", "-p", str(owner)], capture_output=True, text=True).stdout.split()
    return next((w for w in words[1:] if "/" in w and not w.startswith("-")), words[0] if words else "browser")


def wait_for_room(job, mine, known):
    told = time.time() - 25     # first message after 5 seconds, then every 30
    last = time.time()
    while True:
        with Locked():
            jobs = load_jobs()
            now = time.time()
            job["want"], job["lasts"], real = expected(known)     # another copy may have finished and shown its size
            job["sure"] = real > 0
            how = may_start(job, jobs, now, LIMIT, pressure())
            if how:
                job.update(start=now, how=how)
            save(mine, job)
        if how:
            text = nudge() if job.get("spare") else None
            if text:
                say(text)
            if real > LIMIT * CEILING:
                say("this job used %.1f GB last time, and all heavy jobs together may use %.1f GB, so slot will probably have to close it. %s"
                    % (real / 1024, LIMIT * CEILING / 1024, more_room(real)))
            return True
        # A wait is only needless when this job would have fitted and a quarter of the Mac would still be free.
        if spare_mb() > job["want"] + memory_mb() / 4:
            job["spare"] = job.get("spare", 0) + now - last
        last = now
        running = [j for j in jobs if j["start"]]
        busy = ", ".join("%s (%d MB)" % (j["name"], j["mb"]) for j in running) or "a job ahead in line"
        if now - job["since"] > MAX_WAIT[job["kind"]]:
            job["why"] = "no room after %d seconds, behind %d other job%s" % (now - job["since"], len(jobs) - 1, "" if len(jobs) == 2 else "s")
            return False
        if now - told > 30:
            told = now
            say("waiting for memory behind %s. This is normal, nothing has failed." % busy)
        time.sleep(1)


def watch(job, mine, family, child, owner, limited):
    """Returns the reason when slot has to close the job, else None once it ends by itself."""
    strikes, next_look, looks, told = 0, 0, [(time.time(), 0.0)], False
    while True:
        try:
            child.wait(0.25)
            return None
        except subprocess.TimeoutExpired:
            pass
        # A browser driven through a pipe is useless once the program that opened it is gone, and never ends by itself.
        # Commands, and browsers opened on a port, may outlive the program that started them.
        if job["piped"] and os.getppid() != owner:
            return "owner gone"
        if not limited or time.time() < next_look:
            continue
        try:
            job["mb"] = round(family.measure())
            job["peak"] = max(job["peak"], job["mb"])
            now = time.time()
            if now - looks[-1][0] >= min(5, HOT / 4):
                looks.append((now, family.cpu))
                while looks[1][0] <= now - HOT:
                    looks.pop(0)
                job["cores"], job["busy"], job["hot"] = heat(looks)
                if job["hot"] and not told:
                    told = True
                    say(hot_news(job) + HOT_ADVICE)
                    notify("Slot: a job is working this Mac hard", hot_news(job))
            level = pressure()
            with Locked():
                save(mine, job)
                jobs = load_jobs()
                found = emergency(jobs, LIMIT, level)
                strikes = strikes + 1 if found else 0
                # Past the ceiling is certain. Critical memory can be a blip, so it has to show twice.
                if found and (strikes >= 2 or "ceiling" in found[1]) and found[0]["pid"] == job["pid"]:
                    job["closing"] = True
                    save(mine, job)
                    return found[1]
            next_look = time.time() + (0.5 if sum(j["mb"] for j in jobs if j["start"]) > LIMIT * 0.75 else 1)
        except (OSError, ValueError):
            next_look = time.time() + 2     # slot's own trouble must never hurt the job


def hold(cmd, kind):
    owner, me, now = os.getppid(), os.getpid(), time.time()
    limited = not os.environ.get("SLOT_HELD")
    what = identity(cmd, kind, owner)
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = "/"
    job = {"pid": me, "born": usage(me)[1], "name": "%s: %s" % (plain([cwd]), plain(cmd if kind == "run" else [what])),
           "kind": kind, "cwd": cwd, "piped": kind == "browser" and "--remote-debugging-pipe" in cmd, "session": os.environ.get("SLOT_SESSION") or os.environ.get("CLAUDE_CODE_SESSION_ID", ""),
           "since": now, "start": 0, "want": LIMIT * 0.375, "mb": 0, "peak": 0, "how": "", "lasts": None, "max": round(LIMIT * CEILING)}
    mine = STATE / "jobs" / ("%d.json" % me)
    known = STATE / ("known-" + hashlib.sha1("\0".join((kind, cwd, what)).encode(errors="surrogateescape")).hexdigest()[:12] + ".json")
    family = None

    def passed_on(sig, _):
        if family is None:
            try:
                mine.unlink()
            except OSError:
                pass
            os._exit(128 + sig)
        if sig == signal.SIGINT:
            try:
                if os.tcgetpgrp(0) == os.getpgrp():
                    return      # Ctrl-C in a terminal already reached the command
            except OSError:
                pass
        family.send(sig)

    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        if signal.getsignal(s) != signal.SIG_IGN:
            signal.signal(s, passed_on)

    if limited:
        try:
            if not wait_for_room(job, mine, known):
                record(job, "gave up", job["why"])
                mine.unlink()
                say(advice({**job, "what": "gave up"}))
                return TRY_AGAIN
        except Exception as e:
            say("slot has a problem of its own (%s), so this job runs without a limit." % e)
            limited = False
            job["start"] = time.time()

    # Signals wait until the job is known, so one that arrives right now cannot leave it running on its own.
    before = signal.pthread_sigmask(signal.SIG_BLOCK, (signal.SIGTERM, signal.SIGINT, signal.SIGHUP))
    try:
        child = subprocess.Popen(cmd, env={**os.environ, "SLOT_HELD": "1"}, close_fds=False,
                                 preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_SETMASK, before))
        family = Family(child.pid)
    except OSError as e:
        if limited:
            mine.unlink()
        return cannot_start(cmd, e)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)
    if limited:
        job.update(child=child.pid, child_born=usage(child.pid)[1])
        try:
            with Locked():
                save(mine, job)
        except OSError:
            pass
    why = watch(job, mine, family, child, owner, limited)
    if why:
        if why != "owner gone":
            record(job, "closed", why)      # before closing, so an agent that asks at once gets the answer
        family.close()
        child.wait()
    if limited:
        try:
            if why == "owner gone":
                record(job, "tidied", why)
            elif not why:
                record(job, "finished")
            if job["peak"]:
                learn(known, job, bool(why) and why != "owner gone")
            mine.unlink()
        except OSError:
            pass
    if why:
        if why != "owner gone":
            say(advice({**job, "what": "closed", "why": why}))
        return TRY_AGAIN
    return child.returncode if child.returncode >= 0 else 128 - child.returncode


def cannot_start(cmd, e):
    say("could not start %s: %s" % (cmd[0], e.strerror))
    return 127 if isinstance(e, FileNotFoundError) else 126


def become(cmd):
    """Turn into the command, for jobs that need no turn of their own."""
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    try:
        os.execvp(cmd[0], cmd)
    except OSError as e:
        return cannot_start(cmd, e)


# ---- telling the agent ----

def belongs(e, session, cwd):
    return e["session"] == session if session and e["session"] else (e["cwd"] + "/").startswith(cwd.rstrip("/") + "/")


def bad_news(session, cwd, since):
    out = []
    for e in events(200_000):
        if e.get("what") not in ("closed", "gave up") or e["at"] <= since:
            continue
        if belongs(e, session, cwd):
            out.append(e)
    return out


def light(session, cwd):
    """(colour, sentence), or None for an agent that has not used slot here in the last week."""
    now = time.time()
    with Locked():
        jobs = load_jobs()
    mine = [e["peak"] for e in events(200_000) if now - e["at"] < 7 * 86400 and e.get("peak")
            and ((session and e["session"] == session) or (e["cwd"] + "/").startswith(cwd.rstrip("/") + "/"))]
    want = min(middle(mine[-9:]), LIMIT) if mine else LIMIT * 0.375
    wait = forecast(want, jobs, now, LIMIT)
    running = [j for j in jobs if j["start"]]
    busy = "%d heavy job%s using %.1f of %.1f GB on this Mac" % (len(running), " is" if len(running) == 1 else "s are",
                                                              sum(cost(j, now) for j in running) / 1024, LIMIT / 1024)
    if pressure() >= CRITICAL:
        found = "red", "Slot light: RED. This Mac is almost out of memory, so a new browser, test or build has to wait. Reading and editing are fine."
    elif wait:
        found = "yellow", ("Slot light: YELLOW. %s. A browser, test or build started now would wait about %d seconds. "
                           "Doing the reading and editing first, or starting it in the background, avoids that wait." % (busy, max(10, round(wait, -1))))
    else:
        found = "green", "Slot light: GREEN. There is room for a browser, test or build."
    return (*found, bool(mine))


def why():
    news = bad_news(os.environ.get("SLOT_SESSION") or os.environ.get("CLAUDE_CODE_SESSION_ID", ""), os.getcwd(), time.time() - 3600)
    for e in news[-5:]:
        print(time.strftime("%H:%M:%S ", time.localtime(e["at"])) + advice(e))
    if not news:
        print("slot closed nothing here in the last hour. If something failed, look for another cause.")


def hook():
    """Claude Code runs this after a prompt or a tool call. It speaks when a job was closed, a job keeps most cores busy or the light changed, else stays silent."""
    try:
        call = json.load(sys.stdin)
        session = call.get("session_id", "")
        # The agents of a swarm share a session, and each of them has to hear the news.
        helper = call.get("agent_id") or ""
        mark = STATE / ("told-" + re.sub(r"\W", "", session)[:40] + re.sub(r"\W", "", helper)[-24:])
        if not (STATE / "events.jsonl").exists():
            return
        cwd, now = call.get("cwd") or "/nowhere", time.time()
        try:
            told = json.loads(mark.read_text())
        except (OSError, ValueError):
            told = {"news": now - 300 if helper else 0, "light": "green", "at": 0}
        news = bad_news(session, cwd, max(told["news"], now - 3600))
        lines = [advice(e) for e in news[-5:]]
        colour, text, relevant = light(session, cwd)
        # Good news at once. Bad news at most once a minute, so a busy Mac does not fill the conversation.
        if relevant and colour != told["light"] and (colour == "green" or now - told["at"] > 60):
            lines.append(text)
            told.update(light=colour, at=now)
        # Once for each job, and only to the main agent, so a swarm does not tell the person ten times.
        if not helper:
            with Locked():
                hot = {str(j["born"]): j for j in load_jobs() if j.get("hot") and belongs(j, session, cwd)}
            heard = told.get("hot", [])
            lines += [hot_news(j) + HOT_ADVICE for born, j in hot.items() if born not in heard]
            told["hot"] = (heard + [born for born in hot if born not in heard])[-20:]
        text = nudge() if relevant else None
        if text:
            lines.append(text)
        if lines:
            save(mark, {**told, "news": news[-1]["at"] if news else told["news"]})
            print(json.dumps({"hookSpecificOutput": {"hookEventName": call["hook_event_name"], "additionalContext": "\n".join(lines)}}))
    except (OSError, ValueError, KeyError, AttributeError):
        pass


def status():
    with Locked():
        jobs = load_jobs()
    running, now = [j for j in jobs if j["start"]], time.time()
    print("%.1f GB in use, %.1f GB at most. macOS memory: %s." % (sum(j["mb"] for j in running) / 1024, LIMIT * CEILING / 1024, {1: "normal", 2: "warning", 4: "critical"}.get(pressure(), "unknown")))
    for j in jobs:
        if j["start"]:
            cores = "" if "cores" not in j else share(j["cores"]) + ", "
            print("  running %s, %s%d MB, %s" % (j["name"], cores, j["mb"], span(now - j["start"])))
        else:
            print("  waiting %s, %s" % (j["name"], span(now - j["since"])))
    for j in running:
        if j.get("hot"):
            print(hot_news(j) + " Fewer threads or workers would keep it cooler.")
    day = [e for e in events() if now - e["at"] < 86400]
    print(light("", os.getcwd())[1])
    for e in [e for e in day if e["what"] == "closed"][-3:]:
        print("  closed %s %s: %s" % (time.strftime("%H:%M", time.localtime(e["at"])), e["name"], e["why"]))
    print("last 24 hours: %d finished, %d closed, %d gave up waiting" % tuple(sum(e["what"] == w for e in day) for w in ("finished", "closed", "gave up")))
    waits = [e for e in day if e["waited"] >= 5]
    if waits:
        print("  %d of them waited, %d seconds each on average" % (len(waits), sum(e["waited"] for e in waits) / len(waits)))
    text = too_low()
    if text:
        print(text)


# ---- Playwright's browsers ----

def set_limit(value=None):
    if value == "default":
        (STATE / "limit").unlink(missing_ok=True)
    elif value:
        try:
            gb = float(value.lower().replace("gb", ""))
        except ValueError:
            gb = 0
        if not 512 <= gb * 1024 <= memory_mb():
            say("give a number of GB between 0.5 and %d, or: slot limit default" % (memory_mb() / 1024))
            return 2
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / "limit").write_text("%g\n" % gb)
    most = most_mb() / 1024
    print("Heavy jobs may use up to %g GB of this Mac's %d GB. New ones wait in line once %g GB is in use." % (round(most, 1), memory_mb() / 1024, round(most / CEILING, 1)))


def browsers():
    for d in sorted(CACHE.glob("chromium*")):
        names = {p.with_name(p.name[:-5]) if p.name.endswith(".real") else p
                 for g in ("*/chrome-headless-shell*", "*/headless_shell*", "*/*.app/Contents/MacOS/*") for p in d.glob(g)
                 if p.is_file() and not p.name.endswith(".slot-new")}
        for p in sorted(names):
            yield d, p, p.with_name(p.name + ".real")


def head(p):
    with open(p, "rb") as f:
        return f.read(2000).decode("latin1")


def wrap(p, real, script_text):
    """At every moment p is either the real browser or a working stand-in, so stopping halfway breaks nothing."""
    if not p.exists():
        real.rename(p)
    if script_text == head(p):
        return "already in place "
    ours = MARK in head(p)
    if not ours and head(p).startswith("#!"):
        return "left to its owner"
    if not ours:
        if real.exists() and not real.samefile(p):
            real.unlink()           # from an older download; p is the real browser now
        if not real.exists():
            os.link(p, real)
    new = p.with_name(p.name + ".slot-new")
    new.write_text(script_text)
    new.chmod(0o755)
    new.replace(p)
    return "repaired         " if ours else "wrapped          "


class Installing:
    def __enter__(self):
        STATE.mkdir(parents=True, exist_ok=True)
        self.f = open(STATE / "install.lock", "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)

    def __exit__(self, *_):
        self.f.close()


def keep():
    """Copy this file to the one place that browsers start, so updating or moving slot never leaves them without it."""
    here = Path(__file__).resolve()
    if KEPT.exists() and here.samefile(KEPT):
        return
    KEPT.parent.mkdir(parents=True, exist_ok=True)
    new = KEPT.with_name("slot.new%d" % os.getpid())
    new.write_bytes(here.read_bytes())
    new.chmod(0o755)
    new.replace(KEPT)


def number(version):
    return [int(n) for n in re.findall(r"\d+", version)]


def refresh():
    """After an update, the first use of the new slot also renews the copy. An older slot never replaces a newer one."""
    try:
        with open(KEPT, encoding="utf-8") as f:
            found = re.search(r'^VERSION = "(.+)"', f.read(4000), re.M)
        if not found or number(VERSION) > number(found[1]):
            keep()
    except (OSError, ValueError):
        pass        # not installed for browsers, or not ours to fix now


def install():
    end, watching = time.time() + 900, bool(os.environ.get("SLOT_WATCHING"))
    with Installing():
        keep()
    me = shlex.quote(str(KEPT))
    text = ('#!/bin/sh\n# %s runs the real browser when there is room, or right away if slot is missing or broken. Undo: slot uninstall\n'
            '/usr/bin/python3 %s check >/dev/null 2>&1 || exec "$0.real" "$@"\nexec /usr/bin/python3 %s browser "$0.real" "$@"\n' % (MARK, me, me))
    while True:
        unfinished = False
        with Installing():
            for d, p, real in browsers():
                if (d / "INSTALLATION_COMPLETE").exists():
                    print(wrap(p, real, text), p)
                else:
                    unfinished = True
                    if not watching:
                        print("still downloading", p)
        if not (unfinished and watching) or time.time() > end:
            break
        time.sleep(5)
    if watching or os.environ.get("SLOT_NO_WATCH"):
        return
    # A LaunchAgent repeats this when Playwright downloads a new browser.
    plist = HOME / "Library/LaunchAgents" / (AGENT + ".plist")
    want = {"Label": AGENT, "ProgramArguments": ["/usr/bin/python3", str(KEPT), "install"], "WatchPaths": [str(CACHE)],
            "EnvironmentVariables": {"SLOT_WATCHING": "1", **{k: v for k, v in os.environ.items() if k in ("SLOT_CACHE", "SLOT_STATE", "SLOT_KEPT")}},
            "StandardOutPath": str(STATE / "install.log"), "StandardErrorPath": str(STATE / "install.log")}
    service = "gui/%d/%s" % (os.getuid(), AGENT)
    loaded = subprocess.run(["launchctl", "print", service], capture_output=True).returncode == 0
    if not loaded or not plist.exists() or plistlib.loads(plist.read_bytes()) != want:
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(plistlib.dumps(want))
        subprocess.run(["launchctl", "bootout", service], capture_output=True)
        if subprocess.run(["launchctl", "bootstrap", "gui/%d" % os.getuid(), str(plist)]).returncode:
            print("not watching     ", CACHE, "(macOS refused; run slot install again after Playwright updates)")
            return 1
    print("watching         ", CACHE)


def uninstall():
    plist = HOME / "Library/LaunchAgents" / (AGENT + ".plist")
    if plist.exists():
        subprocess.run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), AGENT)], capture_output=True)
        plist.unlink()
    with Installing():
        for _, p, real in browsers():
            if real.exists() and (not p.exists() or MARK in head(p)):
                real.replace(p)
                print("put back ", p)
        KEPT.unlink(missing_ok=True)
        try:
            KEPT.parent.rmdir()
        except OSError:
            pass


def main():
    a = sys.argv[1:]
    refresh()
    if Path(sys.argv[0]).name == "slot-chrome":     # a link to this file, for tools that ask for the path of a browser
        a = ["chrome", *a]
    if a[:1] == ["chrome"]:
        a = ["browser", CHROME, *a[1:]]
    if a[:1] == ["browser"] and len(a) > 1:
        cmd = a[1:]
        # Quick questions such as --version need no turn.
        if "--version" in cmd or not any(x.startswith("--remote-debugging") for x in cmd):
            return become(cmd)
        return hold(cmd, "browser")
    if a[:1] == ["run"] and len(a) > 1:
        cmd = a[2:] if a[1] == "--" else a[1:]
        if cmd:
            # An agent gets no turn of its own. If it did, everything it starts would count as that one turn and skip the line.
            if os.environ.get("SLOT_HELD") or Path(cmd[0]).name in AGENTS:
                return become(cmd)
            return hold(cmd, "run")
    known = {"light": lambda: print(light("", os.getcwd())[1]), "status": status, "why": why, "hook": hook, "install": install, "uninstall": uninstall,
             "check": lambda: 0, "--version": lambda: print("slot " + VERSION)}
    if a and a[0] == "limit" and len(a) < 3:
        return set_limit(*a[1:])
    if len(a) == 1 and a[0] in known:
        try:
            return known[a[0]]()
        except OSError as e:
            say("could not finish: %s" % e)
            return 1
    print(__doc__)
    return 0 if a in ([], ["--help"], ["-h"]) else 2


if __name__ == "__main__":
    sys.exit(main())
