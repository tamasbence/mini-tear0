// Detector faults injected at hit level, at most one per lumi block.
#pragma once

#include <string>
#include <variant>
#include <vector>

#include "raw_event.hpp"
#include "rng.hpp"
#include "simulation.hpp"

namespace daq {

struct NoFault {};

// Tracker hits and calorimeter cells inside the eta-phi window are dropped.
struct DeadRegion {
  double etaMin, etaMax;
  double phiMin, phiWidth;  // phi window [phiMin, phiMin + phiWidth), wraps around
  bool contains(double eta, double phi) const;
};

// Every calorimeter cell energy is multiplied by (1 + delta).
struct CaloScale {
  double delta;
};

// A fraction of events gets (multiplier - 1) times the nominal noise on top.
struct NoiseBurst {
  double fraction;
  double multiplier;
};

// One tracker layer is rotated by shift/r: an r-phi shift that biases the track sagitta.
struct Misalignment {
  int layer;
  double shiftM;
};

using Fault = std::variant<NoFault, DeadRegion, CaloScale, NoiseBurst, Misalignment>;

enum class FaultType { DeadRegion, CaloScale, NoiseBurst, Misalignment };

struct FaultSettings {
  double probability = 0.0;  // per lumi block
  std::vector<FaultType> enabled{FaultType::DeadRegion, FaultType::CaloScale, FaultType::NoiseBurst,
                                 FaultType::Misalignment};
};

FaultType parseFaultType(const std::string& name);
std::vector<FaultType> parseFaultList(const std::string& commaSeparated);

// Draws the block's fault (or NoFault) with randomised parameters.
Fault drawFault(const FaultSettings& settings, const DetectorConfig& detector, Rng& rng);
Fault randomFault(FaultType type, const DetectorConfig& detector, Rng& rng);

void applyFault(const Fault& fault, RawEvent& ev, const DetectorSimulation& sim, Rng& rng);

std::string faultName(const Fault& fault);
// JSON object with the fault parameters, e.g. {"delta": 0.031}.
std::string faultParamsJson(const Fault& fault);

}  // namespace daq
