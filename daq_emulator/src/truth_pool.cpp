#include "truth_pool.hpp"

#include <fstream>
#include <stdexcept>

#include "bytes.hpp"
#include "config.hpp"

namespace daq {
namespace {

constexpr char kMagic[] = "T0POOL01";
constexpr std::uint32_t kVersion = 1;
constexpr std::uint32_t kRecordSize = 100;
constexpr std::size_t kHeaderSize = 24;

}  // namespace

std::string encodeTruthPool(const std::vector<TruthEvent>& events) {
  ByteWriter w;
  w.fixedString(kMagic, 8);
  w.u32(kVersion);
  w.u32(kRecordSize);
  w.u64(events.size());
  for (const auto& ev : events) {
    if (ev.leptons.size() > kMaxLeptons) throw std::runtime_error("too many leptons in event");
    w.u64(ev.eventNumber);
    w.u32(ev.runNumber);
    w.u8(static_cast<std::uint8_t>(ev.leptons.size()));
    w.zeros(3);
    w.f32(ev.met);
    for (int i = 0; i < kMaxLeptons; ++i) {
      if (i < static_cast<int>(ev.leptons.size())) {
        const auto& l = ev.leptons[i];
        w.f32(l.pt);
        w.f32(l.eta);
        w.f32(l.phi);
        w.f32(l.e);
        w.i8(static_cast<std::int8_t>(l.type));
        w.i8(static_cast<std::int8_t>(l.charge));
        w.zeros(2);
      } else {
        w.zeros(20);
      }
    }
  }
  return w.data();
}

std::vector<TruthEvent> decodeTruthPool(const std::string& bytes) {
  ByteReader r(bytes);
  if (r.fixedString(8) != kMagic) throw std::runtime_error("truth pool: bad magic");
  if (r.u32() != kVersion) throw std::runtime_error("truth pool: unsupported version");
  if (r.u32() != kRecordSize) throw std::runtime_error("truth pool: unexpected record size");
  const std::uint64_t n = r.u64();
  if (r.remaining() != n * kRecordSize) throw std::runtime_error("truth pool: size mismatch");

  std::vector<TruthEvent> events(n);
  for (auto& ev : events) {
    ev.eventNumber = r.u64();
    ev.runNumber = r.u32();
    const int nLep = r.u8();
    if (nLep > kMaxLeptons) throw std::runtime_error("truth pool: too many leptons");
    r.skip(3);
    ev.met = r.f32();
    for (int i = 0; i < kMaxLeptons; ++i) {
      TruthLepton l{};
      l.pt = r.f32();
      l.eta = r.f32();
      l.phi = r.f32();
      l.e = r.f32();
      l.type = r.i8();
      l.charge = r.i8();
      r.skip(2);
      if (i < nLep) ev.leptons.push_back(l);
    }
  }
  static_assert(kHeaderSize == 24, "header layout");
  return events;
}

std::vector<TruthEvent> loadTruthPool(const std::string& path) {
  return decodeTruthPool(readFile(path));
}

void saveTruthPool(const std::string& path, const std::vector<TruthEvent>& events) {
  std::ofstream out(path, std::ios::binary);
  if (!out) throw std::runtime_error("cannot write '" + path + "'");
  const std::string bytes = encodeTruthPool(events);
  out.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
}

}  // namespace daq
