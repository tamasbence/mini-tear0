#include "faults.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>
#include <stdexcept>

namespace daq {
namespace {

template <class... Ts>
struct Overloaded : Ts... {
  using Ts::operator()...;
};
template <class... Ts>
Overloaded(Ts...) -> Overloaded<Ts...>;

// Parameter ranges of the randomised faults.
constexpr double kDeadEtaWidthMin = 0.6, kDeadEtaWidthMax = 1.2;
constexpr double kDeadPhiWidthMin = 0.6, kDeadPhiWidthMax = 1.2;
constexpr double kCaloScaleMin = 0.01, kCaloScaleMax = 0.05;
constexpr double kBurstFractionMin = 0.2, kBurstFractionMax = 0.6;
constexpr double kBurstMultiplierMin = 3.0, kBurstMultiplierMax = 8.0;
constexpr double kMisalignShiftMin = 200e-6, kMisalignShiftMax = 500e-6;

void applyDeadRegion(const DeadRegion& f, RawEvent& ev, const DetectorConfig& det) {
  ev.tracker.erase(std::remove_if(ev.tracker.begin(), ev.tracker.end(),
                                  [&](const TrackerHit& h) {
                                    const double r = std::hypot(h.x, h.y);
                                    return f.contains(std::asinh(h.z / r), std::atan2(h.y, h.x));
                                  }),
                   ev.tracker.end());
  ev.calo.erase(std::remove_if(ev.calo.begin(), ev.calo.end(),
                               [&](const CaloCell& c) {
                                 return f.contains(det.caloCellEta(c.ieta), det.caloCellPhi(c.iphi));
                               }),
                ev.calo.end());
}

void applyMisalignment(const Misalignment& f, RawEvent& ev) {
  for (auto& h : ev.tracker) {
    if (h.layer != f.layer) continue;
    const double r = std::hypot(h.x, h.y);
    const double phi = std::atan2(h.y, h.x) + f.shiftM / r;
    h.x = static_cast<float>(r * std::cos(phi));
    h.y = static_cast<float>(r * std::sin(phi));
  }
}

}  // namespace

bool DeadRegion::contains(double eta, double phi) const {
  return eta >= etaMin && eta < etaMax && wrapTwoPi(phi - phiMin) < phiWidth;
}

FaultType parseFaultType(const std::string& name) {
  if (name == "dead_region") return FaultType::DeadRegion;
  if (name == "calo_scale") return FaultType::CaloScale;
  if (name == "noise_burst") return FaultType::NoiseBurst;
  if (name == "misalignment") return FaultType::Misalignment;
  throw std::invalid_argument("unknown fault type '" + name + "'");
}

std::vector<FaultType> parseFaultList(const std::string& commaSeparated) {
  std::vector<FaultType> out;
  std::istringstream in(commaSeparated);
  std::string item;
  while (std::getline(in, item, ',')) {
    if (!item.empty()) out.push_back(parseFaultType(item));
  }
  if (out.empty()) throw std::invalid_argument("empty fault list");
  return out;
}

Fault randomFault(FaultType type, const DetectorConfig& det, Rng& rng) {
  switch (type) {
    case FaultType::DeadRegion: {
      const double etaWidth = rng.uniform(kDeadEtaWidthMin, kDeadEtaWidthMax);
      const double etaMin = rng.uniform(-det.trackerEtaMax, det.trackerEtaMax - etaWidth);
      return DeadRegion{etaMin, etaMin + etaWidth, rng.uniform(-kPi, kPi),
                        rng.uniform(kDeadPhiWidthMin, kDeadPhiWidthMax)};
    }
    case FaultType::CaloScale:
      return CaloScale{rng.sign() * rng.uniform(kCaloScaleMin, kCaloScaleMax)};
    case FaultType::NoiseBurst:
      return NoiseBurst{rng.uniform(kBurstFractionMin, kBurstFractionMax),
                        rng.uniform(kBurstMultiplierMin, kBurstMultiplierMax)};
    case FaultType::Misalignment: {
      // Inner and outer layers are left alone: the circle fit is anchored there.
      const int nLayers = static_cast<int>(det.trackerRadii.size());
      const int layer = nLayers > 2 ? 1 + static_cast<int>(rng.below(nLayers - 2)) : 0;
      return Misalignment{layer, rng.sign() * rng.uniform(kMisalignShiftMin, kMisalignShiftMax)};
    }
  }
  throw std::logic_error("unhandled fault type");
}

Fault drawFault(const FaultSettings& settings, const DetectorConfig& det, Rng& rng) {
  if (settings.enabled.empty() || !rng.bernoulli(settings.probability)) return NoFault{};
  const FaultType type = settings.enabled[rng.below(settings.enabled.size())];
  return randomFault(type, det, rng);
}

void applyFault(const Fault& fault, RawEvent& ev, const DetectorSimulation& sim, Rng& rng) {
  std::visit(Overloaded{
                 [](const NoFault&) {},
                 [&](const DeadRegion& f) { applyDeadRegion(f, ev, sim.config()); },
                 [&](const CaloScale& f) {
                   for (auto& c : ev.calo) c.energy = static_cast<float>(c.energy * (1.0 + f.delta));
                 },
                 [&](const NoiseBurst& f) {
                   if (rng.bernoulli(f.fraction)) {
                     sim.addNoise(ev, rng, sim.noiseScale() * (f.multiplier - 1.0));
                   }
                 },
                 [&](const Misalignment& f) { applyMisalignment(f, ev); },
             },
             fault);
}

std::string faultName(const Fault& fault) {
  return std::visit(Overloaded{
                        [](const NoFault&) { return std::string("none"); },
                        [](const DeadRegion&) { return std::string("dead_region"); },
                        [](const CaloScale&) { return std::string("calo_scale"); },
                        [](const NoiseBurst&) { return std::string("noise_burst"); },
                        [](const Misalignment&) { return std::string("misalignment"); },
                    },
                    fault);
}

std::string faultParamsJson(const Fault& fault) {
  std::ostringstream o;
  o.precision(6);
  std::visit(Overloaded{
                 [&](const NoFault&) { o << "{}"; },
                 [&](const DeadRegion& f) {
                   o << "{\"eta_min\": " << f.etaMin << ", \"eta_max\": " << f.etaMax
                     << ", \"phi_min\": " << f.phiMin << ", \"phi_width\": " << f.phiWidth << "}";
                 },
                 [&](const CaloScale& f) { o << "{\"delta\": " << f.delta << "}"; },
                 [&](const NoiseBurst& f) {
                   o << "{\"fraction\": " << f.fraction << ", \"multiplier\": " << f.multiplier << "}";
                 },
                 [&](const Misalignment& f) {
                   o << "{\"layer\": " << f.layer << ", \"shift_m\": " << f.shiftM << "}";
                 },
             },
             fault);
  return o.str();
}

}  // namespace daq
