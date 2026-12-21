import os, time
def tests(T):
    app, CNC = T.app, T.CNC
    CNC.vars.update(dict(toolchangex=10, toolchangey=10, toolchangez=-1, toolprobex=20, toolprobey=20, toolprobez=-2, tooldistance=5, prbfeed=300, fastprbfeed=0, prbcmd="G38.2"))
    P = lambda n: os.path.join(T.here, n)
    prog = ["G21 G90 G54", "G0 X1 Y1 Z0", "M3 S500", "G1 X2 F500", "T2 M6", "G0 X3 Y3", "G1 X4 F500", "M5", "G0 X0 Y0"]
    yield from T.send("G54 G21 G90 G0 X0 Y0 Z0")
    for pol in (int(x) for x in (os.environ.get("POL") or "0,1,4,2,3").split(",")):
        CNC.toolPolicy = pol; CNC.toolWaitAfterProbe = True
        app.gcode.cnc._lastTool = None
        n0 = T.mark()
        T.runfile(P(f"tc{pol}.nc"), prog)
        holds = []
        t0 = time.time()
        while app.running and time.time() - t0 < 60:
            st = T.state()
            if st.startswith("Hold") or st == "Tool":  # Tool: grblHAL
                holds.append((round(time.time()-t0,1), CNC.vars.get("msg"), app._msg, T.mpos()))
                yield 1.0
                app.resume(); yield 0.5
            yield 0.1
        yield 3
        T.log(f"policy {pol}: holds {holds}")
        T.check(f"tool policy {pol}", not app.running, f"state={T.state()} errs={T.errs(n0)} w={T.wpos()} holds={len(holds)} errline={CNC.vars['errline']!r}")
        if T.state() != "Idle":
            app.softReset(); yield 1.5; app.unlock(); yield 1.5
        yield from T.settle()
        app.sendGCode("$G"); yield 1
        T.log(f"policy {pol} G after: {CNC.vars['G']}")
        yield from T.send("G54 G21 G90 G0 X0 Y0 Z0")
