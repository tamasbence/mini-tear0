// Toy detector geometry and constants, loaded from formats/detector.yaml.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "config.hpp"

namespace daq {

constexpr double kPi = 3.14159265358979323846;
constexpr double kTwoPi = 2.0 * kPi;

struct CaloCellIndex {
  int ieta;
  int iphi;
};

struct DetectorConfig {
  double bField = 2.0;

  std::vector<double> trackerRadii;
  double trackerEtaMax = 2.5;
  double sigmaRPhi = 15e-6;
  double sigmaZ = 100e-6;

  double caloRadius = 1.5;
  double caloEtaMax = 2.5;
  int caloNEta = 100;
  int caloNPhi = 128;
  double caloLateralSigma = 0.02;
  double caloStochastic = 0.10;
  double caloConstant = 0.01;
  double caloMipGeV = 0.5;

  std::vector<double> muonStationRadii;
  double muonSigma = 1e-3;

  int noiseTrackerHits = 700;
  int noiseCaloCells = 1000;
  double noiseCaloMeanGeV = 0.05;

  std::uint64_t hash = 0;  // FNV-1a 64 of the source file bytes

  static DetectorConfig fromText(const std::string& yamlText);
  static DetectorConfig load(const std::string& path);

  double caloDEta() const { return 2.0 * caloEtaMax / caloNEta; }
  double caloDPhi() const { return kTwoPi / caloNPhi; }
  // Returns false if eta is outside the calorimeter acceptance.
  bool caloIndex(double eta, double phi, CaloCellIndex& out) const;
  double caloCellEta(int ieta) const { return -caloEtaMax + (ieta + 0.5) * caloDEta(); }
  double caloCellPhi(int iphi) const { return (iphi + 0.5) * caloDPhi(); }
};

// Maps any angle to [0, 2*pi).
double wrapTwoPi(double phi);
// Maps any angle to [-pi, pi).
double wrapPi(double phi);

}  // namespace daq
