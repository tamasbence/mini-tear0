#include <gtest/gtest.h>

#include <cmath>
#include <map>
#include <numeric>

#include "faults.hpp"
#include "test_helpers.hpp"

using namespace daq;

namespace {

RawEvent handMadeEvent(const DetectorSimulation& sim) {
  Rng rng(11);
  RawEvent ev;
  sim.addLepton(test::lepton(kElectron, 45.0, 0.4, 1.0, -1), 1, rng, ev);
  sim.addLepton(test::lepton(kMuon, 40.0, -1.2, -2.0, +1), 2, rng, ev);
  return ev;
}

double caloSum(const RawEvent& ev) {
  return std::accumulate(ev.calo.begin(), ev.calo.end(), 0.0,
                         [](double s, const CaloCell& c) { return s + c.energy; });
}

}  // namespace

TEST(Faults, NoFaultLeavesEventUntouched) {
  const DetectorSimulation sim(test::idealDetector());
  RawEvent ev = handMadeEvent(sim);
  const RawEvent before = ev;
  Rng rng(1);
  applyFault(NoFault{}, ev, sim, rng);
  EXPECT_EQ(ev.tracker.size(), before.tracker.size());
  EXPECT_EQ(ev.calo.size(), before.calo.size());
  EXPECT_DOUBLE_EQ(caloSum(ev), caloSum(before));
}

TEST(Faults, DeadRegionDropsHitsAndCellsInsideWindowOnly) {
  const DetectorSimulation sim(test::idealDetector());
  RawEvent ev = handMadeEvent(sim);
  const std::size_t muonTrackerHits = std::count_if(ev.tracker.begin(), ev.tracker.end(),
                                                    [](auto& h) { return h.label == 2; });
  Rng rng(1);
  // Window around the electron (eta 0.4, phi ~1.0): the electron disappears, the muon survives.
  applyFault(DeadRegion{0.0, 0.8, 0.6, 0.8}, ev, sim, rng);
  for (const auto& h : ev.tracker) EXPECT_EQ(h.label, 2);
  EXPECT_EQ(ev.tracker.size(), muonTrackerHits);
  ASSERT_EQ(ev.calo.size(), 1u);  // only the muon MIP is left
  EXPECT_EQ(ev.muon.size(), 3u);  // the muon system is unaffected
}

TEST(Faults, DeadRegionPhiWindowWrapsAround) {
  const DeadRegion window{-1.0, 1.0, 3.0, 0.5};  // phi in [3.0, 3.5) wraps past pi
  EXPECT_TRUE(window.contains(0.0, 3.1));
  EXPECT_TRUE(window.contains(0.0, -3.0));  // -3.0 == 3.283 mod 2pi
  EXPECT_FALSE(window.contains(0.0, 2.9));
  EXPECT_FALSE(window.contains(1.5, 3.1));
}

TEST(Faults, CaloScaleScalesEveryCell) {
  const DetectorSimulation sim(test::idealDetector());
  RawEvent ev = handMadeEvent(sim);
  const double before = caloSum(ev);
  Rng rng(1);
  applyFault(CaloScale{0.03}, ev, sim, rng);
  EXPECT_NEAR(caloSum(ev), 1.03 * before, 1e-3);
}

TEST(Faults, NoiseBurstAddsNoiseToAFractionOfEvents) {
  DetectorConfig det = test::repoDetector();
  const DetectorSimulation sim(det);
  Rng rng(2);
  const NoiseBurst burst{0.5, 4.0};
  int burstEvents = 0;
  const int n = 400;
  for (int i = 0; i < n; ++i) {
    RawEvent ev = sim.simulate(TruthEvent{}, rng);
    const std::size_t nominal = ev.tracker.size();
    applyFault(burst, ev, sim, rng);
    if (ev.tracker.size() > nominal) {
      ++burstEvents;
      EXPECT_EQ(ev.tracker.size(), static_cast<std::size_t>(4 * det.noiseTrackerHits));
    }
  }
  EXPECT_NEAR(burstEvents / static_cast<double>(n), 0.5, 0.08);
}

TEST(Faults, MisalignmentShiftsOnlyTheChosenLayerInRPhi) {
  const DetectorConfig det = test::idealDetector();
  const DetectorSimulation sim(det);
  RawEvent ev = handMadeEvent(sim);
  const RawEvent before = ev;
  Rng rng(1);
  applyFault(Misalignment{4, 300e-6}, ev, sim, rng);
  for (std::size_t i = 0; i < ev.tracker.size(); ++i) {
    const auto& a = before.tracker[i];
    const auto& b = ev.tracker[i];
    const double shift = std::hypot(b.x - a.x, b.y - a.y);
    if (a.layer == 4) {
      EXPECT_NEAR(shift, 300e-6, 2e-6);
      EXPECT_NEAR(std::hypot(b.x, b.y), std::hypot(a.x, a.y), 1e-6);  // radius unchanged
    } else {
      EXPECT_EQ(shift, 0.0);
    }
    EXPECT_EQ(a.z, b.z);
  }
}

TEST(Faults, DrawRespectsProbabilityAndEnabledTypes) {
  const DetectorConfig det = test::repoDetector();
  Rng rng(5);
  FaultSettings never;
  never.probability = 0.0;
  FaultSettings always;
  always.probability = 1.0;
  always.enabled = {FaultType::CaloScale};
  for (int i = 0; i < 100; ++i) {
    EXPECT_TRUE(std::holds_alternative<NoFault>(drawFault(never, det, rng)));
    EXPECT_TRUE(std::holds_alternative<CaloScale>(drawFault(always, det, rng)));
  }
  FaultSettings some;
  some.probability = 0.3;
  int faults = 0;
  for (int i = 0; i < 2000; ++i) faults += !std::holds_alternative<NoFault>(drawFault(some, det, rng));
  EXPECT_NEAR(faults / 2000.0, 0.3, 0.04);
}

TEST(Faults, RandomParametersStayInDocumentedRanges) {
  const DetectorConfig det = test::repoDetector();
  Rng rng(6);
  for (int i = 0; i < 200; ++i) {
    const auto dead = std::get<DeadRegion>(randomFault(FaultType::DeadRegion, det, rng));
    EXPECT_GE(dead.etaMin, -det.trackerEtaMax);
    EXPECT_LE(dead.etaMax, det.trackerEtaMax);
    EXPECT_GE(dead.etaMax - dead.etaMin, 0.6);
    const auto scale = std::get<CaloScale>(randomFault(FaultType::CaloScale, det, rng));
    EXPECT_GE(std::fabs(scale.delta), 0.01);
    EXPECT_LE(std::fabs(scale.delta), 0.05);
    const auto mis = std::get<Misalignment>(randomFault(FaultType::Misalignment, det, rng));
    EXPECT_GE(mis.layer, 1);
    EXPECT_LE(mis.layer, static_cast<int>(det.trackerRadii.size()) - 2);
    EXPECT_GE(std::fabs(mis.shiftM), 200e-6);
  }
}

TEST(Faults, NamesAndJson) {
  EXPECT_EQ(faultName(NoFault{}), "none");
  EXPECT_EQ(faultName(CaloScale{0.02}), "calo_scale");
  EXPECT_EQ(faultParamsJson(NoFault{}), "{}");
  EXPECT_EQ(faultParamsJson(CaloScale{0.02}), "{\"delta\": 0.02}");
  EXPECT_EQ(faultParamsJson(Misalignment{3, 0.0003}), "{\"layer\": 3, \"shift_m\": 0.0003}");
  EXPECT_EQ(faultParamsJson(NoiseBurst{0.25, 4}), "{\"fraction\": 0.25, \"multiplier\": 4}");
}

TEST(Faults, ParseFaultList) {
  EXPECT_EQ(parseFaultList("calo_scale,dead_region"),
            (std::vector<FaultType>{FaultType::CaloScale, FaultType::DeadRegion}));
  EXPECT_THROW(parseFaultList("calo_scale,bogus"), std::invalid_argument);
  EXPECT_THROW(parseFaultList(""), std::invalid_argument);
}
