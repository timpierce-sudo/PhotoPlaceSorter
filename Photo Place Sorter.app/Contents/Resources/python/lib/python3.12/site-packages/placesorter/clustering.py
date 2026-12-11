"""Grouping photos by distance between their GPS positions.

No place names and no internet: two photos land in the same group when they
are within ``radius_m`` metres of each other, directly or through a chain of
photos that each are (like walking around a property taking pictures).
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from .models import EARTH_RADIUS_M, Photo, PhotoGroup, Placement, SortPlan


class _UnionFind:
    """Tracks which items are joined into the same group (disjoint-set forest).

    ``find`` gives a group's representative; ``union`` merges two groups. Path
    halving in ``find`` keeps lookups close to constant time.
    """

    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


class ClusteringStrategy(ABC):
    """Splits photos that have GPS into groups of nearby photos."""

    @abstractmethod
    def cluster(self, photos: Sequence[Photo]) -> List[List[Photo]]:
        ...


class DistanceClusterer(ClusteringStrategy):
    """Single-link distance clustering on the sphere.

    Points are placed on a 3D grid of unit-sphere coordinates whose cell size is
    the straight-line (chord) length matching ``radius_m``. Any two photos within
    the radius are then in the same or neighbouring cells, so each photo is only
    compared with a handful of others. This stays exact at the poles and across
    the 180° meridian, and handles tens of thousands of photos quickly.
    """

    def __init__(self, radius_m: float) -> None:
        if radius_m <= 0:
            raise ValueError("radius must be positive")
        self.radius_m = float(radius_m)

    def cluster(self, photos: Sequence[Photo]) -> List[List[Photo]]:
        """Group the photos that have GPS; photos without GPS are ignored here."""
        pts = [p for p in photos if p.location is not None]
        if not pts:
            return []
        angle = min(self.radius_m / EARTH_RADIUS_M, math.pi)
        chord = 2.0 * math.sin(angle / 2.0)  # on the unit sphere
        cell = max(chord, 1e-12)

        xyz: List[Tuple[float, float, float]] = []
        grid: Dict[Tuple[int, int, int], List[int]] = defaultdict(list)
        for i, p in enumerate(pts):
            phi, lmb = math.radians(p.location.latitude), math.radians(p.location.longitude)
            v = (math.cos(phi) * math.cos(lmb), math.cos(phi) * math.sin(lmb), math.sin(phi))
            xyz.append(v)
            grid[(math.floor(v[0] / cell), math.floor(v[1] / cell), math.floor(v[2] / cell))].append(i)

        uf = _UnionFind(len(pts))
        chord_sq = chord * chord * (1 + 1e-12)
        offsets = [(a, b, c) for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1)]
        for key, members in grid.items():
            for dx, dy, dz in offsets:
                other = grid.get((key[0] + dx, key[1] + dy, key[2] + dz))
                if not other:
                    continue
                for i in members:
                    xi, yi, zi = xyz[i]
                    for j in other:
                        if j <= i:
                            continue
                        xj, yj, zj = xyz[j]
                        if (xi - xj) ** 2 + (yi - yj) ** 2 + (zi - zj) ** 2 <= chord_sq:
                            uf.union(i, j)

        groups: Dict[int, List[Photo]] = defaultdict(list)
        for i, p in enumerate(pts):
            groups[uf.find(i)].append(p)
        return list(groups.values())


class NoGpsPolicy(ABC):
    """Decides where photos without GPS go."""

    @abstractmethod
    def assign(self, photo: Photo, groups: List[PhotoGroup]) -> Optional[PhotoGroup]:
        """Return the group to put the photo in, or None for the 'No GPS' folder."""

    def prepare(self, groups: List[PhotoGroup]) -> None:  # optional hook
        pass


class KeepSeparatePolicy(NoGpsPolicy):
    """Every photo without GPS goes to the 'No GPS location' folder."""

    def assign(self, photo: Photo, groups: List[PhotoGroup]) -> Optional[PhotoGroup]:
        return None


class TimeMatchPolicy(NoGpsPolicy):
    """Put a photo without GPS with the GPS photo taken closest in time.

    Useful when a second camera, a screenshot or a photo taken indoors (no fix)
    was shot during the same visit. Only matches within ``max_gap``; anything
    further apart, or with no capture time, goes to 'No GPS location'.
    """

    def __init__(self, max_gap: timedelta = timedelta(minutes=30)) -> None:
        self.max_gap = max_gap
        self._times: List[datetime] = []
        self._owners: List[PhotoGroup] = []

    def prepare(self, groups: List[PhotoGroup]) -> None:
        """Index every GPS photo by time, once per plan, for fast lookups."""
        pairs = sorted(
            ((p.taken_at, g) for g in groups for p in g.photos if p.taken_at and p.has_gps),
            key=lambda t: t[0],
        )
        self._times = [t for t, _ in pairs]
        self._owners = [g for _, g in pairs]

    def assign(self, photo: Photo, groups: List[PhotoGroup]) -> Optional[PhotoGroup]:
        """Binary-search the GPS photo nearest in time, in either direction."""
        if not photo.taken_at or not self._times:
            return None
        i = bisect_left(self._times, photo.taken_at)
        best: Optional[Tuple[timedelta, PhotoGroup]] = None
        for j in (i - 1, i):
            if 0 <= j < len(self._times):
                gap = abs(self._times[j] - photo.taken_at)
                if gap <= self.max_gap and (best is None or gap < best[0]):
                    best = (gap, self._owners[j])
        return best[1] if best else None


class PhotoGrouper:
    """Builds a :class:`SortPlan` from scanned photos. Touches no files."""

    def __init__(self, clusterer: ClusteringStrategy, no_gps_policy: Optional[NoGpsPolicy] = None):
        self.clusterer = clusterer
        self.no_gps_policy = no_gps_policy or KeepSeparatePolicy()

    def plan(self, photos: Sequence[Photo]) -> SortPlan:
        """Cluster GPS photos, place the rest by policy, then number and order the groups."""
        unreadable = [p for p in photos if p.error]
        readable = [p for p in photos if not p.error]
        with_gps = [p for p in readable if p.has_gps]
        without_gps = [p for p in readable if not p.has_gps]

        groups: List[PhotoGroup] = []
        for members in self.clusterer.cluster(with_gps):
            g = PhotoGroup()
            for p in members:
                g.add(p, Placement.GPS)
            groups.append(g)

        self.no_gps_policy.prepare(groups)
        leftovers = PhotoGroup(is_no_location=True)
        for p in without_gps:
            target = self.no_gps_policy.assign(p, groups)
            if target is None:
                leftovers.add(p, Placement.NO_LOCATION)
            else:
                target.add(p, Placement.TIME_MATCH)

        # Number places in the order they were first visited (undated last).
        far_future = datetime.max
        groups.sort(key=lambda g: (g.first_taken or far_future, -len(g.photos)))
        for n, g in enumerate(groups, 1):
            g.index = n
            g.photos.sort(key=lambda p: (p.taken_at or far_future, p.name.lower()))
            g.max_spread_m = self._spread(g)
        if leftovers.photos:
            leftovers.photos.sort(key=lambda p: (p.taken_at or far_future, p.name.lower()))
            groups.append(leftovers)
        radius = getattr(self.clusterer, "radius_m", 0.0)
        return SortPlan(groups=groups, unreadable=unreadable, radius_m=radius)

    @staticmethod
    def _spread(group: PhotoGroup) -> float:
        """Farthest any photo is from the group's centre, in metres."""
        c = group.center
        if c is None:
            return 0.0
        return max((c.distance_to(p) for p in group.gps_points), default=0.0)
