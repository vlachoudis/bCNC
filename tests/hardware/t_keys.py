import time
def tests(T):
    app, CNC = T.app, T.CNC
    c = app.control
    for rep in range(6):
        yield from T.send("G21 G90 G0 X0 Y0 Z0")
        c.step.set(10); app.canvas.focus_force(); yield 0.5
        t0 = time.time()
        app.canvas.event_generate("<KeyPress-Right>", when="tail")
        n = 40 + rep * 7
        for i in range(n):
            yield 0.033
            app.canvas.event_generate("<KeyRelease-Right>", when="tail")
            app.canvas.event_generate("<KeyPress-Right>", when="tail")
        app.canvas.event_generate("<KeyRelease-Right>", when="tail")
        yield 0.06
        xr = T.wpos()[0]; tr = time.time()
        r = yield from T.wait(lambda: T.state() == "Idle", 10)
        T.check(f"held key rep{rep}", time.time() - tr < 1.0, f"x ~release {xr}, final {T.wpos()[0]}, stop took {time.time()-tr:.2f}s, held {tr-t0:.1f}s")
