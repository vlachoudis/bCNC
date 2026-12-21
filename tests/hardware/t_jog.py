import os, time
from t_stream import gen
def tests(T):
    app, CNC = T.app, T.CNC
    c = app.control
    P = lambda n: os.path.join(T.here, n)
    yield from T.send("G21 G90 G0 X0 Y0 Z0")
    if T.want("buttons"):
        for step, fn, exp in ((1, c.moveXup, (1, 0, 0)), (0.1, c.moveYdown, (1, -0.1, 0)),
                              (5, c.moveXupYup, (6, 4.9, 0)), (2, c.moveXdownYdown, (4, 2.9, 0)),
                              (0.5, c.moveZup, (4, 2.9, 0.5)), (0.5, c.moveZdown, (4, 2.9, 0))):
            c.step.set(step); fn()
            yield from T.idle(); yield 0.3
            T.check(f"jog btn {fn.__name__} step {step}", T.near(T.wpos(), exp), f"w={T.wpos()} exp={exp}")
        yield from T.send("G0 X0 Y0 Z0")
    if T.want("keys"):
        c.step.set(10); app.canvas.focus_force(); yield 0.5
        t0 = time.time()
        app.canvas.event_generate("<KeyPress-Right>", when="tail")
        for i in range(60):
            yield 0.033
            app.canvas.event_generate("<KeyRelease-Right>", when="tail")
            app.canvas.event_generate("<KeyPress-Right>", when="tail")
        app.canvas.event_generate("<KeyRelease-Right>", when="tail")
        yield 0.06
        xr = T.wpos()[0]; tr = time.time()
        r = yield from T.wait(lambda: T.state() == "Idle", 10)
        T.check("held key: stops promptly after release", time.time() - tr < 1.0, f"x at release {xr}, final {T.wpos()[0]}, stop took {time.time()-tr:.2f}s, held {tr-t0:.1f}s")
        yield from T.send("G0 X0 Y0 Z0")
    if T.want("run"):
        T.runfile(P("j.nc"), gen(200, 1500))
        yield from T.wait(lambda: T.state() == "Run", 10); yield 1
        n0 = T.mark()
        c.step.set(10); c.moveXup()
        app.canvas.focus_force()
        app.canvas.event_generate("<KeyPress-Up>", when="tail"); yield 0.1
        app.canvas.event_generate("<KeyRelease-Up>", when="tail"); yield 1
        T.check("jog during run refused", not any("$J" in l for l in T.termlog[n0:]) and not T.errs(n0), f"{[l for l in T.termlog[n0:] if '$J' in l]} {T.errs(n0)}")
        app.feedHold(); yield from T.wait(T.hold, 5)
        n0 = T.mark()
        c.moveXup(); yield 1
        T.check("jog during Hold of run refused", not any("$J" in l for l in T.termlog[n0:]), f"{T.termlog[n0:]}")
        app.stopRun()
        yield from T.settle()
    if T.want("holdidle"):
        app.feedHold(); yield 1
        n0 = T.mark()
        T.log("state", T.state(), app._pause)
        c.step.set(1); c.moveXup(); yield 1.5
        T.log("jog in idle-hold ->", T.termlog[n0:], T.state())
        app.resume(); yield 1
        yield from T.idle()
        T.log("after resume", T.state(), T.wpos(), T.errs(n0))
    if T.want("inchmodal"):
        # controller modal G20, bCNC mm
        yield from T.send("G20")
        c.step.set(1); x0 = T.wpos()[0]; c.moveXup()
        yield from T.idle(); yield 0.3
        T.check("jog 1mm while controller G20", abs(T.wpos()[0] - x0 - 1) < 0.01, f"dx={T.wpos()[0]-x0}")
        app.sendGCode("$G"); yield 1
        T.check("controller still G20 after jog", "G20" in CNC.vars["G"], str(CNC.vars["G"]))
        yield from T.send("G21 G0 X0")
    if T.want("cancel"):
        # A key released as its jog repeats: the cancel right after a $J.
        # grblHAL never acknowledged that $J (the next line waited for it),
        # GRBL 1.1 refused a line sent while the jog stopped (error:9)
        write = app.serial_write
        def racing(data):
            r = write(data)
            if isinstance(data, str) and data.startswith("$J"):
                app.serial_write = write
                app.mcontrol.jogStop()
            return r
        for i in range(4):
            yield from T.send("G21 G90 G0 X0 Y0 Z0")
            n0 = T.mark()
            app.mcontrol.jog("X100")
            yield from T.wait(lambda: T.state() == "Jog", 2)  # jogging
            app.serial_write = racing
            app.mcontrol.jog("X100")
            r = yield from T.send("G0 X1")
            app.serial_write = write
            ok = r and T.near(T.wpos()[:1], (1,)) and not T.errs(n0)
            T.check(f"line after a jog cancel {i}", ok, f"w={T.wpos()} {T.errs(n0)} sline={app.sline}")
            if not ok:  # known bug: once is enough, a reset drops the line waiting for its ok
                app.softReset(); yield 2; break
        yield from T.send("G0 X0")
    if T.want("softlimit"):
        yield from T.send("$22=1"); yield from T.send("$20=1")
        yield from T.send("$130=50"); yield from T.send("$131=50"); yield from T.send("$132=20")
        app.softReset(); yield 2
        T.log("after reset w/ homing enabled", T.state())
        app.unlock(); yield 1.5
        yield from T.idle(5)
        n0 = T.mark()
        c.step.set(5); c.moveXup(); yield 1.5
        T.check("jog beyond soft limit -> error:15, no alarm", any("error:15" in l for l in T.errs(n0)) and not any("ALARM" in l for l in T.errs(n0)), f"{T.errs(n0)} state={T.state()} color={CNC.vars['color']}")
        yield from T.wait(lambda: T.state() == "Idle", 5)
        T.log("state after error:15", T.state(), "dro", T.dro(), "alarm flag", app._alarm, "color", CNC.vars["color"])
        n0 = T.mark()
        c.moveXdown(); yield from T.idle(); yield 0.3
        T.check("jog inside after error", abs(T.mpos()[0] + 5) < 0.01 and not T.errs(n0), f"m={T.mpos()} {T.errs(n0)}")
        # held key towards a limit
        c.step.set(10); app.canvas.focus_force()
        app.canvas.event_generate("<KeyPress-Left>", when="tail")
        for i in range(90):
            yield 0.033
            app.canvas.event_generate("<KeyRelease-Left>", when="tail")
            app.canvas.event_generate("<KeyPress-Left>", when="tail")
        app.canvas.event_generate("<KeyRelease-Left>", when="tail")
        yield 2
        T.log("held key to the limit: m", T.mpos(), "state", T.state(), "errs", T.errs(n0)[:3], len(T.errs(n0)))
        # soft limit alarm via G-code
        n0 = T.mark()
        app.sendGCode("G53 G0 X10")  # no Idle to wait for
        alarm = lambda: any("ALARM:2" in l for l in T.errs(n0)) or T.state().startswith("ALARM:2")
        # or at X10: not stopped by the soft limit
        yield from T.wait(lambda: alarm() or (not app.sline and T.near(T.mpos()[:1], (10,))), 16)
        T.check("G0 beyond soft limit -> ALARM:2", alarm(), f"{T.errs(n0)} {T.state()}")
        yield 1  # a reset right after ALARM:2 is lost (GRBL 1.1h hangs)
        app.softReset(); yield 2; app.unlock(); yield 2
        yield from T.wait(lambda: T.state() == "Idle", 5)
        T.check("recover from ALARM:2", T.state() == "Idle", T.state())
        # program run hitting soft limit
        n0 = T.mark()
        T.runfile(P("sl.nc"), ["G21 G90 G53 G0 X-10", "G53 G1 X-20 F2000", "G53 G0 X5", "G53 G0 X-30"])
        r = yield from T.wait(lambda: not app.running, 20)
        yield 2
        T.check("run with soft limit: stops", r and any("ALARM:2" in l for l in T.errs(n0)), f"run={app.running} {T.errs(n0)} {T.state()} m={T.mpos()}")
        app.softReset(); yield 2; app.unlock(); yield 2
        yield from T.wait(lambda: T.state() == "Idle", 5)
        T.check("recover after run ALARM:2", T.state() == "Idle", T.state())
        # the settings: restored by the harness
