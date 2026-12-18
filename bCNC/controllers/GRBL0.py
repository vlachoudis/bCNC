# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2015-2016 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka
#
# GRBL <=0.9 motion controller plugin

import re

from ._GenericController import STATUSPAT
from ._GenericGRBL import _GenericGRBL
from CNC import CNC

# A startup block ($N) run after a reset is echoed "G20ok", by 1.1 ">G20:ok"
STARTUPPAT = re.compile(r"^([A-Z].*?)(ok|error:.*)$")
# Lines changing the offsets of $#: with $10=1 or 2 the work position is
# derived from them (#1438)
OFFSETPAT = re.compile(r"G0*(10|43|49|92)(?!\d)", re.I)


class Controller(_GenericGRBL):
    def parseLine(self, line):
        sline = self.master.sline
        pat = STARTUPPAT.match(line)
        if pat:  # its ok answers no line that bCNC sent (#1809)
            line = f">{pat.group(1)}:{pat.group(2)}"
        elif line == "ok" and sline and OFFSETPAT.search(sline[0]):
            self.viewParameters()
        return super().parseLine(line)

    def parseBracketAngle(self, line):
        pat = STATUSPAT.match(line)
        if pat:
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
            self.master.status(pat.group(1))
