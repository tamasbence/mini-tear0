#include <gtest/gtest.h>

#include <cmath>
#include <numeric>

#include "helix.hpp"
#include "simulation.hpp"
#include "test_helpers.hpp"

using namespace daq;

namespace {

double sumEnergy(const std::vector<CaloCell>& cells) {
  return std::accumulate(cells.begin(), cells.end(), 0.0,
                         [](double s, const CaloCell& c) { return s + c.energy; });
}

}  // namespace

TEST(Simulation, IdealTrackerHitsLieOnTheHelix) {
  const DetectorConfig det = test::idealDetector();
  const DetectorSimulation sim(det);
  Rng rng(1);
  RawEvent ev;
  const TruthLepton l = test::lepton(kElectron, 20.0, 0.5, 0.8, -1);
  sim.addLepton(l, 1, rng, ev);

  ASSERT_EQ(ev.tracker.size(), det.trackerRadii.size());
  for (const auto& h : ev.tracker) {
    const auto expected = intersectCylinder({l.pt, l.eta, l.phi, l.charge}, det.trackerRadii[h.layer],
                                            det.bField);
    ASSERT_TRUE(expected);
    EXPECT_EQ(h.label, 1);
    EXPECT_NEAR(h.x, expected->x, 1e-6);
    EXPECT_NEAR(h.y, expected->y, 1e-6);
    EXPECT_NEAR(h.z, expected->z, 1e-6);
  }
  EXPECT_TRUE(ev.muon.empty());  // electrons do not reach the muon system
}

TEST(Simulation, SmearingHasConfiguredWidth) {
  const DetectorConfig det = test::repoDetector();
  DetectorConfig quiet = det;
  quiet.noiseTrackerHits = 0;
  quiet.noiseCaloCells = 0;
  const DetectorSimulation sim(quiet);
  Rng rng(3);
  const TruthLepton l = test::lepton(kMuon, 50.0, 0.0, 0.0, +1);
  const double r = det.trackerRadii.back();
  const auto ideal = intersectCylinder({l.pt, l.eta, l.phi, l.charge}, r, det.bField);
  double sum2 = 0;
  const int n = 4000;
  for (int i = 0; i < n; ++i) {
    RawEvent ev;
    sim.addLepton(l, 1, rng, ev);
    const auto& h = ev.tracker.back();
    const double dPhi = std::atan2(h.y, h.x) - std::atan2(ideal->y, ideal->x);
    sum2 += (dPhi * r) * (dPhi * r);
  }
  EXPECT_NEAR(std::sqrt(sum2 / n), det.sigmaRPhi, 0.1 * det.sigmaRPhi);
}

TEST(Simulation, MuonsLeaveOneHitPerStationAndAMip) {
  const DetectorConfig det = test::idealDetector();
  const DetectorSimulation sim(det);
  Rng rng(1);
  RawEvent ev;
  sim.addLepton(test::lepton(kMuon, 30.0, -1.0, 2.0, +1), 2, rng, ev);
  ASSERT_EQ(ev.muon.size(), det.muonStationRadii.size());
  for (std::size_t s = 0; s < ev.muon.size(); ++s) {
    EXPECT_EQ(ev.muon[s].station, s);
    EXPECT_EQ(ev.muon[s].label, 2);
    EXPECT_NEAR(std::hypot(ev.muon[s].x, ev.muon[s].y), det.muonStationRadii[s], 1e-4);
  }
  ASSERT_EQ(ev.calo.size(), 1u);
  EXPECT_FLOAT_EQ(ev.calo[0].energy, static_cast<float>(det.caloMipGeV));
}

TEST(Simulation, ShowerConservesEnergyBeforeSmearing) {
  const DetectorSimulation sim(test::idealDetector());
  for (double eta : {-2.0, -0.33, 0.0, 1.27}) {
    for (double phi : {-3.1, 0.0, 0.02, 3.14}) {
      const auto cells = sim.showerCells(eta, phi, 57.3);
      EXPECT_EQ(cells.size(), 9u);
      EXPECT_NEAR(sumEnergy(cells), 57.3, 1e-4);
    }
  }
}

TEST(Simulation, ShowerAtCalorimeterEdgeKeepsEnergyInAcceptance) {
  const DetectorSimulation sim(test::idealDetector());
  const auto cells = sim.showerCells(2.49, 0.0, 10.0);
  EXPECT_EQ(cells.size(), 6u);  // outer eta row is outside the calorimeter
  EXPECT_NEAR(sumEnergy(cells), 10.0, 1e-4);
}

TEST(Simulation, ShowerIsCentredOnImpactCell) {
  const DetectorConfig det = test::idealDetector();
  const DetectorSimulation sim(det);
  const double eta = det.caloCellEta(50), phi = det.caloCellPhi(10);
  const auto cells = sim.showerCells(eta, phi, 10.0);
  const auto hottest = std::max_element(cells.begin(), cells.end(), [](auto& a, auto& b) {
    return a.energy < b.energy;
  });
  EXPECT_EQ(hottest->ieta, 50);
  EXPECT_EQ(hottest->iphi, 10);
}

TEST(Simulation, ElectronClusterSumsToTruthEnergyWithoutSmearing) {
  const DetectorSimulation sim(test::idealDetector());
  Rng rng(1);
  RawEvent ev;
  const TruthLepton l = test::lepton(kElectron, 40.0, 0.3, 1.0, +1);
  sim.addLepton(l, 1, rng, ev);
  EXPECT_NEAR(sumEnergy(ev.calo), l.e, 1e-3);
}

TEST(Simulation, EnergyResolutionMatchesModel) {
  const DetectorConfig det = test::repoDetector();
  const DetectorSimulation sim(det);
  Rng rng(9);
  const double e = 50.0;
  const double expected = std::hypot(det.caloStochastic / std::sqrt(e), det.caloConstant);
  double sum = 0, sum2 = 0;
  const int n = 20000;
  for (int i = 0; i < n; ++i) {
    const double x = sim.smearElectronEnergy(e, rng) / e - 1.0;
    sum += x;
    sum2 += x * x;
  }
  EXPECT_NEAR(sum / n, 0.0, 0.002);
  EXPECT_NEAR(std::sqrt(sum2 / n), expected, 0.05 * expected);
}

TEST(Simulation, OutOfAcceptanceLeptonLeavesNothing) {
  const DetectorSimulation sim(test::idealDetector());
  Rng rng(1);
  RawEvent ev;
  sim.addLepton(test::lepton(kMuon, 30.0, 2.7, 0.0, +1), 1, rng, ev);
  EXPECT_TRUE(ev.tracker.empty());
  EXPECT_TRUE(ev.calo.empty());
  EXPECT_TRUE(ev.muon.empty());
}

TEST(Simulation, NoiseCountsFollowConfigAndScale) {
  const DetectorConfig det = test::repoDetector();
  const DetectorSimulation sim(det, 2.0);
  Rng rng(1);
  const RawEvent ev = sim.simulate(TruthEvent{}, rng);
  EXPECT_EQ(ev.tracker.size(), static_cast<std::size_t>(2 * det.noiseTrackerHits));
  for (const auto& h : ev.tracker) EXPECT_EQ(h.label, 0);
  // Random cells may collide and merge, so allow a few percent fewer.
  EXPECT_LE(ev.calo.size(), static_cast<std::size_t>(2 * det.noiseCaloCells));
  EXPECT_GT(ev.calo.size(), static_cast<std::size_t>(1.8 * det.noiseCaloCells));
}

TEST(Simulation, CellsAreUniqueAfterSimulation) {
  const DetectorSimulation sim(test::repoDetector(), 5.0);
  Rng rng(4);
  const RawEvent ev = sim.simulate(test::dielectronEvent(), rng);
  for (std::size_t i = 1; i < ev.calo.size(); ++i) {
    const auto& a = ev.calo[i - 1];
    const auto& b = ev.calo[i];
    EXPECT_TRUE(a.ieta < b.ieta || (a.ieta == b.ieta && a.iphi < b.iphi));
  }
}

TEST(Simulation, DefaultEventSizeIsAboutTwentyKilobytes) {
  const DetectorSimulation sim(test::repoDetector());
  Rng rng(1);
  const RawEvent ev = sim.simulate(test::dielectronEvent(), rng);
  const std::size_t bytes = 24 + ev.tracker.size() * 16 + ev.calo.size() * 8 + ev.muon.size() * 16;
  EXPECT_GT(bytes, 15000u);
  EXPECT_LT(bytes, 25000u);
}

TEST(MergeCells, SumsDuplicatesAndSorts) {
  std::vector<CaloCell> cells = {{3, 1, 1.0f}, {1, 2, 2.0f}, {3, 1, 0.5f}, {1, 1, 4.0f}};
  mergeCells(cells);
  ASSERT_EQ(cells.size(), 3u);
  EXPECT_EQ(cells[0].ieta, 1);
  EXPECT_EQ(cells[0].iphi, 1);
  EXPECT_EQ(cells[2].ieta, 3);
  EXPECT_FLOAT_EQ(cells[2].energy, 1.5f);
}
