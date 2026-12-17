#include <atomic>
#include <csignal>
#include <iostream>

#include "emulator.hpp"

namespace {
std::atomic<bool> gStop{false};
void onSignal(int) { gStop = true; }
}  // namespace

int main(int argc, char** argv) {
  try {
    const daq::EmulatorOptions options = daq::parseOptions({argv + 1, argv + argc});
    if (options.help) {
      std::cout << daq::usage();
      return 0;
    }
    std::signal(SIGINT, onSignal);
    std::signal(SIGTERM, onSignal);

    auto pool = daq::loadTruthPool(options.poolPath);
    auto detector = daq::DetectorConfig::load(options.detectorPath);
    std::cout << "daq-emulator " << daq::kEmulatorVersion << ": " << pool.size()
              << " truth events, rate " << options.rate << " ev/s, seed " << options.seed
              << ", fault prob " << options.faults.probability << std::endl;

    const double burst = options.rate > 0 ? options.rate * 0.1 : 1.0;
    daq::Emulator emulator(options, std::move(pool), std::move(detector),
                           daq::Pacer(options.rate, burst), std::cout);
    const auto stats = emulator.run(&gStop);
    std::cout << "done: " << stats.blocks << " blocks, " << stats.events << " events, "
              << stats.bytes / 1e6 << " MB in " << stats.seconds << " s" << std::endl;
    return 0;
  } catch (const std::exception& e) {
    std::cerr << "daq-emulator: " << e.what() << "\n\n" << daq::usage();
    return 1;
  }
}
