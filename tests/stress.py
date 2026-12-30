"""Pretend agents fight over a 1 GB limit.  stress.py [slot.py] [--seed N] [--agents N] [--jobs N] [--runaway]

Prints one line: how many jobs finished, how many slot closed, the highest memory, and the longest single job."""
import argparse, json, os, random, subprocess, sys, tempfile, threading, time
from pathlib import Path

here = Path(__file__).resolve().parent
a = argparse.ArgumentParser()
a.add_argument("slot", nargs="?", default=str(here.parent / "slot.py"))
a.add_argument("--seed", type=int, default=7)
a.add_argument("--agents", type=int, default=6)
a.add_argument("--jobs", type=int, default=5)
a.add_argument("--small", action="store_true", help="every job is 20 MB")
a.add_argument("--runaway", action="store_true", help="one more job grows to three times the limit")
o = a.parse_args()
rnd = random.Random(o.seed)
sizes = [60, 90, 140, 220, 380, 460, 560, 680]
plan = [[(s := rnd.randrange(8), max(50, int(sizes[s] * rnd.choice([.7, 1, 1, 1.3])))) for _ in range(o.jobs)] for _ in range(o.agents)]
if o.small:
    plan = [[(0, 20)] * o.jobs for _ in plan]
if o.runaway:
    plan.append([(99, 3000)])
results, top, stop = [], 0, False

with tempfile.TemporaryDirectory() as state:
    env = {**os.environ, "SLOT_STATE": state, "SLOT_KEPT": state + "/slot.py", "SLOT_GB": "2", "SLOT_WARM": "6"}
    env.pop("SLOT_HELD", None)

    def agent(jobs):
        for s, mb in jobs:
            t = time.time()
            p = subprocess.run([sys.executable, o.slot, "run", "--", sys.executable, str(here / "job.py"), "script%d" % s, str(mb), "4"],
                               env=env, capture_output=True, text=True)
            results.append((s, "done" in p.stdout, p.returncode, time.time() - t, "[slot]" in p.stderr and "clos" in p.stderr))

    def look():
        global top
        while not stop:
            now = 0
            for f in Path(state, "jobs").glob("*.json"):
                try:
                    j = json.loads(f.read_text())
                    now += j["mb"] if j["start"] else 0
                except (OSError, ValueError):
                    pass
            top = max(top, now)
            time.sleep(.3)

    t = time.time()
    looker = threading.Thread(target=look)
    looker.start()
    threads = [threading.Thread(target=agent, args=(p,)) for p in plan]
    [x.start() for x in threads]
    [x.join() for x in threads]
    stop = True
    looker.join()
    bad = [r for r in results if not r[1]]
    print(json.dumps({"jobs": len(results), "finished": len(results) - len(bad), "not finished": [(r[0], r[2], "told" if r[4] else "not told") for r in bad],
                      "highest MB": top, "seconds": round(time.time() - t), "longest job": round(max(r[3] for r in results))}))
