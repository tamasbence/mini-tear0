// Truth pool: Open Data leptons used as input to the toy detector (formats/FORMAT.md §1).
#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace daq {

constexpr int kMaxLeptons = 4;
constexpr int kElectron = 11;
constexpr int kMuon = 13;

struct TruthLepton {
  float pt;
  float eta;
  float phi;
  float e;
  int type;    // 11 electron, 13 muon
  int charge;  // +1 / -1
};

struct TruthEvent {
  std::uint64_t eventNumber = 0;
  std::uint32_t runNumber = 0;
  float met = 0.0f;
  std::vector<TruthLepton> leptons;
};

std::string encodeTruthPool(const std::vector<TruthEvent>& events);
std::vector<TruthEvent> decodeTruthPool(const std::string& bytes);

std::vector<TruthEvent> loadTruthPool(const std::string& path);
void saveTruthPool(const std::string& path, const std::vector<TruthEvent>& events);

}  // namespace daq
