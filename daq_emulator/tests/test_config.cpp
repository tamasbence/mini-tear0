#include <gtest/gtest.h>

#include "config.hpp"
#include "detector.hpp"
#include "test_helpers.hpp"

using namespace daq;

TEST(KeyValueConfig, ParsesScalarsListsAndComments) {
  const auto cfg = KeyValueConfig::parse(
      "# comment\n"
      "a: 1.5   # trailing comment\n"
      "\n"
      "b = 42\n"
      "list: [0.1, 0.2 ,0.3]\n"
      "name: hello\n");
  EXPECT_DOUBLE_EQ(cfg.getDouble("a"), 1.5);
  EXPECT_EQ(cfg.getInt("b"), 42);
  EXPECT_EQ(cfg.getDoubleList("list"), (std::vector<double>{0.1, 0.2, 0.3}));
  EXPECT_EQ(cfg.getString("name"), "hello");
  EXPECT_FALSE(cfg.has("missing"));
}

TEST(KeyValueConfig, RejectsMalformedInput) {
  EXPECT_THROW(KeyValueConfig::parse("no separator here"), std::runtime_error);
  EXPECT_THROW(KeyValueConfig::parse(": value"), std::runtime_error);
  const auto cfg = KeyValueConfig::parse("x: abc\ny: 1.5\nz: 1,2");
  EXPECT_THROW(cfg.getDouble("x"), std::runtime_error);
  EXPECT_THROW(cfg.getInt("y"), std::runtime_error);
  EXPECT_THROW(cfg.getDoubleList("z"), std::runtime_error);
  EXPECT_THROW(cfg.getDouble("missing"), std::runtime_error);
}

TEST(Fnv1a64, MatchesReferenceVectors) {
  EXPECT_EQ(fnv1a64(""), 0xcbf29ce484222325ULL);
  EXPECT_EQ(fnv1a64("a"), 0xaf63dc4c8601ec8cULL);
  EXPECT_EQ(fnv1a64("foobar"), 0x85944171f73967e8ULL);
}

TEST(DetectorConfig, LoadsRepositoryFile) {
  const DetectorConfig d = test::repoDetector();
  EXPECT_DOUBLE_EQ(d.bField, 2.0);
  EXPECT_EQ(d.trackerRadii.size(), 10u);
  EXPECT_EQ(d.muonStationRadii.size(), 3u);
  EXPECT_EQ(d.hash, fnv1a64(readFile(DETECTOR_YAML)));
  EXPECT_NEAR(d.caloDEta(), 0.05, 1e-12);
}

TEST(DetectorConfig, HashChangesWithContent) {
  const std::string text = readFile(DETECTOR_YAML);
  EXPECT_NE(DetectorConfig::fromText(text).hash, DetectorConfig::fromText(text + "\n").hash);
}

TEST(DetectorConfig, CaloIndexRoundTripsCellCentres) {
  const DetectorConfig d = test::repoDetector();
  for (int ieta : {0, 37, 99}) {
    for (int iphi : {0, 64, 127}) {
      CaloCellIndex idx{};
      ASSERT_TRUE(d.caloIndex(d.caloCellEta(ieta), d.caloCellPhi(iphi), idx));
      EXPECT_EQ(idx.ieta, ieta);
      EXPECT_EQ(idx.iphi, iphi);
    }
  }
  CaloCellIndex idx{};
  EXPECT_FALSE(d.caloIndex(2.6, 0.0, idx));
  ASSERT_TRUE(d.caloIndex(0.0, -0.01, idx));  // negative phi wraps to the last cell
  EXPECT_EQ(idx.iphi, d.caloNPhi - 1);
}

TEST(Angles, WrapIntoRange) {
  EXPECT_NEAR(wrapTwoPi(-0.5), kTwoPi - 0.5, 1e-12);
  EXPECT_NEAR(wrapTwoPi(7.0), 7.0 - kTwoPi, 1e-12);
  EXPECT_NEAR(wrapPi(4.0), 4.0 - kTwoPi, 1e-12);
  EXPECT_NEAR(wrapPi(-4.0), -4.0 + kTwoPi, 1e-12);
}
