import os
def tests(T):
    app, CNC = T.app, T.CNC
    yield from T.send("$$"); yield 1
    ten = CNC.vars.get("grbl_10", "1")  # restored at the end
    yield from T.send("G10 L2 P1 X10 Y20 Z-5")
    yield from T.send("G10 L2 P2 X-7 Y3 Z1")
    for mode in (os.environ.get("MODES") or "0,1,2,3").split(","):
        yield from T.send(f"$10={mode}")
        for wcs, off in (("G54", (10, 20, -5)), ("G55", (-7, 3, 1))):
            for g92, tlo in ((None, 0), ((1, 2, 3), 0), (None, 2.5), ((1, 2, 3), 2.5)):
                yield from T.send(f"{wcs} G92.1")
                yield from T.send(f"G43.1 Z{tlo}")
                yield from T.send("G53 G0 X0 Y0 Z0")
                yield from T.send("G90 G0 X0 Y0 Z0")  # work zero (with tlo/no g92)
                if g92:
                    # make current pos = g92 values
                    yield from T.send(f"G92 X{g92[0]} Y{g92[1]} Z{g92[2]}")
                yield from T.send("G53 G0 X20 Y30 Z-10")
                # expected
                if g92:
                    # G92 offset = (wcsoff + tlo) - g92  (pos was work zero)
                    g92off = (-g92[0], -g92[1], -g92[2])
                else:
                    g92off = (0, 0, 0)
                wco = (off[0] + g92off[0], off[1] + g92off[1], off[2] + g92off[2] + tlo)
                m = (20, 30, -10)
                w = tuple(a - b for a, b in zip(m, wco))
                expected = lambda: T.near(T.mpos(), m) and T.near(T.wpos(), w)
                ok = yield from T.wait(expected, 1.0)  # WCO refresh
                T.check(f"$10={mode} {wcs} g92={g92} tlo={tlo}", ok,
                        f"m={T.mpos()} w={T.wpos()} exp w={w}")
        # while running: dwell sampling
        yield from T.send("G54 G92.1 G43.1 Z0")
        p = os.path.join(T.here, "prog_dwell.nc")
        T.runfile(p, ["G90 G54", "G0 X5 Y6 Z-1", "G4 P2", "G92 X0 Y0 Z0", "G4 P2", "G0 X1 Y1 Z1", "G4 P2", "G92.1", "G0 X0 Y0 Z0"])
        # Run, or the first move already done (Idle in the dwell, GRBL)
        yield from T.wait(lambda: T.state() == "Run" or T.near(T.mpos(), (15, 26, -6)), 10)
        yield 1.5
        T.check(f"$10={mode} run dwell1", T.near(T.wpos(), (5, 6, -1)) and T.near(T.mpos(), (15, 26, -6)), f"m={T.mpos()} w={T.wpos()}")
        yield 2.0
        T.check(f"$10={mode} run dwell2 after G92", T.near(T.wpos(), (0, 0, 0)) and T.near(T.mpos(), (15, 26, -6)), f"m={T.mpos()} w={T.wpos()}")
        yield 2.0
        T.check(f"$10={mode} run dwell3", T.near(T.wpos(), (1, 1, 1)) and T.near(T.mpos(), (16, 27, -5)), f"m={T.mpos()} w={T.wpos()}")
        yield from T.settle()
        yield 1
        T.check(f"$10={mode} after run", T.near(T.wpos(), (0, 0, 0)) and T.near(T.mpos(), (10, 20, -5)), f"m={T.mpos()} w={T.wpos()}")
    yield from T.send(f"$10={ten}")
    yield from T.send("G54 G92.1 G43.1 Z0")
