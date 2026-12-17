"""Vectorised track fits: many small fits at once, hits grouped by a track index.

All functions take flat hit arrays plus `group` (track index per hit, 0..n_groups-1)
and return one result per group, using bincount sums instead of Python loops.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class CircleFit:
    xc: np.ndarray      # circle centre
    yc: np.ndarray
    radius: np.ndarray
    phi0: np.ndarray    # direction of the track at its point closest to the origin
    charge: np.ndarray  # +1 / -1 from the bending direction (B along +z)


def _sums(group: np.ndarray, n_groups: int, *weights: np.ndarray) -> list[np.ndarray]:
    return [np.bincount(group, weights=w, minlength=n_groups) for w in weights]


def fit_circles(x, y, group, n_groups: int, origin_constrained: bool = True) -> CircleFit:
    """Algebraic (Kåsa) circle fit in the transverse plane.

    Minimises sum (x² + y² + D x + E y + F)²; with `origin_constrained` F = 0, i.e. the
    circle passes through the beam line, which is the toy detector's production point.
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    z2 = x * x + y * y
    ones = np.ones_like(x)
    n, sx, sy, sxx, syy, sxy, sxz, syz, sz = _sums(
        group, n_groups, ones, x, y, x * x, y * y, x * y, x * z2, y * z2, z2)

    with np.errstate(divide="ignore", invalid="ignore"):
        if origin_constrained:
            det = sxx * syy - sxy * sxy
            d = -(syy * sxz - sxy * syz) / det
            e = -(sxx * syz - sxy * sxz) / det
        else:
            a = np.stack([np.stack([sxx, sxy, sx], -1), np.stack([sxy, syy, sy], -1),
                          np.stack([sx, sy, n], -1)], -2)
            b = -np.stack([sxz, syz, sz], -1)
            solvable = np.abs(np.linalg.det(a)) > 0
            sol = np.full((n_groups, 3), np.nan)
            if solvable.any():
                sol[solvable] = np.linalg.solve(a[solvable], b[solvable][..., None])[..., 0]
            d, e = sol[:, 0], sol[:, 1]
        xc, yc = -d / 2.0, -e / 2.0
        radius = np.hypot(xc, yc) if origin_constrained else np.sqrt(xc * xc + yc * yc - sol[:, 2])

        # The track leaves the origin perpendicular to the centre direction, towards its hits.
        mean_x, mean_y = sx / n, sy / n
        phi_c = np.arctan2(yc, xc)
        phi0 = phi_c + np.pi / 2
        backwards = np.cos(phi0) * mean_x + np.sin(phi0) * mean_y < 0
        phi0 = np.where(backwards, phi_c - np.pi / 2, phi0)
        phi0 = np.mod(phi0 + np.pi, 2 * np.pi) - np.pi
        # Centre = q R (sin phi0, -cos phi0)  =>  cross(direction, centre) = -q R.
        cross = np.cos(phi0) * yc - np.sin(phi0) * xc
        charge = np.where(cross <= 0, 1, -1)
    return CircleFit(xc, yc, radius, phi0, charge)


def fit_lines(r, z, group, n_groups: int) -> tuple[np.ndarray, np.ndarray]:
    """Least-squares z = z0 + slope * r per group; returns (slope, z0)."""
    r = np.asarray(r, dtype=np.float64)
    z = np.asarray(z, dtype=np.float64)
    n, sr, sz, srr, srz = _sums(group, n_groups, np.ones_like(r), r, z, r * r, r * z)
    with np.errstate(divide="ignore", invalid="ignore"):
        det = n * srr - sr * sr
        slope = (n * srz - sr * sz) / det
        z0 = (sz - slope * sr) / n
    return slope, z0
