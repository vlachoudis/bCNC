def tests(T):
    app, CNC = T.app, T.CNC
    yield from T.send("G10 L2 P1 X25.4 Y0 Z0")
    yield from T.send("G54 G21 G90 G0 X0 Y0 Z0")
    for rep in (1, 0):
        yield from T.send(f"$13={rep}")
        for inch in (False, True):
            CNC.inch = inch
            yield from T.send("G21 G90 G0 X0 Y0 Z0")
            # jog step 1 X+ via GUI
            app.control.step.set(1)
            app.control.moveXup()
            yield from T.idle()
            yield 0.5
            unit = 25.4 if inch else 1.0
            exp_mm = unit
            T.log(f"$13={rep} inch={inch} after jog X+1: w={T.wpos()} m={T.mpos()}")
            # read raw expectation: wpos in reported units
            rep_div = 25.4 if rep else 1.0
            T.check(f"$13={rep} bCNC inch={inch} jog 1 unit", abs(T.wpos()[0] - exp_mm / rep_div) < 0.002,
                    f"w={T.wpos()} expected {exp_mm/rep_div:.4f}")
            # move to via goto (canvas Move to uses mcontrol.goto)
            app.mcontrol.goto(2, None, None)
            yield from T.idle()
            yield 0.5
            T.check(f"$13={rep} bCNC inch={inch} goto X2", abs(T.wpos()[0] - 2 * unit / rep_div) < 0.002, f"w={T.wpos()}")
            # set WPOS X=5 then check
            app.mcontrol._wcsSet("5", None, None)
            yield 1.0; yield from T.idle()
            yield 1.0
            T.check(f"$13={rep} bCNC inch={inch} set wpos X5", abs(T.wpos()[0] - 5 * unit / rep_div) < 0.002, f"w={T.wpos()} m={T.mpos()}")
            yield from T.send("G10 L2 P1 X25.4 Y0 Z0")
    CNC.inch = False
    yield from T.send("$13=0")
    yield from T.send("G10 L2 P1 X0 Y0 Z0")
    yield from T.send("G21 G90 G0 X0 Y0 Z0")
