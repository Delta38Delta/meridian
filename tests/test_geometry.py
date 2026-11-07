"""Checks the analytic partial derivatives in engine/geometry.py against
central finite differences -- an independent cross-check that doesn't
rely on trusting the hand-derived calculus."""

from __future__ import annotations

import numpy as np
import pytest

from engine import geometry

H = 1e-6


def numeric_grad(f, *args):
    grads = []
    for i in range(len(args)):
        a_plus = list(args)
        a_minus = list(args)
        a_plus[i] += H
        a_minus[i] -= H
        grads.append((f(*a_plus) - f(*a_minus)) / (2 * H))
    return grads


@pytest.mark.parametrize(
    "e1,n1,e2,n2",
    [
        (0.0, 0.0, 30.0, 40.0),
        (10.0, -5.0, -20.0, 60.0),
        (-3.0, -3.0, -3.0 - 1.0, -3.0 - 1.0),
    ],
)
def test_distance_partials_match_finite_difference(e1, n1, e2, n2):
    res = geometry.distance(e1, n1, e2, n2)
    f = lambda a, b, c, d: geometry.distance(a, b, c, d).value
    g = numeric_grad(f, e1, n1, e2, n2)
    analytic = [res.d_wrt_from_e, res.d_wrt_from_n, res.d_wrt_to_e, res.d_wrt_to_n]
    for a, n in zip(analytic, g):
        assert a == pytest.approx(n, abs=1e-5)


@pytest.mark.parametrize(
    "e1,n1,e2,n2",
    [
        (0.0, 0.0, 30.0, 40.0),
        (5.0, 5.0, -10.0, -1.0),
        (0.0, 0.0, -1.0, 1000.0),  # near the wrap boundary
    ],
)
def test_azimuth_partials_match_finite_difference(e1, n1, e2, n2):
    res = geometry.azimuth(e1, n1, e2, n2)

    def f(a, b, c, d):
        # Use raw atan2 (unwrapped) for the finite-difference comparison so
        # wrap discontinuities near 0/2pi don't corrupt the numeric gradient.
        import math
        return math.atan2(c - a, d - b)

    g = numeric_grad(f, e1, n1, e2, n2)
    analytic = [res.d_wrt_from_e, res.d_wrt_from_n, res.d_wrt_to_e, res.d_wrt_to_n]
    for a, n in zip(analytic, g):
        assert a == pytest.approx(n, abs=1e-5)


def test_wrap_0_2pi():
    import math
    assert geometry.wrap_0_2pi(-0.1) == pytest.approx(2 * math.pi - 0.1)
    assert geometry.wrap_0_2pi(2 * math.pi + 0.1) == pytest.approx(0.1)


def test_wrap_pm_pi():
    import math
    assert geometry.wrap_pm_pi(math.radians(359.9) - math.radians(0.1)) == pytest.approx(math.radians(-0.2))
