import os, random
# grblHAL manual tool change (#1602), tool policy "Send M6 commands": sets
# $341=1 (homing without switches: $H only sets the position), restores the
# settings read before. Not grblHAL ($341 unknown): nothing tested.
def tests(T):
    app, CNC = T.app, T.CNC
    P = lambda n: os.path.join(T.here, n)
    yield from T.send("$$"); yield 1
    keys = (341, 22, 44, 45, 46)
    saved = {k: CNC.vars.get(f"grbl_{k}") for k in keys}
    if saved[341] is None:
        T.log("not grblHAL: no $341, skipped"); return
    tool = random.randrange(10, 90, 4)  # grblHAL ignores M6 of the current tool
    old = CNC.toolPolicy
    CNC.toolPolicy = 0  # Send M6 commands
    sent = lambda n0: [l.replace(" ", "") for l in T.termlog[n0:]]

    def home():  # the reset of a purge forgets the homing
        app.unlock(); yield 0.5
        yield from T.send("$H")
        yield from T.send("G10 L20 P1 X0 Y0 Z0")
        yield from T.send("G21 G90 G54")

    def toolState():
        r = yield from T.wait(lambda: app._toolChange and T.state() == "Tool", 15)
        return r

    try:
        for line in ("$341=1", "$22=33", "$44=0", "$45=0", "$46=0"):
            yield from T.send(line)
        yield from home()
        if T.want("job"):
            n0 = T.mark()
            T.runfile(P("tc_job.nc"), ["G21 G90 G54", "G0 X1", f"M6 T{tool}", "G0 X2", "G0 X3"])
            r = yield from toolState()
            T.check("job: Tool state", r, T.state())
            yield 1
            T.check("job: nothing after M6 sent", T.near(T.wpos(), (1, 0, 0)) and "G0X2" not in sent(n0), f"{T.wpos()}")
            app.mcontrol.jog("X0.5")  # the user jogs
            r = yield from T.wait(lambda: T.near(T.wpos(), (1.5, 0, 0)), 10)
            T.check("job: jog during the tool change", r, f"{T.wpos()}")
            app.sendGCode("G10 L20 P1 Z0"); yield 1  # touch off
            app.pause()  # cycle start
            r = yield from T.wait(lambda: not app.running, 30)
            yield from T.idle()
            T.check("job: ends after cycle start", r and T.near(T.wpos(), (3, 0, 0)) and not T.errs(n0), f"{T.wpos()} {T.errs(n0)}")
            tool += 1
            yield from home()
        if T.want("macro"):
            # lines after M6 not of a program: they wait after M6 too
            n0 = T.mark()
            app.submit(["G21 G90 G54", "G0 X1", f"M6 T{tool}", "G0 X2", "G0 X4"])
            r = yield from toolState()
            T.check("macro: Tool state", r, T.state())
            yield 1
            app.mcontrol.jog("Y0.5")
            r = yield from T.wait(lambda: T.near(T.wpos(), (1, 0.5, 0)), 10)
            T.check("macro: jog", r, f"{T.wpos()}")
            app.sendGCode("G10 L20 P1 Z0"); yield 1  # grblHAL: touch off first
            app.pause()
            # grblHAL goes back to the position of M6 (Y0), then X2, X4
            r = yield from T.wait(lambda: T.near(T.wpos(), (4, 0, 0)) and not app.programs, 30)
            T.check("macro: the lines after M6 executed", r and not T.errs(n0), f"{T.wpos()} {T.errs(n0)}")
            tool += 1
            yield from home()
        if T.want("stop"):
            n0 = T.mark()
            T.runfile(P("tc_stop.nc"), ["G21 G90 G54", "G0 X1", f"M6 T{tool}", "G0 X2"])
            r = yield from toolState()
            app.stopRun()
            r = r and (yield from T.wait(lambda: not app.running and not app._toolChange and T.state() in ("Idle", "Alarm"), 15))
            T.check("stop during the tool change", r and "G0X2" not in sent(n0), f"{T.state()} {T.wpos()}")
    finally:
        CNC.toolPolicy = old
    yield from T.settle()
    app.unlock(); yield 0.5
    for k in keys:
        yield from T.send(f"${k}={saved[k]}")
    yield from T.send("$$"); yield 1
    T.check("settings restored", all(CNC.vars.get(f"grbl_{k}") == saved[k] for k in keys), str(saved))
