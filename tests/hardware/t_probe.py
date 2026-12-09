import os
def tests(T):
    app, CNC = T.app, T.CNC
    from CNCRibbon import Page
    pp = Page.frames["Probe:Probe"]; pp.warn = False
    PC = type(Page.frames["ProbeCommon"])
    def setent(e, v):
        e.delete(0, "end"); e.insert(0, v)
    setent(PC.probeFeed, "300"); setent(PC.fastProbeFeed, "0")
    yield from T.send("G21 G90 G54 G0 X0 Y0 Z0")
    def recover():
        app.softReset(); yield 1.5; app.unlock(); yield 1.5
        yield from T.wait(lambda: T.state() == "Idle", 10)
    # G38.2 no contact -> ALARM:5
    setent(pp.probeXdir, ""); setent(pp.probeYdir, ""); setent(pp.probeZdir, "-5")
    n0 = T.mark(); probes0 = len(app.gcode.probe.points) if hasattr(app.gcode.probe, "points") else None
    pp.probe(); yield 4
    T.check("G38.2 no contact -> ALARM:5", any("ALARM:5" in l for l in T.errs(n0)), f"state={T.state()} errs={T.errs(n0)} prb={CNC.vars['prbx'],CNC.vars['prby'],CNC.vars['prbz']} color={CNC.vars['color']}")
    T.log("after ALARM:5: queue", app.queue.qsize(), "sline", app.sline, "running", app.running, "alarm", app._alarm)
    # commands while in alarm
    n0 = T.mark()
    app.sendGCode("G0 X1"); yield 1
    T.log("G0 in alarm ->", T.termlog[n0:], T.state())
    yield from recover()
    T.check("recover after ALARM:5", T.state() == "Idle", T.state())
    # G38.3 no error
    n0 = T.mark()
    yield from T.send("G38.3 Z-8 F300")
    T.check("G38.3 no contact: no error", not T.errs(n0) and T.state() == "Idle" and abs(T.wpos()[2] + 8) < 0.01 , f"{T.errs(n0)} w={T.wpos()}")
    yield from T.send("G0 Z0")
    # ALARM:4 by inverting
    yield from T.send("$6=1")
    n0 = T.mark()
    pp.probe(); yield 3
    T.check("G38.2 probe already triggered -> ALARM:4", any("ALARM:4" in l for l in T.errs(n0)), f"state={T.state()} errs={T.errs(n0)}")
    yield from recover()
    yield from T.send("$6=0")
    # probe center (run with %wait) failing on first probe
    n0 = T.mark()
    pp.diameter.set("10") if hasattr(pp.diameter, "set") else (pp.diameter.delete(0,"end"), pp.diameter.insert(0, "10"))
    pp.probeCenter(); yield 1
    r = yield from T.wait(lambda: not app.running, 20)
    yield 3
    T.check("probe center: ALARM stops the run", r and any("ALARM:5" in l for l in T.errs(n0)), f"run={app.running} state={T.state()} errs={T.errs(n0)} q={app.queue.qsize()}")
    T.log("after probe center fail, G", CNC.vars["G"])
    yield from recover()
    app.sendGCode("$G"); yield 1
    T.check("probe center fail: G90 restored", "G90" in CNC.vars["G"], f"G={CNC.vars['G']}")
    # run an autolevel-like program with probe mid program
    n0 = T.mark()
    T.runfile(os.path.join(T.here, "prb.nc"), ["G21 G90", "G0 X1", "G38.2 Z-3 F200", "G0 Z0", "G0 X2"])
    r = yield from T.wait(lambda: not app.running, 20); yield 3
    T.check("program probe fail stops run", r and any("ALARM:5" in l for l in T.errs(n0)), f"{T.errs(n0)} state={T.state()}")
    yield from recover()
    n0 = T.mark()
    yield from T.send("G90 G0 X0 Y0 Z0")
    T.check("motion after recover", T.near(T.wpos(), (0, 0, 0)) and not T.errs(n0), f"{T.wpos()} {T.errs(n0)}")
