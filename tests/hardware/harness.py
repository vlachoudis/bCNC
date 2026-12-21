#!/usr/bin/env python3
"""Drive the real bCNC GUI against a controller: see README.md.

python harness.py t_xxx.py...  env: DEV (port, required), CTL (bCNC
controller, default GRBL1), OUT (logs, default ./logs), ONLY, NOCONNECT,
LOGSTATUS, TMO (seconds a test, 450), CLAIM (see run.sh).
A test file defines tests(T), a generator yielding the seconds to wait.
The tests run one after the other in the same bCNC, connected once: before
each one bCNC is as after the connect (CNC.vars, a new file, a soft reset),
the settings of the board ($$) as before the first test, also at the end.
Each writes OUT/<test>.out (RESULTS, TIME) and OUT/<test>.py.wire.

No waiting for a time limit: a dialog is closed (a FAIL with its text), a test
running TMO seconds is stopped, a main loop stuck WATCHDOG seconds (60) ends
bCNC with the traceback of every thread (run.sh runs the tests left).
"""
import copy, faulthandler, os, runpy, signal, sys, time, tkinter, traceback
DEV = os.environ["DEV"]
OUT = os.path.abspath(os.environ.get("OUT", "logs"))
os.makedirs(OUT, exist_ok=True)
TESTFILES = [os.path.abspath(f) for f in sys.argv[1:]]
sys.path.insert(0, os.path.dirname(TESTFILES[0]))  # from t_stream import gen
ONLY = os.environ.get("ONLY", "").split(",") if os.environ.get("ONLY") else None
WATCHDOG = float(os.environ.get("WATCHDOG", 60))
TMO = float(os.environ.get("TMO", 450))
CLAIM = os.environ.get("CLAIM")
_mainloop = tkinter.Misc.mainloop
_hooked = []
results = []
T0 = time.time()
LOG = open(os.devnull, "w")

def claim(name):
    """Not taken by another board of the same run (run.sh with several DEV)"""
    try:
        if CLAIM: os.mkdir(os.path.join(CLAIM, name))
        return True
    except FileExistsError:
        return False

def begin(name):
    """The logs of a test: OUT/name.out (its output), OUT/name.py.wire"""
    global LOG, T0
    T0 = time.time()
    LOG.close()
    LOG = open(os.path.join(OUT, name + ".py.wire"), "w")
    sys.stdout = sys.stderr = open(os.path.join(OUT, name + ".out"), "w", buffering=1)
    faulthandler.register(signal.SIGTERM, sys.stderr, all_threads=True, chain=True)
    results.clear()

def end():
    print("\n================ RESULTS ================")
    for name, ok, info in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {info}")
    print(f"TIME {time.time() - T0:.0f}", flush=True)

def wlog(*a):
    try: LOG.write(f"{time.time()-T0:8.3f} " + " ".join(str(x) for x in a) + "\n"); LOG.flush()
    except ValueError: pass  # closed by begin() of the next test (serialIO thread)

def mainloop(self, n=0):
    if not _hooked:
        _hooked.append(1)
        self.after(500, lambda: start(self))
    _mainloop(self, n)

class Ctx: pass

def start(app):
    from CNC import CNC
    import Sender as SenderMod
    T = Ctx(); T.app = app; T.CNC = CNC; T.results = results
    # wire log
    _sw = app.serial_write
    def sw(data):
        b = data if isinstance(data, bytes) else data.encode()
        if len(b) == 1 and b in (b"?",):
            pass
        else:
            wlog("TX", repr(b))
        return _sw(data)
    app.serial_write = sw
    _pr = app.parseReceived
    T.nstat = 0
    def pr(line):
        if line.startswith("<"): T.nstat += 1
        if not line.startswith("<") or os.environ.get("LOGSTATUS"):
            wlog("RX", repr(line), "sline=%d" % len(app.sline))
        return _pr(line)
    app.parseReceived = pr
    _ins = app.terminal.insert
    T.termlog = []
    def ins(index, *elements):
        for e in elements:
            T.termlog.append(str(e)); wlog("TERM", e)
        return _ins(index, *elements)
    app.terminal.insert = ins
    # A dialog would wait for a click until the time limit: logged instead
    from tkinter import messagebox
    T.dialogs = []
    def dialog(kind):
        def show(title=None, message=None, **kw):
            T.dialogs.append(f"{title}: {message}"); wlog("DIALOG", kind, title, message)
            return None if kind.startswith("show") else False
        return show
    for kind in ("showerror", "showwarning", "showinfo", "askyesno", "askokcancel", "askyesnocancel", "askretrycancel"):
        setattr(messagebox, kind, dialog(kind))
    # A modal dialog (a crash report, a question) would hold the test until
    # every wait timed out: closed, its text logged and FAILed
    def texts(w):
        for c in w.winfo_children():
            try:
                yield c.get("1.0", "end").strip() if c.winfo_class() == "Text" else str(c.cget("text"))
            except Exception:
                pass
            yield from texts(c)
    def toplevels(w):
        for c in w.winfo_children():
            if isinstance(c, tkinter.Toplevel): yield c
            yield from toplevels(c)
    scanned = [0]
    def closeDialog():
        grab = app.grab_current()
        tops = [] if grab is None else [grab.winfo_toplevel()]
        if time.time() - scanned[0] > 1:  # also not modal (Updates), not tooltips
            scanned[0] = time.time()
            tops += [w for w in toplevels(app) if w.winfo_viewable() and not w.wm_overrideredirect()]
        for top in dict.fromkeys(tops):
            if top is app or not top.winfo_exists():
                continue  # the status bar of a cancellable operation
            text = " | ".join(t for t in texts(top) if t)
            T.dialogs.append(f"{top.title()}: {text}"); wlog("DIALOG", "window", top.title(), text)
            T.check("no unexpected dialog", False, f"{top.title()}: {text[:300]}")
            try:
                close = top.protocol("WM_DELETE_WINDOW")
                if close: top.tk.eval(close)
            finally:
                if top.winfo_exists(): top.destroy()
    T.state = lambda: CNC.vars["state"]
    T.hold = lambda: T.state().startswith("Hold")  # Grbl 0.9: Hold, 1.1: Hold:0
    T.dro = lambda: app.statusText()
    def timedOut(timeout):
        """A wait that ran to its limit: the lines of the test waiting"""
        where = " < ".join(f"{os.path.basename(f.filename)}:{f.lineno}"
                           for f in traceback.extract_stack()[::-1]
                           if os.path.basename(f.filename).startswith("t_")) or "harness"
        print(f"TIMEOUT {timeout}s at {where} state={T.state()}", flush=True)
        wlog("TIMEOUT", timeout, where, T.state())
    def wait(cond, timeout, poll=0.05):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if cond(): return True
            yield poll
        r = cond()
        if not r: timedOut(timeout)
        return r
    T.wait = wait
    def check(name, ok, info=""):
        results.append((name, bool(ok), info))
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {info}", flush=True)
        wlog("CHECK", "PASS" if ok else "FAIL", name, info)
    T.check = check
    T.log = lambda *a: (print(f"{time.time()-T0:7.2f}", *a, flush=True), wlog("NOTE", *a))
    T.wpos = lambda n=3: tuple(CNC.vars["w" + a] for a in "xyzabc"[:n])
    T.mpos = lambda n=3: tuple(CNC.vars["m" + a] for a in "xyzabc"[:n])
    T.near = lambda p, q, eps=0.011: all(abs(a - b) <= eps for a, b in zip(p, q))
    T.mark = lambda: len(T.termlog)
    T.errs = lambda n0: [l for l in T.termlog[n0:] if "error:" in l or "ALARM" in l]
    T.want = lambda n: ONLY is None or n in ONLY
    T.alarm = lambda: T.state().upper().startswith("ALARM")
    def settle(t=2):
        t0 = time.time()
        while (time.time() - t0 < t or app._purge or app.queue.qsize()
               or app.running or T.state() not in ("Idle", "Check")):
            if time.time() - t0 > 25: return timedOut(25)
            if time.time() - t0 >= t and T.alarm() and not app.running:
                return  # never Idle without a reset or unlock
            yield 0.1
    T.settle = settle
    def idle(timeout=20):
        # Idle in 2 status reports after the last ok: the first one can
        # still be from before the move
        n0 = T.nstat
        def done():
            nonlocal n0
            if app.programs or app.queue.qsize() or app.sline or app._purge:
                n0 = T.nstat
                return False
            # never Idle in an alarm without a reset or unlock
            return T.nstat >= n0 + 2 and (T.state() in ("Idle", "Check") or T.alarm())
        r = yield from wait(done, timeout)
        if r and T.alarm():
            T.log("ALARM, not waiting for Idle:", T.state())
            return False
        return r
    T.idle = idle
    def runfile(path, lines):
        with open(path, "w") as f: f.write("\n".join(lines) + "\n")
        app.load(path); app.run()
    T.runfile = runfile
    def sendwait(cmd, timeout=15):
        app.sendGCode(cmd)
        r = yield from idle(timeout)
        return r
    T.send = sendwait
    SAVED = os.path.join(OUT, "settings.txt")  # $$ before the first test
    def settings():
        """The settings of the board as before the first test, also of a bCNC
        started after this one: a test stopped (TMO) restored nothing"""
        if not app.controller.startswith("GRBL"): return  # no $$ (Marlin)
        yield from sendwait("$$")
        now = {k[5:]: v for k, v in CNC.vars.items() if k.startswith("grbl_")}
        if not os.path.exists(SAVED):
            with open(SAVED, "w") as f: f.writelines(f"${k}={v}\n" for k, v in now.items())
        for line in open(SAVED).read().splitlines():
            k, v = line[1:].split("=", 1)
            if now.get(k) != v:
                T.log("setting restored:", line, "was", now.get(k))
                yield from sendwait(line)
    T.here = OUT  # the programs written by the tests
    T.dev = DEV
    T.SenderMod = SenderMod
    armed = [0.0]  # time the watchdog was set: again only now and then
    def step():
        if time.time() - armed[0] > WATCHDOG / 2:
            armed[0] = time.time()
            faulthandler.dump_traceback_later(WATCHDOG, exit=True)  # stuck
        try:
            closeDialog()
            delay = next(gen)
        except StopIteration:
            return bye()
        except Exception:
            traceback.print_exc(); return bye()
        app.after(int((delay or 0.05) * 1000), step)
    def bye():
        def close():
            try: app.close()
            except Exception: traceback.print_exc()
            os._exit(0)
        app.after(200, close)
    VARS, ATTRS = {}, {}
    def connect():
        app.controllerSet(os.environ.get("CTL", "GRBL1"))
        app.open(DEV, 115200); app.enable()
        ok = yield from wait(lambda: T.state() == "Idle" or T.alarm(), 15)
        ok = ok and (yield from wait(lambda: bool(CNC.vars.get("version")), 10))
        yield 1.5
        if not VARS:  # bCNC after the connect, restored before each test
            VARS.update(copy.deepcopy(CNC.vars))
            ATTRS.update((k, v) for k, v in vars(CNC).items() if not k.startswith("_")
                         and isinstance(v, (bool, int, float, str)))
        return ok
    def fresh():
        """As after a connect: nothing left by the test before"""
        if app.running: app.stopRun()
        yield from wait(lambda: not app.running and not app._purge  # a reset
            and not T.state().startswith(("Run", "Jog", "Hold", "Home")), 30)  # moving: ALARM:3
        CNC.vars.clear(); CNC.vars.update(copy.deepcopy(VARS))
        for k, v in ATTRS.items(): setattr(CNC, k, v)
        app.newFile()
        if app.serial is None and not (yield from connect()):  # closed by the test before
            return False
        yield from settings()  # before the reset: $22 locks at a reset
        n0 = T.mark(); app.softReset()
        yield from wait(lambda: any("rbl" in l for l in T.termlog[n0:]), 5)  # the greeting
        if T.alarm():  # none after a connect (the board restarts)
            app.unlock()
        app.sendGCode("G92.1 G49")  # kept by a reset of grblHAL, not a restart
        app.sendGCode("G53 G0 X0 Y0 Z0")  # a restart is at 0 (no homing)
        return (yield from idle(10))
    def run():
        for path in TESTFILES:
            name = os.path.basename(path)[:-3]
            if not claim(name): continue
            begin(name)
            if os.environ.get("NOCONNECT"): ok = True
            else: ok = (VARS or (yield from connect())) and (yield from fresh())
            T.log("connected", ok, T.state(), CNC.vars.get("version"), app.controller)
            try:
                gen = runpy.run_path(path)["tests"](T)
                for delay in gen:
                    if time.time() - T0 > TMO:
                        print(f"TMO: stopped after {TMO:.0f} s", flush=True)
                        gen.close(); break
                    yield delay
            except Exception:
                traceback.print_exc()
            end()
        if VARS and app.serial: yield from settings()  # as before the tests
    gen = run()
    step()

tkinter.Misc.mainloop = mainloop
sys.argv = ["bCNC"]
runpy.run_module("bCNC", run_name="__main__", alter_sys=True)
