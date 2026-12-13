# Base of the controllers answering every line with "ok" in the way of
# Marlin: Marlin itself and RepRapFirmware in its Marlin compatibility mode.
#
# Unlike GRBL there are no realtime characters: the status is a normal line
# (M114) answered with its own ok, an error is followed by the ok of the
# line and nothing resets the controller on a stop. The lines the plugin
# sends on its own go through Sender.sendInternal(): their ok is recognized
# by the InternalLine at the top of sline and not counted.

import re
import time

from ._GenericController import InternalLine, _GenericController
from CNC import CNC

# Position report of M114, e.g. Marlin
#   X:10.00 Y:0.00 Z:5.00 E:0.00 Count X:800 Y:0 Z:2000
# RepRapFirmware
#   X:10.000 Y:0.000 Z:5.000 E:0.000 Count 800 0 2000 Machine 10.000 ...
POSITIONPAT = re.compile(r"^(?:E:\S+\s+)?X:\s*[-+]?\d")
AXISPAT = re.compile(r"([XYZABC]):\s*([-+]?\d+(?:\.\d*)?)")
# A probe move anywhere in a line (RRF executes several commands per line)
PROBEPAT = re.compile(r"(?<![A-Z])G0*38\.", re.IGNORECASE)

STATUS_POLL = 0.25  # s, between two status queries


class _GenericMarlin(_GenericController):
    def __init__(self, master):
        self.gcode_case = 1
        self.has_override = True  # M220
        self.master = master
        self.resetState()

    # ----------------------------------------------------------------------
    def resetState(self):
        self._statusPending = False  # a status query not answered yet
        self._statusTime = 0.0
        self._waitPending = False  # M400 sent for the WAIT of the Sender
        self._hold = False  # feed hold of bCNC
        self._probeFailed = False
        self._busy = False  # moving according to the controller (RRF)
        self.autoPosition = False  # the controller reports the position
        self._held = None  # position report, maybe the reply of M114

    # ----------------------------------------------------------------------
    # Lines to send at the connection, before any other
    # ----------------------------------------------------------------------
    def initController(self):
        self.resetState()
        self.master.sendInternal("M115", tag="info")

    # ----------------------------------------------------------------------
    # The status query and the ones it needs
    # ----------------------------------------------------------------------
    def statusQuery(self):
        return "M114"

    def viewStatusReport(self):
        if self.master.serial is None:
            return
        # WAIT of the Sender: M400 answers once all the moves are done
        if self.master.sio_wait and not self._waitPending:
            self._waitPending = True
            self.master.sendInternal("M400", tag="wait")
        now = time.time()
        if self._statusPending or now - self._statusTime < STATUS_POLL:
            return
        self._statusPending = True
        self._statusTime = now
        self.master.sendInternal(self.statusQuery(), tag="status")

    # Nothing like $# and $G
    def viewParameters(self):
        pass

    def viewState(self):
        pass

    def viewSettings(self):
        self.master.sendGCode("M503")

    def viewBuild(self):
        self.master.sendGCode("M115")

    # ----------------------------------------------------------------------
    def home(self, event=None):
        self.master._alarm = False
        self.master.sendGCode("G28")

    def unlock(self, clearAlarm=True):
        if clearAlarm:
            self.master._alarm = False

    def softReset(self, clearAlarm=True):
        self.master.stopProbe()
        if clearAlarm:
            self.master._alarm = False

    def setTLO(self, tlo):
        self.master.log.put((
            self.master.MSG_ERROR,
            _("Tool length offset (G43.1) is not supported by {}")
            .format(self.master.controller)))

    # Separate words: one command per line for Marlin
    def jog(self, direction):
        self.master.sendGCode(f"G91 G0 {direction}")
        self.master.sendGCode("G90")

    def goto(self, x=None, y=None, z=None, a=None, b=None, c=None):
        cmd = "G0"
        for letter, value in zip("XYZABC", (x, y, z, a, b, c)):
            if value is not None:
                cmd += f" {letter}{value:g}"
        self.master.sendGCode("G90")
        self.master.sendGCode(cmd)

    # ----------------------------------------------------------------------
    # Feed override: M220, applied by the controller from the next move
    # ----------------------------------------------------------------------
    def overrideSet(self):
        CNC.vars["_OvChanged"] = False
        feed = int(CNC.vars["_OvFeed"])
        if feed != CNC.vars["OvFeed"]:
            CNC.vars["OvFeed"] = feed
            self.master.sendInternal(f"M220 S{feed}", tag="override")

    # ----------------------------------------------------------------------
    # The probe position is the one after the move: M114 right after G38.x
    # ----------------------------------------------------------------------
    def splitLine(self, line):
        if PROBEPAT.search(line):
            return [line, InternalLine("M114\n", "probe", True)]
        return [line]

    # ----------------------------------------------------------------------
    # Feed hold of bCNC: no more lines sent, the plugins add what the
    # controller can do
    # ----------------------------------------------------------------------
    def feedHold(self, event=None):
        if event is not None and not self.master.acceptKey(True):
            return
        if self.master.serial is None:
            return
        self._hold = True
        self.master._pause = True
        self.setState()

    def resume(self, event=None):
        if event is not None and not self.master.acceptKey(True):
            return
        if self.master.serial is None:
            return
        self._hold = False
        self.master._msg = None
        self.master._alarm = False
        self.master._pause = False
        self.setState()

    def purgeController(self):
        self._hold = False
        self.master._pause = False
        self.master.runEnded()
        self.master.stopProbe()

    # ----------------------------------------------------------------------
    # State shown, from what bCNC knows (the plugins may know better)
    # ----------------------------------------------------------------------
    def currentState(self, sline):
        if self._hold:
            return "Hold"
        if (self.master.running or self._busy
                or any(not isinstance(x, InternalLine) for x in sline)):
            return "Run"
        return "Idle"

    def setState(self, sline=()):
        state = self.currentState(sline)
        if (CNC.vars["state"] != state
                or self.master.runningPrev != self.master.running):
            self.master.controllerStateChange(state)
        self.master.runningPrev = self.master.running
        self.displayState(state)
        self.master._posUpdate = True

    # ----------------------------------------------------------------------
    # Parse the replies
    # ----------------------------------------------------------------------
    # ok of the line at the top of sline
    def ack(self, line, cline, sline):
        if not sline:  # not for a line of ours
            self.master.log.put((self.master.MSG_RECEIVE, line))
            return
        entry = sline.pop(0)
        if cline:
            del cline[0]
        if not isinstance(entry, InternalLine) or entry.tag == "part":
            if not isinstance(entry, InternalLine):
                self.master.log.put((self.master.MSG_OK, line))
                self.master._gcount += 1
            return
        if entry.tag == "status":
            self._statusPending = False
        elif entry.tag == "wait":
            self._waitPending = False
            if self.master.sio_wait:  # all moves done
                self.master.sio_wait = False
                self.master._gcount += 1
            self._busy = False
            self.setState(sline)

    # Error reported for the line at the top of sline, its ok follows
    def error(self, line, sline):
        entry = sline[0] if sline else None
        if isinstance(entry, InternalLine) and not entry.program:
            # A line of bCNC itself the firmware doesn't have, not an
            # error of the program
            self.master.log.put((self.master.MSG_RECEIVE, line))
            return
        self.master.log.put((self.master.MSG_ERROR, line))
        if entry is not None:
            if PROBEPAT.search(entry):
                self._probeFailed = True
            CNC.vars["errline"] = entry.strip()
        self.master._alarm = True
        CNC.vars["errcode"] = line
        self.displayState(line)
        self.master._posUpdate = True
        if self.master.running and not self.master._toolChange:
            self.master._stop = True

    # Machine position of a M114 report, None if not in it
    def machinePosition(self, line):
        return None

    # The controller reports the live position on its own (Marlin M154,
    # the object model of RRF): the M114 of the status poll tells the end
    # of the moves planned, not where the tool is. Showing both made the
    # position jump back and forth while moving.
    def livePosition(self):
        return self.autoPosition

    # A report coming while the M114 of the status waits for its reply can
    # be either: the reply is the one right before its ok (Marlin sends
    # nothing between them), known with the next line (heldPosition)
    def position(self, line, sline):
        entry = sline[0] if sline else None
        if (isinstance(entry, InternalLine) and entry.tag == "status"
                and self.livePosition()):
            self.heldPosition(None, sline)  # the one before: a live one
            self._held = line
            return
        self.showPosition(line, sline)

    # Decide on the held position report with the line after it
    def heldPosition(self, line, sline):
        held, self._held = self._held, None
        if held is None:
            return
        entry = sline[0] if sline else None
        if (line is not None and (line == "ok" or line.startswith("ok "))
                and isinstance(entry, InternalLine)
                and entry.tag == "status"):
            # The reply of the M114: only the work offset (both planned),
            # then the work position from the live one
            self.workOffset(held)
            self.setState(sline)
        else:
            self.showPosition(held, sline)

    def showPosition(self, line, sline):
        entry = sline[0] if sline else None
        work = dict(AXISPAT.findall(line.split("Count")[0]))
        for axis in "xyzabc":
            value = work.get(axis.upper())
            if value is not None:
                CNC.vars[f"w{axis}"] = float(value)
        machine = self.machinePosition(line)
        for axis in "xyz":
            w = CNC.vars[f"w{axis}"]
            if machine is None:
                # No machine position: no work offset known
                CNC.vars[f"m{axis}"] = w
            else:
                CNC.vars[f"m{axis}"] = machine[axis]
            CNC.vars[f"wco{axis}"] = CNC.vars[f"m{axis}"] - w
        self.master._posUpdate = True

        if isinstance(entry, InternalLine) and entry.tag == "probe":
            self.probed()
        elif not (isinstance(entry, InternalLine) and entry.tag == "status"):
            if not self.autoPosition:  # not a report on its own
                self.master.log.put((self.master.MSG_RECEIVE, line))
        else:
            self.setState(sline)

    def workOffset(self, line):
        machine = self.machinePosition(line)
        if machine is None:
            return  # Marlin: no machine position, no work offset known
        work = dict(AXISPAT.findall(line.split("Count")[0]))
        for axis in "xyz":
            value = work.get(axis.upper())
            if value is None:
                continue
            CNC.vars[f"wco{axis}"] = machine[axis] - float(value)
            CNC.vars[f"w{axis}"] = (CNC.vars[f"m{axis}"]
                                    - CNC.vars[f"wco{axis}"])
        self.master._posUpdate = True

    def probed(self):
        if self._probeFailed:
            self._probeFailed = False
            return
        CNC.vars["prbx"] = CNC.vars["mx"]
        CNC.vars["prby"] = CNC.vars["my"]
        CNC.vars["prbz"] = CNC.vars["mz"]
        CNC.vars["PRB"] = [CNC.vars["prbx"], CNC.vars["prby"],
                           CNC.vars["prbz"]]
        self.master.gcode.probe.add(
            CNC.vars["wx"], CNC.vars["wy"], CNC.vars["wz"])
        self.master._probeUpdate = True

    # Reply to M115, or to M409 for RRF
    def firmwareInfo(self, line):
        self.master.log.put((self.master.MSG_RECEIVE, line))
        m = re.search(r"FIRMWARE_NAME:\s*(.*?)\s*(?:SOURCE_CODE_URL|"
                      r"FIRMWARE_VERSION|PROTOCOL_VERSION|$)", line)
        if m:
            CNC.vars["version"] = m.group(1)

    # A line not handled by parseLine(), True if parsed
    def parseOther(self, line, cline, sline):
        return False

    def isError(self, line):
        return line.startswith(("Error:", "!!"))

    def parseLine(self, line, cline, sline):
        if not line:
            return True
        if self._held is not None:
            self.heldPosition(line, sline)
        if line == "ok" or line.startswith("ok "):
            self.ack(line, cline, sline)
        elif self.isError(line):
            self.error(line, sline)
        elif POSITIONPAT.match(line):
            self.position(line, sline)
        elif "FIRMWARE_NAME:" in line:
            self.firmwareInfo(line)
        elif self.parseOther(line, cline, sline):
            pass
        else:
            # Not parsed: the Sender logs it
            return False
        return True
