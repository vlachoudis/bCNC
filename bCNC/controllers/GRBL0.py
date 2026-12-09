# GRBL <=0.9 motion controller plugin

import re

from ._GenericController import DOLLARPAT, POSPAT, STATUSPAT, TLOPAT
from ._GenericGRBL import _GenericGRBL
from CNC import CNC

# A startup block ($N) run after a reset is echoed "G20ok", by 1.1 ">G20:ok"
STARTUPPAT = re.compile(r"^([A-Z].*?)(ok|error:.*)$")
# Lines changing the offsets of $#: with $10=1 or 2 the work position is
# derived from them (#1438)
OFFSETPAT = re.compile(r"G0*(10|43|49|92)(?!\d)", re.I)


class Controller(_GenericGRBL):
    def __init__(self, master):
        self.gcode_case = 0
        self.has_override = False
        self.master = master

    def parseLine(self, line, cline, sline):
        pat = STARTUPPAT.match(line)
        if pat:  # its ok answers no line that bCNC sent (#1809)
            line = f">{pat.group(1)}:{pat.group(2)}"
        elif line == "ok" and sline and OFFSETPAT.search(sline[0]):
            self.viewParameters()
        return super().parseLine(line, cline, sline)

    def parseBracketAngle(self, line, cline):
        self.master.sio_status = False
        pat = STATUSPAT.match(line)
        if pat:
            self.displayState(pat.group(1))
            m = [float(v) for v in pat.group(2, 3, 4) if v is not None]
            w = [float(v) for v in pat.group(5, 6, 7) if v is not None]
            if m and w:
                wco = [a - b for a, b in zip(m, w)]
            else:
                # $10=1 or 2 reports only one: the work offset is the one of
                # the coordinate system, G92 and TLO (of $# and $G)
                wco = [a + b for a, b in zip(
                    CNC.vars.get(CNC.vars["WCS"], (0, 0, 0)),
                    CNC.vars.get("G92", (0, 0, 0)))]
                wco[2] += float(CNC.vars.get("TLO") or 0)
                m = m or [a + b for a, b in zip(w, wco)]
            for axis, mpos, offset in zip("xyz", m, wco):
                CNC.vars["m" + axis] = mpos
                CNC.vars["w" + axis] = round(mpos - offset, CNC.digits)
                CNC.vars["wco" + axis] = offset
            self.master._posUpdate = True
            if pat.group(1)[:4] != "Hold" and self.master._msg:
                self.master._msg = None

            # Machine is Idle buffer is empty
            # stop waiting and go on
            if (
                self.master.sio_wait
                and not cline
                and pat.group(1) not in ("Run", "Jog", "Hold")
            ):
                self.master.sio_wait = False
                self.master._gcount += 1

    def parseBracketSquare(self, line):
        try:
            pat = POSPAT.match(line)
            if pat:
                # [PRB:x,y,z:0] is the stale position of a failed probe
                if pat.group(1) == "PRB" and pat.group(6) != "0":
                    CNC.vars["prbx"] = float(pat.group(2))
                    CNC.vars["prby"] = float(pat.group(3))
                    CNC.vars["prbz"] = float(pat.group(4))
                    self.master.gcode.probe.add(
                        CNC.vars["prbx"] + CNC.vars["wx"] - CNC.vars["mx"],
                        CNC.vars["prby"] + CNC.vars["wy"] - CNC.vars["my"],
                        CNC.vars["prbz"] + CNC.vars["wz"] - CNC.vars["mz"],
                    )
                    self.master._probeUpdate = True
                CNC.vars[pat.group(1)] = [
                    float(pat.group(2)),
                    float(pat.group(3)),
                    float(pat.group(4)),
                ]
            else:
                pat = TLOPAT.match(line)
                if pat:
                    CNC.vars[pat.group(1)] = pat.group(2)
                    self.master._probeUpdate = True
                elif DOLLARPAT.match(line):
                    CNC.vars["G"] = line[1:-1].split()
                    CNC.updateG()
                    self.master._gUpdate = True
        except (ValueError, IndexError):
            return False
        return True
