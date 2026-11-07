"""Observation equations and analytic partial derivatives.

All angles here are radians, clockwise from North, azimuth(from, to) =
atan2(dE, dN) where dE = E_to - E_from, dN = N_to - N_from. This module
is the single place where that convention is encoded; adjustment.py
calls into it rather than re-deriving geometry.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

TWO_PI = 2.0 * math.pi


def wrap_0_2pi(angle: float) -> float:
    """Wrap an angle (radians) into [0, 2*pi)."""
    a = math.fmod(angle, TWO_PI)
    if a < 0:
        a += TWO_PI
    return a


def wrap_pm_pi(angle: float) -> float:
    """Wrap an angle (radians) into (-pi, pi]. Used for residuals so that
    e.g. an observed-minus-computed difference of 359.999 deg is treated
    as -0.001 deg, not a near-360-degree blunder."""
    a = math.fmod(angle + math.pi, TWO_PI)
    if a < 0:
        a += TWO_PI
    return a - math.pi


@dataclass
class DistanceResult:
    value: float
    # Partials w.r.t. (E_from, N_from, E_to, N_to)
    d_wrt_from_e: float
    d_wrt_from_n: float
    d_wrt_to_e: float
    d_wrt_to_n: float


def distance(e_from: float, n_from: float, e_to: float, n_to: float) -> DistanceResult:
    dE = e_to - e_from
    dN = n_to - n_from
    d = math.hypot(dE, dN)
    if d == 0.0:
        raise ValueError("Zero-length distance observation between coincident points")
    return DistanceResult(
        value=d,
        d_wrt_from_e=-dE / d,
        d_wrt_from_n=-dN / d,
        d_wrt_to_e=dE / d,
        d_wrt_to_n=dN / d,
    )


@dataclass
class AzimuthResult:
    value: float  # radians, [0, 2*pi)
    d_wrt_from_e: float
    d_wrt_from_n: float
    d_wrt_to_e: float
    d_wrt_to_n: float


def azimuth(e_from: float, n_from: float, e_to: float, n_to: float) -> AzimuthResult:
    dE = e_to - e_from
    dN = n_to - n_from
    d2 = dE * dE + dN * dN
    if d2 == 0.0:
        raise ValueError("Zero-length azimuth observation between coincident points")
    az = wrap_0_2pi(math.atan2(dE, dN))
    # d(atan2(dE,dN))/d(dE) = dN/d2 ; d(atan2(dE,dN))/d(dN) = -dE/d2
    d_az_d_dE = dN / d2
    d_az_d_dN = -dE / d2
    return AzimuthResult(
        value=az,
        d_wrt_from_e=-d_az_d_dE,
        d_wrt_from_n=-d_az_d_dN,
        d_wrt_to_e=d_az_d_dE,
        d_wrt_to_n=d_az_d_dN,
    )


@dataclass
class AngleResult:
    value: float  # radians, [0, 2*pi), angle right from backsight to foresight
    # Partials w.r.t. (E_station, N_station, E_backsight, N_backsight, E_foresight, N_foresight)
    d_wrt_station_e: float
    d_wrt_station_n: float
    d_wrt_backsight_e: float
    d_wrt_backsight_n: float
    d_wrt_foresight_e: float
    d_wrt_foresight_n: float


def horizontal_angle(
    e_station: float,
    n_station: float,
    e_backsight: float,
    n_backsight: float,
    e_foresight: float,
    n_foresight: float,
) -> AngleResult:
    """Angle right: clockwise from (station->backsight) to (station->foresight)."""
    az_to_bs = azimuth(e_station, n_station, e_backsight, n_backsight)
    az_to_fs = azimuth(e_station, n_station, e_foresight, n_foresight)
    angle = wrap_0_2pi(az_to_fs.value - az_to_bs.value)

    # Station partials: it is the "from" point of both azimuths.
    d_station_e = az_to_fs.d_wrt_from_e - az_to_bs.d_wrt_from_e
    d_station_n = az_to_fs.d_wrt_from_n - az_to_bs.d_wrt_from_n

    return AngleResult(
        value=angle,
        d_wrt_station_e=d_station_e,
        d_wrt_station_n=d_station_n,
        d_wrt_backsight_e=-az_to_bs.d_wrt_to_e,
        d_wrt_backsight_n=-az_to_bs.d_wrt_to_n,
        d_wrt_foresight_e=az_to_fs.d_wrt_to_e,
        d_wrt_foresight_n=az_to_fs.d_wrt_to_n,
    )
