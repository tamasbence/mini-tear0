// DAQ emulator: samples truth events, simulates the detector, injects faults and
// writes lumi-block files.
#pragma once

#include <atomic>
#include <cstdint>
#include <ostream>
#include <string>
#include <vector>

#include "detector.hpp"
#include "faults.hpp"
#include "options.hpp"
#include "pacer.hpp"
#include "simulation.hpp"
#include "truth_pool.hpp"

namespace daq {

#ifndef DAQ_EMULATOR_VERSION
#define DAQ_EMULATOR_VERSION "dev"
#endif
constexpr const char* kEmulatorVersion = DAQ_EMULATOR_VERSION;

struct BlockId {
  std::uint32_t run;
  std::uint32_t lb;  // 1-based
};

// The index-th block of the stream (0-based) -> (run, lb).
BlockId blockIdAt(std::uint64_t index, std::uint32_t firstRun, std::uint32_t lbsPerRun);

struct BlockResult {
  BlockId id;
  std::string path;
  std::uint64_t bytes;
  std::string faultName;
};

struct EmulatorStats {
  std::uint64_t blocks = 0;
  std::uint64_t events = 0;
  std::uint64_t bytes = 0;
  double seconds = 0.0;
};

class Emulator {
 public:
  Emulator(EmulatorOptions options, std::vector<TruthEvent> pool, DetectorConfig detector,
           Pacer pacer, std::ostream& log);

  // Writes blocks until the block limit is reached or *stop becomes true.
  EmulatorStats run(const std::atomic<bool>* stop = nullptr);

  // Writes one block; returns nullopt-like empty path if stopped mid-block.
  BlockResult writeBlock(std::uint64_t index, const std::atomic<bool>* stop = nullptr);

 private:
  void appendTruthFault(const BlockId& id, const Fault& fault) const;
  void logBlock(const BlockResult& block, const EmulatorStats& stats) const;

  EmulatorOptions options_;
  std::vector<TruthEvent> pool_;
  DetectorSimulation sim_;
  Pacer pacer_;
  std::ostream& log_;
};

std::string truthEventJson(const BlockId& id, std::uint32_t index, const TruthEvent& ev);

}  // namespace daq
