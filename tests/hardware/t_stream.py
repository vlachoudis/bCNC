import math, os, time
def gen(n, feed=3000, bad=None, extra=None):
    L = ["G21 G90 G17", "G0 X0 Y0 Z0", f"F{feed}"]
    for i in range(1, n + 1):
        a = 2 * math.pi * i / n * 3; rr = 20 * (0.5 + 0.5 * i / n)
        L.append(f"G1 X{rr*math.cos(a):.3f} Y{rr*math.sin(a):.3f} Z{-1-i%3*0.1:.3f}")
        if bad == i: L.append("G1 X1 Q5")
        if extra and i in extra: L += extra[i]
    L += ["G0 X10 Y0", "G2 X-10 Y0 I-10 J0", "G3 X10 Y0 I10 J0", "G0 Z5", "G0 X1 Y2"]
    return L
def tests(T):
    app, CNC = T.app, T.CNC
    P = lambda n: os.path.join(T.here, n)
    if T.want("run"):
        n0 = T.mark(); t0 = time.time()
        T.runfile(P("s_run.nc"), gen(400))
        yield from T.wait(lambda: T.state() == "Run", 10)
        r = yield from T.wait(lambda: not app.running, 200)
        yield from T.settle()
        T.check("run 400+arcs", r and T.near(T.wpos(), (1, 2, 5)) and not T.errs(n0), f"{time.time()-t0:.1f}s pos={T.wpos()} errs={T.errs(n0)} gcount={app._gcount}/{app._runLines}")
    if T.want("check"):
        yield from T.send("$C")
        T.check("check mode on", T.state() == "Check", T.state())
        L = gen(2000)
        n0 = T.mark(); t0 = time.time()
        T.runfile(P("s_chk.nc"), L)
        r = yield from T.wait(lambda: not app.running, 120)
        dt = time.time() - t0
        T.check("check mode run", r and not T.errs(n0), f"{len(L)} lines {dt:.1f}s {len(L)/dt:.0f} l/s errs={T.errs(n0)[:3]} state={T.state()}")
        yield 3
        T.log("state after check-run", T.state(), "G", CNC.vars["G"])
        if T.state() == "Check":
            yield from T.send("$C")
        yield from T.wait(lambda: T.state() == "Idle", 10)
        T.check("check mode off", T.state() == "Idle", T.state())
    if T.want("error"):
        n0 = T.mark()
        T.runfile(P("s_err.nc"), gen(200, 1500, bad=50))
        yield from T.wait(lambda: T.state() == "Run", 10)
        r = yield from T.wait(lambda: not app.running, 60)
        yield 3
        e = T.errs(n0)
        T.check("error stops run", r and e and "error:" in e[0], f"run={app.running} state={T.state()} errs={e}")
        T.check("errline", CNC.vars["errline"].strip() == "G1X1Q5", repr(CNC.vars["errline"]))
        T.log("state after error", T.state(), "dro", T.dro(), "alarm", app._alarm, "pos", T.wpos(), "queue", app.queue.qsize(), "sline", app.sline)
        yield from T.wait(lambda: T.state() == "Idle", 10)
        T.check("error stays on DRO", T.dro().startswith("error:"), T.dro())
        T.check("Idle after error stop", T.state() == "Idle", T.state())
        # rerun right away
        n0 = T.mark()
        T.runfile(P("s_after.nc"), gen(30))
        yield from T.wait(lambda: T.state() == "Run", 10)
        r = yield from T.wait(lambda: not app.running, 60)
        yield from T.settle()
        T.check("rerun after error", r and T.near(T.wpos(), (1, 2, 5)) and not T.errs(n0), f"pos={T.wpos()} errs={T.errs(n0)}")
    if T.want("long"):
        # lines at/over the line limit and buffer size; comments; empty lines
        n0 = T.mark()
        pad = lambda s, n: s + "0" * (n - len(s))  # trailing zeros keep the value
        L = ["G21 G90 F2000", "",
             "(a comment only line)", "; semicolon comment",
             "G1 X1.5" + "0" * 70 + " Y1",     # 79 chars
             "G1 X2.5" + "0" * 71 + " Y1",     # 80 chars
             "G1 X3.5" + "0" * 72 + " Y1",     # 81 chars -> error:11 expected? 
             "G1 X4 (" + "c" * 150 + ") Y2",   # paren comment stripped by bCNC
             "G1 X5 Y3 ;" + "c" * 140,          # ; comment 150 chars
             "G1 X6 Y4", "", "", "G0 X0 Y0"]
        T.runfile(P("s_long.nc"), L)
        r = yield from T.wait(lambda: not app.running, 60)
        yield 2
        T.check("long lines", r, f"pos={T.wpos()} errs={T.errs(n0)} errline={CNC.vars['errline']!r} state={T.state()}")
        yield from T.settle()
    if T.want("eeprom"):
        n0 = T.mark()
        ex = {20: ["G10 L20 P2 X0 Y0 Z0", "$N1=G4P0", "G10 L2 P3 X1 Y2 Z3", "G28.1", "G30.1"],
              60: ["G10 L2 P2 X0 Y0 Z0", "G28.1", "G10 L20 P3 X0 Y0 Z0"]}
        L = gen(120, 3000, extra=ex)
        T.runfile(P("s_eeprom.nc"), L)
        r = yield from T.wait(lambda: not app.running, 120)
        yield from T.settle()
        T.check("eeprom lines mid program", r and not T.errs(n0) and T.near(T.wpos(), (1, 2, 5)), f"pos={T.wpos()} errs={T.errs(n0)} gcount={app._gcount}/{app._runLines}")
        yield from T.send("G10 L2 P3 X0 Y0 Z0")
