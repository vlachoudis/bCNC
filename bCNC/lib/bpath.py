#
# Copyright European Organization for Nuclear Research (CERN)
# All rights reserved
#
# Author: Vasilis.Vlachoudis@cern.ch
# Contributor: @harvie Tomas Mudrunka (2018)
# Date:   10-Mar-2015

from math import (
    atan,
    atan2,
    ceil,
    cos,
    degrees,
    pi,
    sin,
    sqrt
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


# =============================================================================
# Segment
# =============================================================================
class Segment:
    LINE = 1
    CW = 2
    CCW = 3
    _TYPES = ["LINE", "CW  ", "CCW "]
    tag = None  # user data (e.g. the path it was made from), kept by split()

    # ----------------------------------------------------------------------
    def __init__(self, t, s, e, c=None):  # , r=None): #, sPhi=None, ePhi=None):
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
    # Return True if 2 Vectors have the same type, the same
    # A and B and the same C whenever it has a C attribute
    # ----------------------------------------------------------------------
    def equals(self, other):
        if not self.type == other.type:
            return False
        if not eq(self.A, other.A):
            return False
        if not eq(self.B, other.B):
            return False
        if hasattr(self, "C"):
            if hasattr(other, "C"):
                if eq(self.C, other.C):
                    return True
                else:
                    return False
            else:
                return False
        else:
            if hasattr(other, "C"):
                return False
        return True

    # ----------------------------------------------------------------------
    # Return a point ON the segment in the middle (= factor 0.5) or different
    # ----------------------------------------------------------------------
    def midPoint(self):
        return self.extrapolatePoint(self.length() / 2)

    # ----------------------------------------------------------------------
    # Return segment, which naturally continues this segment
    # ----------------------------------------------------------------------
    def suffixSegment(self, dist):
        suffix = Segment(self.type, self.B, self.extrapolatePoint(dist, True))
        if self.type != Segment.LINE:
            suffix.setCenter(self.C)
        return suffix

    # ----------------------------------------------------------------------
    # Return segment, which naturally continues this segment
    # ----------------------------------------------------------------------
    def shortenedSegment(self, dist):
        start = self.extrapolatePoint(dist)
        end = self.B
        if dist >= self.length():
            end = start
        shortened = Segment(self.type, start, end)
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
        # self.A = self.A + ( self.tangentStart() * distance )
        # self.B = self.B + ( self.tangentEnd() * distance )
        # self.correct()

        seg = Segment(
            self.type,
            self.A + (self.tangentStart() * distance),
            self.B + (self.tangentEnd() * distance),
        )

        if self.type != Segment.LINE:
            seg.setCenter(self.C)

        return seg

    # ----------------------------------------------------------------------
    # return segment length
    # ----------------------------------------------------------------------
    def length(self):
        if self.type == Segment.LINE:
            return self.AB.length()

        elif self.type == Segment.CW:
            phi = self.startPhi - self.endPhi

        elif self.type == Segment.CCW:
            phi = self.endPhi - self.startPhi

        if phi < 0.0:
            phi += PI2
        return self.radius * phi

    # ----------------------------------------------------------------------
    # How far the middle of the segment is from its chord
    # ----------------------------------------------------------------------
    def sagitta(self):
        if self.type == Segment.LINE or not self.radius:
            return 0.0
        return self.radius * (1.0 - cos(self.length() / self.radius / 2.0))

    # ----------------------------------------------------------------------
    # Contribution of the segment to the doubled signed area of a closed
    # path (positive = CCW): shoelace term of the chord plus, for arcs,
    # the circular segment between the arc and its chord
    # ----------------------------------------------------------------------
    def area2(self):
        area = self.A[0] * self.B[1] - self.B[0] * self.A[1]
        if self.type != Segment.LINE and self.radius > 0.0:
            phi = self.length() / self.radius
            arc = self.radius ** 2 * (phi - sin(phi))
            area += arc if self.type == Segment.CCW else -arc
        return area

    # ----------------------------------------------------------------------
    # Tangent vector at start
    # ----------------------------------------------------------------------
    def tangentStart(self):
        if self.type == Segment.LINE:
            t = self.AB.clone()
            t.norm()
            return t
        else:
            Oval = self.A - self.C
            Oval.norm()
            if self.type == Segment.CCW:
                # return cross product -Oval x z(0,0,1)
                return Vector(-Oval[1], Oval[0])
            else:
                # return cross product -Oval x z(0,0,1)
                return Vector(Oval[1], -Oval[0])

    # ----------------------------------------------------------------------
    # Tangent vector at end
    # ----------------------------------------------------------------------
    def tangentEnd(self):
        if self.type == Segment.LINE:
            t = self.AB.clone()
            t.norm()
            return t
        else:
            o_ = self.B - self.C
            o_.norm()
            if self.type == Segment.CCW:
                # return cross product -O x z(0,0,1)
                return Vector(-o_[1], o_[0])
            else:
                # return cross product -O x z(0,0,1)
                return Vector(o_[1], -o_[0])

    # ----------------------------------------------------------------------
    # Orthogonal vector at start
    # ----------------------------------------------------------------------
    def orthogonalStart(self):
        if self.type == Segment.LINE:
            o_ = self.AB.orthogonal()
            o_.norm()
            return o_
        else:
            o_ = self.A - self.C
            o_.norm()
            if self.type == Segment.CCW:
                return -o_
            else:
                return o_

    # ----------------------------------------------------------------------
    # Orthogonal vector at end
    # ----------------------------------------------------------------------
    def orthogonalEnd(self):
        if self.type == Segment.LINE:
            o_ = self.AB.orthogonal()
            o_.norm()
            return o_
        else:
            o_ = self.B - self.C
            o_.norm()
            if self.type == Segment.CCW:
                return -o_
            else:
                return o_

    # ----------------------------------------------------------------------
    # Check if point P is on segment
    # WARNING: this is not a robust test is used for the intersect
    # ----------------------------------------------------------------------
    def _insideArc(self, P):
        phi = atan2(P[1] - self.C[1], P[0] - self.C[0])
        if self.type == Segment.CW:
            if phi < self.endPhi - EPS / self.radius:
                phi += PI2
            if phi <= self.startPhi + EPS / self.radius:
                return True
        elif self.type == Segment.CCW:
            if phi < self.startPhi - EPS / self.radius:
                phi += PI2
            if phi <= self.endPhi + EPS / self.radius:
                return True
        if eq(self.A, P) or eq(self.B, P):
            return True
        return False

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
        phi = atan2(P[1] - self.C[1], P[0] - self.C[0])
        if self.type == Segment.CW:
            angle = (self.startPhi - phi) % PI2
        else:
            angle = (phi - self.startPhi) % PI2
        sweep = abs(self.endPhi - self.startPhi)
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

        elif self.type == Segment.LINE and other.type != Segment.LINE:
            return self._intersectLineArc(other)

        elif self.type != Segment.LINE and other.type == Segment.LINE:
            return other._intersectLineArc(self)

        elif self.type != Segment.LINE and other.type != Segment.LINE:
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

        elif self.type == Segment.CW:
            PCx = P[0] - self.C[0]
            PCy = P[1] - self.C[1]
            phi = atan2(PCy, PCx)
            if phi < self.endPhi - EPS / self.radius:
                phi += PI2
            if phi > self.startPhi + EPS / self.radius:
                return sqrt(min((P[0] - Q[0]) ** 2 + (P[1] - Q[1]) ** 2
                                for Q in (self.A, self.B)))
            else:
                return abs(sqrt(PCx**2 + PCy**2) - self.radius)

        elif self.type == Segment.CCW:
            PCx = P[0] - self.C[0]
            PCy = P[1] - self.C[1]
            phi = atan2(PCy, PCx)
            if phi < self.startPhi - EPS / self.radius:
                phi += PI2
            if phi > self.endPhi + EPS / self.radius:
                return sqrt(min((P[0] - Q[0]) ** 2 + (P[1] - Q[1]) ** 2
                                for Q in (self.A, self.B)))
            else:
                return abs(sqrt(PCx**2 + PCy**2) - self.radius)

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
        new._cross = self._cross
        self._cross = True
        self.B = P
        self.AB = self.B - self.A
        if self.type > Segment.LINE:
            new.setCenter(self.C)  # , self.radius, None, self.endPhi)
            # , self.radius, self.startPhi, new.startPhi)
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
        self._length = None

    # ----------------------------------------------------------------------
    def __repr__(self):
        return "{}:\n\t{}".format(
            self.name,
            "\n\t".join([f"{int(i):3d}: {x}" for i, x in enumerate(self)]),
        )

    # ----------------------------------------------------------------------
    def calcBBox(self):
        self.minx = self.miny = 1e10
        self.maxx = self.maxy = -1e10
        for segment in self:
            self.minx = min(self.minx, segment.minx)
            self.miny = min(self.miny, segment.miny)
            self.maxx = max(self.maxx, segment.maxx)
            self.maxy = max(self.maxy, segment.maxy)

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
    # @return the bounding box of the path (very crude)
    # ----------------------------------------------------------------------
    def bbox(self):
        minx = self[0].minx
        miny = self[0].miny
        maxx = self[0].maxx
        maxy = self[0].maxy
        for segment in self[1:]:
            minx = min(minx, segment.minx)
            miny = min(miny, segment.miny)
            maxx = max(maxx, segment.maxx)
            maxy = max(maxy, segment.maxy)
        return minx, miny, maxx, maxy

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
    # Return arcfited path
    # ---------------------------------------------------------------------
    def arcFit(self, prec=0.5, numseg=10):
        def vecdir(TA, TB):
            if ((TA[0] * TB[1]) - (TA[1] * TB[0])) < 0:
                return 1
            return 0

        def arcsteer(A, B):
            TA = A.tangentEnd()
            TB = B.tangentStart()
            return vecdir(TA, TB)

        def arcdir(seg, C):
            CV = C - seg.midPoint()
            CV.normalize()
            return vecdir(seg.tangentStart(), CV)

        def pdist(A, B):
            return sqrt((B[0] - A[0]) ** 2 + (B[1] - A[1]) ** 2)

        def circle3center(A, B, C):
            try:
                xDelta_a = B[0] - A[0]
                yDelta_a = B[1] - A[1]
                xDelta_b = C[0] - B[0]
                yDelta_b = C[1] - B[1]
                center = Vector(0, 0)

                aSlope = yDelta_a / xDelta_a
                bSlope = yDelta_b / xDelta_b
                center[0] = (
                    aSlope * bSlope * (A[1] - C[1])
                    + bSlope * (A[0] + B[0])
                    - aSlope * (B[0] + C[0])
                ) / (2 * (bSlope - aSlope))
                center[1] = (-1
                             * (center[0] - (A[0] + B[0]) / 2)
                             / aSlope + (A[1] + B[1])
                             / 2)

                return center
            except Exception:
                return None

        def arcd2seg(arcd):
            if arcd:
                return Segment.CW
            return Segment.CCW

        def testFit(path, prec, C, r, dir_=None):
            if C is None or r is None:
                return False

            # Small radiuses need more precision
            prec = min(prec, r / 4)

            # Check if there are no parts of arc going far away from the
            # original lines
            # FIXME: currently only comparing lengths and middle points
            if len(path) > 1:
                path._length = None
                arc = Segment(arcd2seg(arcd), path[0].A, path[-1].B, C)
                if abs(path.length() - arc.length()) > prec:
                    return False
                if (pdist(path.distPoint(path.length() / 2),
                          arc.midPoint()) > prec):
                    return False

            # Check if there are no original lines going far away from arc
            for seg in path:
                if seg.type != Segment.LINE:
                    return False
                if abs(pdist(seg.A, C) - r) > prec:
                    return False
                if abs(pdist(seg.B, C) - r) > prec:
                    return False
                if abs(pdist(seg.midPoint(), C) - r) > prec:
                    return False

                # Test direction
                if arcdir(seg, C) != dir_:
                    return False

            return True

        # Get circle center(s) given radius and two points
        def radius2points(A, B, r, arcd=None):
            q = sqrt((B[0] - A[0]) ** 2 + (B[1] - A[1]) ** 2)
            x3 = (A[0] + B[0]) / 2
            y3 = (A[1] + B[1]) / 2

            C = Vector(
                x3 + sqrt(abs(r**2 - (q / 2) ** 2)) * (A[1] - B[1]) / q,
                y3 + sqrt(abs(r**2 - (q / 2) ** 2)) * (B[0] - A[0]) / q,
            )

            D = Vector(
                x3 - sqrt(abs(r**2 - (q / 2) ** 2)) * (A[1] - B[1]) / q,
                y3 - sqrt(abs(r**2 - (q / 2) ** 2)) * (B[0] - A[0]) / q,
            )

            # There are two solutions (C and D), choose which one we need
            if arcd is not None:
                if arcd == 0:
                    return C
                else:
                    return D
            else:
                return C, D

        def path2arc(tmpath):
            # Test if all segments are lines
            for seg in tmpath:
                if seg.type != Segment.LINE:
                    return None, None, None
            # A closed run has no arc: start and end would be one point
            if pdist(tmpath[0].A, tmpath[-1].B) < EPS:
                return None, None, None

            # Find center
            cnt = 0
            C = Vector(0, 0)
            for i in range(1, len(tmpath)):
                Ct = circle3center(tmpath[i - 1].A,
                                   tmpath[i - 1].B, tmpath[i].B)
                if Ct is not None:
                    cnt += 1
                    C += Ct
            if cnt < 1:
                return None, None, None
            C /= cnt

            # Find direction
            arcd = arcdir(tmpath[0], C)

            # Find radius
            r = 0
            for seg in tmpath:
                r += pdist(seg.A, C)
                r += pdist(seg.B, C)
            r /= len(tmpath) * 2

            # Fix center to match start and end of segment:
            # (Not sure if this needed)
            C = radius2points(tmpath[0].A, tmpath[-1].B, r, arcd)

            return C, r, arcd

        def path2gc(path):
            print("(Block-name: debug)")
            print(f"g0 x{path[0].A[0]:f} y{path[0].A[1]:f}")
            for seg in path:
                print(f"g1 x{seg.B[0]:f} y{seg.B[1]:f}")

        numseg = max(2, numseg)
        npath = Path(self.name, self.color)
        i = 0
        while i < len(self):
            found = False
            # FIXME: allow to merge lines with existing arcs when arc fitting
            if i + numseg <= len(self):
                tmpath = Path("tmp")
                tmpath.extend(self[i:i + numseg])
                C, r, arcd = path2arc(tmpath)
                # FIXME: define arc in way that would enable us to fit arcs without fitting lines first
                if testFit(tmpath, prec, C, r, arcd):
                    j = i + numseg
                    while j < len(self):
                        # At most a half circle: past it the chord from
                        # the start shrinks, a full circle would close
                        if (pdist(tmpath[0].A, self[j].B)
                                <= pdist(tmpath[0].A, tmpath[-1].B)):
                            break
                        if not testFit([self[j]], prec, C, r, arcd):
                            break
                        tmpath.append(self[j])
                        if not testFit(tmpath, prec, C, r, arcd):
                            del tmpath[-1]
                            break
                        Co, ro, ign = path2arc(tmpath)
                        if testFit(tmpath, prec, Co, ro, arcd):
                            C, r = Co, ro
                        j += 1

                    if len(tmpath) >= numseg:
                        found = True
                        npath.append(
                            Segment(arcd2seg(arcd),
                                    tmpath[0].A, tmpath[-1].B, C)
                        )
                        i = j

            if not found:
                npath.append(self[i])
                i += 1

        return npath

    # ----------------------------------------------------------------------
    # Return path with merged adjacent lines. It's good to use
    # before arc fiting
    # ----------------------------------------------------------------------
    def mergeLines(self, prec=0.5):
        npath = Path(self.name, self.color)
        i = 0
        while i < len(self):
            found = False
            if self[i].type == Segment.LINE:
                tmpath = Path("tmp")
                tmpath.extend([self[i]])
                j = i + 1
                while j < len(self):
                    # Test if next segment is line
                    if not self[j].type == Segment.LINE:
                        break

                    # Test if there is continuity between lines
                    if not eq(tmpath[-1].B, self[j].A):
                        break

                    # Test if lines are EXACTLY parallel
                    #   (not a good idea, we want little bit of give)
                    # if not eq(tmpath[0].tangentEnd(), self[j].tangentEnd()): break

                    # Test if no point diverts too far from proposed fited
                    # line (within specified precision)
                    fit = Segment(Segment.LINE, tmpath[0].A, self[j].B)
                    toofar = False
                    for seg in tmpath:
                        if fit.distance(seg.B) > prec:
                            toofar = True
                    if toofar:
                        break

                    tmpath.append(self[j])
                    j += 1

                if len(tmpath) > 1:
                    found = True
                    npath.append(Segment(Segment.LINE,
                                         tmpath[0].A, tmpath[-1].B))
                    i = j

            if not found:
                npath.append(self[i])
                i += 1

        return npath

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
        new = []
        for segment in reversed(self):
            segment.invert()
            new.append(segment)
        del self[:]
        self.extend(new)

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
            prev = self[-1]
            Op = prev.orthogonalEnd()
            Eo = prev.B + Op * offset
        else:
            prev = None
            Op = None  # previous orthogonal
            Eo = None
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
                    # FIXME check for radius + offset > 0.0
                    path.append(Segment(segment.type, So, Eo, segment.C))

            Op = Oval
            prev = segment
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
        for i in range(n - 1):
            si = self[i]
            # neighbouring lines can't cross, but a line and an arc can
            if si.type == Segment.LINE and self[i + 1].type == Segment.LINE:
                first = i + 2
            else:
                first = i + 1
            for j in range(first, n):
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
        for i, si in enumerate(self):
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
        # FIXME: for some reason this fails if doing multiple intersections
        #        in such case you have to intersect all paths and then mark
        #        them using markInside() additionally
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
            # search in the close vicinity first
            i0 = last - min(10, len(path))
            if i0 < 0:
                i0 += len(path)
            for i in range(i0, len(path)):
                if path[i].distance(P) < chkofs:
                    return False, i
            for i in range(i0):
                if path[i].distance(P) < chkofs:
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
    # Perform overcut movements on corners, moving at half angle by
    # a certain distance, until the tool reaches the corner of the original
    # path (or its fillet, which needs less)
    # ----------------------------------------------------------------------
    def overcut(self, offset, path):
        radius = abs(offset)
        i = 0 if self.isClosed() else 1  # closed path has corner at start
        while i < len(self):
            prev, segment = self[i - 1], self[i]
            O1 = prev.orthogonalEnd()
            O2 = segment.orthogonalStart()
            cross = O2[0] * O1[1] - O2[1] * O1[0]
            # inner corners between two lines only
            if (
                prev.type == Segment.LINE
                and segment.type == Segment.LINE
                and cross * offset < -EPS
            ):
                # direction towards the corner, at half angle
                D = O1 + O2
                D.normalize()
                if offset > 0.0:
                    D = -D
                # distance to the corner, if the original one is sharp
                reach = radius / sqrt((1.0 + O1 * O2) / 2.0)
                # rounded original corner is closer
                # (ray is longer, to surely hit the sharp corner too)
                ray = Segment(Segment.LINE, segment.A,
                              segment.A + D * 2.0 * reach)
                for s in path:
                    for P in ray.intersect(s):
                        if P is not None:
                            reach = min(reach, (P - segment.A).length())
                # move until the tool edge reaches it
                # (skip tiny moves, as removeZeroLength() would do)
                if reach - radius >= radius / 100.0:
                    tip = segment.A + D * (reach - radius)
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
                    if overcut == 1 and adaptative == 0:
                        pass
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
    # @return True if current Path contains the segment s, with the same
    # type,A, B, and C whenever s has this attribute
    # ----------------------------------------------------------------------
    def hasSeg(self, s):
        for seg in self:
            if seg.equals(s):
                return True
        return False

    # ----------------------------------------------------------------------
    # @return True if current Path and other have the same length, and
    # contains all identical segments, in the same order
    # ----------------------------------------------------------------------
    def isidentical(self, other):
        if not len(self) == len(other):
            return False
        for i, seg in enumerate(self):
            if not self[i].equals(other[i]):
                return False
        return True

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
        for seg in self:
            for oseg in other:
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
    # return eulerian paths
    # It takes bpath with random segments and tries to order and invert them
    # to create longest possible continuous toolpaths that actually makes sense
    # FIXME: This probably can be replaced with split2contours() and i've just
    #        reinvented wheel LOL
    # ----------------------------------------------------------------------
    def eulerize(self, single=False):
        # Find eulerian path of graph
        def eulerPath(graph):
            # counting the number of vertices with odd degree
            odd = [x for x in graph.keys() if len(graph[x]) & 1]
            odd.append(graph.keys()[0])

            if len(odd) > 3:
                # return None
                print("Failed to find eulerian path! Using non-eulerized "
                      + "path instead!")
                # FIXME: Probably we should at least find some non-eulerian
                #        paths instead?
                return graph

            stack = [odd[0]]
            path = []

            # main algorithm
            while stack:
                v = stack[-1]
                if graph[v]:
                    u = graph[v][0]
                    stack.append(u)
                    # deleting edge u-v
                    del graph[u][graph[u].index(v)]
                    del graph[v][0]
                else:
                    path.append(stack.pop())

            return path

        # Encode bpath to graph
        #        bpath segments -> graph nodes
        #        bpath points   -> graph edges
        #   (yes it's confusing, but it has to be this way)
        eulg = {}
        for i, segi in enumerate(self):
            eulg[i] = []
        for i, segi in enumerate(self):
            for j, segj in enumerate(self):
                if i == j:
                    continue
                # TODO: some of these are probably redundant, for now i left
                #       it here to be safe:
                if eq(segi.B, segj.A) or eq(segi.A, segj.B):
                    if j not in eulg[i]:
                        eulg[i].append(j)
                if eq(segi.B, segj.B) or eq(segi.A, segj.A):
                    if j not in eulg[i]:
                        eulg[i].append(j)

        # Return first subgraph from graph
        def getFirstSubGraph(graph):
            if len(graph) == 0:
                return None
            subg = {}
            todo = [graph.keys()[0]]
            while len(todo) > 0:
                if todo[0] in graph.keys():
                    subg[todo[0]] = graph[todo[0]]
                    todo.extend(graph[todo[0]])
                    del graph[todo[0]]
                del todo[0]
            return subg

        # Split to multiple graphs if there are subgraphs without
        # interconnecting edges!
        subgs = []
        subg = getFirstSubGraph(eulg)
        while subg is not None:
            print("subgraph", subg)
            subgs.append(subg)
            subg = getFirstSubGraph(eulg)

        eulpaths = []
        for eulg in subgs:
            # Find eulerian path in graph
            eulp = eulerPath(eulg)
            print("eulerpath", eulp)

            # Reconstruct bpath from eulerian graph
            eulpath = Path("euler")
            lastb = self[eulp[-1]].B
            print("--------")
            for i in eulp:
                seg = self[i]
                if not eq(lastb, seg.A):
                    seg.invert()
                    # seg._cross=False
                print(seg)
                eulpath.append(seg)
                lastb = seg.B
            del eulpath[0]

            eulpaths.append(eulpath)

        # Return path(s)
        if single:
            return eulpaths[0]
            eulpath = Path("euler")
            for p in eulpaths:
                print("path", p)
                eulpath.extend(p)
            return eulpath
        return eulpaths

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
            if self[i].type != Segment.LINE:
                if self[i].type == Segment.CCW:
                    df = self[i].endPhi - self[i].startPhi
                else:
                    df = self[i].startPhi - self[i].endPhi
                if df < pi / 2.0:
                    if self[i].sagitta() < sagitta:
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

                    elif abs(b - 1.0) < EPS:
                        # Semicircle
                        center = (A + B) / 2.0
                        if b < 0.0:
                            t = Segment.CW
                        else:
                            t = Segment.CCW
                        self.append(Segment(t, A, B, center))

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
                        try:
                            OC = sqrt((r - d) * (r + d))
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
                        except Exception:
                            self.append(Segment(Segment.LINE, A, B))
                    A = B
