# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2007-2016 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
import http.client as http
from tkinter import (
    W,
    E,
    EW,
    X,
    BOTH,
    LEFT,
    TOP,
    RIGHT,
    BOTTOM,
    RAISED,
    DISABLED,
    NORMAL,
    IntVar,
    Tk,
    Toplevel,
    Button,
    Frame,
    Label,
    Spinbox,
    LabelFrame,
    messagebox,
)

import tkExtra
import Utils

__author__ = "Vasilis Vlachoudis"
__email__ = "vvlachoudis@gmail.com"


# =============================================================================
# Check for updates of bCNC
# =============================================================================
class CheckUpdateDialog(Toplevel):
    def __init__(self, master, version):
        Toplevel.__init__(self, master)
        self.title("Check for updates")
        self.transient(master)

        # Variables
        self.version = version
        self.pip = None  # running pip upgrade

        # -----
        la = Label(self, image=Utils.icons["bCNC"],
                   relief=RAISED, padx=0, pady=0)
        la.pack(side=TOP, fill=BOTH)

        # ----
        frame = LabelFrame(self, text=_("Version"), padx=3, pady=5)
        frame.pack(side=TOP, fill=BOTH)

        la = Label(frame, text=_("Installed Version:"))
        la.grid(row=0, column=0, sticky=E, pady=1)

        la = Label(frame, text=version, anchor=W)
        la.grid(row=0, column=1, sticky=EW)
        tkExtra.Balloon.set(la, _("Running version of bCNC"))

        la = Label(frame, text=_("Latest PyPI Version:"))
        la.grid(row=1, column=0, sticky=E, pady=1)

        self.webversion = Label(frame, anchor=W)
        self.webversion.grid(row=1, column=1, sticky=EW)
        tkExtra.Balloon.set(self.webversion,
                            _("Latest release version on PyPI"))
        la = Label(frame, text=_("Published at:"))
        la.grid(row=2, column=0, sticky=E, pady=1)

        self.published = Label(frame, anchor=W)
        self.published.grid(row=2, column=1, sticky=EW)
        tkExtra.Balloon.set(
            self.published, _("Published date of the latest PyPI release")
        )

        frame.grid_columnconfigure(1, weight=1)

        # ----
        frame = LabelFrame(self, text=_("Check Interval"), padx=3, pady=5)
        frame.pack(fill=BOTH)

        la = Label(frame, text=_("Last Check:"))
        la.grid(row=0, column=0, sticky=E, pady=1)

        # Last check
        lastCheck = Utils.getInt(Utils.__prg__, "lastcheck", 0)
        if lastCheck == 0:
            lastCheckStr = "unknown"
        else:
            lastCheckStr = time.asctime(time.localtime(lastCheck))

        la = Label(frame, text=lastCheckStr, anchor=W)
        la.grid(row=0, column=1, sticky=EW)
        tkExtra.Balloon.set(la, _("Date last checked"))

        la = Label(frame, text=_("Interval (days):"))
        la.grid(row=1, column=0, sticky=E, pady=1)

        checkInt = Utils.getInt(Utils.__prg__, "checkinterval", 30)
        self.checkInterval = IntVar()
        self.checkInterval.set(checkInt)

        s = Spinbox(
            frame,
            text=self.checkInterval,
            from_=0,
            to_=365,
            background=tkExtra.GLOBAL_CONTROL_BACKGROUND,
        )
        s.grid(row=1, column=1, sticky=EW)
        frame.grid_columnconfigure(1, weight=1)
        tkExtra.Balloon.set(s, _("Days-interval to remind again for checking"))

        # ----
        frame = Frame(self)
        frame.pack(side=BOTTOM, fill=X)
        b = Button(
            frame,
            text=_("Close"),
            image=Utils.icons["x"],
            compound=LEFT,
            command=self.later,
        )
        b.pack(side=RIGHT)

        self.checkButton = Button(
            frame,
            text=_("Check Now"),
            image=Utils.icons["global"],
            compound=LEFT,
            command=self.check,
        )
        self.checkButton.pack(side=RIGHT)
        tkExtra.Balloon.set(
            self.checkButton, _("Check the web site for new versions of bCNC")
        )

        self.bind("<Escape>", self.close)

        self.wait_window()

    # ----------------------------------------------------------------------
    def isNewer(self, version):
        def parse(v):
            return tuple(int(x) for x in re.findall(r"\d+", v))
        return parse(version) > parse(self.version)

    # ----------------------------------------------------------------------
    def check(self):
        h = http.HTTPSConnection("pypi.org")
        h.request(
            "GET",
            "/pypi/bCNC/json",
            None,
            {"User-Agent": "bCNC"},
        )
        r = h.getresponse()
        if r.status == http.OK:
            data = json.loads(r.read().decode("utf-8"))
            latest_version = data["info"]["version"]

            self.webversion.config(text=latest_version)
            # Parse upload_time in ISO8601 format to local date time string

            upload_time_iso = data["urls"][0]["upload_time_iso_8601"]  # e.g. "2025-03-22T19:40:50.268938Z"
            dtUTC = datetime.fromisoformat(upload_time_iso)
            timestamp = dtUTC.timestamp()
            uploadTimeStr = time.asctime(time.localtime(timestamp))
            self.published.config(text=uploadTimeStr)

            if self.isNewer(latest_version):
                self.webversion.config(background="LightGreen")
                if pipInstalled():
                    self.checkButton.config(
                        text=_("Upgrade"), background="LightYellow",
                        command=self.upgrade
                    )
                    tkExtra.Balloon.set(
                        self.checkButton,
                        _("Upgrade bCNC with pip, restart is required")
                    )
                else:
                    self.checkButton.config(
                        text=_("Download"), background="LightYellow",
                        command=self.download
                    )
                    tkExtra.Balloon.set(
                        self.checkButton,
                        _("Open web browser to download bCNC")
                    )
            else:
                self.checkButton.config(state=DISABLED)

        else:
            self.webversion.config(
                text=_("Error {} in connection").format(r.status))

        # Save today as lastcheck date
        Utils.config.set(Utils.__prg__, "lastcheck", str(int(time.time())))

    # ----------------------------------------------------------------------
    def later(self):
        # Save today as lastcheck date
        Utils.config.set(Utils.__prg__, "lastcheck", str(int(time.time())))
        self.close()

    # ----------------------------------------------------------------------
    def download(self):
        import webbrowser

        webbrowser.open("https://pypi.org/project/bCNC/")
        self.checkButton.config(background="LightGray")

    # ----------------------------------------------------------------------
    # Upgrade with the pip of the running python, in the background
    # ----------------------------------------------------------------------
    def upgrade(self):
        if getattr(self.master, "running", False):
            messagebox.showwarning(
                _("Upgrade"), _("Stop the running job first"), parent=self)
            return
        self.checkButton.config(text=_("Upgrading..."), state=DISABLED)
        self.config(cursor="watch")
        self.pipLog = tempfile.TemporaryFile("w+")
        self.pip = subprocess.Popen(
            [sys.executable, "-m", "pip", "install", "--upgrade",
             "--disable-pip-version-check", "--progress-bar", "off", "bCNC"],
            stdout=self.pipLog, stderr=subprocess.STDOUT, text=True,
        )
        self.after(500, self.upgradeDone)

    # ----------------------------------------------------------------------
    def upgradeDone(self):
        if self.pip.poll() is None:
            self.after(500, self.upgradeDone)
            return
        self.config(cursor="")
        self.pipLog.seek(0)
        output = self.pipLog.read().strip()
        self.pipLog.close()
        if self.pip.returncode == 0:
            self.checkButton.config(text=_("Upgraded"))
            messagebox.showinfo(
                _("Upgrade"),
                _("bCNC was upgraded. Restart bCNC to use the new version."),
                parent=self,
            )
        else:
            self.checkButton.config(text=_("Upgrade"), state=NORMAL)
            messagebox.showerror(
                _("Upgrade failed"),
                "\n".join(output.splitlines()[-15:]),
                parent=self,
            )
        self.pip = None

    # ----------------------------------------------------------------------
    def close(self, event=None):
        if self.pip is not None:  # wait for pip to finish
            return
        try:
            Utils.config.set(
                Utils.__prg__, "checkinterval",
                str(int(self.checkInterval.get()))
            )
        except TypeError:
            pass
        self.destroy()


# -----------------------------------------------------------------------------
# True if the running bCNC was installed from PyPI by pip, so pip can
# upgrade it. Not for a git checkout, an editable or local (pip install .)
# install, or a pyinstaller exe.
# -----------------------------------------------------------------------------
def pipInstalled():
    if getattr(sys, "frozen", False):
        return False
    import importlib.metadata
    try:
        dist = importlib.metadata.distribution(Utils.__prg__)
    except importlib.metadata.PackageNotFoundError:
        return False
    if (dist.read_text("INSTALLER") or "").strip() != "pip":
        return False
    if dist.read_text("direct_url.json") is not None:  # not from PyPI
        return False
    # Running from the installed files, not from a checkout
    site = os.path.realpath(dist.locate_file(""))
    here = os.path.realpath(Utils.prgpath)
    return os.path.commonpath([site, here]) == site


# -----------------------------------------------------------------------------
# Check if interval has passed from last check
# -----------------------------------------------------------------------------
def need2Check():
    if Utils.unattended:
        return False

    lastCheck = Utils.getInt(Utils.__prg__, "lastcheck", 0)
    if lastCheck == 0:  # Unknown
        return True

    checkInt = Utils.getInt(Utils.__prg__, "checkinterval", 30)
    if checkInt == 0:  # Check never
        return False

    return lastCheck + checkInt * 86400 < int(time.time())


# =============================================================================
if __name__ == "__main__":
    tk = Tk()
    Utils.loadIcons()
    Utils.loadConfiguration()
    dlg = CheckUpdateDialog(tk, 0)
    tk.mainloop()
