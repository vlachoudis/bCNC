# $Id: bCNC.py,v 1.6 2014/10/15 15:04:48 bnv Exp bnv $
#
# Author: Vasilis Vlachoudis
#  Email: vvlachoudis@gmail.com
#   Date: 17-Jun-2015

import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from collections import ChainMap, deque
from itertools import chain
from datetime import datetime
from queue import (
    Empty,
    Queue,
)

import controllers
from controllers._GenericController import InternalLine
import Pendant
import Utils
from CNC import CNC, MODAL_MODES, PARENPAT, WCS
from Interpreter import IMMEDIATE, REALTIME, WAIT, check, interpret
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
FEED_AHEAD = 500  # lines of programs in the queue of the pump at most

GPAT = re.compile(r"[A-Za-z]\s*[-+]?\d+.*")
FEEDPAT = re.compile(r"[fF]\s*(\d+\.?\d*|\.\d+)")
MODEPAT = re.compile(r"([GgMm])0*(\d+(?:\.\d+)?)")  # G01 -> G1
M6PAT = re.compile(r"M0*6(?![\d.])", re.I)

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
        self.queue = Queue()  # Lines to send, fed by the executor
        self.inbox = Queue()  # Programs submitted, see submit()
        self.programs = deque()  # FIFO of the executor, [0] is executing
        self._waiting = None  # condition the executor waits for
        self._feeding = False  # the executor is running a line
        self._abort = False  # raised to end the programs, see abort()
        self._acked = 0  # lines of the job acknowledged by the controller
        self._paths = []  # (block, line) of the lines of the job sent
        self.pythonAllowed = False  # %% lines of the job allowed on Run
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
        self._cycleStartRun = False  # Request <<Run>> from main thread
        self._jobDonePending = False  # Request jobDone from main thread

        self.running = False
        self.runningPrev = None
        self.cleanAfter = False
        self._quit = 0  # Quit counter to exit program
        self._stop = False  # Raise to stop current run
        self._reset = False  # Raise after a reset: nothing waits for an ok
        self._pause = False  # machine is on Hold
        # Controller is in the grblHAL Tool state of a manual tool change
        self._toolChange = False
        self._alarm = True  # Display alarm message if true
        self._msg = None
        self._pendingBytes = 0  # sent, not acknowledged (buffer bar)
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
    def submit(self, lines, *, sandbox=False, python=False, commands=(),
               job=False):
        """The only way to put lines on the machine, from any thread.
        The executor runs them in order, on the GUI thread, see feed().

        lines    list, or generator (job), of str and of callables (internal
                 code, called in order, may return a line to send)
        sandbox  %python lines allowed (always sandboxed)
        python   %%python lines allowed (full python)
        commands command names allowed (`in`): (), a set, self.commands
        job      exclusive, own variable layer, progress. Refused if
                 anything else runs or the controller is not Idle: an
                 error of the line submitting it, or a message.
        #x=, [expr], G-code, %wait, %msg and realtime are always allowed.

        terminal, macro button:  submit(lines, sandbox=True, python=True,
                                        commands=app.commands)
        job:     submit(gen, sandbox=True, python=app.pythonAllowed, job=True)
        probe, tool change, calibrate, autolevel scan:  submit(lines, job=True)
        pendant: submit(lines, commands=PENDANT_COMMANDS)
        widgets, controller plugins, internal sequences:  submit(lines)
        preview: not submit(), Interpreter.interpret(line, scope)
        """
        if job:
            try:
                self.startJob(len(lines) if isinstance(lines, list) else 0)
            except RuntimeError as e:
                if self._feeding:  # by a line of a program: it fails
                    raise
                self.refused([str(e)])
                return
        flags = dict(sandbox=sandbox, python=python, commands=commands)
        self.inbox.put((lines, flags, job))
        if threading.current_thread() is threading.main_thread():
            self.feed()

    # ----------------------------------------------------------------------
    # Executor: feed the lines of the programs to the pump, in order, each
    # one evaluated when fed. GUI thread (dialogs of entry(), commands).
    # Not reentrant: a dialog runs the event loop, its ticks return at once.
    # ----------------------------------------------------------------------
    def feed(self):
        if self._feeding:
            return
        self._feeding = True
        try:
            if self._abort:  # ends the programs before, not the inbox
                self._aborted()
            self._takeInbox()
            t = time.time()
            while (self.programs and not self._abort
                   and (self._waiting is None or self._waiting())
                   and self.queue.qsize() < FEED_AHEAD
                   and time.time() - t < 0.05):
                self._waiting = None
                lines, flags, scope, job = self.programs[0]
                item = next(lines, None)
                if item is None:
                    self.programs.popleft()
                    continue
                try:
                    act = item() if callable(item) else \
                        interpret(item, scope, self, **flags)
                except Exception as e:
                    self.lineError(item, e)
                    break
                self._takeInbox(True)  # submitted by the line: next
                if act is WAIT:
                    self._waiting = self._done()
                elif isinstance(act, str) and self.serial is not None:
                    self.queue.put(act + "\n")
                    if job:
                        self._paths.append(getattr(item, "path", None))
                    if M6PAT.search(act):  # tool change: the next lines
                        self._waiting = self._done()  # may depend on it
        finally:
            self._feeding = False

    # Programs submitted: immediate lines act now, the others go to the
    # FIFO, at its front if submitted by the line just executed
    def _takeInbox(self, front=False):
        new = []
        while not self.inbox.empty():
            lines, flags, job = self.inbox.get_nowait()
            if self._immediate(lines, flags["commands"]):
                continue
            errors = check(lines, self, **flags) \
                if isinstance(lines, list) else []
            if errors:
                self.refused(errors)
                if job:
                    self.runEnded()
            elif self._toolChange and not job:
                # Commands of the user during a grblHAL tool change (#1602),
                # straight to the pump: the program waits after M6
                scope = ChainMap(self.gcode.vars, CNC.vars)
                try:
                    for line in lines:
                        act = interpret(line, scope, self, **flags)
                        if isinstance(act, str):
                            self.queue.put(act + "\n")
                except Exception as e:
                    self.log.put((Sender.MSG_ERROR, f"{line}: {e}"))
            elif self.running and not job and not front:
                if flags["commands"]:  # typed by the user
                    self.log.put((Sender.MSG_ERROR, _("Running, not sent: {}")
                                  .format(" / ".join(map(str, lines)))))
            elif job:  # own variables, ends when the controller is done
                new.append((chain(lines, ("%wait", self.runEnded)), flags,
                            ChainMap({}, self.gcode.vars, CNC.vars), job))
            else:
                new.append((iter(lines), flags,
                            ChainMap(self.gcode.vars, CNC.vars), job))
        if front:
            self.programs.extendleft(reversed(new))
        else:
            self.programs.extend(new)

    # One line submitted alone controlling the machine or the job: acts at
    # once, before anything queued
    def _immediate(self, lines, commands):
        if not isinstance(lines, list) or len(lines) != 1 \
                or not isinstance(lines[0], str):
            return False
        line = lines[0].strip()
        args = line.split() or [""]
        if line in REALTIME:
            {"!": self.feedHold, "~": self.resume,
             "?": self.mcontrol.viewStatusReport}[line]()
        elif args[0].upper() in IMMEDIATE and args[0].upper() in commands:
            try:
                self.commands[args[0].upper()][0](self, args, line)
            except RuntimeError as e:  # RUN refused
                self.refused([str(e)])
        else:
            return False
        return True

    # %% system(cmd): a shell command, the program waits until it ends,
    # an exit code not 0 is an error (system("cmd &") does not wait)
    def system(self, cmd):
        process = subprocess.Popen(cmd, shell=True)

        def done():
            if process.poll() is None:
                return False
            if process.returncode:
                self.lineError(cmd, _("exit code {}").format(
                    process.returncode))
            return not process.returncode
        self._waiting = done

    # Condition of %wait: all the lines sent executed by the controller,
    # its plugin clears sio_wait once the queue was sent
    def _done(self):
        armed = False

        def done():
            nonlocal armed
            if self.serial is None:
                return True
            if not armed:
                if not self.queue.empty():
                    return False
                armed = self.sio_wait = True
                return False
            return not self.sio_wait
        return done

    # ----------------------------------------------------------------------
    # Job started by submit(job=True)
    # ----------------------------------------------------------------------
    def startJob(self, total):
        hw = (CNC.vars.get("state") or "").split(":")[0]
        if self.serial is None and not CNC.developer:
            raise RuntimeError(_("Serial is not connected"))
        if (self.running or self.programs
                or (self.serial is not None and hw not in ("Idle", "Check"))):
            raise RuntimeError(_("Another program is running or the "
                                 "controller is not Idle"))
        self.clearError()
        self._quit = 0
        self._pause = False
        self.running = True
        self.cleanAfter = True  # purge when the controller is Idle again
        self._acked = 0
        self._paths = []
        CNC.vars["running"] = True
        CNC.vars["_OvChanged"] = True  # force a feed change if any
        self.disable()
        if self._onStart:
            try:
                os.system(self._onStart)
            except Exception:
                pass

    # ----------------------------------------------------------------------
    # Error of a line: the programs end, the reason stays shown
    # ----------------------------------------------------------------------
    def lineError(self, line, error):
        line = str(line).strip()
        self.log.put((Sender.MSG_ERROR, f"{line}: {error}"))
        CNC.vars["errline"] = line
        CNC.vars["errcode"] = str(error)
        self._posUpdate = True
        self.abort()

    # Program refused by check(), nothing of it ran
    def refused(self, errors):
        for error in errors:
            self.log.put((Sender.MSG_ERROR, error))

    # ----------------------------------------------------------------------
    # End the programs, an error of a line or of the controller (any
    # thread). The executor stops the controller, if something moves.
    # ----------------------------------------------------------------------
    def abort(self):
        if self.programs:  # not the lines of programs fed already
            self._stop = True  # the pump drops what it has, at once
            self._abort = True

    def _aborted(self):
        self._abort = False
        if not self._endPrograms():
            return
        hw = (CNC.vars.get("state") or "").split(":")[0]
        # Reset only if something is still moving: a reset in $C leaves
        # check mode, and in Idle it hides the error behind a fresh start
        if CNC.vars.get("errline") and hw not in ("Run", "Jog", "Hold"):
            self.cleanAfter = False
            self.runEnded()
        else:
            self.purgeController()

    # Return if anything was running (a job ends with its program)
    def _endPrograms(self):
        active = bool(self.programs)
        self.programs.clear()
        self._waiting = None
        self.sio_wait = False
        return active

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
        self.pythonAllowed = False  # asked again on Run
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
    # Send one line of a widget or of a controller plugin, see submit()
    # ----------------------------------------------------------------------
    def sendGCode(self, cmd):
        self.submit([cmd])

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
        self.busy()
        if self.serial is not None:
            self.mcontrol.hardResetPre()
            self.openClose()
            self.mcontrol.hardResetAfter()
        self.openClose()
        self.stopProbe()
        self._alarm = False
        CNC.vars["_OvChanged"] = True  # force a feed change if any
        self.notBusy()

    def softReset(self, clearAlarm=True):
        if clearAlarm:
            self.clearError()
            self._alarm = False
        self.mcontrol.softReset()
        self.stopProbe()
        CNC.vars["_OvChanged"] = True  # force a feed change if any

    def unlock(self, clearAlarm=True):
        if clearAlarm:
            self.clearError()
            self._alarm = False
        self.mcontrol.unlock()

    def home(self, event=None):
        self._alarm = False
        self.mcontrol.home()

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

    # Set the work position of the axes given (not None)
    def wcsSet(self, x=None, y=None, z=None, a=None, b=None, c=None):
        pos = {k: float(v) for k, v in zip("XYZABC", (x, y, z, a, b, c))
               if v is not None and abs(float(v)) < 10000.0}
        p = WCS.index(CNC.vars["WCS"])
        self.sendGCode(self.mcontrol.wcsCommand(p, pos))
        self.mcontrol.viewParameters()
        self.event_generate("<<Status>>", data=_("Set workspace {} to {}")
                            .format(WCS[p], " ".join(CNC.fmt(k, v)
                                                     for k, v in pos.items())))
        self.event_generate("<<CanvasFocus>>")

    def feedHold(self):
        if self.serial is None:
            return
        self.mcontrol.feedHold()
        self._pause = True

    def resume(self):
        if self.serial is None:
            return
        self.mcontrol.resume()
        self._msg = None
        self._alarm = False
        self._pause = False

    # Pause/resume button: cycle start in a hold or a tool change
    def pause(self, event=None):
        if self.serial is None:
            return
        if self._pause or self._toolChange:
            self.resume()
        else:
            self.feedHold()

    # Stop the controller and drop what it has, end the run
    def purgeController(self):
        lines = []
        if self.serial is not None:
            try:
                lines = self.mcontrol.purgeController()
            except Exception:
                traceback.print_exc()
        self.runEnded()
        self.stopProbe()
        if self.serial is not None:  # after the run, else refused
            for line in lines:
                self.sendGCode(line)
            self.mcontrol.viewState()
            self.mcontrol.viewParameters()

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
        return self._pendingBytes * 100.0 / self.mcontrol.rx_buffer_size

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
        self._quit = 0
        self._msg = None
        self._pause = False
        self.running = False
        self.lastProcessedPath = 0
        CNC.vars["running"] = False

    # ----------------------------------------------------------------------
    # Stop the current run
    # ----------------------------------------------------------------------
    def stopRun(self, event=None):
        self.feedHold()
        # The stop purges the controller now: no second purge (feed hold
        # and soft reset again) by jobDone() when it reports Idle
        self.cleanAfter = False
        self._stop = True  # the pump drops what it has
        self._endPrograms()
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
    # Reports of the controller plugin, serial thread. See the API in
    # controllers/_GenericController.py
    # ----------------------------------------------------------------------
    def status(self, state):
        """A status report: the plugin wrote the position... to CNC.vars"""
        self.sio_status = False
        if CNC.vars["state"] != state or self.runningPrev != self.running:
            if state == "Idle" and not self.running:
                self.mcontrol.viewParameters()
                self.mcontrol.viewState()
                if self.cleanAfter:  # the job is done: purge
                    self.cleanAfter = False
                    self._jobDonePending = True
        self.runningPrev = self.running
        # Alarm does not hide the ALARM:n of the alarm, with its reason
        if not (state == "Alarm" and CNC.vars["state"].startswith("ALARM:")):
            CNC.vars["state"] = state
        # Manual tool change: the jogging of the user (and its feed hold)
        # is still the tool change, any other state ends it
        main = state.split(":")[0]
        if main == "Tool":
            if not self._toolChange:
                self.mcontrol.toolChangeStart()
            self._toolChange = True
        elif main not in ("Jog", "Hold"):
            self._toolChange = False
        if self.mcontrol.allDone(main):  # the end of %wait
            self.sio_wait = False
        self._posUpdate = True

    def ack(self, line=None):
        """The ok (line, logged) of the oldest line sent: removed, returned"""
        entry = self.sline.pop(0) if self.sline else None
        if line is not None and not isinstance(entry, InternalLine):
            self.log.put((Sender.MSG_OK, line))
        return entry

    def error(self, line, failed=None, alarm=False):
        """error: or ALARM (alarm) of the controller, for the line failed.
        Ends the programs, but an error of a command of the user during a
        tool change (a jog beyond the limits...): the program waits."""
        self.log.put((Sender.MSG_ERROR, line))
        # grblHAL rejects the lines after an error with the same error
        # (until an empty line, $ or reset): keep the first failed line of
        # the job, also answered after the run ended, until the purge
        if failed is not None and not (self.cleanAfter
                                       and CNC.vars["errline"]):
            CNC.vars["errline"] = failed.strip()
        if alarm:
            CNC.vars["state"] = line
        else:  # not the state: a status report would overwrite it
            CNC.vars["errcode"] = line
        self._alarm = True
        self._posUpdate = True
        if alarm or not self._toolChange:
            self.abort()

    def probed(self, x, y, z):
        """A probe point, machine coordinates"""
        CNC.vars["prbx"], CNC.vars["prby"], CNC.vars["prbz"] = x, y, z
        self.gcode.probe.add(x - CNC.vars["wcox"], y - CNC.vars["wcoy"],
                             z - CNC.vars["wcoz"])
        self._probeUpdate = True

    def cycleStart(self):
        """Cycle start button of the machine: runs the program loaded"""
        if CNC.vars["state"] == "Idle" and not self.running:
            self._cycleStartRun = True

    def controllerReset(self):
        """The controller (re)started: the lines sent are lost"""
        self._stop = True  # the pump drops its queue, also with no program
        self.abort()
        del self.sline[:]

    # ----------------------------------------------------------------------
    # Parse one line received from the controller
    # ----------------------------------------------------------------------
    def parseReceived(self, line):
        pending = sum(not isinstance(x, InternalLine) for x in self.sline)
        try:
            parsed = self.mcontrol.parseLine(line)
        except (ValueError, IndexError):
            # Garbled line (e.g. noise on the wire), just log it. Letting it
            # reach serialIO's exception handler would drop the line being
            # sent while it is already counted in sline.
            parsed = False
        # Lines acknowledged (ok or error): progress of the job
        self._acked += max(0, pending - sum(
            not isinstance(x, InternalLine) for x in self.sline))
        if not parsed:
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
        sline = self.sline = []  # lines sent, waiting for their ok
        tosend = None  # next string to send
        split = deque()  # next parts of a line split by the controller
        tr = tg = time.time()  # last time a ? or $G was send to grbl
        sync = False  # wait for the ok of the line written last
        rx = b""  # received, not ended by a newline yet
        lastrx = time.time()  # last time anything was received

        def canSend():
            # Bytes written, not acknowledged yet (tosend is counted)
            pending = sum(map(len, sline)) - len(tosend)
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
                    del sline[:]

                # Lines of the controller plugin (sendInternal), only for
                # the controllers using it
                while self.urgent:
                    line = self.urgent.popleft()
                    # Before the line fetched and not written yet
                    sline.insert(len(sline) - (tosend is not None), line)
                    self.serial_write(line)
                if tosend is None and not split and self.internal:
                    tosend = self.internal.popleft()
                    sline.append(tosend)

                # Next part of a line split by the controller
                if tosend is None and split:
                    tosend = split.popleft()
                    sline.append(tosend)

                # Next line, during a grblHAL tool change only the ones of
                # the user (the program waits after M6)
                if tosend is None and self.queue.qsize() > 0 and (
                        self._toolChange
                        or not self.sio_wait and not self._pause):
                    try:
                        tosend = self.queue.get_nowait()
                    except Empty:
                        continue

                    if tosend is not None:
                        # All modification in tosend should be
                        # done before adding it to sline

                        # Strip inline (parentheses) comments
                        tosend = PARENPAT.sub("", tosend).strip() + "\n"

                        if not self.mcontrol.has_override:
                            tosend = self.overrideFeed(tosend)

                        # Lines to send for it, see splitLine()
                        parts = self.mcontrol.splitLine(tosend)
                        tosend = parts[0]
                        split.extend(parts[1:])

                        sline.append(tosend)  # waiting for its ok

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
                        self.parseReceived(line)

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
                            del sline[-1]
                        tosend = None
                    split.clear()
                    self._toolChange = False  # the reset forgets it
                    self.log.put((Sender.MSG_CLEAR, ""))
                    self._stop = False

                if tosend is not None and canSend():
                    self._pendingBytes = sum(map(len, sline))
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
