# $Id: bCNC.py,v 1.6 2014/10/15 15:04:48 bnv Exp bnv $
#
# Author: Vasilis Vlachoudis
#  Email: vvlachoudis@gmail.com
#   Date: 17-Jun-2015

import os
import re
import socket
import sys
import threading
import time
import traceback
import webbrowser
from collections import deque
from datetime import datetime
from queue import (
    Empty,
    Queue,
)

import controllers
from controllers._GenericController import InternalLine
import Pendant
import Utils
import rexx
from CNC import CNC, MODAL_MODES, MSG, PARENPAT, UPDATE, WAIT
from discover import submodules
from GCode import GCode
import fileformats

__author__ = "Vasilis Vlachoudis"
__email__ = "vvlachoudis@gmail.com"

try:
    import serial
except ImportError:
    serial = None

WIKI = "https://github.com/vlachoudis/bCNC/wiki"

SERIAL_POLL = 0.125  # s
SERIAL_TIMEOUT = 0.10  # s
G_POLL = 10  # s
NO_REPLY = 5  # s without anything received to a status poll

GPAT = re.compile(r"[A-Za-z]\s*[-+]?\d+.*")
FEEDPAT = re.compile(r"[fF]\s*(\d+\.?\d*|\.\d+)")
MODEPAT = re.compile(r"([GgMm])0*(\d+(?:\.\d+)?)")  # G01 -> G1

CONNECTED = "Connected"
NOT_CONNECTED = "Not connected"
NOT_RESPONDING = "Not responding"  # shown instead of the state (#710)

STATECOLORDEF = "LightYellow"  # Default color for unknown types?
STATECOLOR = {
    "Idle": "Yellow",
    "Run": "LightGreen",
    "Alarm": "Red",
    "Jog": "Green",
    "Home": "Green",
    "Check": "Magenta2",
    "Sleep": "LightBlue",
    "Hold": "Orange",
    "Hold:0": "Orange",
    "Hold:1": "OrangeRed",
    "Queue": "OrangeRed",
    "Tool": "Orange",
    "Door": "Red",
    "Door:0": "OrangeRed",
    "Door:1": "Red",
    "Door:2": "Red",
    "Door:3": "OrangeRed",
    CONNECTED: "Yellow",
    NOT_CONNECTED: "OrangeRed",
    NOT_RESPONDING: "OrangeRed",
}


# =============================================================================
# Sender side of the grblHAL manual tool change protocol (#1602). On M6
# grblHAL reports the Tool state and suspends its input. The acknowledge
# (0xA3) puts the lines received after M6 aside and lets the commands of the
# user in (jog, touch off, $TPW), other moves are refused with error:40. The
# cycle start ends it and the lines put aside are executed.
# Used by the serialIO thread only.
# =============================================================================
class ToolChange:
    def __init__(self, sender):
        self.sender = sender
        self.reset()

    def reset(self):
        self.active = False  # acknowledged: only commands of the user are sent
        self.held = None  # line of the program fetched, not sent yet
        self.heldBytes = 0  # bytes of sent lines the controller keeps aside
        self.msgBefore = None  # message shown before, e.g. %msg of a program

    # Acknowledge the tool change and hold the program
    # Return what to send now: nothing
    def start(self, tosend, cline):
        sender = self.sender
        self.active = True
        self.held = tosend
        self.heldBytes = sum(cline)
        sender.mcontrol.toolChangeAck()
        msg = _("Tool change: touch off, then Start")
        self.msgBefore = sender._msg
        if sender._msg is None:
            sender._msg = msg
        sender.log.put((sender.MSG_RECEIVE, msg))
        return None

    # Tool change done, drop a command of the user not sent yet
    # Return what to send now: the line of the program held
    def end(self, tosend, cline, sline):
        sender = self.sender
        if tosend is not None:
            sender.log.put((sender.MSG_ERROR,
                            _("Not sent after the tool change: {}")
                            .format(tosend.strip())))
            if cline:  # counted when it was fetched
                cline.pop()
            if sline:
                sline.pop()
        sender.emptyQueue(sender.toolQueue)
        if sender._msg != self.msgBefore:  # shown during the tool change
            sender._msg = None
        held = self.held
        self.reset()
        return held

    # A stop resets the controller: it forgets the tool change and the lines
    # it kept aside, continue with nothing
    def stop(self):
        self.sender._toolChange = False
        self.sender.emptyQueue(self.sender.toolQueue)
        self.reset()


# =============================================================================
# bCNC Sender class
# =============================================================================
class Sender:
    # Messages types for log Queue
    MSG_BUFFER = 0  # write to buffer one command
    MSG_SEND = 1  # send message
    MSG_RECEIVE = 2  # receive message from controller
    # ok response from controller, move top most command to terminal
    MSG_OK = 3
    MSG_ERROR = 4  # error message or exception
    MSG_RUNEND = 5  # run ended
    MSG_CLEAR = 6  # clear buffer

    def __init__(self):
        # Global variables
        self.history = []
        self._historyPos = None
        # CLI command registry: NAME -> (handler, minlen|None)
        self.commands = {}

        self.controllers = {}
        self.controllerLoad()
        self.controllerSet("GRBL1")

        CNC.loadConfig(Utils.config)
        self.gcode = GCode()
        self.cnc = self.gcode.cnc

        self.log = Queue()  # Log queue returned from GRBL
        self.queue = Queue()  # Command queue to be send to GRBL
        self.pendant = Queue()  # Command queue to be executed from Pendant
        # Commands of the user during a manual tool change (#1602)
        self.toolQueue = Queue()
        self.sline = []  # lines sent, waiting for their ok (serialIO)
        # Lines of the controller plugin, see sendInternal()
        self.internal = deque()
        self.urgent = deque()
        self.serial = None
        self.thread = None

        self._posUpdate = False  # Update position
        self._noReply = False  # status polled, nothing received (#710)
        self._probeUpdate = False  # Update probe
        self._gUpdate = False  # Update $G
        self._update = None  # Generic update
        self._cycleStartRun = False  # Request <<Run>> from main thread
        self._jobDonePending = False  # Request jobDone from main thread

        self.running = False
        self.runningPrev = None
        self.cleanAfter = False
        self._runLines = 0
        self._quit = 0  # Quit counter to exit program
        self._stop = False  # Raise to stop current run
        self._reset = False  # Raise after a reset: nothing waits for an ok
        self._pause = False  # machine is on Hold
        # Controller is in the grblHAL Tool state of a manual tool change
        self._toolChange = False
        self._alarm = True  # Display alarm message if true
        self._msg = None
        self._sumcline = 0
        self._lastFeed = 0  # F of the program, without the override

        self._onStart = ""
        self._onStop = ""

    # ----------------------------------------------------------------------
    def controllerLoad(self):
        # Every module of the controllers package is a controller
        for name, module in submodules(controllers, Utils.addException):
            try:
                self.controllers[name] = module.Controller(self)
            except Exception:  # no Controller, or a bug in it
                Utils.addException()

    # ----------------------------------------------------------------------
    def controllerList(self):
        return sorted(self.controllers.keys())

    # ----------------------------------------------------------------------
    def controllerSet(self, ctl):
        if ctl in self.controllers.keys():
            self.controller = ctl
            CNC.vars["controller"] = ctl
            self.mcontrol = self.controllers[ctl]

    # ----------------------------------------------------------------------
    def quit(self, event=None):
        self.saveConfig()
        Pendant.stop()

    # ----------------------------------------------------------------------
    def loadConfig(self):
        self.controllerSet(Utils.getStr("Connection", "controller"))
        Pendant.port = Utils.getInt("Connection", "pendantport", Pendant.port)
        self.loadHistory()

    # ----------------------------------------------------------------------
    def saveConfig(self):
        self.saveHistory()

    # ----------------------------------------------------------------------
    def loadHistory(self):
        try:
            f = open(Utils.hisFile)
        except Exception:
            return
        self.history = [x.strip() for x in f]
        f.close()

    # ----------------------------------------------------------------------
    def saveHistory(self):
        try:
            f = open(Utils.hisFile, "w")
        except Exception:
            return
        f.write("\n".join(self.history))
        f.close()

    # ----------------------------------------------------------------------
    # Evaluate a line for possible expressions
    # can return a python exception, needs to be caught
    # ----------------------------------------------------------------------
    def evaluate(self, line):
        return self.gcode.evaluate(CNC.compileLine(line, True), self)

    # ----------------------------------------------------------------------
    # Execute a line as gcode if pattern matches
    # @return True on success
    #         False otherwise
    # ----------------------------------------------------------------------
    def executeGcode(self, line):
        if (
            isinstance(line, tuple)
            or line[0] in ("$", "!", "~", "?", "(", "@", "{")
            or GPAT.match(line)
        ):
            self.sendGCode(line)
            return True
        return False

    # ----------------------------------------------------------------------
    # NOTE: must not be named register() — Tk/Misc.register shadows it via MRO
    # ----------------------------------------------------------------------
    def registerCommand(self, name, handler, minlen=None):
        name = name.upper()
        #Check for name conflict
        mine = minlen if minlen is not None else len(name)
        for other, (_, ominlen) in self.commands.items():
            theirs = ominlen if ominlen is not None else len(other)
            shared = 0
            for a, b in zip(name, other):
                if a != b:
                    break
                shared += 1
            if shared >= mine and shared >= theirs:
                print(
                    f"ERROR: command '{name}' conflicts with '{other}'",
                    file=sys.stderr,
                )
                return
        #Actually register
        self.commands[name] = (handler, minlen)

    # ----------------------------------------------------------------------
    def matchCommand(self, cmd):
        hit = self.commands.get(cmd)
        if hit is not None:
            return hit[0]
        for name, (fn, minlen) in self.commands.items():
            if minlen is not None and rexx.abbrev(name, cmd, minlen):
                return fn
        return None

    # ----------------------------------------------------------------------
    # Execute a single command (registry; same system as Application.execute)
    # ----------------------------------------------------------------------
    def executeCommand(self, line):
        if line is None:
            return
        oline = line.strip()
        args = oline.replace(",", " ").split()
        cmd = args[0].upper()
        handler = self.matchCommand(cmd)
        if handler:
            handler(self, args, oline)
            return
        if self.mcontrol.executeCommand(oline, args, cmd):
            return
        return _("unknown command"), _("Invalid command {}").format(oline)

    # ----------------------------------------------------------------------
    def help(self, event=None):
        webbrowser.open(WIKI, new=2)

    # ----------------------------------------------------------------------
    def _saveConfigFile(self, filename=None):
        if filename is None:
            filename = self.gcode.filename
        Utils.setUtf("File", "dir", os.path.dirname(os.path.abspath(filename)))
        Utils.setUtf("File", "file", os.path.basename(filename))
        Utils.setUtf(
            "File", "probe", os.path.basename(self.gcode.probe.filename))

    # ----------------------------------------------------------------------
    # Load a file into editor
    # ----------------------------------------------------------------------
    def load(self, filename):
        """Raises FormatError or OSError when filename cannot be loaded"""
        fmt = fileformats.find(filename)
        if fmt.target == "gcode" and not fmt.native:
            self.gcode.init()
        fmt.load(self.gcode, filename)
        if fmt.target == "gcode":
            self._saveConfigFile(None if fmt.native else filename)
        elif fmt.target == "probe":
            self._saveConfigFile()
        Utils.addRecent(filename)

    # ----------------------------------------------------------------------
    def save(self, filename):
        fmt = fileformats.find(filename, "save")
        if fmt.native:
            if filename is not None:
                self.gcode.filename = filename
                self._saveConfigFile()
            Utils.addRecent(self.gcode.filename)
            return fmt.save(self.gcode, self.gcode.filename)
        result = fmt.save(self.gcode, filename)
        if fmt.target == "probe":
            self._saveConfigFile()
        return result

    # ----------------------------------------------------------------------
    def saveAll(self, event=None):
        if self.gcode.filename:
            self.save(self.gcode.filename)
            if self.gcode.probe.filename:
                self.save(self.gcode.probe.filename)
        return "break"

    # ----------------------------------------------------------------------
    # Serial write
    # ----------------------------------------------------------------------
    def serial_write(self, data):
        if self.serial is None:
            return 0
        if isinstance(data, bytes):
            return self.serial.write(data)
        return self.serial.write(data.encode())

    # ----------------------------------------------------------------------
    # Open serial port
    # ----------------------------------------------------------------------
    def open(self, device, baudrate):
        self.serial = serial.serial_for_url(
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
        sock = getattr(self.serial, "_socket", None)
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # Toggle DTR to reset Arduino
        try:
            self.serial.setDTR(0)
        except OSError:
            pass
        time.sleep(1)
        CNC.vars["state"] = CONNECTED
        CNC.vars["color"] = STATECOLOR[CNC.vars["state"]]
        # toss any data already received, see
        # http://pyserial.sourceforge.net/pyserial_api.html#serial.Serial.flushInput
        self.serial.flushInput()
        try:
            self.serial.setDTR(1)
        except OSError:
            pass
        time.sleep(1)
        self.serial_write("\n\n")
        self.mcontrol.initController()
        self._gcount = 0
        self._alarm = True
        self._toolChange = False
        self.thread = threading.Thread(target=self.serialIO)
        self.thread.start()
        return True

    # ----------------------------------------------------------------------
    # Close serial port
    # ----------------------------------------------------------------------
    def close(self):
        if self.serial is None:
            return
        try:
            self.stopRun()
        except Exception:
            pass
        self._runLines = 0
        self.thread = None
        time.sleep(1)
        try:
            self.serial.close()
        except Exception:
            pass
        self.serial = None
        self.internal.clear()
        self.urgent.clear()
        self._noReply = False
        CNC.vars["state"] = NOT_CONNECTED
        CNC.vars["color"] = STATECOLOR[CNC.vars["state"]]

    # ----------------------------------------------------------------------
    # Send to controller a gcode or command
    # WARNING: it has to be a single line!
    # ----------------------------------------------------------------------
    def sendGCode(self, cmd):
        if self.serial and self._toolChange:
            # Manual tool change: the program waits, the commands of the
            # user (jog, touch off, $TPW) go to the controller before it
            if isinstance(cmd, str):
                self.toolQueue.put(cmd + "\n")
        elif self.serial and not self.running:
            if isinstance(cmd, tuple):
                self.queue.put(cmd)
            else:
                self.queue.put(cmd + "\n")

    # ----------------------------------------------------------------------
    # Send a line of the controller plugin itself: a status query, M400...
    # Its ok is not a line of the program or of the user. An urgent line is
    # written at once, even with the buffer of the controller full, the
    # others before the next line of the program. Only for controllers
    # answering every line with ok (Marlin, RRF), with a ok the plugin
    # recognizes in parseLine() by the InternalLine at the top of sline.
    # ----------------------------------------------------------------------
    def sendInternal(self, line, urgent=False, tag=None):
        if self.serial is None:
            return
        line = InternalLine(line.strip() + "\n", tag)
        (self.urgent if urgent else self.internal).append(line)

    # ----------------------------------------------------------------------
    def sendHex(self, hexcode):
        if self.serial is None:
            return
        self.serial_write(chr(int(hexcode, 16)))
        self.serial.flush()

    # ----------------------------------------------------------------------
    # FIXME: legacy wrappers. try to call mcontrol directly instead:
    # ----------------------------------------------------------------------
    def hardReset(self):
        self.mcontrol.hardReset()

    def softReset(self, clearAlarm=True):
        if clearAlarm:
            self.clearError()
        self.mcontrol.softReset(clearAlarm)

    def unlock(self, clearAlarm=True):
        if clearAlarm:
            self.clearError()
        self.mcontrol.unlock(clearAlarm)

    def home(self, event=None):
        self.mcontrol.home(event)

    def viewSettings(self):
        self.mcontrol.viewSettings()

    def viewParameters(self):
        self.mcontrol.viewParameters()

    def viewState(self):
        self.mcontrol.viewState()

    def viewBuild(self):
        self.mcontrol.viewBuild()

    def viewStartup(self):
        self.mcontrol.viewStartup()

    def checkGcode(self):
        self.mcontrol.checkGcode()

    def grblHelp(self):
        self.mcontrol.grblHelp()

    def grblRestoreSettings(self):
        self.mcontrol.grblRestoreSettings()

    def grblRestoreWCS(self):
        self.mcontrol.grblRestoreWCS()

    def grblRestoreAll(self):
        self.mcontrol.grblRestoreAll()

    def goto(self, x=None, y=None, z=None):
        self.mcontrol.goto(x, y, z)

    def _wcsSet(self, x, y, z):
        self.mcontrol._wcsSet(x, y, z)  # FIXME Duplicate with ControlPage

    def feedHold(self, event=None):
        self.mcontrol.feedHold(event)

    def resume(self, event=None):
        self.mcontrol.resume(event)

    def pause(self, event=None):
        self.mcontrol.pause(event)

    def purgeController(self):
        if self.serial is None:
            self.runEnded()
            return
        try:
            self.mcontrol.purgeController()
        except Exception:
            self.runEnded()

    def g28Command(self):
        self.sendGCode("G28.1")  # FIXME: ???

    def g30Command(self):
        self.sendGCode("G30.1")  # FIXME: ???

    # ----------------------------------------------------------------------
    def emptyQueue(self, queue=None):
        queue = self.queue if queue is None else queue
        while queue.qsize() > 0:
            try:
                queue.get_nowait()
            except Empty:
                break

    # ----------------------------------------------------------------------
    def stopProbe(self):
        if self.gcode.probe.start:
            self.gcode.probe.clear()

    # ----------------------------------------------------------------------
    # Follow the modal G/M codes of a line sent to the controller in
    # CNC.vars["G"]. $G is not polled while running, so without this the
    # modes set by the program (G55, G20, ...) were unknown and the reset
    # after a stop restored the ones from before the run (#1208).
    # ----------------------------------------------------------------------
    def trackModes(self, line):
        if line.startswith("$"):  # $J= jogging does not change the modes
            return
        modes = list(CNC.vars["G"])
        for letter, number in MODEPAT.findall(line.split(";")[0]):
            word = letter.upper() + number
            group = MODAL_MODES.get(word)
            if group is None:
                continue
            for i, g in enumerate(modes):
                if MODAL_MODES.get(g) == group:
                    modes[i] = word
                    break
            else:
                modes.append(word)
        if modes != CNC.vars["G"]:
            CNC.vars["G"] = modes
            CNC.updateG()
            self._gUpdate = True

    # ----------------------------------------------------------------------
    def getBufferFill(self):
        return self._sumcline * 100.0 / self.mcontrol.rx_buffer_size

    # ----------------------------------------------------------------------
    def statusText(self):
        # DRO label. Idle/Check plus a pending parse error would look like
        # success; show the errcode instead until clearError().
        if self._noReply:
            return NOT_RESPONDING
        if self._msg:
            return self._msg
        err = CNC.vars.get("errcode")
        hw = (CNC.vars.get("state") or "").split(":")[0]
        if err and hw in ("Idle", "Check"):
            return err
        return CNC.vars["state"]

    def clearError(self):
        CNC.vars["errline"] = ""
        CNC.vars["errcode"] = ""
        self._posUpdate = True

    def initRun(self):
        self._quit = 0
        self._pause = False
        self._stop = False
        self._paths = None
        self.running = True
        self.disable()
        self.emptyQueue()
        time.sleep(1)

    # ----------------------------------------------------------------------
    # Called when run is finished
    # ----------------------------------------------------------------------
    def runEnded(self):
        if self.running:
            err = (CNC.vars.get("errline") or "").strip()
            if err:
                self.log.put((Sender.MSG_RUNEND,
                              _("Run aborted: {}").format(err)))
            else:
                self.log.put((Sender.MSG_RUNEND, _("Run ended")))
            self.log.put((Sender.MSG_RUNEND, str(datetime.now())))
            self.log.put((Sender.MSG_RUNEND, str(CNC.vars["msg"])))
            if self._onStop:
                try:
                    os.system(self._onStop)
                except Exception:
                    pass
        self._runLines = 0
        self._quit = 0
        self._msg = None
        self._pause = False
        self.running = False
        self.lastProcessedPath = 0
        CNC.vars["running"] = False

    def compileAborted(self):
        # Compile stopped because Stop was pressed, or because the
        # controller already rejected a line that had been streamed.
        # Reset only if something is still moving: a reset in $C leaves
        # check mode, and in Idle it hides the error behind a fresh start.
        self.emptyQueue()
        hw = (CNC.vars.get("state") or "").split(":")[0]
        if CNC.vars.get("errline") and hw not in ("Run", "Jog", "Hold"):
            self.cleanAfter = False
            self._runLines = 0
            self._stop = False
            self.runEnded()
        else:
            self.purgeController()

    # ----------------------------------------------------------------------
    # Stop the current run
    # ----------------------------------------------------------------------
    def stopRun(self, event=None):
        self.feedHold()
        self._stop = True
        # The stop purges the controller now: no second purge (feed hold
        # and soft reset again) by jobDone() when it reports Idle
        self.cleanAfter = False
        # if we are in the process of submitting do not do anything
        if self._runLines != sys.maxsize:
            self.purgeController()

    # ----------------------------------------------------------------------
    # This should be called everytime that milling of g-code file is finished
    # So we can purge the controller for the next job
    # See https://github.com/vlachoudis/bCNC/issues/1035
    # ----------------------------------------------------------------------
    def jobDone(self):
        print(f"Job done. Purging the controller. (Running: {self.running})")
        self.purgeController()

    # ----------------------------------------------------------------------
    # This is called everytime that motion controller changes the state
    # YOU SHOULD PASS ONLY REAL HW STATE TO THIS, NOT BCNC STATE
    # Right now the primary idea of this is to detect when job stopped running
    # ----------------------------------------------------------------------
    def controllerStateChange(self, state):
        print(
            f"Controller state changed to: {state} (Running: {self.running})")
        if state in ("Idle"):
            self.mcontrol.viewParameters()
            self.mcontrol.viewState()

        if (self.cleanAfter is True
                and self.running is False
                and state in ("Idle")):
            self.cleanAfter = False
            self._jobDonePending = True

    # ----------------------------------------------------------------------
    # Parse one line received from the controller
    # ----------------------------------------------------------------------
    def parseReceived(self, line, cline, sline):
        try:
            if self.mcontrol.parseLine(line, cline, sline):
                return
        except (ValueError, IndexError):
            # Garbled line (e.g. noise on the wire), just log it. Letting it
            # reach serialIO's exception handler would drop the line being
            # sent while it is already counted in cline/sline.
            pass
        self.log.put((Sender.MSG_RECEIVE, line))

    # ----------------------------------------------------------------------
    # Feed override for the controllers without one: the F words scaled and,
    # when the override changes, the modal feed. Not the feed of the probes
    # (#466), the probe would hit at the speed of the cut.
    # ----------------------------------------------------------------------
    def overrideFeed(self, line):
        if not GPAT.match(line):  # $ settings, console commands...
            return line
        ov = CNC.vars["_OvFeed"] / 100.0
        pat = FEEDPAT.search(line)
        if pat:
            self._lastFeed = float(pat.group(1))
        if "G38" in line.upper():
            # the modal F may be a scaled one
            if (not pat and self._lastFeed
                    and (ov != 1.0 or CNC.vars["_OvChanged"])):
                line = f"F{self._lastFeed:g}{line}"
            CNC.vars["_OvChanged"] = ov != 1.0  # scale the next moves again
            return line
        if pat and ov != 1.0:
            line = f"{line[:pat.start(1)]}{self._lastFeed * ov:g}" \
                f"{line[pat.end(1):]}"
        elif CNC.vars["_OvChanged"] and self._lastFeed and not pat:
            line = f"F{self._lastFeed * ov:g}{line}"
        CNC.vars["_OvChanged"] = False
        return line

    # ----------------------------------------------------------------------
    # thread performing I/O on serial line
    # ----------------------------------------------------------------------
    def serialIO(self):
        # wait for commands to complete (status change to Idle)
        self.sio_wait = False
        self.sio_status = False  # waiting for status <...> report
        cline = []  # length of pipeline commands
        sline = self.sline = []  # pipeline commands, waiting for their ok
        tosend = None  # next string to send
        split = deque()  # next parts of a line split by the controller
        tr = tg = time.time()  # last time a ? or $G was send to grbl
        tool = ToolChange(self)
        sync = False  # wait for the ok of the line written last
        rx = b""  # received, not ended by a newline yet
        lastrx = time.time()  # last time anything was received

        def canSend():
            # Bytes written, not acknowledged yet (tosend is counted)
            pending = sum(cline) - tool.heldBytes - len(tosend)
            if pending <= 0:
                # Also a line longer than the buffer, else it never fits
                # and blocks the sender (GRBL skips its comment reading it)
                return True
            return (not sync
                    and pending + len(tosend) < self.mcontrol.rx_buffer_size)

        while self.thread:
            t = time.time()
            try:
                # refresh machine position?
                if t - tr > SERIAL_POLL:
                    self.mcontrol.viewStatusReport()
                    tr = t

                    # If Override change, attach feed
                    if CNC.vars["_OvChanged"]:
                        self.mcontrol.overrideSet()

                # The controller dropped the lines not executed yet. Not
                # all print a banner clearing the counters (Smoothie): stale,
                # they blocked the sending until reconnected (#710)
                if self._reset:
                    self._reset = False
                    del cline[:]
                    del sline[:]

                # Manual tool change of grblHAL (Tool state, #1602)
                if self._toolChange and not tool.active:
                    tosend = tool.start(tosend, cline)
                elif tool.active and not self._toolChange:
                    tosend = tool.end(tosend, cline, sline)

                # Lines of the controller plugin (sendInternal), only for
                # the controllers using it
                while self.urgent:
                    line = self.urgent.popleft()
                    # Before the line fetched and not written yet
                    i = len(cline) - (tosend is not None)
                    cline.insert(i, len(line))
                    sline.insert(i, line)
                    self.serial_write(line)
                if tosend is None and not split and self.internal:
                    tosend = self.internal.popleft()
                    cline.append(len(tosend))
                    sline.append(tosend)

                # Next part of a line split by the controller
                if tosend is None and split:
                    tosend = split.popleft()
                    cline.append(len(tosend))
                    sline.append(tosend)

                # Fetch new command to send if...
                if tool.active:  # only the commands of the user
                    source = self.toolQueue if tosend is None else None
                elif tosend is None and not self.sio_wait and not self._pause:
                    source = self.queue
                else:
                    source = None
                if source is not None and source.qsize() > 0:
                    try:
                        tosend = source.get_nowait()
                        if isinstance(tosend, tuple):
                            # wait to empty the grbl buffer and status is Idle
                            if tosend[0] == WAIT:
                                # Don't count WAIT until we are idle!
                                self.sio_wait = True
                            elif tosend[0] == MSG:
                                # Count executed commands as well
                                self._gcount += 1
                                if tosend[1] is not None:
                                    # show our message on machine status
                                    self._msg = tosend[1]
                            elif tosend[0] == UPDATE:
                                # Count executed commands as well
                                self._gcount += 1
                                self._update = tosend[1]
                            else:
                                # Count executed commands as well
                                self._gcount += 1
                            tosend = None

                        elif not isinstance(tosend, str):
                            try:
                                tosend = self.gcode.evaluate(tosend, self)
                                if isinstance(tosend, str):
                                    tosend += "\n"
                                else:
                                    # Count executed commands as well
                                    self._gcount += 1
                            except Exception:
                                for s in str(sys.exc_info()[1]).splitlines():
                                    self.log.put((Sender.MSG_ERROR, s))
                                self._gcount += 1
                                tosend = None
                    except Empty:
                        continue

                    if tosend is not None:
                        # All modification in tosend should be
                        # done before adding it to cline

                        # Strip inline (parentheses) comments
                        tosend = PARENPAT.sub("", tosend).strip() + "\n"

                        if not self.mcontrol.has_override:
                            tosend = self.overrideFeed(tosend)

                        # Lines to send for it, see splitLine()
                        parts = self.mcontrol.splitLine(tosend)
                        tosend = parts[0]
                        split.extend(parts[1:])

                        # Bookkeeping of the buffers
                        sline.append(tosend)
                        cline.append(len(tosend))

                # Anything to receive? Also wait for it (the timeout of the
                # port) with the buffer of the controller full, not to loop
                # at 100% CPU until an ok comes
                full = tosend is not None and not canSend()
                if self.serial.inWaiting() or tosend is None or full:
                    # The timeout can end the read in the middle of a line,
                    # e.g. "o" and "k": parse it once complete (#710)
                    data = self.serial.readline()
                    if data:
                        lastrx = t
                        if self._noReply:
                            self._noReply = False
                            self._posUpdate = True
                    rx += data
                    if rx.endswith(b"\n"):
                        line = rx.decode("ascii", "ignore").strip()
                        rx = b""
                        self.parseReceived(line, cline, sline)

                # Polled but silent: a dead link without a port error (#710)
                if self.sio_status and t - lastrx > NO_REPLY:
                    lastrx = t  # again after NO_REPLY
                    self.log.put((Sender.MSG_ERROR, _("Controller not responding")))
                    # Also in the status box: the last state looks alive
                    self._noReply = True
                    self._posUpdate = True

                # Received external message to stop
                if self._stop:
                    self.emptyQueue()
                    if (isinstance(tosend, InternalLine)
                            and not tosend.program):
                        pass  # a line of the plugin, still sent
                    elif tosend is not None:
                        if sline and sline[-1] is tosend:
                            # Fetched, not written: no ok will come for it
                            del cline[-1]
                            del sline[-1]
                        tosend = None
                    split.clear()
                    tool.stop()
                    self.log.put((Sender.MSG_CLEAR, ""))
                    # WARNING if runLines==maxint then it means we are
                    # still preparing/sending lines from from bCNC.run(),
                    # so don't stop
                    if self._runLines != sys.maxsize:
                        self._stop = False
                        # The run is over (error, alarm, reset): nothing
                        # more to execute, so the main loop ends it (#642)
                        self._runLines = 0

                if tosend is not None and canSend():
                    self._sumcline = sum(cline)
                    # A line of the plugin is sent as it is
                    internal = isinstance(tosend, InternalLine)
                    sync = self.mcontrol.blocksReceive(tosend)
                    if self.mcontrol.gcode_case > 0 and not internal:
                        tosend = tosend.upper()
                    if self.mcontrol.gcode_case < 0 and not internal:
                        tosend = tosend.lower()

                    self.serial_write(tosend)
                    self.trackModes(tosend)

                    if not internal:
                        self.log.put((Sender.MSG_BUFFER, tosend))

                    if tool.active and not internal:
                        # A command of the user: its ok/error is not a line
                        # of the program, don't count it for the end of run
                        self._gcount -= 1
                    tosend = None
                    if not self.running and t - tg > G_POLL:
                        self.mcontrol.viewState()
                        tg = t
            except Exception as e:
                self.log.put((Sender.MSG_RECEIVE, str(e)))
                # Tear down only on serial death (SerialException is an OSError)
                # or if the port was already closed from another thread.
                if isinstance(e, OSError) or self.serial is None:
                    self.emptyQueue()
                    self.close()
                    return
                traceback.print_exc()
                tosend = None
