#include "simulation.hpp"

#include <algorithm>
#include <cmath>

#include "helix.hpp"

namespace daq {
namespace {

HelixParams helixOf(const TruthLepton& l) {
  return HelixParams{l.pt, l.eta, l.phi, l.charge >= 0 ? 1 : -1};
}

}  // namespace

DetectorSimulation::DetectorSimulation(DetectorConfig config, double noiseScale)
    : config_(std::move(config)), noiseScale_(noiseScale) {}

RawEvent DetectorSimulation::simulate(const TruthEvent& truth, Rng& rng) const {
  RawEvent ev;
  ev.eventNumber = truth.eventNumber;
  for (std::size_t i = 0; i < truth.leptons.size(); ++i) {
    addLepton(truth.leptons[i], static_cast<std::uint8_t>(i + 1), rng, ev);
  }
  addNoise(ev, rng, noiseScale_);
  return ev;
}

void DetectorSimulation::addLepton(const TruthLepton& lepton, std::uint8_t label, Rng& rng,
                                   RawEvent& ev) const {
  if (!(std::fabs(lepton.eta) < config_.trackerEtaMax) || lepton.pt <= 0) return;
  addTrackerHits(lepton, label, rng, ev);
  addCaloDeposit(lepton, rng, ev);
  if (lepton.type == kMuon) addMuonHits(lepton, label, rng, ev);
  mergeCells(ev.calo);
}

void DetectorSimulation::addTrackerHits(const TruthLepton& l, std::uint8_t label, Rng& rng,
                                        RawEvent& ev) const {
  const HelixParams h = helixOf(l);
  for (std::size_t layer = 0; layer < config_.trackerRadii.size(); ++layer) {
    const double r = config_.trackerRadii[layer];
    const auto phi = phiAtRadius(h, r, config_.bField);
    if (!phi) break;  // curled up: no further layers reached
    const double phiSmeared = *phi + rng.normal(0.0, config_.sigmaRPhi) / r;
    const double z = r * std::sinh(h.eta) + rng.normal(0.0, config_.sigmaZ);
    ev.tracker.push_back(TrackerHit{static_cast<std::uint8_t>(layer), label,
                                    static_cast<float>(r * std::cos(phiSmeared)),
                                    static_cast<float>(r * std::sin(phiSmeared)),
                                    static_cast<float>(z)});
  }
}

void DetectorSimulation::addMuonHits(const TruthLepton& l, std::uint8_t label, Rng& rng,
                                     RawEvent& ev) const {
  const HelixParams h = helixOf(l);
  for (std::size_t station = 0; station < config_.muonStationRadii.size(); ++station) {
    const double r = config_.muonStationRadii[station];
    const auto phi = phiAtRadius(h, r, config_.bField);
    if (!phi) break;
    const double phiSmeared = *phi + rng.normal(0.0, config_.muonSigma) / r;
    const double z = r * std::sinh(h.eta) + rng.normal(0.0, config_.muonSigma);
    ev.muon.push_back(MuonHit{static_cast<std::uint8_t>(station), label,
                              static_cast<float>(r * std::cos(phiSmeared)),
                              static_cast<float>(r * std::sin(phiSmeared)),
                              static_cast<float>(z)});
  }
}

void DetectorSimulation::addCaloDeposit(const TruthLepton& l, Rng& rng, RawEvent& ev) const {
  const auto phi = phiAtRadius(helixOf(l), config_.caloRadius, config_.bField);
  if (!phi) return;
  if (l.type == kElectron) {
    const double energy = smearElectronEnergy(l.e, rng);
    const auto cells = showerCells(l.eta, *phi, energy);
    ev.calo.insert(ev.calo.end(), cells.begin(), cells.end());
  } else {
    CaloCellIndex idx{};
    if (config_.caloIndex(l.eta, *phi, idx)) {
      ev.calo.push_back(CaloCell{static_cast<std::uint16_t>(idx.ieta),
                                 static_cast<std::uint16_t>(idx.iphi),
                                 static_cast<float>(config_.caloMipGeV)});
    }
  }
}

std::vector<CaloCell> DetectorSimulation::showerCells(double eta, double phi, double energy) const {
  CaloCellIndex centre{};
  if (!config_.caloIndex(eta, phi, centre)) return {};

  struct Weighted {
    int ieta, iphi;
    double w;
  };
  std::vector<Weighted> weights;
  double total = 0.0;
  const double twoSigma2 = 2.0 * config_.caloLateralSigma * config_.caloLateralSigma;
  for (int di = -1; di <= 1; ++di) {
    const int ieta = centre.ieta + di;
    if (ieta < 0 || ieta >= config_.caloNEta) continue;
    for (int dj = -1; dj <= 1; ++dj) {
      const int iphi = (centre.iphi + dj + config_.caloNPhi) % config_.caloNPhi;
      const double dEta = config_.caloCellEta(ieta) - eta;
      const double dPhi = wrapPi(config_.caloCellPhi(iphi) - phi);
      const double w = std::exp(-(dEta * dEta + dPhi * dPhi) / twoSigma2);
      weights.push_back({ieta, iphi, w});
      total += w;
    }
  }
  std::vector<CaloCell> cells;
  for (const auto& wc : weights) {
    cells.push_back(CaloCell{static_cast<std::uint16_t>(wc.ieta), static_cast<std::uint16_t>(wc.iphi),
                             static_cast<float>(energy * wc.w / total)});
  }
  return cells;
}

double DetectorSimulation::smearElectronEnergy(double energy, Rng& rng) const {
  if (energy <= 0) return 0.0;
  const double a = config_.caloStochastic / std::sqrt(energy);
  const double rel = std::sqrt(a * a + config_.caloConstant * config_.caloConstant);
  return std::max(0.0, energy * (1.0 + rng.normal(0.0, rel)));
}

void DetectorSimulation::addNoise(RawEvent& ev, Rng& rng, double scale) const {
  const auto& c = config_;
  const int nTrk = static_cast<int>(std::lround(c.noiseTrackerHits * scale));
  const double sinhEtaMax = std::sinh(c.trackerEtaMax);
  for (int i = 0; i < nTrk; ++i) {
    const auto layer = rng.below(c.trackerRadii.size());
    const double r = c.trackerRadii[layer];
    const double phi = rng.uniform(-kPi, kPi);
    const double z = rng.uniform(-r * sinhEtaMax, r * sinhEtaMax);
    ev.tracker.push_back(TrackerHit{static_cast<std::uint8_t>(layer), 0,
                                    static_cast<float>(r * std::cos(phi)),
                                    static_cast<float>(r * std::sin(phi)), static_cast<float>(z)});
  }
  const int nCells = static_cast<int>(std::lround(c.noiseCaloCells * scale));
  for (int i = 0; i < nCells; ++i) {
    ev.calo.push_back(CaloCell{static_cast<std::uint16_t>(rng.below(c.caloNEta)),
                               static_cast<std::uint16_t>(rng.below(c.caloNPhi)),
                               static_cast<float>(rng.exponential(c.noiseCaloMeanGeV))});
  }
  mergeCells(ev.calo);
}

void mergeCells(std::vector<CaloCell>& cells) {
  if (cells.empty()) return;
  std::sort(cells.begin(), cells.end(), [](const CaloCell& a, const CaloCell& b) {
    return a.ieta != b.ieta ? a.ieta < b.ieta : a.iphi < b.iphi;
  });
  std::size_t out = 0;
  for (std::size_t i = 1; i < cells.size(); ++i) {
    if (cells[i].ieta == cells[out].ieta && cells[i].iphi == cells[out].iphi) {
      cells[out].energy += cells[i].energy;
    } else {
      cells[++out] = cells[i];
    }
  }
  cells.resize(out + 1);
}

}  // namespace daq
