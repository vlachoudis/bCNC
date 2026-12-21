import os, time, threading
from t_stream import gen
def tests(T):
    app, CNC = T.app, T.CNC
    g = app.gstate
    P = lambda n: os.path.join(T.here, n)
    trace = []
    stop = [False]
    def watch():
        last = None
        while not stop[0]:
            v = (CNC.vars["OvFeed"], CNC.vars["OvRapid"], CNC.vars["OvSpindle"])
            if v != last: trace.append((time.time(), v)); last = v
            time.sleep(0.005)
    threading.Thread(target=watch, daemon=True).start()
    def setov(kind, val):
        g.overrideCombo.set(kind); g.overrideComboChange()
        g.override.set(val); g.overrideChange()
    idx = {"Feed": 0, "Rapid": 1, "Spindle": 2}
    def go(kind, val, expect=None, label=""):
        expect = val if expect is None else expect
        i0 = len(trace); t0 = time.time()
        setov(kind, val)
        r = yield from T.wait(lambda: CNC.vars["Ov" + kind] == expect, 14)
        dt = time.time() - t0
        yield 1.5
        seq = [v[idx[kind]] for _, v in trace[i0:]]
        start = seq[0] if seq else None
        # overshoot: any value beyond target in direction of travel
        over = [s for s in seq if (expect > (start or expect) and s > expect) or (expect < (start or expect) and s < expect)]
        T.check(f"{label}{kind} -> {val}", r and not over and CNC.vars["Ov" + kind] == expect,
                f"reported={CNC.vars['Ov'+kind]} in {dt:.2f}s seq={seq}")
    for phase in ("idle", "run"):
        if phase == "run":
            T.runfile(P("ov.nc"), ["M3 S1000"] + gen(2500, 250))  # longer than the checks
            yield from T.wait(lambda: T.state() == "Run", 10); yield 1
        L = phase + " "
        yield from go("Feed", 150, label=L)
        yield from go("Feed", 37, label=L)
        yield from go("Feed", 200, label=L)
        yield from go("Feed", 25, label=L)
        yield from go("Feed", 113, label=L)
        g.resetOverride(); yield from T.wait(lambda: CNC.vars["OvFeed"] == 100, 5)
        T.check(L + "Feed reset", CNC.vars["OvFeed"] == 100, str(CNC.vars["OvFeed"]))
        yield from go("Rapid", 25, label=L)
        yield from go("Rapid", 50, label=L)
        yield from go("Rapid", 75, expect=100, label=L + "(75 snaps up to 100) ")
        yield from go("Rapid", 75, expect=50, label=L + "(75 snaps down to 50) ")
        yield from go("Rapid", 100, label=L)
        yield from go("Spindle", 150, label=L)
        yield from go("Spindle", 50, label=L)
        yield from go("Spindle", 25, label=L)
        yield from go("Spindle", 100, label=L)
        T.log("FS during", phase, CNC.vars["curfeed"], CNC.vars["curspindle"])
    app.stopRun()
    yield from T.settle()
    stop[0] = True
