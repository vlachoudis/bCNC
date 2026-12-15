import os
# 6 axes (grblHAL, FluidNC, Grbl_Esp32, uCNC): DRO, buttons, jog, G92, job.
# bCNC must have the 6 axis option on (CNC.enable6axisopt).


def tests(T):
    app, CNC = T.app, T.CNC
    ac, ad = app.abccontrol, app.abcdro
    yield from T.send("$$"); yield 1
    ten = CNC.vars.get("grbl_10", "1")  # restored at the end
    yield from T.send("G21 G90 G54")
    yield from T.send("G10 L2 P1 X-10 Y-10 Z-15 A-1 B-2 C-3")
    yield from T.send("G0 X1 Y2 Z3 A4 B5 C6")
    yield 1
    T.check("ABC DRO idle", T.near(T.wpos(6), (1, 2, 3, 4, 5, 6))
            and T.near(T.mpos(6), (-9, -8, -12, 3, 3, 3)),
            f"w={T.wpos(6)} m={T.mpos(6)}")
    for s10 in ("0", "1"):
        yield from T.send(f"$10={s10}")
        app.sendGCode("G1 A40 B40 C40 F600")
        yield 1.5
        w, m = T.wpos(6), T.mpos(6)
        T.check(f"ABC DRO moving $10={s10}",
                T.near([w[i] - m[i] for i in range(6)], (10, 10, 15, 1, 2, 3))
                and w[3] > 4.5, f"w={w} m={m}")
        yield from T.idle(30)
        yield from T.send("G0 A4 B5 C6")
    yield from T.send(f"$10={ten}")

    ad.setABC0()
    yield 2
    T.check("zero ABC button", T.near(T.wpos(6)[3:], (0, 0, 0)), f"w={T.wpos(6)}")
    ad.awork.delete(0, "end")
    ad.awork.insert(0, "90")
    ad.setA()
    yield 2
    T.check("set A=90 entry", T.near(T.wpos(6)[3:4], (90,)), f"w={T.wpos(6)}")

    ac.step.set("5")
    w0 = T.wpos(6)
    ac.moveBup()
    yield 0.5
    yield from T.idle(10)
    ac.moveCdown()
    yield 0.5
    yield from T.idle(10)
    w1 = T.wpos(6)
    T.check("jog B+ C-", T.near((w1[4] - w0[4], w1[5] - w0[5]), (5, -5)),
            f"w0={w0} w1={w1}")
    if ac.astep is not ac.step:
        ac.astep.set("1")
        w0 = T.wpos(6)
        ac.moveAup()
        yield 0.5
        yield from T.idle(10)
        T.check("jog A uses the A step", T.near((T.wpos(6)[3] - w0[3],), (1,)),
                f"moved A by {T.wpos(6)[3] - w0[3]}")

    app.canvas.focus_force()
    yield 0.3
    w0 = T.wpos(6)
    app.canvas.event_generate("<KeyPress-period>", when="tail")
    yield 0.08
    app.canvas.event_generate("<KeyRelease-period>", when="tail")
    yield 1
    yield from T.idle(10)
    T.check("A jog key '.'", abs(T.wpos(6)[3] - w0[3]) > 0.5,
            f"w0={w0} w={T.wpos(6)}")

    ac.go2abcorigin()
    yield 0.5
    yield from T.idle(20)
    T.check("go to ABC origin", T.near(T.wpos(6)[3:], (0, 0, 0)),
            f"w={T.wpos(6)}")

    yield from T.send("G92 A10 B20 C30")
    yield from T.send("$#")
    yield 1
    g92 = tuple(CNC.vars.get("G92" + a) for a in "ABC")
    T.check("G92 ABC parsed", g92 == (-10, -20, -30)  # Grbl: offset = old - new
            and T.near(T.wpos(6)[3:], (10, 20, 30)), f"G92ABC={g92} w={T.wpos(6)}")
    yield from T.send("G92.1")

    n0 = T.mark()
    T.runfile(os.path.join(T.here, "abc.nc"),
              ["G21 G90", "G0 X0 Y0 Z0 A0 B0 C0", "F2000"]
              + [f"G1 X{i % 7} A{i * 3} B{-i * 2} C{i}" for i in range(200)]
              + ["G0 X1 Y2 Z5 A1 B2 C3"])
    yield from T.wait(lambda: not app.running, 240)
    yield from T.settle(3)
    T.check("ABC program", T.near(T.wpos(6), (1, 2, 5, 1, 2, 3)) and not T.errs(n0),
            f"w={T.wpos(6)} errs={T.errs(n0)}")
    yield from T.send("G10 L2 P1 X-10 Y-10 Z-15 A0 B0 C0")
    yield from T.send("G0 X0 Y0 Z0 A0 B0 C0")
