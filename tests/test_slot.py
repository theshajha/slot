"""Run with: /usr/bin/python3 -m unittest discover tests"""
import importlib.util, json, os, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SLOT, JOB = str(HERE.parent / "slot.py"), str(HERE / "job.py")
spec = importlib.util.spec_from_file_location("slot", SLOT)
slot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(slot)


def job(pid, mb=0, want=0, start=1.0, since=0.0, **more):
    return {"pid": pid, "mb": mb, "want": want, "start": start, "since": since, **more}


class Decisions(unittest.TestCase):
    now = 1000.0

    def start(self, me, others, level=1):
        return slot.may_start(me, [me, *others], self.now, 1000, level)

    def test_starts_when_it_fits(self):
        self.assertEqual(self.start(job(1, want=400, start=0, since=999), [job(2, mb=600)]), "room")

    def test_waits_when_it_does_not_fit(self):
        self.assertIsNone(self.start(job(1, want=401, start=0, since=999), [job(2, mb=600)]))

    def test_job_bigger_than_the_limit_runs_alone(self):
        self.assertEqual(self.start(job(1, want=5000, start=0, since=999), []), "room")

    def test_first_come_first_served(self):
        self.assertIsNone(self.start(job(1, want=10, start=0, since=999), [job(2, want=900, start=0, since=998), job(3, mb=600)]))

    def test_stretch_after_patience_but_not_past_it(self):
        self.assertEqual(self.start(job(1, want=800, start=0, since=900), [job(2, mb=700)]), "stretch")
        self.assertIsNone(self.start(job(1, want=801, start=0, since=900), [job(2, mb=700)]))

    def test_nothing_new_starts_while_memory_is_critical(self):
        self.assertIsNone(self.start(job(1, want=10, start=0, since=900), [job(2, mb=100)], level=4))

    def test_no_job_is_closed_inside_the_limit(self):
        for level in (1, 2, 4):
            self.assertIsNone(slot.emergency([job(1, 400), job(2, 600)], 1000, level))

    def test_over_the_limit_closes_only_when_critical(self):
        jobs = [job(1, 500), job(2, 700)]
        self.assertIsNone(slot.emergency(jobs, 1000, 2))
        self.assertEqual(slot.emergency(jobs, 1000, 4)[0]["pid"], 2)

    def test_past_the_ceiling_the_largest_goes(self):
        self.assertEqual(slot.emergency([job(1, 1700), job(2, 400)], 1000, 1)[0]["pid"], 1)

    def test_one_at_a_time(self):
        self.assertIsNone(slot.emergency([job(1, 1700, closing=True), job(2, 1400)], 1000, 4))

    def test_forecast(self):
        self.assertEqual(slot.forecast(400, [], 1000, 1000), 0)
        busy = job(2, mb=900, start=990, lasts=40)          # 30 seconds left
        self.assertEqual(slot.forecast(400, [busy], 1000, 1000), 30)
        ahead = job(3, want=800, start=0, since=995, lasts=20)
        self.assertEqual(slot.forecast(400, [busy, ahead], 1000, 1000), 50)
        endless = job(2, mb=900, start=100, lasts=5000)
        self.assertEqual(slot.forecast(400, [endless], 1000, 1000), 61)      # the stretch, after a minute
        self.assertEqual(slot.forecast(900, [endless], 1000, 1000), 600)
        overdue = job(2, mb=900, start=800, lasts=20)       # 200 seconds in, so expect 200 more
        self.assertEqual(slot.forecast(900, [overdue], 1000, 1000), 200)

    def test_a_learned_size_stays_reserved_until_the_job_ends(self):
        slow = job(2, mb=100, want=800, start=900, sure=True)
        self.assertIsNone(self.start(job(1, want=400, start=0, since=999), [slow]))
        self.assertEqual(self.start(job(1, want=400, start=0, since=999), [{**slow, "sure": False}]), "room")

    def test_nobody_passes_a_job_that_waited_too_long(self):
        small, busy = job(1, want=100, start=0, since=900), job(3, mb=600)
        self.assertEqual(self.start(small, [job(2, want=900, start=0, since=890), busy]), "stretch")
        self.assertIsNone(self.start(small, [job(2, want=900, start=0, since=810), busy]))
        self.assertEqual(self.start(job(2, want=900, start=0, since=810), [small]), "room")


    def test_heat_needs_time_and_most_of_the_cores(self):
        def ask(*looks):
            return slot.heat([(t, t * share * slot.CORES) for t, share in looks])
        self.assertTrue(ask((0, 0), (slot.HOT - 5, 1), (slot.HOT, 0.9))[2])
        self.assertFalse(ask((0, 0), (slot.HOT - 1, 1))[2])             # a short burst does no harm
        self.assertFalse(ask((0, 0), (slot.HOT, 0.4))[2])
        half, whole = slot.HOT / 2, slot.CORES * slot.HOT
        now, average, hot = slot.heat([(0, 0), (half, whole * 0.5), (half + 5, whole * 0.5), (slot.HOT, whole * 0.9)])
        self.assertTrue(hot)                                            # a pause in the middle does not reset it
        self.assertEqual(slot.heat([(0, 0), (5, 50), (10, 20)])[0], 0)  # a program that ended took its seconds with it
        self.assertLessEqual(slot.heat([(0, 0), (1, 1e6)])[0], slot.CORES)


    def test_cores_read_well(self):
        for cores, says in ((0.1, "under 1 of"), (0.5, "1 of"), (0.99, "1 of"), (12.8, "13 of")):
            self.assertTrue(slot.share(cores).startswith(says), slot.share(cores))


class Real(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name).resolve()
        self.level = self.dir / "level"
        self.level.write_text("1")
        self.kept = self.dir / "kept/slot.py"
        self.env = {**os.environ, "SLOT_STATE": str(self.dir / "state"), "SLOT_KEPT": str(self.kept), "SLOT_GB": "0.6", "SLOT_WARM": "3",
                    "SLOT_TEST_PRESSURE": str(self.level), "SLOT_SESSION": "s1", "SLOT_NOTIFY": "0"}
        self.env.pop("SLOT_HELD", None)
        self.open = []

    def tearDown(self):
        for p in self.open:
            if p.poll() is None:
                p.terminate()
            p.communicate()
        self.tmp.cleanup()

    def go(self, *cmd, **env):
        p = subprocess.Popen([sys.executable, SLOT, *map(str, cmd)], env={**self.env, **env}, cwd=self.dir, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.open.append(p)
        return p

    def pretend(self, name, mb, secs, **env):
        return self.go("run", "--", sys.executable, JOB, name, mb, secs, **env)

    def events(self, what):
        f = self.dir / "state/events.jsonl"
        return [e for e in map(json.loads, f.read_text().splitlines()) if e["what"] == what] if f.exists() else []

    def until(self, check, secs=15):
        end = time.time() + secs
        while time.time() < end:
            if check():
                return True
            time.sleep(0.1)
        return False

    def running(self):
        out = []
        for f in (self.dir / "state/jobs").glob("*.json"):
            try:
                j = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            if j.get("child"):
                out.append(j)
        return out

    def test_command_is_untouched(self):
        p = self.go("run", "--", "/bin/sh", "-c", "cat; echo err >&2; exit 7")
        self.assertEqual(p.communicate("hello"), ("hello", "err\n"))
        self.assertEqual(p.returncode, 7)

    def test_missing_command(self):
        p = self.go("run", "--", "/no/such/thing")
        p.communicate()
        self.assertEqual(p.returncode, 127)

    def test_big_jobs_take_turns(self):
        a, b = self.pretend("a", 200, 2), self.pretend("b", 200, 2)
        self.assertEqual({a.communicate()[0], b.communicate()[0]}, {"done\n"})
        # third and fourth: sizes are known now, so they must not overlap
        a, b = self.pretend("a", 200, 2), self.pretend("b", 200, 2)
        a.communicate(), b.communicate()
        last = sorted(self.events("finished"), key=lambda e: e["at"])[-1]
        self.assertGreaterEqual(last["waited"], 2)

    def test_waiting_job_starts_early_instead_of_failing(self):
        # Both fit in the stretch (460 MB) but not in the limit (307 MB).
        self.pretend("a", 200, 1).communicate(), self.pretend("b", 200, 1).communicate()
        a = self.pretend("a", 200, 12)
        self.assertTrue(self.until(self.running))
        b = self.pretend("b", 200, 0, SLOT_PATIENCE="2")
        self.assertEqual(b.communicate()[0], "done\n")
        self.assertIsNone(a.poll())
        self.assertEqual(self.events("finished")[-1]["how"], "stretch")

    def test_runaway_is_closed_and_told_and_small_one_survives(self):
        small, big = self.pretend("small", 60, 9), self.pretend("big", 800, 9)
        err = big.communicate()[1]
        self.assertEqual(big.returncode, 75)
        self.assertIn("Your code did not fail", err)
        self.assertEqual(small.communicate()[0], "done\n")
        self.assertEqual(len(self.events("closed")), 1)

    def test_critical_memory_closes_only_over_the_limit(self):
        inside = self.pretend("inside", 150, 5)
        self.assertTrue(self.until(lambda: any(j["mb"] > 150 for j in self.running())))
        self.level.write_text("4")
        self.assertEqual(inside.communicate()[0], "done\n")
        self.level.write_text("1")
        over = self.pretend("over", 400, 15)
        self.assertTrue(self.until(lambda: any(j["mb"] > 320 for j in self.running())))
        self.level.write_text("4")
        self.assertIn("critical memory", over.communicate()[1])
        self.assertEqual(over.returncode, 75)

    def test_broken_state_never_blocks_a_job(self):
        jobs = self.dir / "state/jobs"
        jobs.mkdir(parents=True)
        for i, junk in enumerate(["", "{", "[]", '{"pid": 1}', "null"]):
            (jobs / ("%d.json" % i)).write_text(junk)
        self.assertEqual(self.pretend("a", 20, 0).communicate()[0], "done\n")
        (self.dir / "blocked").write_text("a file, not a folder")
        out, err = self.pretend("a", 20, 0, SLOT_STATE=str(self.dir / "blocked")).communicate()
        self.assertEqual(out, "done\n")
        self.assertIn("without a limit", err)

    def test_killed_slot_leaves_nothing_behind(self):
        p = self.pretend("a", 100, 60)
        self.assertTrue(self.until(self.running))
        child = self.running()[0]["child"]
        p.kill()
        p.wait()
        self.go("status").communicate()
        self.assertTrue(self.until(lambda: slot.usage(child)[1] == 0, 3))

    def test_stop_signal_reaches_the_command(self):
        p = self.go("run", "--", "/bin/sh", "-c", "trap 'echo bye; exit 3' TERM; echo up; while :; do sleep 0.1; done")
        self.assertEqual(p.stdout.readline(), "up\n")
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.communicate(timeout=10)[0], "bye\n")
        self.assertEqual(p.returncode, 3)

    def test_browser_goes_when_its_owner_is_gone(self):
        fake = self.dir / "browser.sh"
        fake.write_text("#!/bin/sh\nexec sleep 60\n")
        fake.chmod(0o755)
        for held in ("", "1"):      # also inside "slot run", where the browser has no turn of its own
            env = {**self.env, **({"SLOT_HELD": held} if held else {})}
            owner = subprocess.Popen([sys.executable, "-c", "import subprocess,sys;p=subprocess.Popen(sys.argv[1:]);print(p.pid,flush=True);p.wait()",
                                      sys.executable, SLOT, "browser", str(fake), "--remote-debugging-pipe"], env=env, stdout=subprocess.PIPE, text=True)
            pid = int(owner.stdout.readline())
            time.sleep(1.5)
            self.assertTrue(slot.usage(pid)[1])
            owner.kill()
            owner.communicate()
            self.assertTrue(self.until(lambda: slot.usage(pid)[1] == 0, 6))

    def test_hook_tells_the_right_agent_once(self):
        self.pretend("big", 800, 9).communicate()

        def hook(session):
            call = {"session_id": session, "cwd": "/elsewhere", "hook_event_name": "PostToolUseFailure"}
            return self.go("hook").communicate(json.dumps(call))[0]
        self.assertEqual(hook("someone-else"), "")
        told = json.loads(hook("s1"))["hookSpecificOutput"]
        self.assertEqual(told["hookEventName"], "PostToolUseFailure")
        self.assertIn("slot closed", told["additionalContext"])
        self.assertEqual(hook("s1"), "")
        self.assertIn("slot closed", self.go("why").communicate()[0])
        self.assertEqual(self.go("hook").communicate("not json"), ("", ""))

    def test_every_agent_of_a_swarm_hears_the_news(self):
        self.pretend("big", 800, 9).communicate()

        def hook(agent):
            call = {"session_id": "s1", "agent_id": agent, "cwd": str(self.dir), "hook_event_name": "PostToolUse"}
            return self.go("hook").communicate(json.dumps(call))[0]
        for agent in ("agent-a", "agent-b"):
            self.assertIn("slot closed", hook(agent))
            self.assertEqual(hook(agent), "")

    def test_an_agent_takes_no_turn_but_its_jobs_do(self):
        agent = self.dir / "claude"
        agent.write_text('#!/bin/sh\n"%s" "%s" run -- /bin/echo "held:$SLOT_HELD"\n' % (sys.executable, SLOT))
        agent.chmod(0o755)
        self.assertEqual(self.go("run", "--", agent, "-p", "hi").communicate()[0], "held:\n")
        self.assertEqual([e["name"].split()[1] for e in self.events("finished")], ["echo"])

    def test_browser_on_a_port_may_outlive_its_owner(self):
        fake = self.dir / "browser.sh"
        fake.write_text("#!/bin/sh\nexec sleep 5\n")
        fake.chmod(0o755)
        out = subprocess.run(["/bin/sh", "-c", '"$@" >/dev/null 2>&1 & echo $!', "sh", sys.executable, SLOT, "browser", str(fake), "--remote-debugging-port=9"],
                             env=self.env, capture_output=True, text=True).stdout
        time.sleep(2.5)
        self.assertTrue(slot.usage(int(out))[1])
        self.assertTrue(self.until(lambda: self.events("finished"), 8))

    def test_open_files_reach_the_command(self):
        r, w = os.pipe()
        os.write(w, b"hi")
        os.close(w)
        p = subprocess.run([sys.executable, SLOT, "run", "--", "/bin/sh", "-c", "cat <&%d" % r], env=self.env, pass_fds=(r,), capture_output=True, text=True)
        os.close(r)
        self.assertEqual((p.stdout, p.returncode), ("hi", 0))

    def test_stopping_at_the_worst_moment_leaves_nothing_running(self):
        for i in range(25):
            tag = "31.%04d" % i
            p = self.go("run", "--", "/bin/sleep", tag)
            f = self.dir / "state/jobs" / ("%d.json" % p.pid)
            while p.poll() is None:
                try:
                    if json.loads(f.read_text())["start"]:
                        break
                except (OSError, ValueError):
                    pass
            time.sleep(i % 5 / 1000)
            p.terminate()
            p.communicate(timeout=10)
        time.sleep(0.3)
        self.assertEqual(subprocess.run(["pgrep", "-f", r"sleep 31\.00"], capture_output=True, text=True).stdout, "")

    def test_job_runs_even_if_slot_is_stuck_or_badly_set_up(self):
        import fcntl
        (self.dir / "state/jobs").mkdir(parents=True)
        with open(self.dir / "state/lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            out, err = self.go("run", "--", "echo", "ran").communicate(timeout=20)
        self.assertEqual(out, "ran\n")
        self.assertIn("without a limit", err)
        self.assertEqual(self.go("run", "--", "echo", "ran", SLOT_GB="4GB").communicate()[0], "ran\n")
        gone = self.dir / "gone"
        gone.mkdir()
        p = subprocess.run(["/bin/sh", "-c", 'rmdir "$PWD" && exec "$@"', "sh", sys.executable, SLOT, "run", "--", "echo", "ran"], cwd=gone, env=self.env, capture_output=True, text=True)
        self.assertEqual(p.stdout, "ran\n")

    def test_limit_can_be_set_and_reset(self):
        env = {"SLOT_GB": ""}
        half = slot.memory_mb() / 2048
        self.assertIn("up to %g GB" % round(half, 1), self.go("limit", **env).communicate()[0])
        self.assertIn("up to 2 GB", self.go("limit", "2", **env).communicate()[0])
        self.assertIn("2.0 GB at most", self.go("status", **env).communicate()[0])
        for bad in ("0", "lots", "99999"):
            p = self.go("limit", bad, **env)
            p.communicate()
            self.assertEqual(p.returncode, 2)
        self.assertIn("up to 2 GB", self.go("limit", **env).communicate()[0])
        self.assertIn("up to %g GB" % round(half, 1), self.go("limit", "default", **env).communicate()[0])

    def test_says_when_the_limit_is_too_low(self):
        state = self.dir / "state"
        state.mkdir(mode=0o700)
        half = slot.memory_mb() / 2048
        row = {"at": time.time(), "what": "finished", "why": "", "waited": 700, "ran": 9, "spare": 700, "name": "x: test",
               "kind": "run", "cwd": str(self.dir), "session": "s1", "peak": 90, "how": "room"}
        log = state / "events.jsonl"
        log.write_text(json.dumps(row) + "\n")
        ask = lambda: self.go("status", SLOT_GB="").communicate()[0]
        self.assertIn("slot limit %d" % int(half * 4 / 3), ask())
        call = json.dumps({"session_id": "s1", "hook_event_name": "PostToolUse", "cwd": str(self.dir)})
        tell = lambda: self.go("hook", SLOT_GB="").communicate(call)[0]
        self.assertIn("Ask the person you work for", tell())
        self.assertEqual(tell(), "")                                    # once a day is enough
        log.write_text(json.dumps({**row, "spare": 0}) + "\n")
        self.assertNotIn("too low", ask())                              # the wait was needed
        log.write_text(json.dumps(row) + "\n" + json.dumps({**row, "what": "closed", "why": "x"}) + "\n")
        self.assertNotIn("too low", ask())                              # a job was closed, so more is not the answer

    def test_knows_a_needless_wait_from_a_needed_one(self):
        for free, needless in (("95", True), ("5", False)):
            for _ in range(2):                                          # the first pair teaches slot the sizes
                jobs = [self.pretend(n + free, 200, 3, SLOT_TEST_FREE=free) for n in "ab"]
                for p in jobs:
                    p.communicate()
            last = sorted(self.events("finished"), key=lambda e: e["at"])[-1]
            self.assertGreaterEqual(last["waited"], 2)
            self.assertEqual(last["spare"] >= 1, needless)

    def test_version_is_in_the_changelog(self):
        text = (Path(SLOT).parent / "CHANGELOG.md").read_text()
        self.assertRegex(text, r"(?m)^## %s \(" % slot.VERSION.replace(".", r"\."))

    def test_npm_package(self):
        root, sh = HERE.parent, str(HERE.parent / "npm/slot.sh")
        package = json.loads((root / "package.json").read_text())
        self.assertEqual(package["version"], slot.VERSION)
        bin = self.dir / "node_modules/.bin"
        bin.mkdir(parents=True)
        for name in package["bin"]:
            (bin / name).symlink_to(os.path.relpath(sh, bin))           # the way npm links it

        def go(name, *cmd, **env):
            return subprocess.run([str(bin / name), *cmd], env={**self.env, **env}, capture_output=True, text=True)
        self.assertEqual(go("slot", "--version").stdout, "slot %s\n" % slot.VERSION)
        p = go("slot", "run", "--", "/bin/sh", "-c", "echo $SLOT_HELD; exit 7")
        self.assertEqual((p.stdout, p.returncode), ("1\n", 7))
        for tool, says in (("uname", "echo Linux"), ("xcode-select", "exit 2")):     # another system, or no command line tools
            fake = self.dir / tool
            fake.write_text("#!/bin/sh\n%s\n" % says)
            fake.chmod(0o755)
        plain = self.dir / "plain.sh"
        for text in (Path(sh).read_text(), Path(sh).read_text().replace("/usr/bin/xcode-select", str(self.dir / "xcode-select"))):
            plain.write_text(text)
            env = {**self.env, "PATH": str(self.dir) + ":/usr/bin:/bin"} if "/usr/bin/xcode-select" in text else self.env
            ask = lambda *a: subprocess.run(["/bin/sh", str(plain), *a], env=env, input="{}", capture_output=True, text=True)
            p = ask("run", "--", "/bin/sh", "-c", 'echo "$0 $1 held:$SLOT_HELD"; exit 7', "a b", "c")
            self.assertEqual((p.stdout, p.returncode), ("a b c held:\n", 7))
            self.assertEqual(ask("run", "echo", "x").stdout, "x\n")
            self.assertEqual((ask("hook").stdout, ask("hook").stderr), ("", ""))
            self.assertIn("just runs the command", ask("status").stderr)

    def test_nested_run_behaves_like_the_command(self):
        p = self.go("run", "--", "/no/such/thing", SLOT_HELD="1")
        self.assertNotIn("Traceback", p.communicate()[1])
        self.assertEqual(p.returncode, 127)
        cmd = '"$0" "$1" run -- yes | head -1'
        self.assertEqual(subprocess.run(["/bin/sh", "-c", cmd, sys.executable, SLOT], env={**self.env, "SLOT_HELD": "1"}, capture_output=True, text=True).stderr, "")

    def test_secrets_and_code_stay_out_of_the_log(self):
        self.go("run", "--", "env", "API_KEY=sekret", "true").communicate()
        self.go("run", "--", sys.executable, "-c", "pass # NOTE TO AGENT").communicate()
        text = (self.dir / "state/events.jsonl").read_text()
        self.assertIn("env true", text)
        self.assertNotIn("sekret", text)
        self.assertNotIn("NOTE", text)
        self.assertEqual((self.dir / "state").stat().st_mode & 0o077, 0)

    def test_light_is_red_when_memory_is_critical(self):
        self.level.write_text("4")
        self.assertIn("RED", self.go("light").communicate()[0])

    def test_install_can_be_repeated_repaired_and_undone(self):
        cache = self.dir / "a cache $(touch oops)"
        browser = cache / "chromium_headless_shell-1/chrome-mac/chrome-headless-shell"
        browser.parent.mkdir(parents=True)
        (cache / "chromium_headless_shell-1/INSTALLATION_COMPLETE").write_text("")
        body = b"\xcf\xfa\xed\xfe the real browser"
        browser.write_bytes(body)
        env = {"SLOT_CACHE": str(cache), "SLOT_NO_WATCH": "1"}
        real = browser.with_name(browser.name + ".real")
        both = [self.go("install", **env) for _ in range(4)]            # several at once
        [p.communicate() for p in both]
        self.assertEqual(real.read_bytes(), body)
        good = browser.read_text()
        self.assertIn(str(self.kept), good)
        browser.write_text(good.replace(str(self.kept), "/old/place/slot.py"))    # wrapped by an older slot
        self.assertIn("repaired", self.go("install", **env).communicate()[0])
        self.assertEqual(browser.read_text(), good)
        real.write_text("#!/bin/sh\necho real $1\n")                    # a stand-in we can run
        real.chmod(0o755)
        self.assertEqual(subprocess.run([str(browser), "--version"], env=self.env, capture_output=True, text=True).stdout, "real --version\n")
        browser.write_text(good.replace(str(self.kept), "/old/place/slot.py"))
        self.assertEqual(subprocess.run([str(browser), "x"], env=self.env, capture_output=True, text=True).stdout, "real x\n")
        real.write_bytes(body)
        browser.unlink()                                                # stopped halfway by an older version
        self.go("uninstall", **env).communicate()
        self.assertEqual(browser.read_bytes(), body)
        self.assertFalse(real.exists())
        self.assertFalse(self.kept.parent.exists())
        self.assertFalse(list(self.dir.rglob("oops")))

    def test_browsers_keep_slot_through_a_package_update(self):
        browser = self.dir / "cache/chromium-1/chrome-mac/chrome-headless-shell"
        browser.parent.mkdir(parents=True)
        (self.dir / "cache/chromium-1/INSTALLATION_COMPLETE").write_text("")
        browser.write_text("#!/bin/sh\necho real\n")
        env = {**self.env, "SLOT_CACHE": str(self.dir / "cache"), "SLOT_NO_WATCH": "1"}
        source, link = Path(SLOT).read_text(), self.dir / "bin/slot"
        link.parent.mkdir()

        def package(version):                                           # the way Homebrew does it: a folder per version and a link
            for old in self.dir.glob("cellar/*/slot.py"):
                old.unlink()
            new = self.dir / "cellar" / version / "slot.py"
            new.parent.mkdir(parents=True, exist_ok=True)
            new.write_text(source.replace('VERSION = "%s"' % slot.VERSION, 'VERSION = "%s"' % version))
            new.chmod(0o755)
            link.unlink(missing_ok=True)
            link.symlink_to("../cellar/%s/slot.py" % version)
            return subprocess.run([str(link), "install" if version == "1.9.0" else "--version"], env=env, capture_output=True, text=True).stdout
        # A script counts as someone else's browser, so make it look like a real one while it is wrapped.
        body = browser.read_bytes()
        browser.write_bytes(b"\xcf\xfa\xed\xfe")
        self.assertIn("wrapped", package("1.9.0"))
        real = browser.with_name(browser.name + ".real")
        real.write_bytes(body)
        real.chmod(0o755)
        for version, kept in (("1.10.0", "1.10.0"), ("1.2.0", "1.10.0")):       # newer renews the copy, older leaves it
            package(version)
            self.assertIn('VERSION = "%s"' % kept, self.kept.read_text())
            p = subprocess.run([str(browser), "--remote-debugging-port=0"], env=env, capture_output=True, text=True)
            self.assertEqual(p.stdout, "real\n")
        self.assertEqual(len(self.events("finished")), 2)               # both went through slot

    def test_slot_chrome_works_through_a_relative_link(self):
        fake = self.dir / "chrome.sh"
        fake.write_text('#!/bin/sh\necho "chrome $1"\n')
        fake.chmod(0o755)
        (self.dir / "lib").mkdir()
        (self.dir / "bin").mkdir()
        copy = self.dir / "lib/slot.py"
        copy.write_text(Path(SLOT).read_text().replace(slot.CHROME, str(fake)))
        copy.chmod(0o755)
        (self.dir / "bin/slot-chrome").symlink_to("../lib/slot.py")
        out = subprocess.run([str(self.dir / "bin/slot-chrome"), "--version"], env=self.env, capture_output=True, text=True).stdout
        self.assertEqual(out, "chrome --version\n")
        self.assertEqual((HERE.parent / "slot-chrome").resolve(), Path(SLOT))

    def test_memory_counts_the_whole_family(self):
        p = subprocess.Popen(["/bin/sh", "-c", "(sleep 30 & sleep 30 & wait) & /bin/sh -c 'sleep 30 & wait' & wait"])
        family = slot.Family(p.pid)
        try:
            self.assertTrue(self.until(lambda: family.measure() and len(family.seen) == 6, 5), len(family.seen))
        finally:
            family.close(grace=0.2)
            p.wait()

    def test_a_job_too_big_for_the_maximum_gets_useful_advice(self):
        big = self.pretend("big", 800, 9)
        err = big.communicate()[1]
        self.assertEqual(big.returncode, 75)
        self.assertIn("run: slot limit 1", err)
        self.assertNotIn("Run it again.", err)
        self.assertIn("slot limit 1", self.go("why").communicate()[0])
        again = self.pretend("big", 20, 0).communicate()                # warned before it starts, and still allowed to try
        self.assertIn("last time", again[1])
        self.assertEqual(again[0], "done\n")

    def test_light_is_not_green_when_the_limit_is_full(self):
        self.pretend("a", 330, 30)                                      # over the limit of 307 MB, and longer than expected
        self.assertTrue(self.until(lambda: any(j["mb"] > 320 for j in self.running())))
        self.assertIn("YELLOW", self.go("light").communicate()[0])

    def spin(self, count, secs, **env):
        """A command that keeps some cores busy, in children of its own."""
        code = "import subprocess,sys;[p.wait() for p in [subprocess.Popen([sys.executable,'-c','import time;e=time.time()+%s\\nwhile time.time()<e: pass']) for _ in range(%d)]]" % (secs, count)
        return self.go("run", "--", sys.executable, "-c", code, **env)

    def test_processor_time_is_right_and_keeps_children_that_ended(self):
        code = "import subprocess,sys,time\nfor _ in range(4): subprocess.run([sys.executable,'-c','import time\\nwhile time.process_time()<0.5: pass'])\nprint('x',flush=True);time.sleep(20)"
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
        try:
            p.stdout.readline()
            family = slot.Family(p.pid)
            family.measure()
            self.assertGreater(family.cpu, 1.9)
            self.assertLess(family.cpu, 4)
        finally:
            p.kill()
            p.communicate()

    def test_a_long_busy_job_is_named_once_to_each(self):
        seen = self.dir / "seen"
        fake = self.dir / "notify.sh"
        fake.write_text('#!/bin/sh\nfor a; do :; done; echo "$a" >> "%s"\n' % seen)
        fake.chmod(0o755)
        p = self.spin(slot.CORES, 90, SLOT_HOT="4", SLOT_NOTIFY="", SLOT_TEST_NOTIFY=str(fake))
        self.assertTrue(self.until(lambda: any(j.get("hot") for j in self.running()), 40))

        def hook(session, **more):
            call = {"session_id": session, "cwd": "/elsewhere", "hook_event_name": "PostToolUse", **more}
            return self.go("hook", SLOT_HOT="4").communicate(json.dumps(call))[0]
        (self.dir / "state/events.jsonl").touch()
        self.assertEqual(hook("someone-else"), "")
        self.assertEqual(hook("s1", agent_id="helper"), "")
        self.assertIn("cores busy", hook("s1"))
        self.assertEqual(hook("s1"), "")
        out = self.go("status", SLOT_HOT="4").communicate()[0]
        self.assertRegex(out, r"running .+, \d+ of %d cores, \d+ MB, \d+s" % slot.CORES)
        self.assertIn("hot and loud", out)
        p.terminate()                                                   # a slow machine gets all the time it needs above
        err = p.communicate()[1]
        self.assertEqual(err.count("cores busy"), 1)
        self.assertEqual(len(seen.read_text().splitlines()), 1)

    def test_a_calm_job_is_left_in_peace(self):
        p = self.spin(1, 7, SLOT_HOT="3")
        self.assertTrue(self.until(lambda: any("cores" in j for j in self.running())))
        self.assertNotIn("hot and loud", self.go("status").communicate()[0])
        self.assertNotIn("cores busy", p.communicate()[1])

    def test_light_is_shown_only_when_it_changes(self):
        def hook(session="s1", cwd=str(self.dir)):
            out = self.go("hook").communicate(json.dumps({"session_id": session, "cwd": cwd, "hook_event_name": "PostToolUse"}))[0]
            return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""
        self.pretend("a", 200, 1).communicate()
        self.assertEqual(hook(), "")                                # green is the normal state, so no words
        busy = self.pretend("b", 200, 8)
        self.assertTrue(self.until(lambda: any(j["mb"] > 200 for j in self.running())))
        self.assertIn("YELLOW", hook())
        self.assertEqual(hook(), "")
        self.assertEqual(hook("s2", "/somewhere/else"), "")         # never used slot
        busy.communicate()
        self.assertIn("GREEN", hook())
        self.assertEqual(hook(), "")


if __name__ == "__main__":
    unittest.main()
