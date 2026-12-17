import numpy as np
import pytest

from services.common.reco.fit import fit_circles, fit_lines

from ..helpers import helix_point

RADII = np.array([0.05, 0.09, 0.14, 0.20, 0.28, 0.37, 0.48, 0.61, 0.79, 1.00])
B = 2.0


def track_hits(tracks):
    """Flattened ideal hits for several (pt, eta, phi, charge) tracks + group index."""
    xs, ys, zs, groups = [], [], [], []
    for g, (pt, eta, phi, q) in enumerate(tracks):
        x, y, z = helix_point(pt, eta, phi, q, RADII, B)
        xs.append(x), ys.append(y), zs.append(z), groups.append(np.full(len(RADII), g))
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(zs), np.concatenate(groups)


TRACKS = [(5.0, 0.3, 1.0, 1), (40.0, -1.2, -2.5, -1), (200.0, 2.0, 3.1, 1), (1.0, 0.0, -0.4, -1)]


@pytest.mark.parametrize("constrained", [True, False])
def test_circle_fit_recovers_pt_phi_and_charge_exactly(constrained):
    x, y, _, g = track_hits(TRACKS)
    fit = fit_circles(x, y, g, len(TRACKS), origin_constrained=constrained)
    pt = 0.3 * B * fit.radius
    np.testing.assert_allclose(pt, [t[0] for t in TRACKS], rtol=1e-5)
    np.testing.assert_allclose(fit.phi0, [t[2] for t in TRACKS], atol=1e-6)
    np.testing.assert_array_equal(fit.charge, [t[3] for t in TRACKS])


def test_circle_centre_follows_the_toy_helix_convention():
    pt, phi0, q = 10.0, 0.7, 1
    x, y, _, g = track_hits([(pt, 0.0, phi0, q)])
    fit = fit_circles(x, y, g, 1)
    radius = pt / (0.3 * B)
    assert fit.xc[0] == pytest.approx(q * radius * np.sin(phi0), rel=1e-5)
    assert fit.yc[0] == pytest.approx(-q * radius * np.cos(phi0), rel=1e-5)


def test_phi_near_the_branch_cut_is_wrapped():
    x, y, _, g = track_hits([(30.0, 0.0, np.pi - 1e-4, -1), (30.0, 0.0, -np.pi + 1e-4, 1)])
    fit = fit_circles(x, y, g, 2)
    assert np.all(np.abs(fit.phi0) <= np.pi)
    assert abs(abs(fit.phi0[0]) - np.pi) < 1e-3


def test_resolution_with_smearing_is_close_to_the_sagitta_expectation():
    rng = np.random.default_rng(0)
    pt_true, n = 40.0, 400
    tracks = [(pt_true, 0.0, rng.uniform(-3, 3), rng.choice([-1, 1])) for _ in range(n)]
    x, y, _, g = track_hits(tracks)
    phi = np.arctan2(y, x) + rng.normal(0, 15e-6, len(x)) / np.hypot(x, y)
    r = np.hypot(x, y)
    fit = fit_circles(r * np.cos(phi), r * np.sin(phi), g, n)
    rel = 0.3 * B * fit.radius / pt_true - 1
    assert abs(np.mean(rel)) < 0.002
    assert 0.001 < np.std(rel) < 0.01


def test_line_fit_gives_eta_and_intercept():
    r = np.tile(RADII, 2)
    z = np.concatenate([RADII * np.sinh(0.8) + 0.01, RADII * np.sinh(-1.5)])
    g = np.repeat([0, 1], len(RADII))
    slope, z0 = fit_lines(r, z, g, 2)
    np.testing.assert_allclose(np.arcsinh(slope), [0.8, -1.5], atol=1e-9)
    np.testing.assert_allclose(z0, [0.01, 0.0], atol=1e-9)


def test_degenerate_groups_give_nan_not_errors():
    x = np.array([0.1, 0.2])
    y = np.array([0.0, 0.0])
    fit = fit_circles(x, y, np.array([0, 1]), 2)  # one hit per track
    assert np.isnan(fit.radius).all() or np.isinf(fit.radius).all()
    fit = fit_circles(x, y, np.array([0, 1]), 2, origin_constrained=False)
    assert np.isnan(fit.radius).all()
