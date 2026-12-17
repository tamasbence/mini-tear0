#include "emulator.hpp"

#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>

#include "atomic_file.hpp"
#include "raw_format.hpp"
#include "rng.hpp"

namespace daq {

BlockId blockIdAt(std::uint64_t index, std::uint32_t firstRun, std::uint32_t lbsPerRun) {
  return BlockId{static_cast<std::uint32_t>(firstRun + index / lbsPerRun),
                 static_cast<std::uint32_t>(index % lbsPerRun + 1)};
}

Emulator::Emulator(EmulatorOptions options, std::vector<TruthEvent> pool, DetectorConfig detector,
                   Pacer pacer, std::ostream& log)
    : options_(std::move(options)),
      pool_(std::move(pool)),
      sim_(std::move(detector), options_.noiseScale),
      pacer_(std::move(pacer)),
      log_(log) {
  if (pool_.empty()) throw std::invalid_argument("truth pool is empty");
}

EmulatorStats Emulator::run(const std::atomic<bool>* stop) {
  EmulatorStats stats;
  const double start = Pacer::steadyNow();
  const std::uint64_t limit = options_.blockLimit();
  for (std::uint64_t index = 0; limit == 0 || index < limit; ++index) {
    if (stop && stop->load()) break;
    const BlockResult block = writeBlock(index, stop);
    if (block.path.empty()) break;  // stopped mid-block, partial block discarded
    stats.blocks += 1;
    stats.events += options_.eventsPerLb;
    stats.bytes += block.bytes;
    stats.seconds = Pacer::steadyNow() - start;
    logBlock(block, stats);
  }
  stats.seconds = Pacer::steadyNow() - start;
  return stats;
}

BlockResult Emulator::writeBlock(std::uint64_t index, const std::atomic<bool>* stop) {
  const BlockId id = blockIdAt(index, options_.firstRun, options_.lbsPerRun);
  Rng rng(blockSeed(options_.seed, id.run, id.lb));
  const Fault fault = drawFault(options_.faults, sim_.config(), rng);

  const std::string path = options_.outDir + "/" + blockFileName(id.run, id.lb);
  AtomicFile file(path);
  file.write(encodeBlockHeader(BlockHeader{id.run, id.lb, options_.eventsPerLb, options_.lbsPerRun,
                                           sim_.config().hash, kEmulatorVersion}));

  std::ofstream truthEvents;
  if (options_.truthSampleEvery > 0) {
    truthEvents.open(options_.truthDir + "/truth_events.jsonl", std::ios::app);
  }
  for (std::uint32_t i = 0; i < options_.eventsPerLb; ++i) {
    if (stop && stop->load()) return BlockResult{id, "", 0, ""};
    pacer_.acquire();
    const TruthEvent& truth = pool_[rng.below(pool_.size())];
    RawEvent ev = sim_.simulate(truth, rng);
    applyFault(fault, ev, sim_, rng);
    file.write(encodeEvent(ev));
    if (truthEvents.is_open() && i % options_.truthSampleEvery == 0) {
      truthEvents << truthEventJson(id, i, truth) << '\n';
    }
  }
  file.write(encodeTrailer(options_.eventsPerLb));
  file.commit();
  appendTruthFault(id, fault);
  return BlockResult{id, path, file.bytesWritten(), faultName(fault)};
}

void Emulator::appendTruthFault(const BlockId& id, const Fault& fault) const {
  std::ofstream out(options_.truthDir + "/truth_faults.jsonl", std::ios::app);
  if (!out) throw std::runtime_error("cannot write truth_faults.jsonl in " + options_.truthDir);
  out << "{\"run\": " << id.run << ", \"lb\": " << id.lb << ", \"fault\": \"" << faultName(fault)
      << "\", \"params\": " << faultParamsJson(fault) << "}\n";
}

void Emulator::logBlock(const BlockResult& block, const EmulatorStats& stats) const {
  if (options_.quiet) return;
  const double secs = stats.seconds > 0 ? stats.seconds : 1e-9;
  log_ << std::fixed << std::setprecision(1) << "run " << block.id.run << " lb " << block.id.lb
       << " fault=" << block.faultName << " size=" << block.bytes / 1e6 << "MB"
       << " | blocks=" << stats.blocks << " events/s=" << stats.events / secs
       << " MB/s=" << std::setprecision(2) << stats.bytes / 1e6 / secs << std::endl;
}

std::string truthEventJson(const BlockId& id, std::uint32_t index, const TruthEvent& ev) {
  std::ostringstream o;
  o.precision(7);
  o << "{\"run\": " << id.run << ", \"lb\": " << id.lb << ", \"index\": " << index
    << ", \"event_number\": " << ev.eventNumber << ", \"leptons\": [";
  for (std::size_t i = 0; i < ev.leptons.size(); ++i) {
    const auto& l = ev.leptons[i];
    if (i) o << ", ";
    o << "{\"label\": " << i + 1 << ", \"pt\": " << l.pt << ", \"eta\": " << l.eta
      << ", \"phi\": " << l.phi << ", \"e\": " << l.e << ", \"type\": " << l.type
      << ", \"charge\": " << l.charge << "}";
  }
  o << "]}";
  return o.str();
}

}  // namespace daq
