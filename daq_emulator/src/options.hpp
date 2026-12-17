// Emulator command-line / config-file options.
// Config files use the same keys as the long options: `rate = 50` or `rate: 50`.
// Command-line values override the config file.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "faults.hpp"

namespace daq {

struct EmulatorOptions {
  std::string poolPath;
  std::string detectorPath;
  std::string outDir = ".";
  std::string truthDir;  // defaults to outDir
  double rate = 100.0;   // events/s, 0 = as fast as possible
  std::uint64_t seed = 1;
  std::uint32_t eventsPerLb = 2000;
  std::uint32_t lbsPerRun = 20;
  std::uint32_t firstRun = 1;
  std::uint32_t maxRuns = 0;    // 0 = unlimited
  std::uint32_t maxBlocks = 0;  // 0 = unlimited
  double noiseScale = 1.0;
  std::uint32_t truthSampleEvery = 0;  // 0 = no truth_events.jsonl
  FaultSettings faults;
  bool quiet = false;
  bool help = false;

  // Total blocks to write, 0 = unlimited.
  std::uint64_t blockLimit() const;
};

EmulatorOptions parseOptions(const std::vector<std::string>& args);
std::string usage();

}  // namespace daq
