#include <gtest/gtest.h>

#include <algorithm>
#include <fstream>
#include <sstream>

#include "config.hpp"
#include "emulator.hpp"
#include "raw_format.hpp"
#include "test_helpers.hpp"

using namespace daq;

namespace {

std::vector<TruthEvent> smallPool() {
  std::vector<TruthEvent> pool;
  for (int i = 0; i < 20; ++i) {
    pool.push_back(i % 2 ? test::dielectronEvent(i) : test::dimuonEvent(i));
  }
  return pool;
}

EmulatorOptions testOptions(const std::string& dir) {
  EmulatorOptions o;
  o.poolPath = "unused";
  o.detectorPath = DETECTOR_YAML;
  o.outDir = dir;
  o.truthDir = dir;
  o.rate = 0;
  o.seed = 17;
  o.eventsPerLb = 25;
  o.lbsPerRun = 3;
  o.firstRun = 100;
  o.quiet = true;
  return o;
}

EmulatorStats runEmulator(const EmulatorOptions& o) {
  std::ostringstream log;
  Emulator emu(o, smallPool(), test::repoDetector(), Pacer(o.rate), log);
  return emu.run();
}

std::vector<std::string> lines(const std::string& path) {
  std::ifstream in(path);
  std::vector<std::string> out;
  for (std::string l; std::getline(in, l);) out.push_back(l);
  return out;
}

}  // namespace

TEST(BlockSchedule, RunsAndLumiBlocks) {
  EXPECT_EQ(blockIdAt(0, 100, 3).run, 100u);
  EXPECT_EQ(blockIdAt(0, 100, 3).lb, 1u);
  EXPECT_EQ(blockIdAt(2, 100, 3).lb, 3u);
  EXPECT_EQ(blockIdAt(3, 100, 3).run, 101u);
  EXPECT_EQ(blockIdAt(3, 100, 3).lb, 1u);
  EXPECT_EQ(blockIdAt(59, 1, 20).run, 3u);
  EXPECT_EQ(blockIdAt(59, 1, 20).lb, 20u);
}

TEST(Emulator, WritesExpectedBlocksAndBoundaries) {
  test::TempDir dir;
  auto o = testOptions(dir.path());
  o.maxRuns = 2;
  const auto stats = runEmulator(o);
  EXPECT_EQ(stats.blocks, 6u);
  EXPECT_EQ(stats.events, 150u);

  for (std::uint32_t run : {100u, 101u}) {
    for (std::uint32_t lb = 1; lb <= 3; ++lb) {
      const auto block = decodeBlock(readFile(dir.path() + "/" + blockFileName(run, lb)));
      EXPECT_EQ(block.header.run, run);
      EXPECT_EQ(block.header.lb, lb);
      EXPECT_EQ(block.header.nEvents, 25u);
      EXPECT_EQ(block.header.lbsInRun, 3u);
      EXPECT_EQ(block.header.detectorHash, test::repoDetector().hash);
      EXPECT_EQ(block.header.emulatorVersion, kEmulatorVersion);
      EXPECT_EQ(block.events.size(), 25u);
    }
  }
  auto files = dir.files();
  EXPECT_EQ(std::count_if(files.begin(), files.end(),
                          [](auto& f) { return f.find(".tmp") != std::string::npos; }),
            0);
}

TEST(Emulator, DeterministicForFixedSeed) {
  test::TempDir a, b, c;
  auto oa = testOptions(a.path());
  oa.maxBlocks = 2;
  oa.faults.probability = 0.5;
  auto ob = oa;
  ob.outDir = ob.truthDir = b.path();
  auto oc = oa;
  oc.outDir = oc.truthDir = c.path();
  oc.seed = 18;
  runEmulator(oa);
  runEmulator(ob);
  runEmulator(oc);
  const std::string name = blockFileName(100, 2);
  EXPECT_EQ(readFile(a.path() + "/" + name), readFile(b.path() + "/" + name));
  EXPECT_NE(readFile(a.path() + "/" + name), readFile(c.path() + "/" + name));
  EXPECT_EQ(readFile(a.path() + "/truth_faults.jsonl"), readFile(b.path() + "/truth_faults.jsonl"));
}

TEST(Emulator, BlockContentDoesNotDependOnStreamPosition) {
  // Each block has its own seeded stream: run 101 lb 1 is identical whether
  // written after run 100 or as the very first block.
  test::TempDir a, b;
  auto oa = testOptions(a.path());
  oa.maxBlocks = 4;
  auto ob = testOptions(b.path());
  ob.firstRun = 101;
  ob.maxBlocks = 1;
  runEmulator(oa);
  runEmulator(ob);
  const std::string name = blockFileName(101, 1);
  EXPECT_EQ(readFile(a.path() + "/" + name), readFile(b.path() + "/" + name));
}

TEST(Emulator, TruthFaultsHaveOneLinePerBlock) {
  test::TempDir dir;
  auto o = testOptions(dir.path());
  o.maxBlocks = 5;
  o.faults.probability = 1.0;
  o.faults.enabled = {FaultType::CaloScale};
  runEmulator(o);
  const auto truth = lines(dir.path() + "/truth_faults.jsonl");
  ASSERT_EQ(truth.size(), 5u);
  EXPECT_EQ(truth[0].rfind("{\"run\": 100, \"lb\": 1, \"fault\": \"calo_scale\", \"params\": {\"delta\": ", 0),
            0u);
  EXPECT_NE(truth[4].find("\"run\": 101, \"lb\": 2"), std::string::npos);
}

TEST(Emulator, FaultFreeRunHasNoneFaults) {
  test::TempDir dir;
  auto o = testOptions(dir.path());
  o.maxBlocks = 3;
  runEmulator(o);
  for (const auto& l : lines(dir.path() + "/truth_faults.jsonl")) {
    EXPECT_NE(l.find("\"fault\": \"none\", \"params\": {}"), std::string::npos);
  }
}

TEST(Emulator, TruthEventSampling) {
  test::TempDir dir;
  auto o = testOptions(dir.path());
  o.maxBlocks = 2;
  o.truthSampleEvery = 5;
  runEmulator(o);
  const auto truth = lines(dir.path() + "/truth_events.jsonl");
  ASSERT_EQ(truth.size(), 10u);  // 25 events per block, every 5th, 2 blocks
  EXPECT_EQ(truth[0].rfind("{\"run\": 100, \"lb\": 1, \"index\": 0, ", 0), 0u);
  EXPECT_NE(truth[1].find("\"index\": 5"), std::string::npos);
  EXPECT_NE(truth[0].find("\"label\": 1"), std::string::npos);
}

TEST(Emulator, StopFlagDiscardsPartialBlock) {
  test::TempDir dir;
  auto o = testOptions(dir.path());
  std::atomic<bool> stop{true};
  std::ostringstream log;
  Emulator emu(o, smallPool(), test::repoDetector(), Pacer(0), log);
  const auto stats = emu.run(&stop);
  EXPECT_EQ(stats.blocks, 0u);
  EXPECT_TRUE(dir.files().empty());
}

TEST(Emulator, LogsPerBlockStatistics) {
  test::TempDir dir;
  auto o = testOptions(dir.path());
  o.maxBlocks = 2;
  o.quiet = false;
  std::ostringstream log;
  Emulator emu(o, smallPool(), test::repoDetector(), Pacer(0), log);
  emu.run();
  EXPECT_NE(log.str().find("run 100 lb 2"), std::string::npos);
  EXPECT_NE(log.str().find("events/s="), std::string::npos);
  EXPECT_NE(log.str().find("MB/s="), std::string::npos);
}

TEST(Emulator, RejectsEmptyPool) {
  std::ostringstream log;
  EXPECT_THROW(Emulator(testOptions("/tmp"), {}, test::repoDetector(), Pacer(0), log),
               std::invalid_argument);
}

TEST(Emulator, TruthEventJsonFormat) {
  TruthEvent ev;
  ev.eventNumber = 5;
  ev.leptons = {test::lepton(kMuon, 10.0, 0.5, 1.0, -1)};
  const std::string json = truthEventJson({3, 4}, 9, ev);
  EXPECT_EQ(json.rfind("{\"run\": 3, \"lb\": 4, \"index\": 9, \"event_number\": 5, \"leptons\": [{\"label\": 1, \"pt\": 10,", 0), 0u);
  EXPECT_NE(json.find("\"type\": 13, \"charge\": -1}]}"), std::string::npos);
}
