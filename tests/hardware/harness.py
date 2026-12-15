#!/usr/bin/env python3
"""Drive the real bCNC GUI against a controller: see README.md.

python harness.py t_xxx.py  env: DEV (port, required), CTL (bCNC controller,
default GRBL1), OUT (logs, default ./logs), ONLY, NOCONNECT, LOGSTATUS.
A test file defines tests(T), a generator yielding the seconds to wait.
"""
import os, runpy, sys, time, tkinter, traceback
DEV = os.environ["DEV"]
OUT = os.path.abspath(os.environ.get("OUT", "logs"))
os.makedirs(OUT, exist_ok=True)
TESTFILE = os.path.abspath(sys.argv[1])
sys.path.insert(0, os.path.dirname(TESTFILE))  # from t_stream import gen
ONLY = os.environ.get("ONLY", "").split(",") if os.environ.get("ONLY") else None
_mainloop = tkinter.Misc.mainloop
_hooked = []
results = []
T0 = time.time()
LOG = open(os.path.join(OUT, os.path.basename(TESTFILE) + ".wire"), "w")

def wlog(*a):
    LOG.write(f"{time.time()-T0:8.3f} " + " ".join(str(x) for x in a) + "\n"); LOG.flush()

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
    T.state = lambda: CNC.vars["state"]
    T.hold = lambda: T.state().startswith("Hold")  # Grbl 0.9: Hold, 1.1: Hold:0
    T.dro = lambda: app.statusText()
    def wait(cond, timeout, poll=0.05):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if cond(): return True
            yield poll
        return cond()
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
    def settle(t=2):
        t0 = time.time()
        while (time.time() - t0 < t or app._purge or app.queue.qsize()
               or app.running or T.state() not in ("Idle", "Check")):
            if time.time() - t0 > 25: break
            yield 0.1
    T.settle = settle
    def idle(timeout=20):
        n0 = T.nstat
        r = yield from wait(lambda: T.nstat >= n0 + 2 and T.state() == "Idle" and not app.queue.qsize() and not app.sline and not app._purge, timeout)
        return r
    T.idle = idle
    def runfile(path, lines):
        with open(path, "w") as f: f.write("\n".join(lines) + "\n")
        app.load(path); app.run()
    T.runfile = runfile
    def sendwait(cmd, timeout=15):
        app.sendGCode(cmd); yield 0.3
        r = yield from idle(timeout)
        return r
    T.send = sendwait
    T.here = OUT  # the programs written by the tests
    T.dev = DEV
    T.SenderMod = SenderMod
    ns = runpy.run_path(TESTFILE)
    gen = ns["tests"](T)
    def step():
        try:
            delay = next(gen)
        except StopIteration:
            return finish()
        except Exception:
            traceback.print_exc(); return finish()
        app.after(int((delay or 0.05) * 1000), step)
    def finish():
        print("\n================ RESULTS ================")
        for name, ok, info in results:
            print(f"{'PASS' if ok else 'FAIL'}  {name}  {info}")
        sys.stdout.flush()
        def bye():
            try: app.close()
            except Exception: traceback.print_exc()
            os._exit(0)
        app.after(200, bye)
    if os.environ.get("NOCONNECT"):
        step(); return
    app.controllerSet(os.environ.get("CTL", "GRBL1"))
    app.open(DEV, 115200); app.enable()
    def connected():
        ok = yield from wait(lambda: T.state() == "Idle" or T.state().startswith("ALARM") or T.state()=="Alarm", 15)
        ok = ok and (yield from wait(lambda: bool(CNC.vars.get("version")), 10))
        yield 1.5
        T.log("connected", ok, T.state(), CNC.vars.get("version"), app.controller)
        yield from ns["tests"](T)
    gen = connected()
    step()

tkinter.Misc.mainloop = mainloop
sys.argv = ["bCNC"]
runpy.run_module("bCNC", run_name="__main__", alter_sys=True)
