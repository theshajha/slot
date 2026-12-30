"""A pretend job: takes MB of memory over about 2 seconds, holds it for SECONDS, prints done."""
import sys, time
mb, hold = int(sys.argv[-2]), float(sys.argv[-1])
kept = []
for _ in range(10):
    kept.append(bytearray(b"\x5a") * (mb * 1048576 // 10))
    time.sleep(0.2)
time.sleep(hold)
print("done")
