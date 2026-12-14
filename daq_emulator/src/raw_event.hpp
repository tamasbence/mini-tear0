// Pseudo-raw detector data for one event.
#pragma once

#include <cstdint>
#include <vector>

namespace daq {

struct TrackerHit {
  std::uint8_t layer;
  std::uint8_t label;  // 1-based truth lepton index, 0 = noise
  float x, y, z;
};

struct CaloCell {
  std::uint16_t ieta;
  std::uint16_t iphi;
  float energy;
};

struct MuonHit {
  std::uint8_t station;
  std::uint8_t label;
  float x, y, z;
};

struct RawEvent {
  std::uint64_t eventNumber = 0;
  std::vector<TrackerHit> tracker;
  std::vector<CaloCell> calo;
  std::vector<MuonHit> muon;
};

}  // namespace daq
