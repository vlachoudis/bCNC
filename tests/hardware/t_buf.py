def tests(T):
    app, CNC = T.app, T.CNC
    yield from T.send("G21 G90 G0 X0")
    for i, total in enumerate((126, 127, 128, 129, 200, 300)):
        base = f"G0X{i+1} ;"
        line = base + "c" * (total - 1 - len(base))   # + newline == total bytes
        n0 = T.mark()
        app.sendGCode(line); app.sendGCode("G0Y0")
        r = yield from T.idle(8); yield 0.3
        T.check(f"line of {total} bytes incl. newline", r and T.near(T.wpos()[:1], (i + 1,)) and not T.errs(n0), f"w={T.wpos()} errs={T.errs(n0)} sline={len(app.sline)}")
    n0 = T.mark()
    app.sendGCode("G0X1.0000000000000000000000000000000000000000000000000000000000000000000000000000000")
    yield 2
    T.log("overlong real line ->", T.errs(n0), "sline", app.sline)
    yield from T.send("G0 X0")
    T.check("sender alive after error:11", T.near(T.wpos()[:1], (0,)), str(T.wpos()))
