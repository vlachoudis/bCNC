# Marlin motion controller plugin
#
# Marlin executes one command per line: the lines with several are split
# (splitLine), e.g. "G91 G38.2 Z-10" is sent as "G91" and "G38.2 Z-10".
#
# Works best with these options in Configuration_adv.h:
#   EMERGENCY_PARSER            M410 (stop) acts at once, not after the
#                               lines sent before it
#   REALTIME_REPORTING_COMMANDS P000/R000: feed hold and resume. Without
#                               it bCNC stops sending, the moves already
#                               planned are still done
#   G38_PROBE_TARGET            probing (G38.2, G38.3)
#   CNC_COORDINATE_SYSTEMS      G54..G59
#   AUTO_REPORT_POSITION        the position every second while moving
#   AUTO_REPORT_REAL_POSITION   (M154): M114 is answered only after the
#                               lines sent before it, and tells the end of
#                               the moves planned, not where the tool is.
#                               With M154 only its position is shown.
# The position shown is the work position, the machine position is not
# reported.
#
# Marlin bug: Stop during an arc (G2/G3) stops it, but a second later the
# rest of the arc and the lines after it are done anyway.
#
# Prusa-Firmware-Buddy (MK4, XL, MINI...) is Marlin with differences:
# - M410 stops the planner for good (until a reset): all the moves after
#   it are discarded. Stop only stops sending there.

import re

from ._GenericController import InternalLine
from ._GenericMarlin import PROBEPAT, _GenericMarlin
from CNC import CNC

WORDPAT = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
# Commands with a text argument, never split
TEXTPAT = re.compile(r"^M(?:117|118|23|28|30|32|33|928)(?!\d)")


class Controller(_GenericMarlin):
    # Room in the 128 bytes of the serial buffer of an AVR for the urgent
    # lines (P000, M410...) written whatever the buffer is
    rx_buffer_size = 100

    def __init__(self, master):
        super().__init__(master)
        self.caps = {}
        self.buddy = False  # Prusa-Firmware-Buddy
        self.p000 = True  # not "Unknown command" (not in the M115 report)

    # By the name: nothing in the M115 report tells how M410 acts. The
    # planner of Buddy (PreciseStepping) drains until resume_queuing(),
    # called only by the printer itself; upstream Marlin drops the moves
    # for a second in every configuration.
    def firmwareInfo(self, line):
        super().firmwareInfo(line)
        self.buddy = "FIRMWARE_NAME:Prusa-Firmware-Buddy" in line

    # ----------------------------------------------------------------------
    # One command per line. The last part is the line counted, the others
    # are sent before it. A probe is followed by M114 for its position.
    # ----------------------------------------------------------------------
    def splitLine(self, line):
        code = line.split(";")[0].strip().upper()
        groups = []
        moved = False  # a command moved before its parameters
        if code and '"' not in code and not TEXTPAT.match(code):
            words = WORDPAT.findall(code)
            if "".join(a + b for a, b in words) == code.replace(" ", ""):
                for letter, number in words:
                    word = letter + number
                    if not groups:
                        groups.append([word])
                        continue
                    group = groups[-1]
                    if letter not in "GM" or group[-1] == "G53":
                        group.append(word)  # a parameter, or after G53
                    elif any(w[0] in "GM" for w in group):
                        groups.append([word])  # a new command
                    else:
                        # Command after its parameters (F100 G1 X1): first,
                        # after the line number
                        group.insert(1 if group[0][0] == "N" else 0, word)
                        moved = True
        if len(groups) < 2 and not moved:
            parts = [line]
        else:
            parts = [InternalLine(" ".join(g) + "\n", "part", True)
                     for g in groups[:-1]]
            parts.append(" ".join(groups[-1]) + "\n")
        lines = []
        for part in parts:
            lines.append(part)
            if PROBEPAT.search(part):
                lines.append(InternalLine("M114\n", "probe", True))
        return lines

    # ----------------------------------------------------------------------
    # Capability reported by M115, None if not reported at all
    def cap(self, name):
        if not self.caps:
            return None
        return self.caps.get(name, False)

    # P000/R000 of REALTIME_REPORTING_COMMANDS act only through the
    # emergency parser, without it they are lines doing nothing
    def realtime(self):
        return self.cap("EMERGENCY_PARSER") is not False and self.p000

    def feedHold(self, event=None):
        if event is not None and not self.master.acceptKey(True):
            return
        if self.realtime():
            self.master.sendInternal("P000", urgent=True)
        super().feedHold()

    def resume(self, event=None):
        if event is not None and not self.master.acceptKey(True):
            return
        if self.realtime():
            self.master.sendInternal("R000", urgent=True)
        super().resume()

    # Stop: M410 drops the planned moves, and the moves planned in the next
    # second: the lines still in the buffers, but also the first ones of a
    # program started right after. The dwell holds them until then.
    #
    # Marlin bug: an arc (G2/G3) being planned when M410 of the emergency
    # parser comes is still planned after that second, from where it
    # stopped, and the lines after it are done too.
    def purgeController(self):
        if self.buddy:
            # Stop sending only: M410 would leave Prusa's planner discarding
            # every move until the printer is reset
            if self.master.running:
                self.master.log.put((
                    self.master.MSG_RECEIVE,
                    _("Stopped sending. Prusa firmware: the moves already "
                      "queued in the printer are still done")))
            super().purgeController()
            return
        self.master.sendInternal("M410", urgent=True)
        if self._hold and self.realtime():
            # Steppers paused by P000 stay paused after M410
            self.master.sendInternal("R000", urgent=True)
        self.master.sendInternal("G4 P1100", tag="stop")
        # Spindle off, unless M115 told there is none (a printer)
        if self.cap("SPINDLE") is not False or self.cap("LASER"):
            self.master.sendInternal("M5", tag="stop")
        # The position: M114 told where the moves dropped would have ended
        self.master.sendInternal(self.statusQuery(), tag="status")
        self._statusPending = True
        super().purgeController()

    def unlock(self, clearAlarm=True):
        super().unlock(clearAlarm)
        # Restart after being stopped. S: without the "Resend:" and its
        # second ok (and the flush of the queue). M999 R resets a Prusa.
        self.master.sendGCode("M999 S")

    # ----------------------------------------------------------------------
    # Work offset: G92 (G10 is the retract of the filament in Marlin)
    # ----------------------------------------------------------------------
    def _wcsSet(self, x, y, z, a=None, b=None, c=None):
        pos = ""
        for letter, value in zip("XYZABC", (x, y, z, a, b, c)):
            if value is not None and abs(float(value)) < 10000.0:
                pos += CNC.fmt(letter, float(value))
        self.master.sendGCode("G92" + pos)
        self.master.event_generate(
            "<<Status>>",
            data=_("Set workspace {} to {}").format(CNC.vars["WCS"], pos))
        self.master.event_generate("<<CanvasFocus>>")

    # ----------------------------------------------------------------------
    def isError(self, line):
        return (super().isError(line)
                or line.startswith("echo:Unknown command"))

    def error(self, line, sline):
        entry = sline[0] if sline else None
        if (isinstance(entry, InternalLine)
                and entry.strip() in ("P000", "R000")):
            # Without REALTIME_REPORTING_COMMANDS
            self.p000 = False
        super().error(line, sline)

    def parseOther(self, line, cline, sline):
        if line == "start":
            # Marlin (re)started: what was sent is lost
            self.master.log.put((self.master.MSG_RECEIVE, line))
            self.master._stop = True
            self.master.abort()
            del cline[:]
            del sline[:]
            self.resetState()
            self.master.sendInternal("M115", tag="info")
            return True
        if line.startswith(("echo:busy:", "busy:")) or line == "wait":
            return True  # keepalive of Marlin
        if line.startswith("Cap:"):
            name, _sep, value = line[4:].partition(":")
            self.caps[name] = value.strip() == "1"
            if name == "EMERGENCY_PARSER" and not self.caps[name]:
                self.master.log.put((
                    self.master.MSG_RECEIVE,
                    _("Marlin without EMERGENCY_PARSER: stop and feed hold "
                      "act after the lines sent before them")))
            elif name == "AUTOREPORT_POS" and self.caps[name]:
                self.autoPosition = True
                self.master.sendInternal("M154 S1", tag="info")
        return False  # logged by the Sender
