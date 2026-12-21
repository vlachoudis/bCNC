#!/usr/bin/env python3
"""Fake Marlin (or RepRapFirmware with --rrf) on stdin/stdout for the
integration tests of the MARLIN and RepRapFW controllers.

Simple, with the behaviors of the protocol that matter for a sender:
- every line is answered with "ok" when executed, a move when it is
  planned in a 16 block planner; no more line is read while it is full
- errors ("Error:...", "echo:Unknown command") are followed by the ok
- Marlin executes ONE command per line: "G91 G0 X1" is only G91
- M114: work position of the last planned move (Marlin), plus the machine
  position (RRF); M400 waits for the moves; G92 (and G10 L20 for RRF)
  sets the work offset; G28 homes to 0
- G38.2/G38.3 toward -Z stop at machine Z=0 (the probe), else the
  probe fails (an error for G38.2)
- G4 P<ms> dwells: nothing executed meanwhile
- Marlin: emergency parser, acting when the line is received: M410 drops
  the planned moves (and the ones planned in the next second), P000 and
  R000 pause and resume the steppers; "start" at power on; M154 S<s>:
  the live work position every s seconds (AUTO_REPORT_REAL_POSITION),
  SPEEDUP times faster like the moves
- RRF: starts in its own mode (as if config.g had M555 P1, the default is
  Marlin): no ok before M555 P2, an empty line instead. Several commands
  per line, one ok. M409 K"state.status" (a blank line before the ok),
  then the object model with the live machine position every 2 s while a
  line waits (SPEEDUP times faster). An unknown command is a warning.
  M3/M4/M5 act when received: a warning tells when moves are still queued.
  M112 halts at once, M999 resets (the program exits)
"""
import json
import os
import re
import select
import sys
import time
from collections import deque

RRF = "--rrf" in sys.argv
SPEEDUP = 10.0  # moves and reports this many times faster than Marlin/RRF
RAPID = 3000.0  # mm/min of G0
PLANNER = 16
PROBE_Z = 0.0  # machine Z where the probe triggers, like Marlin's sim
WORDPAT = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")

pos = [0.0, 0.0, 0.0]  # machine position at the end of the planned moves
offset = [0.0, 0.0, 0.0]  # work = machine - offset
absolute = True
feed = 1000.0
planner = deque()  # [target, seconds] of the moves not done
started = None  # start time of the first move of the planner
paused = None  # time of P000
drop_until = 0.0  # M410: moves dropped until then
lines = deque()  # received lines not executed
marlin_ok = not RRF  # RRF answers ok only after M555 P2
halted = False
done = [0.0, 0.0, 0.0]  # machine position of the last move done (live)
om_report = None  # RRF: time of the last object model report, after M409
dwell_until = 0.0  # G4
auto_report = 0.0  # Marlin M154: seconds between the reports, 0 off
auto_next = 0.0


def out(text):
    os.write(1, (text + "\n").encode())


def ok():
    out("ok" if marlin_ok else "")


def step():
    """Advance the moves in time"""
    global started
    now = time.time()
    if paused is not None:
        return
    while planner:
        if started is None:
            started = now
        target, seconds = planner[0]
        if now - started < seconds:
            return
        planner.popleft()
        done[:] = target
        started += seconds
    started = None


def plan(target, rate):
    dist = sum((a - b) ** 2 for a, b in zip(target, pos)) ** 0.5
    if time.time() < drop_until:
        return  # Marlin after M410
    planner.append((list(target), dist / max(rate, 1e-3) * 60 / SPEEDUP))
    pos[:] = target


def report(machine=pos):
    work = [p - o for p, o in zip(machine, offset)]
    if RRF:
        out("X:{:.3f} Y:{:.3f} Z:{:.3f} E:0.000 Count 0 0 0 "
            "Machine {:.3f} {:.3f} {:.3f} Bed comp 0.000".format(*work, *pos))
    else:
        out("X:{:.2f} Y:{:.2f} Z:{:.2f} E:0.00 Count X:0 Y:0 Z:0"
            .format(*work))


def error(text):
    out(("Error: " if RRF else "Error:") + text)


def target(words):
    t = list(pos)
    for i, axis in enumerate("XYZ"):
        if axis in words:
            v = float(words[axis])
            t[i] = (v + offset[i]) if absolute else (t[i] + v)
    return t


def emergency(line):
    """Commands acting when received"""
    global paused, started, drop_until, halted
    code = line.strip().upper()
    if RRF:
        if code.startswith("M112"):
            planner.clear()
            halted = True
            out("Emergency Stop! Reset the controller to continue.")
        return
    if code == "M410":
        planner.clear()
        started = None
        pos[:] = done  # Marlin: the position from the steppers
        drop_until = time.time() + 1.0
    elif code == "P000" and paused is None:
        paused = time.time()
    elif code == "R000" and paused is not None:
        if started is not None:
            started += time.time() - paused
        paused = None


def execute(line):
    """Execute a line, False if it must wait for room in the planner"""
    code = line.split(";")[0].strip().upper()
    if not code:
        return True  # empty line: no answer
    if RRF:
        cmds = [c for c in re.split(r"\s*(?=[GM]\d)", code) if c]
    else:
        cmds = [code]  # one command, the other G/M words are parameters
    for i, c in enumerate(cmds):
        m = re.match(r"([GMPRS])(\d+(?:\.\d+)?)", c)
        if not m:
            if RRF:
                error(f"Bad command: {c}")
            else:
                out(f'echo:Unknown command: "{c}"')
            continue
        cmd = m.group(1) + f"{float(m.group(2)):g}"
        if not command(cmd, dict(WORDPAT.findall(c[m.end():])), c):
            lines[0] = " ".join(cmds[i:])  # the rest, when there is room
            return False
    ok()
    return True


def command(cmd, params, code):
    """Execute a command, False if the planner is full, answers but no ok"""
    global absolute, feed, marlin_ok, dwell_until, om_report
    global auto_report, auto_next
    if time.time() < dwell_until:
        return False
    if "F" in params:
        feed = float(params["F"])
    if cmd in ("G0", "G1", "G38.2", "G38.3") and len(planner) >= PLANNER:
        return False
    if cmd in ("P0", "R0", "S0") and not RRF:
        pass  # realtime commands, done when received
    elif cmd in ("G0", "G1"):
        plan(target(params), RAPID if cmd == "G0" else feed)
    elif cmd in ("G38.2", "G38.3"):
        t = target(params)
        if t[2] < pos[2] and t[2] <= PROBE_Z <= pos[2]:
            t[2] = PROBE_Z
            plan(t, feed)
        else:
            plan(t, feed)
            if cmd == "G38.2":
                error("Failed to reach target" if not RRF
                      else "G38.2: Probe was not triggered during probing "
                      "move")
    elif cmd == "G4":
        if planner:
            return False  # after the moves, like Marlin
        dwell_until = time.time() + float(params.get("P", 0)) / 1000
    elif cmd == "G90":
        absolute = True
    elif cmd == "G91":
        absolute = False
    elif cmd == "G92" or (cmd == "G10" and RRF and params.get("L") == "20"):
        for i, axis in enumerate("XYZ"):
            if axis in params:
                offset[i] = pos[i] - float(params[axis])
    elif cmd == "G28":
        plan([0.0, 0.0, 0.0], RAPID)
    elif cmd in ("M3", "M4", "M5") and RRF:
        if planner:  # RRF over USB: acts now, not after the moves
            out(f"Warning: fake: {cmd} with moves queued")
    elif cmd in ("G17", "G21", "G54", "G94", "M3", "M5", "M220", "M999"):
        pass
    elif cmd == "M114":
        report()
    elif cmd == "M400":
        if planner:
            return False
    elif cmd == "M410":
        pass  # done when received
    elif cmd == "M115":
        if RRF:
            out("FIRMWARE_NAME: RepRapFirmware for Duet 3 Fake "
                "FIRMWARE_VERSION: 3.6.0")
        else:
            out("FIRMWARE_NAME:Marlin bugfix-2.1.x (fake) "
                "SOURCE_CODE_URL:github.com/MarlinFirmware/Marlin")
            out("Cap:EMERGENCY_PARSER:1")
            out("Cap:AUTOREPORT_POS:1")
    elif cmd == "M154" and not RRF:
        auto_report = float(params.get("S", 0)) / SPEEDUP
        auto_next = time.time() + auto_report
    elif cmd == "M555" and RRF:
        if params.get("P") == "2":
            marlin_ok = True
    elif cmd == "M409" and RRF:
        out(json.dumps({"key": "state.status", "flags": "",
                        "result": status()}))
        if marlin_ok:
            out("")  # the JSON ends with a newline, then "\nok"
        om_report = time.time()
    elif cmd == "M112" and RRF:
        pass  # done when received
    else:
        if RRF:
            out(f"Warning: {cmd}: Command is not supported")
        else:
            out(f'echo:Unknown command: "{code}"')
    return True


def auto_position():
    """Marlin: the live position every M154 S seconds"""
    global auto_next
    if auto_report <= 0 or time.time() < auto_next:
        return
    auto_next = time.time() + auto_report
    report(done)


def status():
    return "halted" if halted else "busy" if planner else "idle"


def object_model():
    """RRF: report of the whole object model while a line waits"""
    global om_report
    if om_report is None or time.time() - om_report < 2.0 / SPEEDUP:
        return
    om_report = time.time()
    axes = [{"machinePosition": round(p, 3), "userPosition": 0.0}
            for p in done]
    out(json.dumps({"key": "", "flags": "d99fi", "result": {
        "move": {"axes": axes}, "state": {"status": status()}}},
        separators=(",", ":")))


def main():
    if not RRF:
        out("start")
        out("echo:Marlin bugfix-2.1.x (fake)")
    partial = b""
    while True:
        step()
        auto_position()
        r, _w, _x = select.select([0], [], [], 0.01)
        if r:
            data = os.read(0, 1024)
            if not data:
                return
            partial += data
            while b"\n" in partial:
                raw, partial = partial.split(b"\n", 1)
                line = raw.decode("ascii", "ignore").strip()
                emergency(line)
                if RRF and line.upper().startswith("M999"):
                    return  # the board resets: the port is gone
                if line and not (RRF and line.upper().startswith("M112")):
                    lines.append(line)
        while lines and not halted:
            if not execute(lines[0]):
                if RRF:
                    object_model()
                break  # planner full: read nothing more
            lines.popleft()
        if halted:
            lines.clear()


if __name__ == "__main__":
    main()
