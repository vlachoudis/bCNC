def tests(T):
    app, CNC = T.app, T.CNC
    T.check("connect", T.state() == "Idle", f"{T.state()} ctl={app.controller} ver={CNC.vars.get('version')}")
    r = yield from T.send("G90 G0 X10 Y5 Z-1")
    T.check("G0", T.near(T.wpos(), (10, 5, -1)), str(T.wpos()))
    yield from T.send("G0 X0 Y0 Z0")
