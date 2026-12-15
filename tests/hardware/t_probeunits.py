import time
def tests(T):
    app, CNC = T.app, T.CNC
    from CNCRibbon import Page
    pp = Page.frames["Probe:Probe"]; pp.warn = False
    PC = type(Page.frames["ProbeCommon"])
    def setent(e, v): e.delete(0, "end"); e.insert(0, v)
    setent(PC.probeFeed, "300"); setent(PC.fastProbeFeed, "0")
    setent(pp.probeXdir, ""); setent(pp.probeYdir, ""); setent(pp.probeZdir, "-2")
    CNC.inch = False
    yield from T.send("G10 L2 P1 X0 Y0 Z0")  # no offset left by other tests
    yield from T.send("G21 G90 G54 G0 X0 Y0 Z0")
    yield from T.send("$N0=G20")
    app.softReset(); yield 2.5; yield from T.idle()
    app.sendGCode("$G"); yield 1
    T.log("modal after reset", CNC.vars["G"])
    n0 = T.mark(); feeds = []
    pp.probe(); t0 = time.time()
    while time.time() - t0 < 6:
        if T.state() == "Run": feeds.append(CNC.vars["curfeed"])
        if T.state().startswith("ALARM"): break
        yield 0.05
    yield 1
    sent = [l for l in T.termlog[n0:] if "G38" in l]
    T.check("probe cmd carries G21 (bCNC mm, $N0=G20)", sent and sent[0].upper().startswith("G21") , f"sent={sent}")
    T.check("probe travel 2 mm -> ALARM:5 at Z-2", any("ALARM:5" in l for l in T.errs(n0)) and abs(T.mpos()[2] + 2) < 0.01, f"m={T.mpos()} errs={T.errs(n0)}")
    T.check("probe feed 300 mm/min", feeds and abs(max(feeds) - 300) < 5, f"feeds seen={sorted(set(feeds))}")
    app.softReset(); yield 1.5; app.unlock(); yield 1.5
    yield from T.wait(lambda: T.state() == "Idle", 10)
    # bCNC inch, controller G21: probe -0.1 in, feed 10 in/min
    CNC.inch = True
    yield from T.send("G21 G0 Z0")
    setent(PC.probeFeed, "10"); setent(pp.probeZdir, "-0.1")
    n0 = T.mark(); feeds = []
    pp.probe(); t0 = time.time()
    while time.time() - t0 < 8:
        if T.state() == "Run": feeds.append(CNC.vars["curfeed"])
        if T.state().startswith("ALARM"): break
        yield 0.05
    yield 1
    sent = [l for l in T.termlog[n0:] if "G38" in l]
    T.check("probe cmd carries G20 (bCNC inch)", sent and sent[0].upper().startswith("G20"), f"sent={sent}")
    T.check("probe inch travel 0.1in = 2.54 mm", abs(T.mpos()[2] + 2.54) < 0.01, f"m={T.mpos()}")
    T.check("probe inch feed 10 in/min = 254 mm/min", feeds and abs(max(feeds) - 254) < 5, f"feeds={sorted(set(feeds))}")
    CNC.inch = False
    app.softReset(); yield 1.5; app.unlock(); yield 1.5
    yield from T.send("$N0=")
    app.softReset(); yield 2.5; app.unlock(); yield 1
    yield from T.send("G21 G90 G0 X0 Y0 Z0")
