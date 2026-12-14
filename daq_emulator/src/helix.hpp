// Helix of a charged particle from the origin in a solenoidal field along +z.
//
// Transverse radius R [m] = pT [GeV] / (0.3 * B [T]). A positive particle bends
// clockwise seen from +z; the circle centre is q * R * (sin phi0, -cos phi0).
// At transverse radius r the particle's azimuth is phi0 - q * asin(r / 2R) and
// z = r * sinh(eta) (straight line in r-z, good enough at these momenta).
#pragma once

#include <optional>

namespace daq {

struct Point3 {
  double x;
  double y;
  double z;
};

struct HelixParams {
  double pt;      // GeV
  double eta;
  double phi0;    // azimuth of the momentum at the origin
  int charge;     // +1 or -1
};

double helixRadius(double pt, double bField);
double ptFromRadius(double radius, double bField);

// Azimuth of the particle position when it crosses transverse radius r;
// empty if the helix never reaches r (r > 2R, the particle curls up).
std::optional<double> phiAtRadius(const HelixParams& h, double r, double bField);

// Intersection with a barrel cylinder of radius r.
std::optional<Point3> intersectCylinder(const HelixParams& h, double r, double bField);

// Signed curvature centre (x, y) of the transverse circle.
Point3 helixCentre(const HelixParams& h, double bField);

}  // namespace daq
