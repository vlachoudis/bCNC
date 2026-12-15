import os
from t_stream import gen
def tests(T):
    app, CNC = T.app, T.CNC
    P = lambda n: os.path.join(T.here, n)
    yield from T.send("G54 G21 G90 G92.1")
    yield from T.send("G43.1Z0")
    yield from T.send("G0 X0 Y0 Z0")
    if T.want("alarmrun"):
        app.sendGCode("G1 X30 F300"); yield 1; app.softReset(); yield 2
        T.log("state", T.state())
        n0 = T.mark()
        T.runfile(P("m1.nc"), gen(20))
        yield 2
        T.check("run while ALARM: refused", not app.running and T.dialogs and "not Idle" in T.dialogs[-1] and not any(e.startswith("error:") for e in T.errs(n0)), f"run={app.running} dialogs={T.dialogs[-1:]} errs={T.errs(n0)} state={T.state()}")
        app.unlock(); yield 2
        yield from T.wait(lambda: T.state() == "Idle", 10)
        yield from T.send("G0 X0")
    if T.want("m0"):
        n0 = T.mark()
        T.runfile(P("m0.nc"), ["G21 G90", "G0 X5", "M0", "G0 X6", "M1", "G0 X7", "M30"])
        yield from T.wait(lambda: T.state().startswith("Hold"), 10); yield 1
        T.check("M0 -> Hold, running, pause flag", app.running and app._pause, f"{T.state()} run={app.running} pause={app._pause}")
        app.run(); yield 1   # Start = cycle start
        r = yield from T.wait(lambda: not app.running, 15)
        yield from T.settle()
        T.check("M0 resumed by Start, M1 ignored, M30 end", r and T.near(T.wpos()[:1], (7,)) and not T.errs(n0), f"{T.wpos()} {T.errs(n0)} {T.state()}")
    if T.want("short"):
        for prog in (["G0 X1"], ["(only comment)"], ["G0 X0", "%wait", "G0 X2", "%wait"]):
            n0 = T.mark()
            T.runfile(P("ms.nc"), prog)
            r = yield from T.wait(lambda: not app.running, 15)
            yield from T.settle()
            T.check(f"short program {prog}", r and not T.errs(n0), f"run={app.running} state={T.state()} w={T.wpos()} errs={T.errs(n0)}")
    if T.want("checkerr"):
        yield from T.send("$C")
        n0 = T.mark()
        # Many lines after an early error so compile is still running when
        # GRBL answers (check mode is instant); a purge would reset to Idle
        T.runfile(P("mc.nc"), gen(2000, bad=5))
        r = yield from T.wait(lambda: not app.running, 30)
        yield 3
        e = T.errs(n0)
        T.check("check mode error stops, stays in check",
                r and e[:1] in (["error:20"], ["error:36"])
                and T.state() == "Check" and T.dro().startswith("error:")
                and "G1X1Q5" in (CNC.vars["errline"] or "").replace(" ", ""),
                f"{e} state={T.state()} dro={T.dro()} errline={CNC.vars['errline']!r}")
        T.log("after check err", T.state(), T.dro())
        if T.state() == "Check":
            yield from T.send("$C")
        yield from T.wait(lambda: T.state() == "Idle", 10)
        yield from T.send("G0 X0 Y0 Z0")
    if T.want("closerun"):
        T.runfile(P("mcl.nc"), gen(300, 1000))
        yield from T.wait(lambda: T.state() == "Run", 10); yield 2
        app.close(); yield 2
        T.check("close during run", not app.running and app.serial is None, f"run={app.running} state={T.state()}")
        app.open(T.dev, 115200)
        r = yield from T.wait(lambda: T.state() == "Idle", 15); yield 2
        n0 = T.mark()
        T.runfile(P("m2.nc"), gen(10))
        r = yield from T.wait(lambda: not app.running, 30)
        yield from T.settle()
        T.check("run after close/reopen", r and not T.errs(n0) and T.near(T.wpos(), (1, 2, 5)), f"{T.wpos()} {T.errs(n0)}")
