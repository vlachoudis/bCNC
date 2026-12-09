def tests(T):
    app, CNC = T.app, T.CNC
    from CNCRibbon import Page
    sp = Page.frames["Serial"]
    sp.portCombo.set(T.dev); sp.baudCombo.set("115200")
    # auto-select: currently GRBL1; set GRBL0 and reopen
    app.close(); yield 1
    app.controllerSet("GRBL0")
    app.open(T.dev, 115200)
    yield from T.wait(lambda: T.state() == "Idle", 10); yield 2
    T.check("autoselect GRBL0->GRBL1", app.controller == "GRBL1", f"ctl={app.controller} mcontrol={type(app.mcontrol).__module__}")
    T.check("state Idle after autoselect", T.state() == "Idle", T.state())
    r = yield from T.send("G0 X3"); T.check("move after autoselect", T.near(T.wpos(), (3, 0, 0)), str(T.wpos()))
    # hard reset via GUI
    n0 = T.mark()
    app.hardReset(); yield 1
    r = yield from T.wait(lambda: T.state() == "Idle", 15); yield 2
    T.check("hard reset -> Idle", r and app.serial is not None, f"{T.state()} pos={T.mpos()}")
    # soft reset idle
    app.softReset(); yield 2
    r = yield from T.wait(lambda: T.state() == "Idle", 10)
    T.check("soft reset idle", r, T.state())
    # soft reset during motion -> ALARM:3 ; then unlock
    app.sendGCode("G1 X50 F300"); yield 1.5
    T.check("moving", T.state() == "Run", T.state())
    n0 = T.mark()
    app.softReset(); yield 2
    T.log("after reset in motion", T.state(), T.errs(n0), app._alarm, CNC.vars["color"])
    T.check("ALARM:3 shown", T.state().startswith("ALARM:3") or "ALARM:3" in " ".join(T.errs(n0)), f"{T.state()} {T.errs(n0)}")
    app.unlock(); yield 2
    r = yield from T.wait(lambda: T.state() == "Idle", 10)
    T.check("unlock after ALARM:3", r, f"{T.state()} color={CNC.vars['color']}")
    r = yield from T.send("G0 X0")
    T.check("move after unlock", T.near(T.wpos(), (0, 0, 0)), str(T.wpos()))
    # reopen as GRBL1 while controller... GRBL1->GRBL0? (only GRBL1 firmware, so check stays GRBL1)
    app.close(); yield 1
    T.check("closed state", T.state() == "Not connected", T.state())
    app.open(T.dev, 115200)
    r = yield from T.wait(lambda: T.state() == "Idle", 10); yield 2
    T.check("reopen", r, T.state())
    r = yield from T.send("G0 Y1")
    T.check("move after reopen", T.near(T.wpos(), (0, 1, 0)), str(T.wpos()))
    yield from T.send("G0 Y0")
