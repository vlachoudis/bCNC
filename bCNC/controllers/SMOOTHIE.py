# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2015-2016 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
#
# Smoothieboard motion controller plugin

import time

from ._GenericController import _GenericController
from CNC import CNC


class Controller(_GenericController):
    gcode_case = 1

    consoleCommands = (
        "help", "version", "mem", "ls", "cd", "pwd", "cat", "rm", "mv",
        "remount", "play", "progress", "abort", "reset", "dfu", "break",
        "config-get", "config-set", "get", "set_temp", "net", "load", "save",
        "upload", "calc_thermistor", "thermistors", "md5sum", "fire",
        "switch")

    def hardResetPre(self):
        self.master.serial_write(b"reset\n")

    def hardResetAfter(self):
        time.sleep(6)

    def viewBuild(self):
        self.master.serial_write(b"version\n")
        self.master.sendGCode("$I")

    def grblHelp(self):
        self.master.serial_write(b"help\n")

    def parseBracketAngle(self, line):
        # <Idle|MPos:68.9980,-49.9240,40.0000,12.3456|WPos:68.9980,-49.9240,40.0000|F:12345.12|S:1.2>
        ln = line[1:-1]  # strip off < .. >

        # split fields
        lval = ln.split("|")

        # strip of rest into a dict of name: [values,...,]
        d = {
            a: [float(y) for y in b.split(",")]
            for a, b in [x.split(":") for x in lval[1:]]
        }
        CNC.vars["mx"] = float(d["MPos"][0])
        CNC.vars["my"] = float(d["MPos"][1])
        CNC.vars["mz"] = float(d["MPos"][2])
        CNC.vars["wx"] = float(d["WPos"][0])
        CNC.vars["wy"] = float(d["WPos"][1])
        CNC.vars["wz"] = float(d["WPos"][2])
        CNC.vars["wcox"] = CNC.vars["mx"] - CNC.vars["wx"]
        CNC.vars["wcoy"] = CNC.vars["my"] - CNC.vars["wy"]
        CNC.vars["wcoz"] = CNC.vars["mz"] - CNC.vars["wz"]
        if "F" in d:
            CNC.vars["curfeed"] = float(d["F"][0])
        self.master.status(lval[0])
