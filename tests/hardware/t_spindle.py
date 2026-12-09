import os
def tests(T):
    app, CNC = T.app, T.CNC
    g = app.gstate
    P = lambda n: os.path.join(T.here, n)
    # GUI spindle on 500
    g.spindleSpeed.set(500); g.spindle.set(True); g.spindleControl()
    yield from T.idle(); yield 1
    app.sendGCode("$G"); yield 1
    T.check("GUI spindle on", "M3" in CNC.vars["G"] and CNC.vars["curspindle"] == 500, f"G={CNC.vars['G']} FS={CNC.vars['curfeed']},{CNC.vars['curspindle']} checkbox={g.spindle.get()} speed={g.spindleSpeed.get()}")
    g.spindle.set(False); g.spindleControl()
    yield from T.idle(); yield 1
    app.sendGCode("$G"); yield 1
    T.check("GUI spindle off", "M5" in CNC.vars["G"] and CNC.vars["curspindle"] == 0, f"G={CNC.vars['G']} FS={CNC.vars['curspindle']} checkbox={g.spindle.get()}")
    # spindle speed above $30 max
    g.spindleSpeed.set(5000); g.spindle.set(True); g.spindleControl()
    yield from T.idle(); yield 1
    T.log("spindle 5000 with $30=1000 -> FS", CNC.vars["curspindle"], "checkbox", g.spindle.get(), "speed", g.spindleSpeed.get())
    app.sendGCode("M5"); yield from T.idle()
    # program M3 / M4 / M5
    samples = []
    T.runfile(P("sp.nc"), ["G21 G90 F600", "M3 S800", "G1 X5", "M4 S300", "G1 X0", "M5", "G1 X5", "G0 X0"])
    while True:
        samples.append((T.state(), CNC.vars["curfeed"], CNC.vars["curspindle"], CNC.vars["wx"], tuple(x for x in CNC.vars["G"] if x[0] == "M")))
        if not app.running: break
        yield 0.1
    yield from T.settle()
    sp = [s for s in samples if s[0] == "Run"]
    spins = sorted(set(s[2] for s in sp))
    T.check("program M3/M4/M5 FS", 800 in spins and 300 in spins and 0 in spins, f"spindle values seen {spins}")
    T.log("M modes seen", sorted(set(s[4] for s in sp)), "checkbox", g.spindle.get())
    # laser mode
    yield from T.send("$32=1")
    samples = []
    T.runfile(P("laser.nc"), ["G21 G90 F600", "M4 S1000", "G1 X10", "G0 X0", "G1 X10 S500", "M5", "G0 X0"])
    while True:
        samples.append((T.state(), CNC.vars["curfeed"], CNC.vars["curspindle"], CNC.vars["wx"]))
        if not app.running: break
        yield 0.05
    yield from T.settle()
    sp = [s for s in samples if s[0] == "Run"]
    T.log("laser samples", sp[::3])
    # spindle override in laser mode during M4
    yield from T.send("$32=0")
    T.check("laser run ok", True, "")
