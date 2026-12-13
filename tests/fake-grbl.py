#!/usr/bin/env python3
"""Fake GRBL 1.1 on stdin/stdout for the integration tests.

Simple, but with state, so a test can check what an everyday session
does: streaming, feed hold and resume, reset, jogging and the parser
state. Not a real simulator (see GRBL_SIM in the tests for that):
- lines are planned into a 15 block buffer, "ok" when planned
- moves take their time (distance / feed, SPEEDUP times faster), the
  position jumps to the end point when a move is done (arcs too)
- states Idle, Run, Hold:0, Jog, Alarm; realtime ? ! ~ Ctrl-X and 0x85
- reset while moving gives ALARM:3 like GRBL, and resets the parser
  state to G0 G54 G17 G21 G90 G94
- $G, $#, $C, $J=, $X, $H; G10 L2/L20 sets work offsets, G43.1 is accepted
- G38.x fails with ALARM:5 (probe fail), M100 answers error:20
- soft limits at +-TRAVEL mm: a move beyond gives ALARM:2, a critical
  alarm (nothing but a reset is accepted, then $X), a jog error:15
- everything is in mm internally, positions are reported in mm
- M6 is unsupported (error:20) like in GRBL 1.1, unless the manual tool
  change of grblHAL is enabled ($341=1): then M6 with a new tool waits for
  the moves, the state is Tool and the input is suspended; 0xA3
  acknowledges it: the received lines are put aside and new ones are
  accepted (motion, except jogging, answers error:40); ~ restores the
  lines put aside and continues
- EEPROM writes ($x=, G10) take EEPROM_WRITE seconds, then ok. Like GRBL
  on AVR with the interrupts off, what arrives meanwhile is lost
"""
import math
import os
import re
import select
import sys
import time
from collections import deque

SPEEDUP = 10.0  # moves are this many times faster than the feed says
RAPID = 3000.0  # mm/min of G0 and G53 moves
PLANNER = 15  # planner blocks, including the one executing
TRAVEL = 1000.0  # mm, soft limits of every axis in machine coordinates
EEPROM_WRITE = 0.05  # s
WORDPAT = re.compile(r"([A-Z])([-+]?[\d.]+)")
M6PAT = re.compile(r"M0*6(?![\d.])")
EEPROMPAT = re.compile(r"^\$N?\d+=|G0*10(?![\d.])")

pos = [0.0, 0.0, 0.0]  # machine position
offsets = {p: [0.0, 0.0, 0.0] for p in range(54, 60)}
offsets[55] = [100.0, 50.0, 0.0]  # G55 differs, to see WCS mistakes
planner = deque()  # [target or None for a dwell, seconds]
current = None  # move being executed: [target, seconds left]
rx = deque()  # received lines not yet planned
state = "Idle"
alarm = False
critical = False  # critical alarm: wait for a reset, ignore all lines
modes = {}
tool_change_mode = 0  # $341 of grblHAL, 0: M6 unsupported like in GRBL 1.1
tool = 0  # tool in the spindle
next_tool = 0  # tool selected by T
tool_change = False  # manual tool change pending (Tool state)
tool_ack = False  # tool change acknowledged by the sender (0xA3)
put_aside = deque()  # lines received before the acknowledge


def reset_modes():
    modes.update(motion=0, wcs=54, plane=17, units=21, distance=90,
                 feed=94, spindle=5, coolant=9, f=0.0, s=0.0)


def say(text):
    sys.stdout.write(text + "\r\n")
    sys.stdout.flush()


def fmt(values):
    return ",".join(f"{v:.3f}" for v in values)


def status():
    wco = offsets[modes["wcs"]]
    say(f"<{state}|MPos:{fmt(pos)}|FS:{modes['f']:.0f},{modes['s']:.0f}"
        f"|WCO:{fmt(wco)}>")


def end_of_planner():
    """Machine position after all planned moves"""
    for move, _ in reversed(planner):
        if move is not None:
            return move
    if current is not None and current[0] is not None:
        return current[0]
    return pos


def target(words, relative, machine=False):
    """Machine position for the axis words of a line"""
    k = 25.4 if modes["units"] == 20 else 1.0
    wco = [0.0, 0.0, 0.0] if machine else offsets[modes["wcs"]]
    base = end_of_planner()
    new = list(base)
    for i, axis in enumerate("XYZ"):
        if axis in words:
            v = words[axis] * k
            new[i] = base[i] + v if relative else v + wco[i]
    return new


def beyond_travel(move):
    return any(abs(v) > TRAVEL for v in move)


def soft_limit():
    """GRBL stops, resets and waits for a reset of the user"""
    global alarm, critical, current, state
    planner.clear()
    current = None
    alarm = critical = True
    state = "Alarm"
    say("ALARM:2")
    say("[MSG:Reset to continue]")


def plan(move, rate):
    """Add a move at rate mm/min to the planner"""
    distance = math.dist(end_of_planner(), move)
    planner.append([move, distance / rate * 60.0 / SPEEDUP])


def execute_line(line):
    """Plan one line, return the response"""
    global alarm, state, next_tool, tool_change, tool_change_mode, current
    if not line:
        return "ok"
    if line == "$X":
        alarm = False
        state = "Idle"
        say("[MSG:Caution: Unlocked]")
        return "ok"
    if line == "$G":
        m = modes
        say(f"[GC:G{m['motion']} G{m['wcs']} G{m['plane']} G{m['units']} "
            f"G{m['distance']} G{m['feed']} M{m['spindle']} M{m['coolant']} "
            f"T0 F{m['f']:g} S{m['s']:g}]")
        return "ok"
    if line == "$#":
        for p in range(54, 60):
            say(f"[G{p}:{fmt(offsets[p])}]")
        for name in ("G28", "G30", "G92"):
            say(f"[{name}:0.000,0.000,0.000]")
        say("[TLO:0.000]")
        say("[PRB:0.000,0.000,0.000:0]")
        return "ok"
    if line.startswith("$J="):
        if alarm or state not in ("Idle", "Jog", "Tool"):
            return "error:8"
        words = dict((a, float(v)) for a, v in WORDPAT.findall(line[3:]))
        relative = "G91" in line or (
            "G90" not in line and modes["distance"] == 91)
        move = target(words, relative, "G53" in line)
        if beyond_travel(move):
            return "error:15"  # jog target exceeds machine travel
        plan(move, words.get("F", RAPID))
        state = "Jog"
        return "ok"
    if line == "$C":
        if state == "Check":
            say("[MSG:Disabled]")
            planner.clear()
            current = None
            reset_modes()
            state = "Idle"
            say("ok")
            say("")
            say("Grbl 1.1h ['$' for help]")
            return None
        if state != "Idle":
            return "error:8"
        state = "Check"
        say("[MSG:Enabled]")
        return "ok"
    if line == "$H":
        pos[:] = [0.0, 0.0, 0.0]
        alarm = False
        state = "Idle"
        return "ok"
    if line.startswith("$341="):
        tool_change_mode = int(float(line[5:]))
        return "ok"
    if line.startswith("$"):
        return "ok"
    if alarm:
        return "error:9"
    if line.startswith("M100"):
        return "error:20"

    words = {}
    gcodes = []
    m6 = False
    for letter, value in WORDPAT.findall(line):
        if letter == "G":
            gcodes.append(value)
        elif letter == "M":
            code = int(float(value))
            if code == 6:
                if not tool_change_mode:
                    return "error:20"  # GRBL 1.1: unsupported M command
                m6 = True
            elif code in (3, 4, 5):
                modes["spindle"] = code
            elif code in (7, 8, 9):
                modes["coolant"] = code
        else:
            words[letter] = float(value)
    machine = dwell = l10 = False
    for g in gcodes:
        if g.startswith("38"):
            alarm = True
            planner.clear()
            state = "Alarm"
            return "ALARM:5"
        code = float(g)
        if code in (0, 1, 2, 3):
            modes["motion"] = int(code)
        elif 54 <= code <= 59:
            modes["wcs"] = int(code)
        elif code in (17, 18, 19):
            modes["plane"] = int(code)
        elif code in (20, 21):
            modes["units"] = int(code)
        elif code in (90, 91):
            modes["distance"] = int(code)
        elif code in (93, 94):
            modes["feed"] = int(code)
        elif code == 53:
            machine = True
        elif code == 4:
            dwell = True
        elif code == 10:
            l10 = True
        elif code == 43.1:  # tool length offset, its Z is not a move
            return "ok"
        elif code in (49, 80):
            pass
        else:
            return "error:20"
    if "F" in words:
        modes["f"] = words["F"]
    if "S" in words:
        modes["s"] = words["S"]
    if "T" in words:
        next_tool = int(words["T"])
    if m6:  # the main loop waits for the moves before
        if next_tool != tool:
            tool_change = True
            state = "Tool"
        return "ok"
    if l10:  # G10 L2/L20 Pn: set the offset of WCS n
        wcs = 53 + int(words.get("P", 1))
        for i, axis in enumerate("XYZ"):
            if axis in words:
                v = words[axis] * (25.4 if modes["units"] == 20 else 1.0)
                if words.get("L") == 20:  # current position becomes v
                    offsets[wcs][i] = end_of_planner()[i] - v
                else:
                    offsets[wcs][i] = v
        return "ok"
    if state == "Check":
        # Parse only, like GRBL $C: no motion, stay in Check after errors
        if any(a in words for a in "XYZ"):
            rapid = modes["motion"] == 0 or machine
            if not rapid and modes["f"] == 0:
                return "error:22"
        return "ok"
    if dwell:
        planner.append([None, words.get("P", 0.0) / SPEEDUP])
    elif any(a in words for a in "XYZ"):
        if tool_change:
            return "error:40"  # motion not allowed during a tool change
        rapid = modes["motion"] == 0 or machine
        if not rapid and modes["f"] == 0:
            return "error:22"  # feed rate undefined
        move = target(words, modes["distance"] == 91 and not machine,
                      machine)
        if beyond_travel(move):
            soft_limit()
            return None  # no response, GRBL waits for a reset
        plan(move, RAPID if rapid else modes["f"])
    else:
        return "ok"
    if state == "Idle":
        state = "Run"
    return "ok"


def realtime(c):
    global state, alarm, current, critical, tool, tool_change, tool_ack
    if c == b"?":
        status()
    elif c == b"!":
        if state in ("Run", "Jog"):
            state = "Hold:0"
    elif c == b"\xa3":  # tool change acknowledge
        if tool_change and not tool_ack:
            tool_ack = True
            put_aside.extend(rx)
            rx.clear()
    elif c == b"~":
        if tool_change and state == "Tool":
            # tool change done, the lines put aside are processed again
            # (the ones received since the acknowledge are lost)
            tool = next_tool
            tool_change = tool_ack = False
            rx.clear()
            rx.extend(put_aside)
            put_aside.clear()
            state = "Run" if planner or current else "Idle"
        elif state.startswith("Hold"):
            state = "Run" if planner or current else "Idle"
    elif c == b"\x85":  # jog cancel
        if state == "Jog":
            planner.clear()
            current = None
            state = "Idle"
    elif c == b"\x18":  # reset
        if state in ("Run", "Jog") and (planner or current):
            alarm = True  # stopped while moving, position lost
            say("ALARM:3")
        planner.clear()
        current = None
        critical = False
        rx.clear()
        tool_change = tool_ack = False
        put_aside.clear()
        reset_modes()
        state = "Alarm" if alarm else "Idle"
        say("")
        say("Grbl 1.1h ['$' for help]")
        if alarm:
            say("[MSG:'$H'|'$X' to unlock]")
    else:
        return False
    return True


def execute(dt):
    """Advance the moves by dt seconds"""
    global current, state
    while state in ("Run", "Jog") and dt > 0:
        if current is None:
            if not planner:
                state = "Tool" if tool_change else "Idle"
                return
            current = planner.popleft()
        used = min(dt, current[1])
        current[1] -= used
        dt -= used
        if current[1] > 0:
            return
        if current[0] is not None:
            pos[:] = current[0]
        current = None


def main():
    reset_modes()
    say("Grbl 1.1h ['$' for help]")
    line = b""
    last = time.monotonic()
    while True:
        ready, _, _ = select.select([0], [], [], 0.005)
        if ready:
            data = os.read(0, 256)
            if not data:
                break
            for byte in data:
                c = bytes([byte])
                if realtime(c):
                    continue
                if c in (b"\n", b"\r"):
                    rx.append(line.decode(errors="replace").strip().upper())
                    line = b""
                else:
                    line += c
        # plan received lines while there is room (GRBL waits otherwise)
        while (rx and not critical
               and len(planner) + (current is not None) < PLANNER):
            if tool_change and not tool_ack:
                break  # input suspended until the acknowledge
            if (tool_change_mode and M6PAT.search(rx[0])
                    and (planner or current)):
                break  # M6 waits for the moves to finish
            received = rx.popleft()
            response = execute_line(received)
            if EEPROMPAT.search(received):
                time.sleep(EEPROM_WRITE)
                while select.select([0], [], [], 0)[0] and os.read(0, 256):
                    pass  # what arrived meanwhile is lost
                rx.clear()
                line = b""
            if response is not None:
                say(response)
        now = time.monotonic()
        execute(now - last)
        last = now


if __name__ == "__main__":
    main()
