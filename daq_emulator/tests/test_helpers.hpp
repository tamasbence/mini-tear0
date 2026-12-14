#pragma once

#include <dirent.h>
#include <stdlib.h>
#include <unistd.h>

#include <cmath>
#include <string>
#include <vector>

#include "detector.hpp"
#include "truth_pool.hpp"

namespace daq::test {

inline DetectorConfig repoDetector() { return DetectorConfig::load(DETECTOR_YAML); }

// Detector without noise or smearing, for exact checks.
inline DetectorConfig idealDetector() {
  DetectorConfig d = repoDetector();
  d.sigmaRPhi = 0;
  d.sigmaZ = 0;
  d.muonSigma = 0;
  d.caloStochastic = 0;
  d.caloConstant = 0;
  d.noiseTrackerHits = 0;
  d.noiseCaloCells = 0;
  return d;
}

inline TruthLepton lepton(int type, double pt, double eta, double phi, int charge) {
  return TruthLepton{static_cast<float>(pt), static_cast<float>(eta), static_cast<float>(phi),
                     static_cast<float>(pt * std::cosh(eta)), type, charge};
}

inline TruthEvent dielectronEvent(std::uint64_t number = 7) {
  TruthEvent ev;
  ev.eventNumber = number;
  ev.runNumber = 284500;
  ev.met = 12.5f;
  ev.leptons = {lepton(kElectron, 45.0, 0.4, 1.0, -1), lepton(kElectron, 40.0, -0.8, -2.0, +1)};
  return ev;
}

inline TruthEvent dimuonEvent(std::uint64_t number = 8) {
  TruthEvent ev;
  ev.eventNumber = number;
  ev.leptons = {lepton(kMuon, 42.0, 1.1, 0.5, +1), lepton(kMuon, 38.0, -1.5, 2.8, -1)};
  return ev;
}

// Temporary directory, removed (with its files) on destruction.
class TempDir {
 public:
  TempDir() {
    char tmpl[] = "/tmp/daq_test_XXXXXX";
    path_ = mkdtemp(tmpl);
  }
  ~TempDir() {
    for (const auto& f : files()) ::unlink((path_ + "/" + f).c_str());
    ::rmdir(path_.c_str());
  }
  const std::string& path() const { return path_; }
  std::vector<std::string> files() const {
    std::vector<std::string> out;
    if (DIR* d = opendir(path_.c_str())) {
      while (dirent* e = readdir(d)) {
        const std::string name = e->d_name;
        if (name != "." && name != "..") out.push_back(name);
      }
      closedir(d);
    }
    return out;
  }

 private:
  std::string path_;
};

}  // namespace daq::test
