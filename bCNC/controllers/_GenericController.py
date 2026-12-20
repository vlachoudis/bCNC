# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2014-2017 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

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
    master.cycleStart()         cycle start button of the machine pressed

Sending:
    master.serial_write(data)   bytes at once (realtime commands)
    master.sendInternal(line, tag=)     a line of the plugin, its ok is not
                                the one of a line of the program
    master.sendGCode(line)      a G-code line (no python, no commands)

Read only: master.sline (lines sent waiting for their ok), master.running
(a job runs), master.sio_wait (the program waits for the end of the moves),
master._toolChange. Refresh of the GUI: master._posUpdate, _gUpdate,
_probeUpdate. A reset written by the plugin sets master._reset (the lines
sent are lost).

The Sender calls:
    openSerial(device, baudrate)    connect
    initController()                once connected
    parseLine(line)                 each line received
    allDone(state), toolChangeStart()   see below
    rx_buffer_size, splitLine(), blocksReceive(), gcode_case,
    has_override                    streaming
    consoleCommands                 words of the commands of the controller
    the actions of the GUI below: jog, home, unlock, feedHold, resume,
    softReset, wcsCommand, setTLO, view*, overrideSet, purgeController...

purgeController() (GUI thread) stops the controller and returns the lines
to send once the run ended. It may be a generator waiting without blocking
the GUI, each yield a tick: yield from self.wait(seconds, until)
"""

import re
import socket
import time

from CNC import CNC, MODAL_MODES

import Utils

try:
    import serial
except ImportError:
    serial = None

SERIAL_TIMEOUT = 0.10  # s, of readline()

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
    gcode_case = 0  # lines sent: 1 upper case, -1 lower case, 0 as they are
    has_override = False  # feed override of its own, else F scaled
    consoleCommands = ()  # words of the controller's own commands, sent
    #                       as they are by the terminal and the macros

    def __init__(self, master):
        self.master = master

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

    # ----------------------------------------------------------------------
    # The connection: pyserial or an object like it, with write(bytes),
    # flush(), readline() (b"" after a short timeout), inWaiting() and
    # close(). A controller reached otherwise (websocket, python API)
    # returns its own.
    # ----------------------------------------------------------------------
    def openSerial(self, device, baudrate):
        port = serial.serial_for_url(
            device.replace("\\", "\\\\"),  # Escape for windows
            baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=SERIAL_TIMEOUT,
            xonxoff=False,
            rtscts=False,
        )
        # socket:// or rfc2217://: send the short lines at once, without
        # waiting for the ack of the previous one (Nagle) #1629
        sock = getattr(port, "_socket", None)
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # Toggle DTR to reset Arduino, toss what was received before
        try:
            port.setDTR(0)
        except OSError:
            pass
        time.sleep(1)
        port.flushInput()
        try:
            port.setDTR(1)
        except OSError:
            pass
        time.sleep(1)
        return port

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

    # In a purge: wait the seconds, or until the condition is true
    @staticmethod
    def wait(seconds, until=lambda: False):
        end = time.time() + seconds
        while time.time() < end and not until():
            yield

    # Lines to send first after the reset of the purge
    def purgeControllerExtra(self):
        return []

    def overrideSet(self):
        pass

    # ----------------------------------------------------------------------
    def softReset(self):
        if self.master.serial:
            try:
                self.master.serial_write(b"\030")
                self.master._reset = True  # the lines sent are lost
            except Exception:
                pass

    # ----------------------------------------------------------------------
    def unlock(self):
        self.master.sendGCode("$X")

    # ----------------------------------------------------------------------
    def home(self):
        self.master.sendGCode("$H")

    def viewStatusReport(self):
        if self.master.serial is None:
            return
        self.master.serial_write(b"?")
        self.master.sio_status = True

    def viewParameters(self):
        self.master.sendGCode("$#")

    def viewState(self):  # Maybe rename to viewParserState() ???
        query = self.stateQuery()
        if query:
            self.master.sendGCode(query)

    # The line asking the modes, feed, spindle... (%state), None if none
    def stateQuery(self):
        return "$G"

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
    # The line setting the work offset of WCS[p] (G54...), pos: {"X": 1.0}
    def wcsCommand(self, p, pos):
        cmd = {6: "G28.1", 7: "G30.1", 8: "G92"}.get(
            p, f"{self.units()}G10L20P{p + 1}")
        return cmd + "".join(CNC.fmt(k, v) for k, v in pos.items())

    # ----------------------------------------------------------------------
    def _serialRealtime(self, data):
        try:
            self.master.serial_write(data)
            self.master.serial.flush()
        except Exception:
            pass

    # ----------------------------------------------------------------------
    def feedHold(self):
        self._serialRealtime(b"!")

    def resume(self):
        self._serialRealtime(b"~")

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
    # Stop: drop what the controller has in its buffers, unfortunately GRBL
    # needs a reset for it. Returns the lines to send once the run ended:
    # the modes the reset forgot.
    # ---------------------------------------------------------------------
    def purgeController(self):
        self.master.serial_write(b"!")
        self.master.serial.flush()
        # A reset before the hold has stopped the motion is ALARM:3, the
        # modes restored below are then refused (error:9)
        yield from self.wait(1)
        yield from self.wait(10, lambda: CNC.vars["state"] not in (
            "Run", "Jog", "Hold:1"))
        # Grbl 0.9 reports Hold also while decelerating: until it stands
        pos = None
        for _i in range(20):
            now = tuple(CNC.vars["m" + a] for a in "xyz")
            if CNC.vars["state"] != "Hold" or pos == now:
                break
            pos = now
            yield from self.wait(0.5)
        G = self.restoreModes()  # remember $G
        TLO = CNC.vars["TLO"]
        # The reset clears G92: set again the work position it gave
        g92 = any(float(v) for v in CNC.vars.get("G92") or ())
        w = CNC.vars["wx"], CNC.vars["wy"], CNC.vars["wz"]
        self.master.softReset(False)  # reset controller
        yield from self.wait(1)  # the lines sent before its end are lost
        lines = self.purgeControllerExtra()
        if G:
            lines.append(G)  # restore $G
        # TLO and position as reported, in mm, not in the units of $G
        lines.append(f"G21G43.1Z{TLO}")  # restore TLO
        if g92:
            lines.append("G21G92X%gY%gZ%g" % w)
        if G:
            lines.append(G)  # its units again
        return lines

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
                self.master.controllerSet(  # FluidNC is Grbl 4.1
                    "GRBL0" if CNC.vars["version"][0] == "0" else "GRBL1")

        else:
            # We return false in order to tell that we can't parse this line
            # Sender will log the line in such case
            return False

        # Parsing successful
        return True
