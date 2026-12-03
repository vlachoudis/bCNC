# GRBL <=0.9 motion controller plugin

from ._GenericController import DOLLARPAT, POSPAT, STATUSPAT, TLOPAT
from ._GenericGRBL import _GenericGRBL
from CNC import CNC


class Controller(_GenericGRBL):
    def __init__(self, master):
        self.gcode_case = 0
        self.has_override = False
        self.master = master

    def parseBracketAngle(self, line, cline):
        self.master.sio_status = False
        pat = STATUSPAT.match(line)
        if pat:
            if not self.master._alarm:
                CNC.vars["state"] = pat.group(1)
            CNC.vars["mx"] = float(pat.group(2))
            CNC.vars["my"] = float(pat.group(3))
            CNC.vars["mz"] = float(pat.group(4))
            CNC.vars["wx"] = float(pat.group(5))
            CNC.vars["wy"] = float(pat.group(6))
            CNC.vars["wz"] = float(pat.group(7))
            CNC.vars["wcox"] = CNC.vars["mx"] - CNC.vars["wx"]
            CNC.vars["wcoy"] = CNC.vars["my"] - CNC.vars["wy"]
            CNC.vars["wcoz"] = CNC.vars["mz"] - CNC.vars["wz"]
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
