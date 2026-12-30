"""Finite upright cone swept along one admitted straight feed."""

from math import hypot, sqrt, ulp


class ConeFeed:
    __slots__ = ("start", "end", "radius", "rise", "roundoff", "lowest_tip",
                 "distance", "direction", "dz", "stationary_shift", "monotone_end")

    def __init__(self, start, end, stock):
        self.start, self.end = start, end
        self.radius = stock.radius
        self.rise = stock.length / self.radius
        self.lowest_tip = min(start[2], end[2])
        scale = max(map(abs, (*start, *end, *stock.lo, *stock.hi, stock.length, self.radius)))
        # Cover roundoff in coordinate differences, the unit direction and
        # the two projections at the scale of this feed and grid.
        self.roundoff = 32 * ulp(scale) * max(1., self.rise)
        if not stock.hi[2] + self.roundoff < self.lowest_tip + stock.length:
            raise ValueError("The stock top must stay below the cone base along every feed.")

        vx, vy, self.dz = (b-a for a, b in zip(start, end))
        distance = self.distance = hypot(vx, vy)
        if not distance:
            return
        self.direction = vx/distance, vy/distance
        rise_along_feed = self.rise * distance
        if self.dz >= rise_along_feed:
            self.monotone_end = 0.
        elif self.dz <= -rise_along_feed:
            self.monotone_end = distance
        else:
            self.monotone_end = None
            abs_dz = abs(self.dz)
            self.stationary_shift = self.dz / sqrt(
                (rise_along_feed-abs_dz) * (rise_along_feed+abs_dz))

    def height(self, x, y):
        """Minimum cone surface within reach, omitting tangency above the stock."""
        ax, ay, az = self.start
        px, py = x-ax, y-ay
        radius, rise = self.radius, self.rise
        distance = self.distance
        if not distance:
            radial = hypot(px, py)
            return self.lowest_tip + rise*radial if radial < radius else None

        ux, uy = self.direction
        along = px*ux + py*uy
        away = abs(px*uy - py*ux)
        # The clipping boundary is at the cone base. The stock-top margin
        # established above makes tangency and roundoff there unable to cut.
        if away >= radius:
            return None
        half = sqrt((radius-away) * (radius+away))
        first, last = max(0., along-half), min(distance, along+half)
        if first > last:
            return None

        # Along physical XY distance s the surface is
        # az + dz*s/distance + rise*hypot(s-along, away). It is convex.
        # For a monotone slope use the corresponding interval endpoint.
        # Otherwise clip its stationary point, or the cusp when away is zero.
        s = self.monotone_end
        if s is None:
            s = along - self.stationary_shift*away
        s = min(last, max(first, s))
        if s == 0.:
            return az + rise*hypot(px, py)
        bx, by, bz = self.end
        if s == distance:
            return bz + rise*hypot(x-bx, y-by)
        return az + (s/distance)*self.dz + rise*hypot(s-along, away)
