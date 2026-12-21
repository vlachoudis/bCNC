import os, time
from t_stream import gen
def tests(T):
    app, CNC = T.app, T.CNC
    P = lambda n: os.path.join(T.here, n)
    if T.want("hold"):
        n0 = T.mark()
        T.runfile(P("h1.nc"), gen(300, 1500))
        yield from T.wait(lambda: T.state() == "Run", 10); yield 3
        app.pause()   # pause button
        r = yield from T.wait(T.hold, 5)
        yield from T.wait(lambda: T.state() != "Hold:1", 5)  # decelerating
        p1 = T.wpos(); yield 2; p2 = T.wpos()
        T.check("pause button holds", r and p1 == p2 and app.running and app._pause, f"{T.state()} {p1} {p2}")
        t_on_hold = time.time()
        app.run()  # Start while in Hold -> resume
        r = yield from T.wait(lambda: T.state() == "Run", 5)
        T.check("Start in Hold resumes", r, T.state())
        yield 2
        app.feedHold()
        yield from T.wait(T.hold, 5); yield 1
        app.pause()  # pause button again = resume
        r = yield from T.wait(lambda: T.state() == "Run", 5)
        T.check("pause button resumes", r, T.state())
        r = yield from T.wait(lambda: not app.running, 120)
        yield from T.settle()
        T.check("held run completes", r and T.near(T.wpos(), (1, 2, 5)) and not T.errs(n0), f"{T.wpos()} {T.errs(n0)}")
    if T.want("stop"):
        for prog_modes in ("G20 G91 G55", "G21 G90 G54"):
            yield from T.send("G10 L2 P2 X1 Y1 Z1")
            yield from T.send("G21 G90 G54 G0 X0 Y0 Z0")
            n0 = T.mark()
            L = [prog_modes.replace("G91", "G90"), "G0 X0 Y0", "F60"] + [f"G1 X{0.1*(i%2)} Y{0.05*i}" for i in range(200)]
            if "G91" in prog_modes: L += ["G91"] + ["G1 X0.01"] * 200
            T.runfile(P("h_stop.nc"), L)
            yield from T.wait(lambda: T.state() == "Run", 10)
            yield (12 if "G91" in prog_modes else 3)
            T.log("modes before stop", CNC.vars["G"])
            app.stopRun()
            r = yield from T.wait(lambda: not app.running and T.state() == "Idle", 15)
            yield from T.settle(3)
            yield 3
            exp = prog_modes.replace('G91', '').split()
            T.check(f"stop {prog_modes}: no alarm, Idle", r and not any("ALARM" in l for l in T.termlog[n0:]), f"{T.state()} errs={T.errs(n0)}")
            T.check(f"stop {prog_modes}: modes restored", all(g in CNC.vars["G"] for g in exp), f"G={CNC.vars['G']}")
            T.check(f"stop {prog_modes}: queues empty", app.queue.qsize() == 0 and not app.sline and app.buffer.size() == 0, f"q={app.queue.qsize()} sline={app.sline} buf={app.buffer.size()}")
            # run again after stop
            n0 = T.mark()
            T.runfile(P("h_after.nc"), gen(20))
            yield from T.wait(lambda: T.state() == "Run", 10)
            r = yield from T.wait(lambda: not app.running, 60)
            yield from T.settle()
            yield 3
            T.check(f"run after stop {prog_modes}", r and T.near(T.wpos(), (1, 2, 5)) and not T.errs(n0), f"{T.wpos()} {T.errs(n0)} G={CNC.vars['G']}")
        yield from T.send("G10 L2 P2 X0 Y0 Z0")
        yield from T.send("G21 G90 G54")
    if T.want("stopslow"):
        # low accel: hold takes > 1 s
        yield from T.send("$$")
        accel = CNC.vars.get("grbl_120", "500")  # restored at the end
        yield from T.send("$120=20")
        n0 = T.mark()
        T.runfile(P("h_slow.nc"), ["G21 G90 G0 X0", "G0 X150", "G0 X0"])
        yield from T.wait(lambda: T.state() == "Run", 10)
        yield 2.5
        T.log("speed at stop", CNC.vars.get("curfeed"))
        app.stopRun()
        yield from T.wait(lambda: not app.running, 15)
        yield 4
        T.check("stop while decelerating >1s: no ALARM", not any("ALARM" in l for l in T.termlog[n0:]), f"state={T.state()} errs={T.errs(n0)}")
        yield from T.wait(lambda: T.state() == "Idle", 10)
        yield from T.send(f"$120={accel}")
        yield from T.send("G0 X0")
    if T.want("holdidle"):
        # feed hold while idle then Start (#1654) and a manual cmd after
        app.feedHold(); yield 1
        T.log("hold at idle state", T.state(), app._pause)
        app.run(); yield 1
        r = yield from T.send("G0 X1")
        T.check("hold at idle -> start -> move", T.near(T.wpos()[:1], (1,)), f"{T.state()} {T.wpos()}")
        yield from T.send("G0 X0")
