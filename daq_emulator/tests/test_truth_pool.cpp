#include <gtest/gtest.h>

#include "test_helpers.hpp"
#include "truth_pool.hpp"

using namespace daq;

TEST(TruthPool, EncodesFixedSizeRecords) {
  const std::vector<TruthEvent> events = {test::dielectronEvent(1), test::dimuonEvent(2)};
  EXPECT_EQ(encodeTruthPool(events).size(), 384u + 2u * 100u);
}

TEST(TruthPool, RoundTrips) {
  std::vector<TruthEvent> events = {test::dielectronEvent(1), test::dimuonEvent(2)};
  events[1].leptons.push_back(test::lepton(kElectron, 10, 2.0, 3.0, -1));
  events[1].leptons.push_back(test::lepton(kMuon, 9, -2.0, -3.0, +1));
  const auto decoded = decodeTruthPool(encodeTruthPool(events));
  ASSERT_EQ(decoded.size(), events.size());
  for (std::size_t i = 0; i < events.size(); ++i) {
    EXPECT_EQ(decoded[i].eventNumber, events[i].eventNumber);
    EXPECT_EQ(decoded[i].runNumber, events[i].runNumber);
    EXPECT_FLOAT_EQ(decoded[i].met, events[i].met);
    ASSERT_EQ(decoded[i].leptons.size(), events[i].leptons.size());
    for (std::size_t j = 0; j < events[i].leptons.size(); ++j) {
      const auto& a = decoded[i].leptons[j];
      const auto& b = events[i].leptons[j];
      EXPECT_FLOAT_EQ(a.pt, b.pt);
      EXPECT_FLOAT_EQ(a.eta, b.eta);
      EXPECT_FLOAT_EQ(a.phi, b.phi);
      EXPECT_FLOAT_EQ(a.e, b.e);
      EXPECT_EQ(a.type, b.type);
      EXPECT_EQ(a.charge, b.charge);
    }
  }
}

TEST(TruthPool, FileRoundTrip) {
  test::TempDir dir;
  const std::string path = dir.path() + "/events.npy";
  saveTruthPool(path, {test::dielectronEvent(5)});
  const auto loaded = loadTruthPool(path);
  ASSERT_EQ(loaded.size(), 1u);
  EXPECT_EQ(loaded[0].eventNumber, 5u);
}

TEST(TruthPool, RejectsCorruptInput) {
  std::string bytes = encodeTruthPool({test::dielectronEvent()});
  std::string badMagic = bytes;
  badMagic[0] = 'X';
  EXPECT_THROW(decodeTruthPool(badMagic), std::runtime_error);
  EXPECT_THROW(decodeTruthPool(bytes.substr(0, bytes.size() - 1)), std::runtime_error);
  EXPECT_THROW(decodeTruthPool(bytes.substr(0, 10)), std::runtime_error);
}

TEST(TruthPool, RejectsOtherRecordLayoutsAndCounts) {
  const std::string bytes = encodeTruthPool({test::dielectronEvent()});
  std::string otherType = bytes;
  otherType.replace(otherType.find("'<f4'"), 5, "'<i4'");
  EXPECT_THROW(decodeTruthPool(otherType), std::runtime_error);
  std::string otherCount = bytes;
  otherCount.replace(otherCount.find("(1,)"), 4, "(2,)");
  EXPECT_THROW(decodeTruthPool(otherCount), std::runtime_error);
}

TEST(TruthPool, RejectsTooManyLeptons) {
  TruthEvent ev = test::dielectronEvent();
  ev.leptons.resize(5, ev.leptons[0]);
  EXPECT_THROW(encodeTruthPool({ev}), std::runtime_error);
}
