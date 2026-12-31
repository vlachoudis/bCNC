#!/usr/bin/env python3
"""Launch bCNC, wait until it is fully loaded, save a screenshot and quit.

Usage: python unittests/screenshot/screenshot.py OUTPUT.png [bCNC arguments...]

Not a unittest.TestCase — keep the name without a test_ prefix so
``unittest discover`` does not pick it up.

bCNC loads files given on the command line before entering the Tk mainloop,
so we hook mainloop(): once it runs, loading is done.  We then give the
deferred redraws (idle callbacks, DRAW_AFTER timer, OpenGL render) some time,
grab the application window and quit bCNC cleanly.

Environment:
  SCREENSHOT_DELAY_MS  time to wait after entering mainloop (default 3000)
  BCNC_UNATTENDED      set to 1 by default: no dialogs, see Utils.py
"""
import os
import runpy
import sys
import tkinter

from PIL import ImageGrab

os.environ.setdefault("BCNC_UNATTENDED", "1")
OUTPUT = sys.argv.pop(1)
DELAY_MS = int(os.environ.get("SCREENSHOT_DELAY_MS", "3000"))

_mainloop = tkinter.Misc.mainloop
_hooked = False


def mainloop(self, n=0):
    global _hooked
    if not _hooked:
        _hooked = True

        def shot():
            self.update()
            x, y = self.winfo_rootx(), self.winfo_rooty()
            bbox = (x, y, x + self.winfo_width(), y + self.winfo_height())
            ImageGrab.grab(bbox=bbox, xdisplay=os.environ.get("DISPLAY")) \
                .save(OUTPUT)
            print(f"Screenshot saved to {OUTPUT}")
            self.quit()

        self.after(DELAY_MS, shot)
    _mainloop(self, n)


tkinter.Misc.mainloop = mainloop

sys.argv[0] = "bCNC"
runpy.run_module("bCNC.__main__", run_name="__main__", alter_sys=True)
