import time
def tests(T):
    app, CNC = T.app, T.CNC
    from CNCRibbon import Page
    sp = Page.frames["Serial"]; sp.portCombo.set(T.dev); sp.baudCombo.set("115200")
    for k, v in (("$130", 5), ("$131", 5), ("$132", 3), ("$25", 300), ("$24", 25), ("$22", 1)):
        yield from T.send(f"{k}={v}")
    n0 = T.mark()
    app.hardReset(); yield 1
    yield from T.wait(lambda: app.serial is not None and T.state() not in ("Connected", "Not connected"), 15); yield 3
    T.check("connect with homing lock -> Alarm", T.state().startswith("Alarm") or T.state().startswith("ALARM"), f"state={T.state()} color={CNC.vars['color']} msgs={[l for l in T.termlog[n0:] if 'MSG' in l or 'ALARM' in l]}")
    n0 = T.mark()
    app.home(); t0 = time.time()
    r = yield from T.wait(lambda: "ALARM:9" in " ".join(T.termlog[n0:]) or T.state().startswith("ALARM"), 30)
    T.check("$H without switches -> ALARM:9", any("ALARM:9" in l for l in T.errs(n0)) or T.state().startswith("ALARM:9"), f"after {time.time()-t0:.1f}s state={T.state()} errs={T.errs(n0)} queue={app.queue.qsize()} sline={app.sline}")
    yield 2
    T.log("state 2s after alarm", T.state(), "sline", app.sline, "color", CNC.vars["color"])
    n0 = T.mark()
    app.unlock(); yield 2
    T.log("after $X", T.state(), T.termlog[n0:])
    if T.state() != "Idle":
        app.softReset(); yield 2; app.unlock(); yield 2
    r = yield from T.wait(lambda: T.state() == "Idle", 10)
    T.check("$X after ALARM:9 -> Idle", r, f"{T.state()} {T.termlog[n0:]}")
    n0 = T.mark()
    yield from T.send("G91 G0 X-1"); yield from T.send("G90")
    T.check("move after homing alarm", not T.errs(n0), f"{T.errs(n0)} {T.state()}")
    # reset in hold during homing? skip. Restore
    for k, v in (("$22", 0), ("$130", 200), ("$131", 200), ("$132", 200), ("$25", 500), ("$24", 25)):
        yield from T.send(f"{k}={v}")
    app.softReset(); yield 2
    yield from T.idle()
