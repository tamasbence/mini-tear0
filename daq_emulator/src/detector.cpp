#include "detector.hpp"

#include <cmath>
#include <stdexcept>

namespace daq {

DetectorConfig DetectorConfig::fromText(const std::string& yamlText) {
  const KeyValueConfig kv = KeyValueConfig::parse(yamlText);
  DetectorConfig d;
  d.bField = kv.getDouble("b_field_t");
  d.trackerRadii = kv.getDoubleList("tracker_radii_m");
  d.trackerEtaMax = kv.getDouble("tracker_eta_max");
  d.sigmaRPhi = kv.getDouble("tracker_sigma_rphi_m");
  d.sigmaZ = kv.getDouble("tracker_sigma_z_m");
  d.caloRadius = kv.getDouble("calo_radius_m");
  d.caloEtaMax = kv.getDouble("calo_eta_max");
  d.caloNEta = static_cast<int>(kv.getInt("calo_n_eta"));
  d.caloNPhi = static_cast<int>(kv.getInt("calo_n_phi"));
  d.caloLateralSigma = kv.getDouble("calo_lateral_sigma");
  d.caloStochastic = kv.getDouble("calo_stochastic");
  d.caloConstant = kv.getDouble("calo_constant");
  d.caloMipGeV = kv.getDouble("calo_mip_gev");
  d.muonStationRadii = kv.getDoubleList("muon_station_radii_m");
  d.muonSigma = kv.getDouble("muon_sigma_m");
  d.noiseTrackerHits = static_cast<int>(kv.getInt("noise_tracker_hits"));
  d.noiseCaloCells = static_cast<int>(kv.getInt("noise_calo_cells"));
  d.noiseCaloMeanGeV = kv.getDouble("noise_calo_mean_gev");
  d.hash = fnv1a64(yamlText);

  if (d.trackerRadii.empty() || d.trackerRadii.size() > 255) {
    throw std::runtime_error("detector: need 1..255 tracker layers");
  }
  if (d.muonStationRadii.empty() || d.muonStationRadii.size() > 255) {
    throw std::runtime_error("detector: need 1..255 muon stations");
  }
  if (d.caloNEta <= 0 || d.caloNPhi <= 0 || d.caloNEta > 65535 || d.caloNPhi > 65535) {
    throw std::runtime_error("detector: invalid calorimeter granularity");
  }
  return d;
}

DetectorConfig DetectorConfig::load(const std::string& path) { return fromText(readFile(path)); }

bool DetectorConfig::caloIndex(double eta, double phi, CaloCellIndex& out) const {
  if (!(std::fabs(eta) < caloEtaMax)) return false;
  out.ieta = static_cast<int>(std::floor((eta + caloEtaMax) / caloDEta()));
  out.iphi = static_cast<int>(std::floor(wrapTwoPi(phi) / caloDPhi()));
  if (out.ieta >= caloNEta) out.ieta = caloNEta - 1;
  if (out.iphi >= caloNPhi) out.iphi = caloNPhi - 1;
  return true;
}

double wrapTwoPi(double phi) {
  double w = std::fmod(phi, kTwoPi);
  if (w < 0) w += kTwoPi;
  return w >= kTwoPi ? 0.0 : w;
}

double wrapPi(double phi) {
  double w = wrapTwoPi(phi + kPi) - kPi;
  return w;
}

}  // namespace daq
