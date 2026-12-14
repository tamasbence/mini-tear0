#include <gtest/gtest.h>

#include <cmath>

#include "detector.hpp"
#include "helix.hpp"

using namespace daq;

TEST(Helix, RadiusFromPt) {
  // R = pT / (0.3 B): 30 GeV in 2 T -> 50 m.
  EXPECT_NEAR(helixRadius(30.0, 2.0), 50.0, 1e-12);
  EXPECT_NEAR(ptFromRadius(helixRadius(17.3, 2.0), 2.0), 17.3, 1e-12);
}

TEST(Helix, IntersectionLiesOnLayerAndOnCircle) {
  for (int charge : {-1, +1}) {
    const HelixParams h{5.0, 0.7, 1.2, charge};
    const Point3 c = helixCentre(h, 2.0);
    const double R = helixRadius(h.pt, 2.0);
    for (double r : {0.05, 0.5, 1.0}) {
      const auto p = intersectCylinder(h, r, 2.0);
      ASSERT_TRUE(p.has_value());
      EXPECT_NEAR(std::hypot(p->x, p->y), r, 1e-12);                // on the layer
      EXPECT_NEAR(std::hypot(p->x - c.x, p->y - c.y), R, 1e-9);     // on the helix circle
      EXPECT_NEAR(p->z, r * std::sinh(h.eta), 1e-12);
    }
  }
}

TEST(Helix, CentreIsPerpendicularToMomentumAndThroughOrigin) {
  const HelixParams h{10.0, 0.0, 0.3, +1};
  const Point3 c = helixCentre(h, 2.0);
  EXPECT_NEAR(std::hypot(c.x, c.y), helixRadius(10.0, 2.0), 1e-9);
  EXPECT_NEAR(c.x * std::cos(h.phi0) + c.y * std::sin(h.phi0), 0.0, 1e-9);
}

TEST(Helix, BendingDirectionFollowsCharge) {
  // Positive particles bend clockwise in +z field: azimuth decreases with radius.
  const auto plus = phiAtRadius({2.0, 0.0, 0.0, +1}, 1.0, 2.0);
  const auto minus = phiAtRadius({2.0, 0.0, 0.0, -1}, 1.0, 2.0);
  ASSERT_TRUE(plus && minus);
  EXPECT_LT(*plus, 0.0);
  EXPECT_GT(*minus, 0.0);
  EXPECT_NEAR(*plus, -*minus, 1e-12);
}

TEST(Helix, SagittaMatchesCurvatureForBothCharges) {
  // Deflection at radius r: asin(r / 2R) -> recover pT from it.
  for (int charge : {-1, +1}) {
    for (double pt : {1.0, 10.0, 100.0}) {
      const auto phi = phiAtRadius({pt, 0.0, 0.0, charge}, 1.0, 2.0);
      ASSERT_TRUE(phi);
      const double R = 1.0 / (2.0 * std::sin(std::fabs(*phi)));
      EXPECT_NEAR(ptFromRadius(R, 2.0), pt, pt * 1e-9);
      EXPECT_EQ(*phi < 0 ? +1 : -1, charge);
    }
  }
}

TEST(Helix, LowPtParticleCurlsBeforeOuterLayer) {
  // 0.2 GeV in 2 T: R = 0.333 m, so it never reaches r = 1 m.
  const HelixParams h{0.2, 0.0, 0.0, +1};
  EXPECT_TRUE(intersectCylinder(h, 0.5, 2.0).has_value());
  EXPECT_FALSE(intersectCylinder(h, 1.0, 2.0).has_value());
}
