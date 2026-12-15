"""Base of the controller plugins: every module of this package with a
Controller class is a controller (see Sender.controllerLoad).

A plugin translates between bCNC and the protocol of one controller. It
writes what it receives to CNC.vars and reports to the Sender (master),
it never changes the state of the Sender itself.

Reports, called from parseLine() (serial thread):
    master.status(state)        each status report, after the position
                                (CNC.vars) is written: "Idle", "Run",
                                "Hold:0", "Tool" (waits for a manual tool
                                change), "Alarm"...
    master.ack(line)            the ok of the oldest line sent (sline[0]),
                                returns it
    master.error(line, failed, alarm)   error or alarm, for the line failed
    master.controllerReset()    the controller (re)started
    master.probed(x, y, z)      a probe point, machine coordinates

Sending:
    master.serial_write(data)   bytes at once (realtime commands)
    master.sendInternal(line, tag=)     a line of the plugin, its ok is not
                                the one of a line of the program
    master.sendGCode(line)      a line, as typed by the user

Read only: master.sline (lines sent waiting for their ok), master.running
(a job runs), master.sio_wait (the program waits for the end of the moves),
master._toolChange. Refresh of the GUI: master._posUpdate, _gUpdate,
_probeUpdate.

The Sender calls parseLine(line), allDone(state), toolChangeStart(), the
streaming hooks (rx_buffer_size, splitLine, blocksReceive, gcode_case,
has_override) and the actions of the GUI below (jog, home, feedHold...).
"""

import re
import time

from CNC import CNC, MODAL_MODES, WCS

import Utils

# GRBLv1
SPLITPAT = re.compile(r"[:,]")

# GRBLv0: <Idle,MPos:x,y,z,WPos:x,y,z,...> ($10 may leave out either one)
_XYZ = r"([+\-]?\d*\.\d*),([+\-]?\d*\.\d*),([+\-]?\d*\.\d*)(?:,[+\-]?\d*\.\d*){0,3}"
STATUSPAT = re.compile(
    rf"^<(\w*?)(?:,MPos:{_XYZ})?(?:,WPos:{_XYZ})?(?:,.*)?>$"
)
POSPAT = re.compile(
    r"^\[(...):([+\-]?\d*\.\d*),([+\-]?\d*\.\d*),([+\-]?\d*\.\d*)(?:,[+\-]?\d*\.\d*)?(?:,[+\-]?\d*\.\d*)?(?:,[+\-]?\d*\.\d*)?(:(\d*))?\]$"
)
# FIXME: add example for strings this regexes shall convert

TLOPAT = re.compile(r"^\[(...):([+\-]?\d*\.\d*)\]$")
DOLLARPAT = re.compile(r"^\[G\d* .*\]$")

# States of a status report still executing the lines sent
BUSY = ("Run", "Jog", "Hold", "Tool", "Home", "Door")

# Only used in this file
VARPAT = re.compile(r"^\$(\d+)=(\d*\.?\d*) *\(?.*")


# A line the controller plugin sends on its own (status query, M400...),
# see Sender.sendInternal(). Its ok is not a line of the program or of the
# user. tag tells the plugin what the line was for. program: sent for a
# line of the program (see splitLine), dropped with it on a stop.
class InternalLine(str):
    def __new__(cls, text, tag=None, program=False):
        line = super().__new__(cls, text)
        line.tag = tag
        line.program = program
        return line


class _GenericController:
    # Bytes of lines sent and not acknowledged the controller can hold
    rx_buffer_size = 128

    # Class attributes, not set in __init__: the plugins don't call it

    def test(self):
        print("test supergen")

    # Lines to send for one line of the program or of the user. The one
    # that is a plain str is counted as that line, the others must be
    # InternalLine. E.g. Marlin executes a single command per line.
    def splitLine(self, line):
        return [line]

    # The controller can't receive while it executes the line: nothing
    # more is sent until its ok (GRBL writing the EEPROM)
    def blocksReceive(self, line):
        return False

    # All the lines sent are executed (the end of %wait), from the main
    # state of a status report (Hold of Hold:0)
    def allDone(self, state):
        return not self.master.sline and state not in BUSY

    # The controller reported the state Tool: it waits for a manual tool
    # change, then a cycle start
    def toolChangeStart(self):
        pass

    def initController(self):
        text = Utils.getStr("CNC","init")
        if text:
            # Deal with a device in feedhold from prior session
            self.master.serial_write("%~\n")
            time.sleep(1)
            # And write out the firmware config
            self.master.serial_write(text)

    def setTLO(self, tlo):
        self.master.sendGCode(f"{self.units()}G43.1Z{tlo}")

    def executeCommand(self, oline, line, cmd):
        return False

    def hardResetPre(self):
        pass

    def hardResetAfter(self):
        pass

    def viewStartup(self):
        pass

    def checkGcode(self):
        pass

    def viewSettings(self):
        pass

    def grblRestoreSettings(self):
        pass

    def grblRestoreWCS(self):
        pass

    def grblRestoreAll(self):
        pass

    def purgeControllerExtra(self):
        pass

    def overrideSet(self):
        pass

    def hardReset(self):
        self.master.busy()
        if self.master.serial is not None:
            self.hardResetPre()
            self.master.openClose()
            self.hardResetAfter()
        self.master.openClose()
        self.master.stopProbe()
        self.master._alarm = False
        CNC.vars["_OvChanged"] = True  # force a feed change if any
        self.master.notBusy()

    # ----------------------------------------------------------------------
    def softReset(self, clearAlarm=True):
        if self.master.serial:
            try:
                self.master.serial_write(b"\030")
                self.master._reset = True
            except Exception:
                pass
        self.master.stopProbe()
        if clearAlarm:
            self.master._alarm = False
        CNC.vars["_OvChanged"] = True  # force a feed change if any

    # ----------------------------------------------------------------------
    def unlock(self, clearAlarm=True):
        if clearAlarm:
            self.master._alarm = False
        self.master.sendGCode("$X")

    # ----------------------------------------------------------------------
    def home(self, event=None):
        self.master._alarm = False
        self.master.sendGCode("$H")

    def viewStatusReport(self):
        if self.master.serial is None:
            return
        self.master.serial_write(b"?")
        self.master.sio_status = True

    def viewParameters(self):
        self.master.sendGCode("$#")

    def viewState(self):  # Maybe rename to viewParserState() ???
        self.master.sendGCode("$G")

    # ----------------------------------------------------------------------
    # The units of bCNC for the moves of the user: the controller may be in
    # the other ones, of a program or a startup block (#1812)
    @staticmethod
    def units():
        return "G20" if CNC.inch else "G21"

    # ----------------------------------------------------------------------
    def jog(self, direction):
        self.master.sendGCode(f"G91{self.units()}G0{direction}")
        self.master.sendGCode("G90")

    # Stop the jogging of a key held down, see Application.jogKey(). None:
    # no jog cancel, the controller ends the jogs it has planned
    jogStop = None

    # ----------------------------------------------------------------------
    def goto(self, x=None, y=None, z=None, a=None, b=None, c=None):
        cmd = f"G90{self.units()}G0"
        if x is not None:
            cmd += f"X{x:g}"
        if y is not None:
            cmd += f"Y{y:g}"
        if z is not None:
            cmd += f"Z{z:g}"
        if a is not None:
            cmd += f"A{a:g}"
        if b is not None:
            cmd += f"B{b:g}"
        if c is not None:
            cmd += f"C{c:g}"
        self.master.sendGCode(f"{cmd}")

    # ----------------------------------------------------------------------
    def _wcsSet(self, x, y, z, a=None, b=None, c=None):
        p = WCS.index(CNC.vars["WCS"])
        if p < 6:
            cmd = f"{self.units()}G10L20P{p + 1}"
        elif p == 6:
            cmd = "G28.1"
        elif p == 7:
            cmd = "G30.1"
        elif p == 8:
            cmd = "G92"

        pos = ""
        if x is not None and abs(float(x)) < 10000.0:
            pos += CNC.fmt("X", float(x))
        if y is not None and abs(float(y)) < 10000.0:
            pos += CNC.fmt("Y", float(y))
        if z is not None and abs(float(z)) < 10000.0:
            pos += CNC.fmt("Z", float(z))
        if a is not None and abs(float(a)) < 10000.0:
            pos += CNC.fmt("A", float(a))
        if b is not None and abs(float(b)) < 10000.0:
            pos += CNC.fmt("B", float(b))
        if c is not None and abs(float(c)) < 10000.0:
            pos += CNC.fmt("C", float(c))
        cmd += pos
        self.master.sendGCode(cmd)
        self.viewParameters()
        self.master.event_generate(
            "<<Status>>",
            data=(_("Set workspace {} to {}").format(WCS[p], pos))
        )
        self.master.event_generate("<<CanvasFocus>>")

    # ----------------------------------------------------------------------
    def _serialRealtime(self, data):
        if self.master.serial is None:
            return False
        try:
            self.master.serial_write(data)
            self.master.serial.flush()
            return True
        except Exception:
            return False

    # ----------------------------------------------------------------------
    def feedHold(self, event=None):
        if event is not None and not self.master.acceptKey(True):
            return
        if not self._serialRealtime(b"!"):
            return
        self.master._pause = True

    # ----------------------------------------------------------------------
    def resume(self, event=None):
        if event is not None and not self.master.acceptKey(True):
            return
        if not self._serialRealtime(b"~"):
            return
        self.master._msg = None
        self.master._alarm = False
        self.master._pause = False

    # ----------------------------------------------------------------------
    # G modes from $G to send again after the reset of purgeController().
    # Not the motion mode: after the reset the feed is 0, so an explicit
    # G1/G2/G3/G38.x fails with error:22 and the controller rejects the
    # whole line, WCS and units included (#1208). Not G43.1 either, TLO
    # is restored on its own.
    # ----------------------------------------------------------------------
    RESTORE_MODES = ("WCS", "plane", "units", "distance", "feedmode")

    def restoreModes(self):
        return " ".join(
            g for g in CNC.vars["G"]
            if MODAL_MODES.get(g) in self.RESTORE_MODES
        )

    # ----------------------------------------------------------------------
    # Purge the buffer of the controller. Unfortunately we have to perform
    # a reset to clear the buffer of the controller
    # ---------------------------------------------------------------------
    def purgeController(self):
        self.master.serial_write(b"!")
        self.master.serial.flush()
        time.sleep(1)
        # A reset before the hold has stopped the motion is ALARM:3, the
        # modes restored below are then refused (error:9)
        t = time.time()
        while (CNC.vars["state"] in ("Run", "Jog", "Hold:1")
               and time.time() - t < 10):
            time.sleep(0.1)
        G = self.restoreModes()  # remember $G
        TLO = CNC.vars["TLO"]
        # The reset clears G92: set again the work position it gave
        g92 = any(float(v) for v in CNC.vars.get("G92") or ())
        w = CNC.vars["wx"], CNC.vars["wy"], CNC.vars["wz"]
        self.softReset(False)  # reset controller
        self.purgeControllerExtra()
        self.master.runEnded()
        self.master.stopProbe()
        if G:
            self.master.sendGCode(G)  # restore $G
        # TLO and position as reported, in mm, not in the units of $G
        self.master.sendGCode(f"G21G43.1Z{TLO}")  # restore TLO
        if g92:
            self.master.sendGCode("G21G92X%gY%gZ%g" % w)
        if G:
            self.master.sendGCode(G)  # its units again
        self.viewState()
        self.viewParameters()

    # ----------------------------------------------------------------------
    # [...] of GRBL 0.9 (and Smoothie): $# ([G54:x,y,z], [PRB:x,y,z:1]...),
    # [TLO:z], $G
    # ----------------------------------------------------------------------
    def parseBracketSquare(self, line):
        try:
            pat = POSPAT.match(line)
            if pat:
                values = [float(v) for v in pat.group(2, 3, 4)]
                # [PRB:x,y,z:0] is the stale position of a failed probe
                if pat.group(1) == "PRB" and pat.group(6) != "0":
                    self.master.probed(*values)
                CNC.vars[pat.group(1)] = values
            else:
                pat = TLOPAT.match(line)
                if pat:
                    CNC.vars[pat.group(1)] = pat.group(2)
                    self.master._probeUpdate = True
                elif DOLLARPAT.match(line):
                    CNC.vars["G"] = line[1:-1].split()
                    CNC.updateG()
                    self.master._gUpdate = True
        except (ValueError, IndexError):
            return False
        return True

    # ----------------------------------------------------------------------
    def parseLine(self, line):
        if not line:
            return True

        elif line[0] == "<":
            if not self.master.sio_status:
                self.master.log.put((self.master.MSG_RECEIVE, line))
            else:
                self.parseBracketAngle(line)

        elif line[0] == "[":
            self.master.log.put((self.master.MSG_RECEIVE, line))
            if not self.parseBracketSquare(line):
                CNC.vars["state"] = f"Garbage receive: {line}"

        elif line[0] == ">":
            # A startup block ($N) run after a reset, ">G20:ok": its ok
            # answers no line that bCNC sent
            self.master.log.put((
                self.master.MSG_ERROR if "error:" in line
                else self.master.MSG_RECEIVE, line))

        elif "error:" in line or "ALARM:" in line:
            self.master.error(line, self.master.ack(), "ALARM:" in line)

        elif line.find("ok") >= 0:
            self.master.ack(line)

        elif line[0] == "$":
            self.master.log.put((self.master.MSG_RECEIVE, line))
            pat = VARPAT.match(line)
            if pat:
                CNC.vars[f"grbl_{pat.group(1)}"] = pat.group(2)

        elif line[:4] == "Grbl" or line[:13] == "CarbideMotion":
            self.master.log.put((self.master.MSG_RECEIVE, line))
            self.master.controllerReset()
            CNC.vars["version"] = line.split()[1]
            # Detect controller (skip banners without version number,
            # e.g. "Grbl for ARM32 ...")
            if (self.master.controller in ("GRBL0", "GRBL1")
                    and CNC.vars["version"][:1].isdigit()):
                self.master.controllerSet(
                    "GRBL%d" % (int(CNC.vars["version"][0])))

        else:
            # We return false in order to tell that we can't parse this line
            # Sender will log the line in such case
            return False

        # Parsing successful
        return True
