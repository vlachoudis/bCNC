#!/usr/bin/env python3
"""Dummy GRBL 1.1 on stdin/stdout whose probing always fails.

Like fake-grbl.sh it never moves, but it keeps the alarm state:
- G38.x answers ALARM:5 (probe fail) and locks out G-code (error:9)
- M100 answers error:20 (unsupported command)
- $X unlocks, Ctrl-X resets and keeps the alarm, like GRBL does
"""
import os
import sys

alarm = False


def say(text):
    sys.stdout.write(text + "\r\n")
    sys.stdout.flush()


say("Grbl 1.1h ['$' for help]")
line = b""
while True:
    c = os.read(0, 1)
    if not c:
        break
    if c == b"?":
        state = "Alarm" if alarm else "Idle"
        say(f"<{state}|MPos:0.000,0.000,0.000|FS:0,0|WCO:0.000,0.000,0.000>")
    elif c == b"\x18":
        line = b""
        say("")
        say("Grbl 1.1h ['$' for help]")
        if alarm:
            say("[MSG:'$H'|'$X' to unlock]")
    elif c in (b"!", b"~"):
        pass
    elif c in (b"\n", b"\r"):
        cmd = line.decode(errors="replace").strip().upper()
        line = b""
        if not cmd:
            say("ok")  # GRBL answers empty lines too
        elif cmd == "$X":
            alarm = False
            say("[MSG:Caution: Unlocked]")
            say("ok")
        elif cmd.startswith("$"):
            say("ok")
        elif alarm:
            say("error:9")
        elif "G38" in cmd:
            alarm = True
            say("ALARM:5")
        elif "M100" in cmd:
            say("error:20")
        else:
            say("ok")
    else:
        line += c
