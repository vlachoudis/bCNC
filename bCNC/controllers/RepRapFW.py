# RepRapFirmware 3.x (RRF: Duet and its STM32 port) motion controller plugin,
# over USB
#
# Experimental: written from the RRF 3.5-3.7 sources and documentation,
# not tested on a real board.
#
# The USB channel is in Marlin compatibility (M555 P2, the default unless
# config.g changes it): every line is answered with one "ok", the commands
# of a line all executed. In its own mode RRF answers with an empty line.
#
# The status alternates M114 (work and machine position) and
# M409 K"state.status". Both wait behind the line RRF is executing, e.g. a
# move waiting for room in its queue. After a M409 RRF also reports the
# whole object model every 2 s while the channel is busy, with the live
# machine position: it is shown while a program runs.
#
# Over USB M3/M4/M5 (and M7/M8/M9 macros) act when received, not after the
# moves before them: M400 is sent before them.
#
# Limits of streaming over USB:
# - feed hold: bCNC stops sending, the moves queued in RRF are still done
#   (M25.1 of RRF 3.7.1 is not used yet)
# - stop: emergency stop (M112) and reset of the board (M999): the USB
#   connection is lost, connect again. M112 acts at once from RRF 3.6.3,
#   before it after the lines sent before it. The spindle stops on M112
#   only in the CNC mode of RRF (M453).
# - an unsupported command ("Warning: ... Command is not supported") is an
#   error and ends the program

import json
import re
import time

from ._GenericController import InternalLine
from ._GenericMarlin import _GenericMarlin
from CNC import CNC, WCS

MACHINEPAT = re.compile(r"Machine((?:\s+[-+]?\d+(?:\.\d*)?)+)")
# Spindle and coolant, acting when received: after M400
SYNCPAT = re.compile(r"(?<![A-Z\d.])M0*[345789](?![\d.])", re.IGNORECASE)
COMMENTPAT = re.compile(r"\(.*?\)|;.*")

# state.status of the object model -> state of bCNC, else Run
STATES = {
    "idle": "Idle",
    "off": "Idle",
    "paused": "Hold",
    "pausing": "Hold",
    "held": "Hold",
    "halted": "Alarm",
}


class Controller(_GenericMarlin):
    def __init__(self, master):
        super().__init__(master)
        self.gcode_case = 0  # quoted strings, e.g. M409 K"move.axes"
        self._status = None  # state.status of RRF
        self._query = 0

    # ----------------------------------------------------------------------
    def initController(self):
        self._status = None
        # Marlin compatibility on this channel, its "ok" is not counted:
        # wait for it before sending anything else
        serial = self.master.serial
        self.master.serial_write("M555 P2\n")
        end = time.time() + 2.0
        while time.time() < end:
            line = serial.readline().decode("ascii", "ignore").strip()
            if line == "ok":
                break
            if line:
                self.master.log.put((self.master.MSG_RECEIVE, line))
        else:
            self.master.log.put((
                self.master.MSG_ERROR,
                _("No answer to M555 P2, is it RepRapFirmware?")))
        super().initController()

    def statusQuery(self):
        self._query ^= 1
        return "M114" if self._query else 'M409 K"state.status"'

    # ----------------------------------------------------------------------
    # Several commands per line are fine, one ok for the line. M400 before
    # the spindle and coolant, not to act before the moves sent before.
    # ----------------------------------------------------------------------
    def splitLine(self, line):
        parts = super().splitLine(line)
        if SYNCPAT.search(COMMENTPAT.sub("", line)):
            parts.insert(0, InternalLine("M400\n", "part", True))
        return parts

    # ----------------------------------------------------------------------
    def currentState(self, sline):
        state = STATES.get(self._status)
        if state in ("Hold", "Alarm"):
            return state
        return super().currentState(sline)

    # Moving: the object model tells the live position
    def livePosition(self):
        return self._busy

    def machinePosition(self, line):
        m = MACHINEPAT.search(line)
        if not m:
            return None
        values = [float(x) for x in m.group(1).split()]
        if len(values) < 3:
            return None
        return dict(zip("xyz", values))

    def isError(self, line):
        # An unknown G/M code is only a warning in RRF
        return super().isError(line) or (
            line.startswith("Warning:")
            and "Command is not supported" in line)

    def parseOther(self, line, cline, sline):
        if not line.startswith("{"):
            return False
        try:
            reply = json.loads(line)
        except ValueError:
            return False
        if not isinstance(reply, dict):
            return False
        key = reply.get("key")
        if key == "state.status":
            self.setStatus(reply.get("result"), sline)
            return True
        if key == "" and isinstance(reply.get("result"), dict):
            self.objectModel(reply["result"], sline)
            return True
        return False

    def setStatus(self, status, sline):
        self._status = status
        self._busy = status not in ("idle", "off", None)
        self.setState(sline)

    # The object model reported on its own every 2 s, while busy
    def objectModel(self, model, sline):
        state = model.get("state")
        if isinstance(state, dict) and isinstance(state.get("status"), str):
            self.setStatus(state["status"], sline)
        move = model.get("move")
        axes = move.get("axes") if isinstance(move, dict) else None
        if not isinstance(axes, list):
            return
        # X, Y, Z are the first axes of RRF; live machine position, the
        # work offset of the last M114
        for axis, entry in zip("xyz", axes):
            if not isinstance(entry, dict):
                continue
            value = entry.get("machinePosition")
            if isinstance(value, (int, float)):
                CNC.vars[f"m{axis}"] = float(value)
                CNC.vars[f"w{axis}"] = float(value) - CNC.vars[f"wco{axis}"]
        self.master._posUpdate = True

    # ----------------------------------------------------------------------
    def feedHold(self, event=None):
        if event is not None and not self.master.acceptKey(True):
            return
        super().feedHold()
        self.master.log.put((
            self.master.MSG_RECEIVE,
            _("Feed hold: no more lines sent, the moves queued in "
              "RepRapFirmware are still done")))

    def purgeController(self):
        if self.master.running or self._busy:
            # No other way to stop the moves queued: emergency stop, then
            # reset of the board
            self.master.serial_write("M112\nM999\n")
            self.master.log.put((
                self.master.MSG_ERROR,
                _("Emergency stop, RepRapFirmware is reset: connect again")))
        super().purgeController()

    # ----------------------------------------------------------------------
    # Work offset: G10 L20, P1..P9 for G54..G59.3
    # ----------------------------------------------------------------------
    def _wcsSet(self, x, y, z, a=None, b=None, c=None):
        p = WCS.index(CNC.vars["WCS"])
        cmd = f"G10 L20 P{p + 1}"
        pos = ""
        for letter, value in zip("XYZABC", (x, y, z, a, b, c)):
            if value is not None and abs(float(value)) < 10000.0:
                pos += " " + CNC.fmt(letter, float(value))
        self.master.sendGCode(cmd + pos)
        self.master.event_generate(
            "<<Status>>",
            data=_("Set workspace {} to {}").format(CNC.vars["WCS"], pos))
        self.master.event_generate("<<CanvasFocus>>")
