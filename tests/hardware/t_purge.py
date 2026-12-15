import os
def tests(T):
    app, CNC = T.app, T.CNC
    P = lambda n: os.path.join(T.here, n)
    def dump(tag):
        T.log(tag, "G92", CNC.vars.get("G92"), "TLO", CNC.vars.get("TLO"), "w", T.wpos(), "m", T.mpos(), "G", CNC.vars["G"])
    for units in ("G21", "G20"):
        yield from T.send("G21 G90 G54 G92.1")
        yield from T.send("G0 X10 Y10 Z0")
        yield from T.send("G92 X0 Y0")          # user zeroes with G92
        yield from T.send("G43.1 Z1")           # TLO 1 mm
        yield from T.send("$#"); yield 1
        dump("before")
        n0 = T.mark()
        T.runfile(P("p.nc"), [f"{units} G90", "G0 X0.1 Y0.1", "G0 X0 Y0"])
        r = yield from T.wait(lambda: not app.running, 30)
        yield from T.settle(4)
        yield from T.send("$#"); yield 1
        dump("after job " + units)
        T.check(f"job end ({units} prog) keeps G92", T.near(T.wpos()[:2], (0, 0)), f"w={T.wpos()} m={T.mpos()} G92={CNC.vars.get('G92')}")
        T.check(f"job end ({units} prog) keeps TLO=1", abs(float(CNC.vars.get("TLO")) - 1.0) < 1e-3, f"TLO={CNC.vars.get('TLO')}")
    yield from T.send("G21 G92.1 G43.1 Z0 G0 X0 Y0 Z0")
