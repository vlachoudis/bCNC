"""The MARLIN controller against Prusa-Firmware-Buddy (MK4) in Mini404,
see tests/emulator/qemu-buddy/build.sh:

    PYTHONPATH=$PWD/bCNC:$PWD python3 tests/emulator/qemu-buddy/check.py \\
        socket://127.0.0.1:5555 [nobuddy]

Streams, holds and resumes, stops, then moves again and unlocks (M999 S).
The steppers must move after the stop: M114 "Count", the position of
Buddy goes on after M410 while its planner drops every move.
"nobuddy": without the Buddy branch of the controller (stop with M410),
the run fails so.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "..", "..", "unittests",
                                "integration"))
from test_streaming import HeadlessSender  # noqa: E402

from CNC import CNC  # noqa: E402

PORT = sys.argv[1] if len(sys.argv) > 1 else "socket://127.0.0.1:5555"
s = HeadlessSender()
s.controllerSet("MARLIN")
s.open(PORT, 115200)
if not s.waitFor(lambda: CNC.vars["state"] == "Idle" and s.mcontrol.caps,
                 60):
    sys.exit("not connected")
print("connected, buddy:", s.mcontrol.buddy, flush=True)
if "nobuddy" in sys.argv[2:]:
    s.mcontrol.buddy = False
    print("Buddy branch disabled: stop sends M410", flush=True)
failed = []


def position():
    """The position and the steps of the motors"""
    s.sendGCode("M114")
    s.waitFor(lambda: False, 1.5)
    count = [line for line in s.received if "Count" in line]
    return ((CNC.vars["wx"], CNC.vars["wy"], CNC.vars["wz"]),
            count[-1].split("Count")[1].strip() if count else None)


def run(lines, label, timeout=120):
    s.errors.clear()
    s.runLines(lines)
    ended = s.waitFor(lambda: not s.running, timeout)
    s.waitFor(lambda: CNC.vars["state"] == "Idle", 60)
    pos = position()
    print(label, "ended" if ended else "TIMEOUT", s.errors[:3], pos,
          flush=True)
    if not ended or s.errors:
        failed.append(label)
    return pos


def check_moved(before, after, label):
    if before[1] == after[1]:
        print("  FAIL: the steppers did not move", flush=True)
        failed.append(label)


# No homing in the emulator
run(["G92 X100 Y100 Z20"], "set position")
square = ["G90", "G0 Z20 F1200", "G0 X100 Y100 F6000"]
for _ in range(3):
    square += ["G1 X140 Y100 F4000", "G1 X140 Y140", "G1 X100 Y140",
               "G1 X100 Y100"]
run(square, "square")

back_and_forth = ["G90"] + [f"G1 X{100 + 40 * (i % 2)} Y100 F1500"
                            for i in range(12)]
s.runLines(back_and_forth)
s.waitFor(lambda: s._acked > 3, 30)
s.pause()
if not s.waitFor(lambda: CNC.vars["state"] == "Hold", 15):
    failed.append("hold")
print("hold:", CNC.vars["state"], flush=True)
s.waitFor(lambda: False, 3)
s.resume()
if not s.waitFor(lambda: not s.running, 120):
    failed.append("resume")
s.waitFor(lambda: CNC.vars["state"] == "Idle", 60)
print("resume:", s.errors[:3], position(), flush=True)

s.runLines(back_and_forth + back_and_forth)
s.waitFor(lambda: s._acked > 5, 30)
s.stopRun()
s.waitFor(lambda: not s.running and not s._purge
          and CNC.vars["state"] == "Idle", 120)
stopped = position()
print("stop:", CNC.vars["state"], stopped, flush=True)
check_moved(stopped, run(["G90", "G0 X120 Y120 Z25 F6000"],
                         "move after stop"), "move after stop")

s.received.clear()
s.mcontrol.unlock()
s.waitFor(lambda: False, 3)
if any("Resend" in line or "start" in line for line in s.received):
    failed.append("M999 S")
print("M999 S:", s.received[-4:], CNC.vars["state"], flush=True)
moved = position()
check_moved(moved, run(["G90", "G0 X110 Y110 Z30 F6000"],
                       "move after M999 S"), "move after M999 S")
s.close()

print("FAILED: " + ", ".join(failed) if failed else "OK")
sys.exit(1 if failed else 0)
