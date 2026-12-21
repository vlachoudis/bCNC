def tests(T):
    app, CNC = T.app, T.CNC
    from CNCRibbon import Page
    d = app.dro; c = app.control; g = app.gstate
    def wcs_after():
        app.mcontrol.viewParameters(); app.mcontrol.viewState()
    def reset():  # until the greeting, not a fixed time
        n0 = T.mark(); app.softReset()
        yield from T.wait(lambda: any("rbl" in l for l in T.termlog[n0:]), 2.5)
        yield from T.idle()
    if T.want("zero"):
        yield from T.send("G21 G90 G54 G92.1 G0 X10 Y20 Z-3")
        for fn, ax in ((d.setX0, 0), (d.setY0, 1), (d.setZ0, 2)):
            yield from T.send("G10 L2 P1 X0 Y0 Z0")
            exp = list(T.mpos()); exp[ax] = 0
            fn(); yield from T.idle()
            ok = yield from T.wait(lambda: T.near(T.wpos(), exp), 1.5)
            T.check(f"{fn.__name__}", ok, f"w={T.wpos()}")
        yield from T.send("G10 L2 P1 X0 Y0 Z0")
        d.setXY0(); ok = yield from T.wait(lambda: T.near(T.wpos(), (0, 0, -3)), 1.5)
        T.check("setXY0", ok, f"w={T.wpos()}")
        yield from T.send("G10 L2 P1 X0 Y0 Z0")
        d.setXYZ0(); ok = yield from T.wait(lambda: T.near(T.wpos(), (0, 0, 0)), 1.5)
        T.check("setXYZ0", ok, f"w={T.wpos()}")
        # set WPOS entries
        d.xwork.delete(0, "end"); d.xwork.insert(0, "5"); d.setX()
        yield from T.wait(lambda: T.near(T.wpos()[:1], (5,)), 1.5)
        d.ywork.delete(0, "end"); d.ywork.insert(0, "-2.5"); d.setY()
        ok = yield from T.wait(lambda: T.near(T.wpos(), (5, -2.5, 0)), 1.5)
        T.check("set WPOS X5 Y-2.5", ok, f"w={T.wpos()} m={T.mpos()}")
    if T.want("switch"):
        import ControlPage
        yield from T.send("G10 L2 P1 X0 Y0 Z0")
        for i in range(6):
            yield from T.send(f"G10 L2 P{i+1} X{i*10} Y{i} Z0")
        yield from T.send("G54 G53 G0 X100 Y50 Z0")
        for i in range(6):
            ControlPage.wcsvar.set(i); g.wcsChange(); yield from T.idle()
            ok = yield from T.wait(lambda: T.near(T.wpos(), (100 - i*10, 50 - i, 0)) and CNC.vars["WCS"] == f"G{54+i}", 1.5)
            T.check(f"WCS button G{54+i}", ok, f"w={T.wpos()} WCS={CNC.vars['WCS']}")
        ControlPage.wcsvar.set(1); g.wcsChange(); yield from T.idle()
        # set zero in G55, check G54 untouched
        d.setX0(); yield from T.idle()
        app.sendGCode("$#")
        ok = yield from T.wait(lambda: abs(float(CNC.vars["G55"][0]) - 100) < 0.01 and abs(float(CNC.vars["G54"][0])) < 0.01, 3)
        T.check("zero X in G55 writes G55", ok, f"G54={CNC.vars['G54']} G55={CNC.vars['G55']}")
        ControlPage.wcsvar.set(0); g.wcsChange(); yield from T.idle()
        for i in range(6):
            yield from T.send(f"G10 L2 P{i+1} X0 Y0 Z0")
    if False:  # WCS has no G92 entry
        import ControlPage
        from CNC import WCS
        yield from T.send("G54 G0 X3 Y4 Z0")
        ControlPage.wcsvar.set(WCS.index("G92")); g.wcsChange(); yield 1.5
        T.log("WCS after selecting G92", CNC.vars["WCS"], "termlog tail", T.termlog[-4:])
        d.setXY0(); yield 1.5
        app.sendGCode("$#"); yield 1
        T.check("zero XY with G92 selected", T.near(T.wpos()[:2], (0, 0)), f"w={T.wpos()} G92={CNC.vars.get('G92')} WCS={CNC.vars['WCS']} errs={T.errs(0)[-2:]}")
        yield from T.send("G92.1")
        ControlPage.wcsvar.set(0); g.wcsChange(); yield 1
    if T.want("origin"):
        # far: the fast XY move at safe Z lasts several status reports
        yield from T.send("G54 G21 G90 G0 X100 Y100 Z-2")
        CNC.vars["safe"] = 3.5
        c.go2origin(); yield 0.5
        maxz = -99
        while True:
            maxz = max(maxz, T.wpos()[2])
            if T.state() == "Idle" and not app.queue.qsize() and not app.sline: break
            yield 0.05
        yield 0.5
        T.check("go to origin (safe 3.5)", T.near(T.wpos(), (0, 0, 0)) and abs(maxz - 3.5) < 0.05, f"w={T.wpos()} max z {maxz}")
        CNC.vars["safe"] = 3.0
    if T.want("moveto"):
        yield from T.send("G54 G21 G90 G0 X0 Y0 Z0")
        app.mcontrol.goto(12.5, -7, None); yield from T.idle(); yield 0.3
        T.check("canvas Move to", T.near(T.wpos(), (12.5, -7, 0)), f"w={T.wpos()}")
    if T.want("tlo"):
        g.tlo.delete(0, "end") if hasattr(g.tlo, "delete") else None
        try:
            g.tlo.set("1.5")
        except Exception:
            g.tlo.insert(0, "1.5")
        g.setTLO()
        ok = yield from T.wait(lambda: abs(float(CNC.vars["TLO"]) - 1.5) < 1e-3 and abs(T.wpos()[2] + 1.5) < 0.01, 1.5)
        T.check("TLO set from control", ok, f"TLO={CNC.vars['TLO']} w={T.wpos()}")
        yield from T.send("G43.1 Z0")
    if T.want("units"):
        # startup block G20, bCNC in mm
        yield from T.send("$N0=G20")
        yield from reset()
        yield from T.send("$G")
        T.log("modal after reset", CNC.vars["G"])
        yield from T.send("G53 G0 X0 Y0 Z0")
        yield from T.send("G10 L20 P1 X0 Y0 Z0")
        app.mcontrol.goto(10, None, None); yield from T.idle(); yield 0.3
        T.check("G20 startup: Move to X10 (mm)", T.near(T.wpos()[:1], (10,)), f"w={T.wpos()}")
        yield from reset()   # modal G20 again
        d.xwork.delete(0, "end"); d.xwork.insert(0, "5"); d.setX()
        ok = yield from T.wait(lambda: T.near(T.wpos()[:1], (5,)), 2)
        T.check("G20 startup: set WPOS X=5 (mm)", ok, f"w={T.wpos()} m={T.mpos()}")
        yield from T.send("G21 G10 L20 P1 X0 Y0 Z0")
        yield from reset()
        CNC.vars["safe"] = 3.0
        yield from T.send("G53 G0 X4 Y4 Z-10")  # far (G20: inch), see above
        yield from reset()
        c.go2origin(); yield 0.5
        maxz = -99
        while True:
            maxz = max(maxz, T.mpos()[2])
            if T.state() == "Idle" and not app.queue.qsize() and not app.sline: break
            yield 0.05
        T.check("G20 startup: go to origin safe Z 3 mm", abs(maxz - 3) < 0.5, f"max Z machine={maxz}")
        yield from reset()
        g.tlo.delete(0, "end"); g.tlo.insert(0, "1")
        g.setTLO(); ok = yield from T.wait(lambda: abs(float(CNC.vars["TLO"]) - 1) < 1e-3, 1.5)
        T.check("G20 startup: TLO 1 mm", ok, f"TLO={CNC.vars['TLO']}")
        yield from T.send("G21 G43.1 Z0")
        # probe goto2Probe
        CNC.vars["prbx"], CNC.vars["prby"], CNC.vars["prbz"] = 5.0, 6.0, -1.0
        yield from reset()
        Page.frames["Probe:Probe"].goto2Probe(); yield from T.idle(); yield 0.5
        T.check("G20 startup: goto probe pos (machine mm)", T.near(T.mpos(), (5, 6, -1)), f"m={T.mpos()}")
        yield from T.send("$N0=")
        yield from reset()
        yield from T.send("G21 G90 G53 G0 X0 Y0 Z0")
