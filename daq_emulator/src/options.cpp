#include "options.hpp"

#include <algorithm>
#include <map>
#include <set>
#include <stdexcept>

#include "config.hpp"

namespace daq {
namespace {

const std::set<std::string> kValueKeys = {
    "pool",         "detector",   "outdir",     "truth-dir",   "rate",        "seed",
    "events-per-lb", "lbs-per-run", "first-run", "max-runs",    "max-blocks",  "noise-scale",
    "truth-sample-every", "fault-prob", "faults", "config"};
const std::set<std::string> kFlagKeys = {"quiet", "help"};

double toDouble(const std::string& key, const std::string& v) {
  try {
    std::size_t used = 0;
    const double d = std::stod(v, &used);
    if (used == v.size()) return d;
  } catch (const std::exception&) {
  }
  throw std::invalid_argument("--" + key + ": not a number: '" + v + "'");
}

std::uint64_t toUnsigned(const std::string& key, const std::string& v) {
  const double d = toDouble(key, v);
  if (d < 0 || d != static_cast<double>(static_cast<std::uint64_t>(d))) {
    throw std::invalid_argument("--" + key + ": expected a non-negative integer");
  }
  return static_cast<std::uint64_t>(d);
}

std::map<std::string, std::string> parseCommandLine(const std::vector<std::string>& args) {
  std::map<std::string, std::string> values;
  for (std::size_t i = 0; i < args.size(); ++i) {
    const std::string& arg = args[i];
    if (arg == "-h") {
      values["help"] = "1";
      continue;
    }
    if (arg.rfind("--", 0) != 0) throw std::invalid_argument("unexpected argument '" + arg + "'");
    std::string key = arg.substr(2);
    std::string value;
    const auto eq = key.find('=');
    if (eq != std::string::npos) {
      value = key.substr(eq + 1);
      key = key.substr(0, eq);
    }
    if (kFlagKeys.count(key)) {
      values[key] = "1";
    } else if (kValueKeys.count(key)) {
      if (eq == std::string::npos) {
        if (i + 1 >= args.size()) throw std::invalid_argument("--" + key + " needs a value");
        value = args[++i];
      }
      values[key] = value;
    } else {
      throw std::invalid_argument("unknown option '--" + key + "'");
    }
  }
  return values;
}

}  // namespace

std::uint64_t EmulatorOptions::blockLimit() const {
  const std::uint64_t byRuns = static_cast<std::uint64_t>(maxRuns) * lbsPerRun;
  if (maxBlocks == 0) return byRuns;
  if (byRuns == 0) return maxBlocks;
  return std::min<std::uint64_t>(maxBlocks, byRuns);
}

EmulatorOptions parseOptions(const std::vector<std::string>& args) {
  const auto cli = parseCommandLine(args);
  std::map<std::string, std::string> values;
  if (cli.count("config")) {
    const KeyValueConfig file = KeyValueConfig::load(cli.at("config"));
    for (const auto& [key, value] : file.entries()) {
      if (!kValueKeys.count(key) && !kFlagKeys.count(key)) {
        throw std::invalid_argument("unknown key '" + key + "' in config file");
      }
      values[key] = value;
    }
  }
  for (const auto& [key, value] : cli) values[key] = value;

  EmulatorOptions o;
  const auto has = [&](const char* k) { return values.count(k) > 0; };
  o.help = has("help");
  if (o.help) return o;
  o.quiet = has("quiet") && values.at("quiet") != "0" && values.at("quiet") != "false";
  if (has("pool")) o.poolPath = values.at("pool");
  if (has("detector")) o.detectorPath = values.at("detector");
  if (has("outdir")) o.outDir = values.at("outdir");
  o.truthDir = has("truth-dir") ? values.at("truth-dir") : o.outDir;
  if (has("rate")) o.rate = toDouble("rate", values.at("rate"));
  if (has("seed")) o.seed = toUnsigned("seed", values.at("seed"));
  if (has("events-per-lb")) o.eventsPerLb = static_cast<std::uint32_t>(toUnsigned("events-per-lb", values.at("events-per-lb")));
  if (has("lbs-per-run")) o.lbsPerRun = static_cast<std::uint32_t>(toUnsigned("lbs-per-run", values.at("lbs-per-run")));
  if (has("first-run")) o.firstRun = static_cast<std::uint32_t>(toUnsigned("first-run", values.at("first-run")));
  if (has("max-runs")) o.maxRuns = static_cast<std::uint32_t>(toUnsigned("max-runs", values.at("max-runs")));
  if (has("max-blocks")) o.maxBlocks = static_cast<std::uint32_t>(toUnsigned("max-blocks", values.at("max-blocks")));
  if (has("noise-scale")) o.noiseScale = toDouble("noise-scale", values.at("noise-scale"));
  if (has("truth-sample-every")) o.truthSampleEvery = static_cast<std::uint32_t>(toUnsigned("truth-sample-every", values.at("truth-sample-every")));
  if (has("fault-prob")) o.faults.probability = toDouble("fault-prob", values.at("fault-prob"));
  if (has("faults")) o.faults.enabled = parseFaultList(values.at("faults"));

  if (o.poolPath.empty()) throw std::invalid_argument("--pool is required");
  if (o.detectorPath.empty()) throw std::invalid_argument("--detector is required");
  if (o.rate < 0) throw std::invalid_argument("--rate must be >= 0");
  if (o.eventsPerLb == 0) throw std::invalid_argument("--events-per-lb must be > 0");
  if (o.lbsPerRun == 0) throw std::invalid_argument("--lbs-per-run must be > 0");
  if (o.firstRun == 0) throw std::invalid_argument("--first-run must be > 0");
  if (o.noiseScale < 0) throw std::invalid_argument("--noise-scale must be >= 0");
  if (o.faults.probability < 0 || o.faults.probability > 1) {
    throw std::invalid_argument("--fault-prob must be in [0, 1]");
  }
  return o;
}

std::string usage() {
  return R"(daq-emulator: toy detector + DAQ emulator writing raw lumi-block files

Required:
  --pool PATH               truth pool (events.npy)
  --detector PATH           detector config (formats/detector.yaml)
Output:
  --outdir DIR              where run<R>_lb<L>.raw files go (default .)
  --truth-dir DIR           where truth_faults.jsonl / truth_events.jsonl go (default outdir)
  --truth-sample-every N    write every N-th event's truth leptons (default 0 = off)
Stream:
  --rate R                  events per second, 0 = as fast as possible (default 100)
  --seed S                  random seed (default 1)
  --events-per-lb N         events per lumi block (default 2000)
  --lbs-per-run N           lumi blocks per run (default 20)
  --first-run N             first run number (default 1)
  --max-runs N              stop after N runs (default 0 = never)
  --max-blocks N            stop after N blocks (default 0 = never)
  --noise-scale X           multiply the detector noise (event size knob, default 1)
Faults:
  --fault-prob P            probability of a fault per lumi block (default 0)
  --faults LIST             comma list of dead_region,calo_scale,noise_burst,misalignment
Other:
  --config FILE             read options from FILE (key = value, same names)
  --quiet                   no per-block statistics
  --help
)";
}

}  // namespace daq
