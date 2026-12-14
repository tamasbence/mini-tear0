#include "helix.hpp"

#include <cmath>

namespace daq {

double helixRadius(double pt, double bField) { return pt / (0.3 * bField); }

double ptFromRadius(double radius, double bField) { return 0.3 * bField * radius; }

std::optional<double> phiAtRadius(const HelixParams& h, double r, double bField) {
  const double R = helixRadius(h.pt, bField);
  const double s = r / (2.0 * R);
  if (s > 1.0) return std::nullopt;
  return h.phi0 - h.charge * std::asin(s);
}

std::optional<Point3> intersectCylinder(const HelixParams& h, double r, double bField) {
  const auto phi = phiAtRadius(h, r, bField);
  if (!phi) return std::nullopt;
  return Point3{r * std::cos(*phi), r * std::sin(*phi), r * std::sinh(h.eta)};
}

Point3 helixCentre(const HelixParams& h, double bField) {
  const double R = helixRadius(h.pt, bField);
  return Point3{h.charge * R * std::sin(h.phi0), -h.charge * R * std::cos(h.phi0), 0.0};
}

}  // namespace daq
