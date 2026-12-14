// Toy detector simulation: truth leptons -> tracker hits, calorimeter cells, muon hits, noise.
#pragma once

#include <vector>

#include "detector.hpp"
#include "raw_event.hpp"
#include "rng.hpp"
#include "truth_pool.hpp"

namespace daq {

class DetectorSimulation {
 public:
  explicit DetectorSimulation(DetectorConfig config, double noiseScale = 1.0);

  // Full event: every lepton (labels 1..n) plus detector noise.
  RawEvent simulate(const TruthEvent& truth, Rng& rng) const;

  void addLepton(const TruthLepton& lepton, std::uint8_t label, Rng& rng, RawEvent& ev) const;
  // Random tracker hits (label 0) and low-energy cells; `scale` multiplies the configured rate.
  void addNoise(RawEvent& ev, Rng& rng, double scale) const;

  // Electron shower: 3x3 cells around the impact cell, Gaussian lateral profile,
  // energies sum exactly to `energy` (no smearing here).
  std::vector<CaloCell> showerCells(double eta, double phi, double energy) const;
  double smearElectronEnergy(double energy, Rng& rng) const;

  const DetectorConfig& config() const { return config_; }
  double noiseScale() const { return noiseScale_; }

 private:
  void addTrackerHits(const TruthLepton& l, std::uint8_t label, Rng& rng, RawEvent& ev) const;
  void addMuonHits(const TruthLepton& l, std::uint8_t label, Rng& rng, RawEvent& ev) const;
  void addCaloDeposit(const TruthLepton& l, Rng& rng, RawEvent& ev) const;

  DetectorConfig config_;
  double noiseScale_;
};

// Sorts cells by (ieta, iphi) and sums duplicates, so each cell appears once.
void mergeCells(std::vector<CaloCell>& cells);

}  // namespace daq
