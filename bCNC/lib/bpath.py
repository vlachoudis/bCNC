# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2014 European Organization for Nuclear Research (CERN)
# SPDX-FileCopyrightText: 2014-2018 @vlachoudis Vasilis Vlachoudis <Vasilis.Vlachoudis@cern.ch>
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

from math import (
    atan,
    atan2,
    ceil,
    cos,
    degrees,
    hypot,
    pi,
    sin,
    sqrt,
    tan
)
from operator import itemgetter

from bmath import Vector, quadratic

__author__ = "Vasilis Vlachoudis"
__email__ = "Vasilis.Vlachoudis@cern.ch"

# The tolerance of all geometry: points closer than EPS are the same
# point, a segment shorter than EPS has no length. It is a distance in the
# units of the drawing (mm or inch), the same everywhere, not scaled by the
# coordinates: the errors it covers (rounded G-code, gaps in drawings)
# don't grow with the distance from the origin, the float error (1e-13 at
# 1000) is far below it. Everything compared with it is a distance:
# EPS**2 for squared distances, EPS / radius for an angle on an arc,
# EPS / length for a position along a segment.
EPS = 1e-5
EPS2 = EPS**2
PI2 = 2.0 * pi


# -----------------------------------------------------------------------------
# Compare two Vectors if they are the same
# -----------------------------------------------------------------------------
def eq(A, B, acc=EPS):
    if A is None or B is None:
        return False
    return (A[0] - B[0]) ** 2 + (A[1] - B[1]) ** 2 < acc * acc


# -----------------------------------------------------------------------------
# Do two bounding boxes (minx, miny, maxx, maxy) overlap
# -----------------------------------------------------------------------------
def overlap(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


# =============================================================================
# Segment
# =============================================================================
class Segment:
    LINE = 1
    CW = 2
    CCW = 3
    _TYPES = ["LINE", "CW  ", "CCW "]
    tag = None  # user data (e.g. the path it was made from), kept by split()
    rapid = False  # a line written as G0 by GCode.fromPath(), kept by split()
    marks = ()  # lines of g-code before it, e.g. GCode.HELICAL_START

    # ----------------------------------------------------------------------
    def __init__(self, t, s, e, c=None):
        self.type = t
        self.A = s
        self.B = e
        self.AB = self.B - self.A  # vector from start to end
        self._cross = False  # end point is a path crossing point
        self._inside = []  # auxiliary variable for tab and island operations
        if self.type == Segment.LINE:
            self.calcBBox()
        elif c is not None:
            self.setCenter(c)

    # ----------------------------------------------------------------------
    def setStart(self, s):
        self.A = s
        self.AB = self.B - self.A
        if self.type == Segment.LINE:
            self.calcBBox()
        else:
            self.correct()

    # ----------------------------------------------------------------------
    def setEnd(self, e):
        self.B = e
        self.AB = self.B - self.A
        if self.type == Segment.LINE:
            self.calcBBox()
        else:
            self.correct()

    # ----------------------------------------------------------------------
    def setCenter(self, c):
        self.C = c
        self.correct()

    # ----------------------------------------------------------------------
    # Correct arc so radius, center, start and end point to match
    # ----------------------------------------------------------------------
    def correct(self):
        if self.type == Segment.LINE:
            return  # There's no use for this on lines

        # ends within EPS: a full circle, unless the arc goes the short way
        full = self.AB.length2() < EPS2
        if full:
            CA, CB = self.A - self.C, self.B - self.C
            cross = CA[0] * CB[1] - CA[1] * CB[0]
            full = cross <= 0.0 if self.type == Segment.CCW else cross >= 0.0
        if not full:
            # Correct center by finding the intersection of the
            # orthogonal line from the middle of the start-end segment
            # and the line in the direction start-existing.C

            # First line is   R = M + P*r
            # Mid point
            M = 0.5 * (self.A + self.B)
            # perpendicular vector
            P = self.AB.orthogonal()

            # Second line is  R = S + CS*t
            # S=start, C=center
            CS = self.C - self.A

            #    R = S + CS*t = M + P*r
            # =>  CS*t - P*r = M - S = MS
            MS = M - self.A

            # linear system
            #    CSx*t - Px*r = MSx
            #    CSy*t - Py*r = MSy

            #      | CSx  -Px |
            # Dt = |          |
            #      | CSy  -Py |
            D = -CS[0] * P[1] + CS[1] * P[0]
            if abs(D) < EPS2:
                self.change2Line()
                return

            #      | MSx  -Px |
            # Dt = |          |
            #      | MSy  -Py |
            Dt = -MS[0] * P[1] + MS[1] * P[0]

            t = Dt / D

            # C = R(t) = S + CS*t
            # C = self.C
            self.C = self.A + CS * t
            if t < 0.0:
                # change type
                if self.type == Segment.CW:
                    self.type = Segment.CCW
                else:
                    self.type = Segment.CW

        # -------------------------------------------------------------
        # Check angles in ARC to ensure proper values
        # -------------------------------------------------------------
        self.radius = (self.A - self.C).length()  # based on starting point
        self.startPhi = atan2(self.A[1] - self.C[1], self.A[0] - self.C[0])
        self.endPhi = atan2(self.B[1] - self.C[1], self.B[0] - self.C[0])
        if full:
            self.endPhi = self.startPhi

        if self.type == Segment.CW:
            # CW/Inverted: it must be end < start
            if self.startPhi <= self.endPhi:
                self.startPhi += PI2
        elif self.type == Segment.CCW:
            # CCW/Normal: it must be start < end
            if self.endPhi <= self.startPhi:
                self.endPhi += PI2

        self.calcBBox()

    # ----------------------------------------------------------------------
    def change2Line(self):
        self.type = Segment.LINE
        self.calcBBox()

    # ----------------------------------------------------------------------
    # Invert segment
    # ----------------------------------------------------------------------
    def invert(self):
        self.marks = ()
        self.A, self.B = self.B, self.A
        self.AB = -self.AB
        if self.type != Segment.LINE:
            if self.type == Segment.CW:
                self.type = Segment.CCW
            elif self.type == Segment.CCW:
                self.type = Segment.CW
            self.startPhi, self.endPhi = self.endPhi, self.startPhi
            self.correct()

    # ----------------------------------------------------------------------
    def calcBBox(self):
        xs = [self.A[0], self.B[0]]
        ys = [self.A[1], self.B[1]]
        if self.type != Segment.LINE:
            # the points of the circle furthest right, up, left and down,
            # where on the arc
            lo, hi = sorted((self.startPhi, self.endPhi))
            for k, (dx, dy) in enumerate(((1, 0), (0, 1), (-1, 0), (0, -1))):
                phi = k * pi / 2.0
                phi += PI2 * ceil((lo - phi) / PI2)  # first one from lo
                if phi <= hi:
                    xs.append(self.C[0] + dx * self.radius)
                    ys.append(self.C[1] + dy * self.radius)
        self.minx = min(xs) - EPS
        self.maxx = max(xs) + EPS
        self.miny = min(ys) - EPS
        self.maxy = max(ys) + EPS

    # ----------------------------------------------------------------------
    def __repr__(self):
        if self._cross:
            c = "x"
        else:
            c = ""
        if self.type == Segment.LINE:
            return "{} {} {}{} L:{:g}".format(
                Segment._TYPES[self.type - 1],
                repr(self.A),
                repr(self.B),
                c,
                self.length(),
            )
        else:
            return "{} {} {}{} C:{} R:{:g} Phi:[{:g}..{:g}] L:{:g}".format(
                Segment._TYPES[self.type - 1],
                repr(self.A),
                repr(self.B),
                c,
                self.C,
                self.radius,
                degrees(self.startPhi),
                degrees(self.endPhi),
                self.length(),
            )

    # ----------------------------------------------------------------------
    # Return a point ON the segment (or extrapolated outside of it) at
    # distance traveled from A (or B)
    # ----------------------------------------------------------------------
    def extrapolatePoint(self, dist, B=False):
        if self.type == Segment.LINE:
            if not B:
                return self.A + (self.tangentStart() * dist)
            else:
                return self.B + (self.tangentStart() * dist)
        else:
            if self.type == Segment.CW:
                dist = -dist

            # Handle circle/ARC with zero radius
            # (where did we get such segment???)
            if self.radius == 0:
                return self.B

            raddist = dist / self.radius
            if not B:
                phi = self.startPhi + raddist
            else:
                phi = self.endPhi + raddist
            return Vector(
                self.C[0] + self.radius * cos(phi),
                self.C[1] + self.radius * sin(phi)
            )

    # ----------------------------------------------------------------------
    # Return a point ON the segment at distance traveled
    # from A to B (or B to A when negative)
    # ----------------------------------------------------------------------
    def distPoint(self, dist):
        if dist >= 0:
            return self.extrapolatePoint(dist)
        else:
            return self.extrapolatePoint(abs(dist), True)

    # ----------------------------------------------------------------------
    # Is other the same segment: type, ends (and center), within EPS?
    # ----------------------------------------------------------------------
    def equals(self, other):
        return (self.type == other.type and eq(self.A, other.A)
                and eq(self.B, other.B)
                and (self.type == Segment.LINE or eq(self.C, other.C)))

    # ----------------------------------------------------------------------
    # Return a point ON the segment in the middle (= factor 0.5) or different
    # ----------------------------------------------------------------------
    def midPoint(self):
        return self.extrapolatePoint(self.length() / 2)

    # ----------------------------------------------------------------------
    # Return segment, which naturally continues this segment by dist
    # ----------------------------------------------------------------------
    def suffixSegment(self, dist):
        suffix = Segment(self.type, self.B, self.extrapolatePoint(dist, True))
        if self.type != Segment.LINE:
            suffix.setCenter(self.C)
        return suffix

    # ----------------------------------------------------------------------
    # Return the rest of this segment after dist from its start (a point
    # at the end, if dist is its length or more)
    # ----------------------------------------------------------------------
    def shortenedSegment(self, dist):
        if dist >= self.length():
            return Segment(Segment.LINE, self.B, self.B)
        shortened = Segment(self.type, self.extrapolatePoint(dist), self.B)
        if self.type != Segment.LINE:
            shortened.setCenter(self.C)
        return shortened

    # ----------------------------------------------------------------------
    # Linearize this segment and return resulted segments
    # ----------------------------------------------------------------------
    def linearize(self, maxseg=1, splitlines=False):
        linearized = []
        if splitlines or self.type == Segment.CW or self.type == Segment.CCW:
            count = int(ceil(self.length() / maxseg))
            if count == 0:
                count = 1  # fix for zero length
            step = self.length() / count
            for i in range(0, count):
                linearized.append(
                    Segment(
                        Segment.LINE,
                        self.distPoint(i * step),
                        self.distPoint((i + 1) * step),
                    )
                )
        else:
            linearized.append(self)
        return linearized

    # ----------------------------------------------------------------------
    # Return tangential offset of this segment
    # ----------------------------------------------------------------------
    def tangentialOffset(self, distance):
        seg = Segment(
            self.type,
            self.A + (self.tangentStart() * distance),
            self.B + (self.tangentEnd() * distance),
        )

        if self.type != Segment.LINE:
            seg.setCenter(self.C)

        return seg

    # ----------------------------------------------------------------------
    # The angle an arc turns, 0..2pi (correct() keeps start < end for CCW,
    # end < start for CW)
    # ----------------------------------------------------------------------
    def sweep(self):
        return abs(self.endPhi - self.startPhi)

    # ----------------------------------------------------------------------
    # return segment length
    # ----------------------------------------------------------------------
    def length(self):
        if self.type == Segment.LINE:
            return self.AB.length()
        return self.radius * self.sweep()

    # ----------------------------------------------------------------------
    # How far the middle of the segment is from its chord
    # ----------------------------------------------------------------------
    def sagitta(self):
        if self.type == Segment.LINE:
            return 0.0
        return self.radius * (1.0 - cos(self.sweep() / 2.0))

    # ----------------------------------------------------------------------
    # Contribution of the segment to the doubled signed area of a closed
    # path (positive = CCW): shoelace term of the chord plus, for arcs,
    # the circular segment between the arc and its chord
    # ----------------------------------------------------------------------
    def area2(self):
        area = self.A[0] * self.B[1] - self.B[0] * self.A[1]
        if self.type != Segment.LINE:
            phi = self.sweep()
            arc = self.radius ** 2 * (phi - sin(phi))
            area += arc if self.type == Segment.CCW else -arc
        return area

    # ----------------------------------------------------------------------
    # Unit vector orthogonal to the segment at its point P, to its left
    # ----------------------------------------------------------------------
    def _orthogonal(self, P):
        if self.type == Segment.LINE:
            o = self.AB.orthogonal()
        elif self.type == Segment.CCW:
            o = self.C - P
        else:
            o = P - self.C
        o.norm()
        return o

    def orthogonalStart(self):
        return self._orthogonal(self.A)

    def orthogonalEnd(self):
        return self._orthogonal(self.B)

    # ----------------------------------------------------------------------
    # The edge this segment of an offset path was made from, extended past
    # its ends: a long line or the whole circle (of an arc around a corner of
    # the original path only the corner, a point, which crosses nothing).
    # P is on the segment.
    # ----------------------------------------------------------------------
    def offsetEdge(self, P, offset):
        O = self._orthogonal(P) * offset
        E = P - O
        if self.type == Segment.LINE:
            far = O.orthogonal() * 1000.0
            return Segment(Segment.LINE, E - far, E + far)
        if eq(E, self.C):
            return Segment(Segment.LINE, E, E)
        return Segment(self.type, E, E, self.C)

    # Unit tangent vector, in the direction of the segment
    def tangentStart(self):
        o = self.orthogonalStart()
        return Vector(o[1], -o[0])

    def tangentEnd(self):
        o = self.orthogonalEnd()
        return Vector(o[1], -o[0])

    # ----------------------------------------------------------------------
    # Angle of P around the center of the arc, from its start in the
    # direction of the arc, 0..2pi
    # ----------------------------------------------------------------------
    def _angle(self, P):
        phi = atan2(P[1] - self.C[1], P[0] - self.C[0])
        if self.type == Segment.CW:
            return (self.startPhi - phi) % PI2
        return (phi - self.startPhi) % PI2

    # ----------------------------------------------------------------------
    # Is P in the angle of the arc (EPS past its ends too)?
    # ----------------------------------------------------------------------
    def _onArc(self, P):
        angle = self._angle(P)
        tol = EPS / self.radius
        return angle <= self.sweep() + tol or angle >= PI2 - tol

    # ----------------------------------------------------------------------
    # Is the point P of the circle on the arc? For the intersections
    # ----------------------------------------------------------------------
    def _insideArc(self, P):
        return self._onArc(P) or eq(self.A, P) or eq(self.B, P)

    # ----------------------------------------------------------------------
    # How far you turn (in radians) when standing at P and watching someone
    # walk this segment from A to B. Positive = counter-clockwise turn.
    # Used by Path.isInside()
    # ----------------------------------------------------------------------
    def windingAngle(self, P):
        ax, ay = self.A[0] - P[0], self.A[1] - P[1]
        bx, by = self.B[0] - P[0], self.B[1] - P[1]
        # turn from looking at A to looking at B, the short way (max 180 deg)
        angle = atan2(ax * by - ay * bx, ax * bx + ay * by)
        if self.type == Segment.LINE:
            return angle

        # Arc: from outside its circle the short way is always right.
        # From inside, the arc walks around you in its own direction,
        # so if the short way turns the wrong way, take the long way.
        cx, cy = self.C[0] - P[0], self.C[1] - P[1]
        if cx * cx + cy * cy < self.radius * self.radius:
            if self.type == Segment.CCW and angle <= 0.0:
                angle += PI2
            elif self.type == Segment.CW and angle >= 0.0:
                angle -= PI2
        return angle

    # ----------------------------------------------------------------------
    # return a increasing number LINE:length2 or CW/CCW:angle of point P
    # on the segment wrt to the start point. Useful for sorting points
    # on segments @see Path.intersectSelf()
    # ----------------------------------------------------------------------
    def order(self, P):
        if self.type == Segment.LINE:
            return (P - self.A).length2()
        return self._arcAngle(P)[0]

    # ----------------------------------------------------------------------
    # Angle of point P along the arc from its start, and whether P is out of
    # the arc. A point out of the arc (a crossing found a bit past its end,
    # e.g. 1e-6 by rounding) is at its nearer end: otherwise its angle wraps
    # around, sorting it first and splitting the arc into an almost full
    # circle (issue #1989)
    # ----------------------------------------------------------------------
    def _arcAngle(self, P):
        angle = self._angle(P)
        sweep = self.sweep()
        if angle <= sweep:
            return angle, False
        return (sweep if angle - sweep < PI2 - angle else 0.0), True

    # ----------------------------------------------------------------------
    # Intersect a line with line
    # ----------------------------------------------------------------------
    def _intersectLineLine(self, other):
        # check for intersection
        DD = -self.AB[0] * other.AB[1] + self.AB[1] * other.AB[0]
        if abs(DD) < EPS2:
            return None, None

        Dt = (
            -(other.A[0] - self.A[0]) * other.AB[1]
            + (other.A[1] - self.A[1]) * other.AB[0]
        )
        t = Dt / DD
        P = self.AB * t + self.A
        if (
            self.minx <= P[0] <= self.maxx
            and other.minx <= P[0] <= other.maxx
            and self.miny <= P[1] <= self.maxy
            and other.miny <= P[1] <= other.maxy
        ):
            return P, None
        return None, None

    # ----------------------------------------------------------------------
    # Intersect a line segment with an arc
    # ----------------------------------------------------------------------
    def _intersectLineArc(self, arc):
        # AB = self.B
        # a  = AB.length2()
        a = self.AB[0] ** 2 + self.AB[1] ** 2
        if a < EPS2:
            return None, None
        tol = EPS / sqrt(a)  # EPS as a fraction of the line

        # CA = self.A-arc.C
        # b  = 2.0*AB*CA
        # c  = CA.length2() - arc.radius**2
        CAx = self.A[0] - arc.C[0]
        CAy = self.A[1] - arc.C[1]
        b = 2.0 * (self.AB[0] * CAx + self.AB[1] * CAy)

        # c  = CAx**2 + CAy**2 - arc.radius**2
        if abs(CAx) < abs(CAy):
            c = CAy**2 + (CAx + arc.radius) * (CAx - arc.radius)
        else:
            c = CAx**2 + (CAy + arc.radius) * (CAy - arc.radius)

        t1, t2 = quadratic(b / a, c / a)
        if t1 is None:
            return None, None
        if t1 < -tol or t1 > 1.0 + tol:
            P1 = None
        elif abs(t1) <= tol:  # if t1 is near zero, then we are on point A
            P1 = Vector(self.A)
        elif t1 >= 1.0 - tol:
            P1 = Vector(self.B)
        else:
            # P1 = AB*t1 + self.A
            P1 = Vector(self.AB[0] * t1 + self.A[0],
                        self.AB[1] * t1 + self.A[1])
        if P1 and not arc._insideArc(P1):
            P1 = None

        if t2 < -tol or t2 > 1.0 + tol:
            P2 = None
        elif abs(t2) <= tol:  # if t2 is near zero, then we are on point A
            P2 = Vector(self.A)
        elif t2 >= 1.0 - tol:
            P2 = Vector(self.B)
        else:
            # P2 = AB*t2 + self.A
            P2 = Vector(self.AB[0] * t2 + self.A[0],
                        self.AB[1] * t2 + self.A[1])
        if P2 and not arc._insideArc(P2):
            P2 = None

        # force P1 to have always the solution if any
        if P1 is None:
            return P2, None
        return P1, P2

    # ----------------------------------------------------------------------
    # Intersect a circle with circle
    # ----------------------------------------------------------------------
    def _intersectCircleCircle(self, other):
        # Circle circle intersection
        CC = other.C - self.C
        d = CC.norm()
        if d <= EPS or d > self.radius + other.radius + EPS:
            return None, None
        # x = (d**2 + self.radius**2 - other.radius**2) / (2.*d)
        if abs(d) < abs(self.radius):
            x = (self.radius**2
                 + (d + other.radius) * (d - other.radius)) / (2.0 * d)
        else:
            x = (d**2
                 + (self.radius + other.radius)
                 * (self.radius - other.radius)) / (2.0 * d)

        # y**2, the circles are EPS from touching when it is 2*radius*EPS
        diff = (self.radius - x) * (self.radius + x)
        tol = 2.0 * self.radius * EPS
        if diff < -tol:
            return None, None
        elif diff < tol:
            diff = 0.0
        y = sqrt(diff)

        Oval = CC.orthogonal()

        P1 = self.C + x * CC + y * Oval
        if not self._insideArc(P1) or not other._insideArc(P1):
            P1 = None

        P2 = self.C + x * CC - y * Oval
        if not self._insideArc(P2) or not other._insideArc(P2):
            P2 = None

        # force P1 to have always the solution if any
        if P1 is None:
            return P2, None
        return P1, P2

    # ----------------------------------------------------------------------
    # Intersect with another segment
    # returns two points
    # ----------------------------------------------------------------------
    def intersect(self, other):
        # intersect their bounding boxes
        if max(self.minx, other.minx) > min(self.maxx, other.maxx):
            return None, None
        if max(self.miny, other.miny) > min(self.maxy, other.maxy):
            return None, None

        if self.type == Segment.LINE and other.type == Segment.LINE:
            return self._intersectLineLine(other)

        elif self.type == Segment.LINE:
            return self._intersectLineArc(other)
        elif other.type == Segment.LINE:
            return other._intersectLineArc(self)
        return self._intersectCircleCircle(other)

    # ----------------------------------------------------------------------
    # Return minimum distance of P from segment
    # ----------------------------------------------------------------------
    def distance(self, P):
        if self.type == Segment.LINE:
            AB2 = self.AB[0] ** 2 + self.AB[1] ** 2
            APx = P[0] - self.A[0]
            APy = P[1] - self.A[1]
            if AB2 < EPS2:
                return sqrt(APx**2 + APy**2)
            dot = APx * self.AB[0] + APy * self.AB[1]
            proj = dot / AB2
            if proj < 0.0:
                return sqrt(APx**2 + APy**2)
            elif proj > 1.0:
                return sqrt((P[0] - self.B[0]) ** 2 + (P[1] - self.B[1]) ** 2)
            else:
                d = (APx**2 + APy**2) - dot * proj
                if d < EPS2:
                    return 0.0
                return sqrt(d)

        # arc: from the circle, or past the ends from the nearer one
        if self._onArc(P):
            return abs(sqrt((P[0] - self.C[0]) ** 2 + (P[1] - self.C[1]) ** 2)
                       - self.radius)
        return sqrt(min((P[0] - Q[0]) ** 2 + (P[1] - Q[1]) ** 2
                        for Q in (self.A, self.B)))

    # ----------------------------------------------------------------------
    # Is P the start point (of an arc also a point a bit before it)
    # ----------------------------------------------------------------------
    def atStart(self, P):
        if eq(P, self.A):
            return True
        return self.type != Segment.LINE and self._arcAngle(P) == (0.0, True)

    # ----------------------------------------------------------------------
    # Split segment at crossing point P and mark the crossing with _cross
    # @return the new second part, or None if P is an end point
    # ----------------------------------------------------------------------
    def split(self, P):
        if self.atStart(P):
            return None  # it is the end of the previous segment
        if eq(P, self.B):
            self._cross = True
            return None
        if self.type != Segment.LINE and self._arcAngle(P)[1]:
            self._cross = True  # past the end: it is the end
            return None

        new = Segment(self.type, P, self.B)
        new.tag = self.tag
        new.rapid = self.rapid
        new._cross = self._cross
        new._inside = list(self._inside)
        self._cross = True
        self.B = P
        self.AB = self.B - self.A
        if self.type != Segment.LINE:
            new.setCenter(self.C)
            self.setCenter(self.C)
        else:
            self.calcBBox()
        return new


# =============================================================================
# Path: a list of joint segments
# Closed path?
# Path length
# reverse
# ignore zero length segments
# =============================================================================
class Path(list):
    def __init__(self, name, color=None):
        self.name = name
        self.color = color
        self.cutHere = False  # split mark before it, see GCode.importPath
        self.toolChange = ()  # lines before it, see GCode.toPath
        self._length = None

    # ----------------------------------------------------------------------
    def __repr__(self):
        return "{}:\n\t{}".format(
            self.name,
            "\n\t".join([f"{int(i):3d}: {x}" for i, x in enumerate(self)]),
        )

    # ----------------------------------------------------------------------
    # @return true if path is closed
    # ----------------------------------------------------------------------
    def isClosed(self):
        return self and eq(self[0].A, self[-1].B)

    # ----------------------------------------------------------------------
    # Close path by connecting the with a line segment
    # ----------------------------------------------------------------------
    def close(self):
        self._length = None
        self.append(Segment(Segment.LINE, self[-1].B, self[0].A))

    # ----------------------------------------------------------------------
    # Join path at the end
    # ----------------------------------------------------------------------
    def join(self, path):
        self._length = None
        self.append(Segment(Segment.LINE, self[-1].B, path[0].A))
        self.extend(path)

    # ----------------------------------------------------------------------
    # @return total length of path
    # ----------------------------------------------------------------------
    def length(self):
        if self._length is not None:
            return self._length
        self._length = 0.0
        for segment in self:
            self._length += segment.length()
        return self._length

    # ----------------------------------------------------------------------
    # Find minimum distance of point P wrt to the path
    # ----------------------------------------------------------------------
    def distance(self, P):
        return min(x.distance(P) for x in self)

    # ----------------------------------------------------------------------
    # Change path direction:
    #   +1 for Segment.CW
    #   -1 for Segment.CCW
    # ----------------------------------------------------------------------
    def directionSet(self, opdir):
        curdir = self._direction()
        if curdir == 0:
            return False
        if curdir != opdir:
            self.invert()
        return True

    # ----------------------------------------------------------------------
    # Return:
    #       -1 for Segment.CCW closed path
    #        0 for open path
    #       +1 for Segment.CW  closed path
    # ----------------------------------------------------------------------
    def direction(self):
        if not self.isClosed():
            return 0
        return self._direction()

    # ----------------------------------------------------------------------
    # Return +1 for CW, -1 for CCW, 0 if undecidable (zero area)
    # Open paths are treated as closed by a straight line.
    # Arcs are accounted exactly, approximating them by their chords gives
    # wrong results e.g. for U shapes (issue #1198)
    # ----------------------------------------------------------------------
    def _direction(self):
        if not self:
            return 0
        area = sum(segment.area2() for segment in self)
        # implicit closing chord (zero for closed paths)
        area += self[-1].B[0] * self[0].A[1] - self[0].A[0] * self[-1].B[1]
        if area < -EPS2:
            return 1  # CW
        if area > EPS2:
            return -1  # CCW
        return 0

    # ----------------------------------------------------------------------
    # @return the bounding box of the path
    # ----------------------------------------------------------------------
    def bbox(self):
        return (min(s.minx for s in self), min(s.miny for s in self),
                max(s.maxx for s in self), max(s.maxy for s in self))

    # ----------------------------------------------------------------------
    # @return the center of the path (based on bbox)
    # ----------------------------------------------------------------------
    def center(self):
        minx, miny, maxx, maxy = self.bbox()
        x = (minx + maxx) / 2
        y = (miny + maxy) / 2
        return x, y

    # ---------------------------------------------------------------------
    # Return a point ON the path at distance traveled from
    # A to B (or B to A when negative), the end at or past it (also when
    # rounding puts the length a hair past it)
    # ---------------------------------------------------------------------
    def distPoint(self, dist):
        if dist < 0:
            dist = self.length() + dist
        for segment in self:
            if dist - segment.length() <= 0:
                return segment.distPoint(dist)
            dist -= segment.length()
        return self[-1].B

    # -----------------------------------------------------------------
    # Return linearized path (arcs are subdivided to lines)
    # -----------------------------------------------------------------
    def linearize(self, maxseg=1, splitlines=False):
        linearized = Path(self.name, self.color)
        for seg in self:
            linearized.extend(seg.linearize(maxseg, splitlines))
        return linearized

    # ---------------------------------------------------------------------
    # Replace runs of connected lines by fitted segments: fit(run) returns
    # the segments replacing the run, or None when it doesn't fit. A run
    # starts with minrun lines and grows as long as it still fits.
    # ---------------------------------------------------------------------
    def _fitRuns(self, fit, minrun):
        npath = Path(self.name, self.color)
        i = 0
        while i < len(self):
            fitted, end = [self[i]], i + 1
            j = i + 1  # self[i:j] are connected lines
            while (j < len(self) and self[j - 1].type == Segment.LINE
                    and self[j].type == Segment.LINE
                    and eq(self[j - 1].B, self[j].A)):
                j += 1
                if j - i >= minrun:
                    segments = fit(self[i:j])
                    if segments is None:
                        break
                    fitted, end = segments, j
            npath.extend(fitted)
            i = end
        return npath

    # ---------------------------------------------------------------------
    # Return path with runs of at least numseg connected lines replaced by
    # arcs where no point of the lines is further than prec from the arc
    # and no point of the arc further than prec from the lines. A closed
    # run fitting a circle becomes two arcs.
    # ---------------------------------------------------------------------
    def arcFit(self, prec=0.5, numseg=10):
        def fit(run):
            # The arc goes from A to B. A full circle (a closed run) has
            # no end to fit, B is its vertex furthest from A, the circle
            # is two arcs A -> B -> A.
            A = run[0].A
            closed = eq(A, run[-1].B)
            B = run[-1].B
            if closed:
                B = max((s.B for s in run),
                        key=lambda P: (P[0] - A[0]) ** 2 + (P[1] - A[1]) ** 2)
            ux, uy = B[0] - A[0], B[1] - A[1]
            L2 = ux * ux + uy * uy
            if L2 < EPS2:
                return None  # all of it in one point

            # The center is on the perpendicular bisector of AB, at
            # C = M + t*(-uy, ux), so the arc starts at A and ends at B.
            # For a vertex P (relative to M) on the circle
            # |P - C|^2 = |A - C|^2, which is linear in t:
            #     q = |P|^2 - L2/4 = 2*t*e      e = (-uy, ux) . P
            # 2*t is the slope of the line (e, q) nearest to all vertices
            # (total least squares). Fitting only q would turn the noise
            # of a shallow arc into a small radius.
            Mx, My = (A[0] + B[0]) / 2, (A[1] + B[1]) / 2
            num = den = sqq = 0.0
            for s in run:
                px, py = s.B[0] - Mx, s.B[1] - My
                e = py * ux - px * uy
                q = px * px + py * py - L2 / 4
                num += q * e
                den += e * e
                sqq += q * q
            if den < EPS2 * L2:
                return None  # vertices on the chord: a line, not an arc
            t = tan(atan2(2 * num, den - sqq) / 2) / 2
            if not closed and L2 < (2 * prec * t) ** 2:
                # Bulges less than prec / 4 (or is almost a full circle):
                # a line, controllers are inaccurate with a huge radius
                line = Segment(Segment.LINE, A, B)
                if all(line.distance(s.B) <= prec for s in run):
                    return [line]
            C = Vector(Mx - t * uy, My + t * ux)
            r = sqrt(L2 / 4 + t * t * L2)

            # Within prec of the arc: the distance from C is largest at
            # the ends of a line and smallest at its point nearest to C.
            # Every line turns around C the same way and all of them once
            # around at most, so the lines, seen from C, cover the arc once.
            sweep = 0.0
            for s in run:
                ax, ay = s.A[0] - C[0], s.A[1] - C[1]
                bx, by = s.B[0] - C[0], s.B[1] - C[1]
                if abs(hypot(bx, by) - r) > prec:
                    return None
                cross = ax * by - ay * bx
                # the infinite line is quicker to check, and never further
                if (abs(cross) < (r - prec) * hypot(bx - ax, by - ay)
                        and r - s.distance(C) > prec):
                    return None
                turn = atan2(cross, ax * bx + ay * by)
                if turn * sweep < 0:
                    return None
                sweep += turn
            # closed: around once (2pi up to rounding), open: less
            if abs(sweep) > PI2 + EPS or not closed and abs(sweep) >= PI2:
                return None
            kind = Segment.CCW if sweep > 0 else Segment.CW
            ends = ((A, B), (B, A)) if closed else ((A, B),)
            # made only for the longest run that fits
            return (Segment(kind, *AB, C) for AB in ends)

        return self._fitRuns(fit, max(2, numseg))

    # ----------------------------------------------------------------------
    # Return path with runs of connected lines replaced by single lines
    # where no vertex is further than prec from the line. It's good to use
    # before arc fitting
    # ----------------------------------------------------------------------
    def mergeLines(self, prec=0.5):
        def fit(run):
            line = Segment(Segment.LINE, run[0].A, run[-1].B)
            if any(line.distance(s.B) > prec for s in run[:-1]):
                return None
            return [line]

        return self._fitRuns(fit, 2)

    # ----------------------------------------------------------------------
    # Return true if point P(x,y) is inside the path
    # Stand at P and keep looking at someone walking once along the path.
    # Count how many full turns you made when they are back at the start:
    #   point inside  -> they walked around you -> 1 turn  (360 deg)
    #   point outside -> you turned there and back -> 0 turns
    # Odd number of turns = inside (paths looping twice count as outside).
    # Unlike casting a ray, hitting a vertex exactly is not a special case.
    # WARNING: the path must be closed otherwise it is meaningless,
    #          and the result is undefined for points lying on the path
    # ----------------------------------------------------------------------
    def isInside(self, P):
        # total turning / 360 deg = number of full turns
        winding = round(sum(seg.windingAngle(P) for seg in self) / PI2)
        return bool(winding & 1)

    # ----------------------------------------------------------------------
    # Invert the whole path
    # ----------------------------------------------------------------------
    def invert(self):
        for segment in self:
            segment.invert()
        list.reverse(self)

    reverse = invert

    # ----------------------------------------------------------------------
    # Split path into contours
    # This not only SPLITs path to contours, it also takes unsorted segments
    # and JOINs them to closed loops if possible
    # FIXME: If this is true, this should be probably called reconstructContours()
    # ----------------------------------------------------------------------
    def split2contours(self, acc=EPS):
        if not self:
            return []

        path = Path(self.name, self.color)
        paths = [path]

        # Find the segment with an endpoint closest to P (within acc).
        # Always prefer the closest one: the first one within acc might
        # skip over the real neighbour of finely subdivided segments.
        # @return (index, matched_on_B) or (None, None)
        def closest(P):
            best = None
            bestd2 = float("inf")
            for i, segment in enumerate(self):
                for onB, Q in ((False, segment.A), (True, segment.B)):
                    d2 = (P[0] - Q[0]) ** 2 + (P[1] - Q[1]) ** 2
                    if d2 < bestd2:
                        best, bestd2, bestQ = (i, onB), d2, Q
                        if d2 == 0.0:
                            return best
            if eq(P, bestQ, acc):
                return best
            return None, None

        # a path ending within acc of its start ends at its start
        def close(path):
            if (len(path) > 1 and path[-1].B is not path[0].A
                    and eq(path[-1].B, path[0].A, acc)):
                path[-1].setEnd(path[0].A)

        # Push first element as start point
        path.append(self.pop(0))

        # Repeat until all segments are used
        while self:
            # Find the segment that continues after the end point
            i, onB = closest(path[-1].B)
            if i is not None:
                segment = self.pop(i)
                if onB:
                    segment.invert()
                if segment.A is not path[-1].B:
                    segment.setStart(path[-1].B)  # close the gap
                path.append(segment)
                continue

            # Find the segment that continues before the start point
            i, onB = closest(path[0].A)
            if i is not None:
                segment = self.pop(i)
                if not onB:
                    segment.invert()
                if segment.B is not path[0].A:
                    segment.setEnd(path[0].A)  # close the gap
                path.insert(0, segment)
                continue

            close(path)
            # Not found push a path start point
            path = Path(self.name, self.color)
            paths.append(path)
            path.append(self.pop(0))

        close(path)
        return paths

    # ----------------------------------------------------------------------
    # Return path with offset
    # ----------------------------------------------------------------------
    def offset(self, offset, name=None):
        if name is None:
            name = self.name
        path = Path(name, self.color)

        if self.isClosed():
            Op = self[-1].orthogonalEnd()  # previous orthogonal
            Eo = self[-1].B + Op * offset
        else:
            Op = Eo = None
        for segment in self:
            Oval = segment.orthogonalStart()
            So = segment.A + Oval * offset
            # Join with the previous edge
            if Eo is not None and eq(Eo, So):
                # possibly a full circle
                if segment.type != Segment.LINE and len(self) == 1:
                    path.append(Segment(segment.type, Eo, So, segment.C))
            elif Op is not None:
                # if cross*offset
                cross = Oval[0] * Op[1] - Oval[1] * Op[0]
                dot = Oval[0] * Op[0] + Oval[1] * Op[1]
                # (the chord of the arc is about |cross * offset|)
                if (abs(cross * offset) > EPS or dot < 0.0) \
                        and cross * offset >= 0:
                    # either a circle
                    t = Segment.CW if offset > 0 else Segment.CCW
                    path.append(Segment(t, Eo, So, segment.A))
                else:
                    # or a straight line if inside
                    path.append(Segment(Segment.LINE, Eo, So))

            # connect with previous point
            Oval = segment.orthogonalEnd()
            Eo = segment.B + Oval * offset
            if (So - Eo).length2() > EPS2:
                if segment.type == Segment.LINE:
                    path.append(Segment(Segment.LINE, So, Eo))
                else:
                    # offset beyond the center flips the arc, the
                    # callers drop it with removeExcluded()
                    path.append(Segment(segment.type, So, Eo, segment.C))

            Op = Oval
        return path

    # ----------------------------------------------------------------------
    # Return path with offset, overcuts and cleanup
    # ----------------------------------------------------------------------
    def offsetClean(self, offset, overcut=False, name=None):
        path = self  # deepcopy??
        # Remove tiny segments
        path.removeZeroLength(abs(offset) / 100.0)
        # Convert very small arcs to lines
        path.convert2Lines(abs(offset) / 10.0)
        # Determine offset direction
        D = path.direction()
        if D == 0:
            D = 1
        # Offset
        opath = path.offset(D * offset, name)
        # Post clean
        if opath:
            opath.intersectSelf()
            opath.removeExcluded(path, D * offset)
            opath.removeZeroLength(abs(offset) / 100.0)
            opath = opath.split2contours()
            if overcut:
                for p in opath:
                    p.overcut(D * offset, path)

        return opath

    # ----------------------------------------------------------------------
    # intersect path with self and mark all intersections
    # ----------------------------------------------------------------------
    def intersectSelf(self):
        n = len(self)
        crossings = []
        # Only the pairs overlapping in x can cross (see intersect()):
        # sorted by minx, the others are skipped
        order = sorted(range(n), key=lambda k: self[k].minx)
        for a in range(n):
            maxx = self[order[a]].maxx
            for b in range(a + 1, n):
                if self[order[b]].minx > maxx:
                    break
                i, j = min(order[a], order[b]), max(order[a], order[b])
                si = self[i]
                # neighbouring lines can't cross, but a line and an arc can
                if (j == i + 1 and si.type == Segment.LINE
                        and self[j].type == Segment.LINE):
                    continue
                for P in si.intersect(self[j]):
                    if P is None:
                        continue
                    # skip the joint shared by neighbouring segments
                    if j == i + 1 and eq(P, si.B):
                        continue
                    if i == 0 and j == n - 1 and eq(P, si.A):
                        continue
                    crossings += [(i, P), (j, P)]
        return self._splitAtCrossings(crossings)

    # ----------------------------------------------------------------------
    # Split segments at the crossing points [(segment#, point), ...]
    # and mark the segments ending at a crossing with _cross
    # @return sorted list of (segment#, order, point)
    # ----------------------------------------------------------------------
    def _splitAtCrossings(self, crossings):
        closed = self.isClosed()
        points = []
        for i, P in crossings:
            # crossing at the start of a segment = at the end of previous one
            # (split() then only marks it as crossing, without splitting)
            if self[i].atStart(P):
                if i == 0 and not closed:
                    continue  # start of an open path, nothing to mark
                i = (i - 1) % len(self)
            points.append((i, self[i].order(P), P))

        # split from the end, so the indexes of points not yet used stay valid
        # (duplicate points only mark the already split segment as crossing)
        points.sort(key=itemgetter(0, 1))
        for i, o, P in reversed(points):
            new = self[i].split(P)
            if new is not None:
                self.insert(i + 1, new)
        return points

    # ----------------------------------------------------------------------
    # mark all segments of intersected path that lay inside another path
    # ----------------------------------------------------------------------
    def markInside(self, path, setinside):
        for si in self:
            if path.isInside(si.midPoint()):
                si._inside.append(setinside)

    # ----------------------------------------------------------------------
    # intersect path with other path and mark all intersections
    # ----------------------------------------------------------------------
    def intersectPath(self, path, setinside=None):
        crossings = [
            (i, P)
            for i, si in enumerate(self)
            for cut in path
            for P in si.intersect(cut)
            if P is not None
        ]
        points = self._splitAtCrossings(crossings)

        # Mark inside segments
        if setinside is not None:
            self.markInside(path, setinside)

        return points

    # ----------------------------------------------------------------------
    # remove the excluded segments from an intersect path, which are closer
    # to the original path than the offset. All segments between two
    # crossings (marked by intersectSelf()) share the same decision.
    # ----------------------------------------------------------------------
    def removeExcluded(self, path, offset):
        # a segment as far from the path as the offset, give or take rounding
        chkofs = abs(offset) - EPS

        # --------------------------------------------------------------
        # Return if point P is far enough (not closer than chkofs),
        # and index of the segment of path to start the next search from
        # --------------------------------------------------------------
        def isFar(P, last):
            x, y = P[0], P[1]

            def near(s):  # its bounding box first
                return (s.minx - x < chkofs and x - s.maxx < chkofs
                        and s.miny - y < chkofs and y - s.maxy < chkofs
                        and s.distance(P) < chkofs)

            # search in the close vicinity first
            i0 = last - min(10, len(path))
            if i0 < 0:
                i0 += len(path)
            for i in range(i0, len(path)):
                if near(path[i]):
                    return False, i
            for i in range(i0):
                if near(path[i]):
                    return False, i
            return True, last

        # The path may start in the middle of a run of segments between
        # crossings, it continues at the end of the path: start after the
        # last crossing, otherwise the run is decided twice and the result
        # may be left open.
        first = max((i + 1 for i, segment in enumerate(self)
                     if segment._cross), default=0)

        # FIXME Can become more intelligent
        #    check if really it crosses the segment
        #    or it goes back (only touching)
        # Decide each run by its first segment, but not by a tiny one (as
        # removeZeroLength() would remove): a corner rounded by the offset
        # radius shrinks to an arc of a few nm, its middle at the corner of
        # the path, and a line next to it not quite tangent is closer than
        # the offset: the whole run would be dropped (#1989)
        tiny = abs(offset) / 100.0
        n = len(self)
        exclude = set()
        run = []
        last = 0
        for k in range(n):
            i = (first + k) % n
            run.append(i)
            if self[i]._cross or k == n - 1:  # end of the run
                pick = next((j for j in run if self[j].length() >= tiny),
                            run[0])
                include, last = isFar(self[pick].midPoint(), last)
                if not include:
                    exclude.update(run)
                run = []
        self[:] = [segment for i, segment in enumerate(self)
                   if i not in exclude]

    # ----------------------------------------------------------------------
    # Perform overcut movements on corners, moving towards the corner of the
    # original path until the tool reaches it (or its fillet, which needs
    # less)
    # ----------------------------------------------------------------------
    def overcut(self, offset, path):
        def nearest(A, seg, others):  # crossing, from A (0 for none)
            return min((P - A for s in others
                        if s.minx <= seg.maxx and s.maxx >= seg.minx
                        and s.miny <= seg.maxy and s.maxy >= seg.miny
                        for P in seg.intersect(s) if P is not None),
                       key=Vector.length, default=Vector(0.0, 0.0))

        radius = abs(offset)
        i = 0 if self.isClosed() else 1  # closed path has corner at start
        while i < len(self):
            prev, segment = self[i - 1], self[i]
            O1 = prev.orthogonalEnd()
            O2 = segment.orthogonalStart()
            cross = O2[0] * O1[1] - O2[1] * O1[0]
            # inner corners only (nearly straight ones are reached anyway,
            # skipping them here is just faster)
            if cross * offset < -EPS and O1 * O2 < 0.98:
                # the original corner is where the edges of both meet
                edges = [s.offsetEdge(segment.A, offset)
                         for s in (prev, segment)]
                D = nearest(segment.A, edges[0], edges[1:])
                reach = D.norm()
                # (ray is a bit longer, to surely hit the corner)
                ray = Segment(Segment.LINE, segment.A,
                              segment.A + D * (reach + radius / 10.0))
                # move until the tool edge reaches it, or its fillet, which is
                # closer (nothing is there in a neck too narrow for the tool)
                # (skip tiny moves, as removeZeroLength() would do, and
                # corners behind a curved edge)
                move = nearest(segment.A, ray, path).length() - radius
                if (move >= radius / 100.0
                        and nearest(segment.A, ray, edges).length()
                        >= reach - radius / 100.0):
                    tip = segment.A + D * move
                    self[i:i] = [
                        Segment(Segment.LINE, segment.A, tip),
                        Segment(Segment.LINE, tip, segment.A),
                    ]
                    i += 2
            i += 1

    # ----------------------------------------------------------------------
    def trochovercut(self, offset, overcut, adaptative, adaptedRadius):
        if self.isClosed():
            prev = self[-1]
            Op = prev.orthogonalEnd()
        else:
            prev = None
            Op = None  # previous orthogonal
        i = 0
        while i < len(self):
            segment = self[i]
            Oss = segment.orthogonalStart()
            if Op is not None:
                cross = Oss[0] * Op[1] - Oss[1] * Op[0]
                if (
                    prev.type == Segment.LINE
                    and segment.type == Segment.LINE
                    and cross * offset < -EPS
                ):
                    # find direction
                    D = Oss + Op
                    D.normalize()
                    if offset > 0.0:
                        D = -D

                    # a marker, long enough not to be removed as zero
                    Dpolice = D * (10.0 * EPS)

                    costheta = Oss * Op
                    costheta2 = sqrt((1.0 + costheta) / 2.0)
                    distance = abs(offset) * (1.0 / costheta2 - 1.0)
                    if overcut == 0 and adaptative == 1:
                        distance = abs(adaptedRadius) * (1.0 / costheta2 - 1.0)
                        distance += abs(adaptedRadius)
                    elif overcut == 1 and adaptative == 1:
                        distance += abs(adaptedRadius)
                    D *= distance
                    if adaptative:
                        self.insert(
                            i, Segment(Segment.LINE,
                                       segment.A,
                                       segment.A + Dpolice)
                        )
                        self.insert(
                            i + 1, Segment(Segment.LINE,
                                           segment.A + Dpolice,
                                           segment.A)
                        )
                        self.insert(
                            i + 2, Segment(Segment.LINE,
                                           segment.A,
                                           segment.A + D)
                        )
                        self.insert(
                            i + 3, Segment(Segment.LINE,
                                           segment.A + D,
                                           segment.A)
                        )
                        i += 4
                    else:
                        self.insert(i, Segment(Segment.LINE,
                                               segment.A,
                                               segment.A + D))
                        self.insert(
                            i + 1, Segment(Segment.LINE,
                                           segment.A + D,
                                           segment.A)
                        )
                        i += 2
            prev = segment
            Op = prev.orthogonalEnd()
            i += 1

    # ----------------------------------------------------------------------
    # @return index of segment that starts with point P
    # else return None
    # ----------------------------------------------------------------------
    def hasPoint(self, P):
        for i, segment in enumerate(self):
            if eq(segment.A, P):
                return i
        return None

    # ----------------------------------------------------------------------
    # @return True if the path contains the segment s (Segment.equals)
    # ----------------------------------------------------------------------
    def hasSeg(self, s):
        return any(seg.equals(s) for seg in self)

    # ----------------------------------------------------------------------
    # @return True if the path has the same segments as other, in the same
    # order
    # ----------------------------------------------------------------------
    def isidentical(self, other):
        return len(self) == len(other) and all(
            a.equals(b) for a, b in zip(self, other))

    # ----------------------------------------------------------------------
    # @return True if distance of P to the current path is < EPS
    # ----------------------------------------------------------------------
    def isOnPath(self, P):
        # cheap bounding box test first (boxes are padded by EPS)
        return any(
            s.minx <= P[0] <= s.maxx
            and s.miny <= P[1] <= s.maxy
            and s.distance(P) < EPS
            for s in self
        )

    # ----------------------------------------------------------------------
    # @return values 1,-1,0,2
    # 1  : segment is inside path
    # -1 : segment is outside path
    # 0  : ambiguous : either seg is on the path, either it intersect the path
    # 2  : path is empty
    # Touching the path only with its own end points is fine (e.g. after
    # the paths were split by intersectPath()). Otherwise, if the segment
    # meets the path, part of it may be inside and part outside.
    # ----------------------------------------------------------------------
    def isSegInside(self, seg):
        if len(self) == 0:
            return 2
        for segpath in self:
            if (segpath.minx > seg.maxx or segpath.maxx < seg.minx
                    or segpath.miny > seg.maxy or segpath.maxy < seg.miny):
                continue  # as intersect() checks first, without the call
            for P in segpath.intersect(seg):
                if P is not None and not eq(P, seg.A) and not eq(P, seg.B):
                    return 0  # crosses or touches the path in the middle
        # Whole segment is on one side of the path, its middle tells which.
        mid = seg.midPoint()
        if self.isOnPath(mid):
            return 0  # lies along the path
        return 1 if self.isInside(mid) else -1

    # ----------------------------------------------------------------------
    # Checks if this path is inside the other one
    # @return 1  : self is inside other
    #         -1 : self is outside other
    #         0  : ambiguous, the paths touch or intersect
    # ----------------------------------------------------------------------
    def isPathInside(self, other):
        def near(path, box):  # its segments that may meet the box
            return [seg for seg in path if overlap(
                (seg.minx, seg.miny, seg.maxx, seg.maxy), box)]

        others = near(other, self.bbox())
        for seg in near(self, other.bbox()):
            for oseg in others:
                if (oseg.minx > seg.maxx or oseg.maxx < seg.minx
                        or oseg.miny > seg.maxy or oseg.maxy < seg.miny):
                    continue  # as intersect() checks first, without the call
                if any(P is not None for P in seg.intersect(oseg)):
                    return 0
        return 1 if other.isInside(self[0].A) else -1

    # ----------------------------------------------------------------------
    # push back cycle/rotate 0..idx segments to the end
    # ----------------------------------------------------------------------
    def moveBack(self, idx):
        self.extend(self[:idx])
        del self[:idx]

    # ----------------------------------------------------------------------
    # merge loops
    # ----------------------------------------------------------------------
    def mergeLoops(self, loops):
        i = 0
        merged = False
        while i < len(loops):
            loop = loops[i]
            if not loop.isClosed():
                i += 1
                continue
            # find if they share a common point
            for j, segment in enumerate(self):
                k = loop.hasPoint(segment.A)
                if k is not None:
                    if k > 0:
                        loop.moveBack(k)
                    self[j:j] = loop
                    merged = True
                    del loops[i]
                    break
            else:
                i += 1
        return merged

    # ----------------------------------------------------------------------
    # Remove zero length segments
    # Replace small arcs with lines
    # ----------------------------------------------------------------------
    def removeZeroLength(self, eps=EPS, sagitta=None):
        # arcs bulging less than sagitta become lines
        if sagitta is None:
            sagitta = eps * 5
        closed = self.isClosed()
        i = 0
        while i < len(self):
            if self[i].length() < eps:
                start = self[i].A
                end = self[i].B
                # Delete it, together with following tiny segments that would
                # shrink to a point when joined (an arc would turn into a full
                # circle). Longer runs of tiny segments get merged instead.
                del self[i]
                while (
                    i < len(self)
                    and self[i].length() < eps
                    and (self[i].B - start).length() < eps
                ):
                    end = self[i].B
                    del self[i]
                # Join segments, but only within a chain: after
                # removeExcluded() the path can consist of several chains,
                # and the next segment may start a different one
                if i < len(self) and (self[i].A - end).length() < eps:
                    self[i].setStart(start)
                elif i > 0 and (self[i - 1].B - start).length() < eps:
                    self[i - 1].setEnd(end)
                continue

            # Convert to line segments ones with small saggita
            if (self[i].type != Segment.LINE and self[i].sweep() < pi / 2.0
                    and self[i].sagitta() < sagitta):
                self[i].change2Line()
            i += 1

        # Keep closed paths closed
        if closed and self:
            self[-1].setEnd(self[0].A)

    # ----------------------------------------------------------------------
    # Convert to LINES small segments
    # ----------------------------------------------------------------------
    def convert2Lines(self, minlen):
        for segment in self:
            if segment.type == Segment.LINE:
                continue
            if segment.length() <= minlen:
                segment.change2Line()

    # ----------------------------------------------------------------------
    # Convert a dxf layer to a list of segments
    # ----------------------------------------------------------------------
    def fromDxf(self, dxf, layer, units=0):
        for entity in layer:
            self.color = entity.color()
            A = dxf.convert(entity.start(), units)
            B = dxf.convert(entity.end(), units)
            if entity.type == "LINE":
                if not eq(A, B):
                    self.append(Segment(Segment.LINE, A, B))

            elif entity.type == "CIRCLE":
                center = dxf.convert(entity.center(), units)
                self.append(Segment(Segment.CCW, A, B, center))

            elif entity.type == "ARC":
                t = Segment.CW if entity._invert else Segment.CCW
                center = dxf.convert(entity.center(), units)
                self.append(Segment(t, A, B, center))

            elif entity.type in ("POLYLINE", "LWPOLYLINE", "SPLINE"):
                # split it into multiple line segments
                xy = list(zip(
                    dxf.convert(entity[10], units),
                    dxf.convert(entity[20], units)
                ))
                if entity.isClosed():
                    xy.append(xy[0])
                bulge = entity.bulge()
                if not isinstance(bulge, list):
                    bulge = [bulge] * len(xy)
                if entity._invert:
                    # reverse and negate bulge
                    xy.reverse()
                    bulge = [-x for x in bulge[::-1]]

                for i, (x, y) in enumerate(xy[1:]):
                    b = bulge[i]
                    B = Vector(x, y)
                    if eq(A, B):
                        continue
                    if abs(b) * (B - A).length() / 2.0 < EPS:  # sagitta
                        self.append(Segment(Segment.LINE, A, B))

                    else:
                        # arc with bulge = b
                        theta = 4.0 * atan(abs(b))
                        if abs(b) > 1.0:
                            theta = 2.0 * pi - theta
                        AB = A - B
                        ABlen = AB.length()
                        d = ABlen / 2.0
                        r = d / sin(theta / 2.0)
                        C = (A + B) / 2.0
                        # (a semicircle: 0, or a hair below by rounding)
                        OC = sqrt(max(0.0, (r - d) * (r + d)))
                        if b < 0.0:
                            t = Segment.CW
                        else:
                            t = Segment.CCW
                            OC = -OC
                        if abs(b) > 1.0:
                            OC = -OC
                        center = Vector(
                            C[0] - OC * AB[1] / ABlen,
                            C[1] + OC * AB[0] / ABlen
                        )
                        self.append(Segment(t, A, B, center))
                    A = B


# =============================================================================
# How many of the other paths is each path inside of
# =============================================================================
def nesting(paths, inside=lambda path, other: (
        other.isClosed() and path.isPathInside(other) == 1)):
    boxes = [path.bbox() for path in paths]
    return [sum(overlap(box, obox) and inside(path, other)
                for other, obox in zip(paths, boxes) if other is not path)
            for path, box in zip(paths, boxes)]


# =============================================================================
# The most nested paths first, the outlines around them last: the stock holds
# until everything in them is cut. Otherwise the order is kept.
# =============================================================================
def nestedFirst(paths):
    return [path for _level, path in sorted(
        zip(nesting(paths), paths), key=lambda item: -item[0])]
