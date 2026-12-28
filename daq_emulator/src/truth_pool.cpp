#include "truth_pool.hpp"

#include <fstream>
#include <stdexcept>

#include "bytes.hpp"
#include "config.hpp"

namespace daq {
namespace {

// NumPy .npy version 1.0: magic, version, u16 header length, then a Python dict literal padded
// with spaces and ended by a newline. NumPy always writes the dict in this exact form, so the
// record layout is checked by comparing text; only the event count varies.
const std::string kMagic("\x93NUMPY\x01\x00", 8);
const std::string kDictBegin =
    "{'descr': [('event_number', '<u8'), ('run_number', '<u4'), ('n_lep', '|u1'), "
    "('_reserved', '|V3'), ('met', '<f4'), "
    "('leptons', [('pt', '<f4'), ('eta', '<f4'), ('phi', '<f4'), ('e', '<f4'), "
    "('type', '|i1'), ('charge', '|i1'), ('_reserved', '|V2')], (4,))], "
    "'fortran_order': False, 'shape': (";
const std::string kDictEnd = ",), }";
constexpr std::size_t kPreambleSize = 10;  // magic + version + header length
constexpr std::size_t kHeaderSize = 384;   // whole header as NumPy pads it (a multiple of 64)
constexpr std::size_t kRecordSize = 100;

std::string npyDict(std::size_t nEvents) {
  return kDictBegin + std::to_string(nEvents) + kDictEnd;
}

}  // namespace

std::string encodeTruthPool(const std::vector<TruthEvent>& events) {
  ByteWriter w;
  std::string dict = npyDict(events.size());
  dict.resize(kHeaderSize - kPreambleSize - 1, ' ');
  dict += '\n';
  w.fixedString(kMagic, kMagic.size());
  w.u16(static_cast<std::uint16_t>(dict.size()));
  w.fixedString(dict, dict.size());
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
  if (bytes.compare(0, kMagic.size(), kMagic) != 0) {
    throw std::runtime_error("truth pool: not a .npy version 1.0 file");
  }
  ByteReader r(bytes);
  r.skip(kMagic.size());
  const std::size_t dictSize = r.u16();
  const std::size_t dictOffset = r.offset();
  r.skip(dictSize);

  std::string dict = bytes.substr(dictOffset, dictSize);
  dict.erase(dict.find_last_not_of(" \n") + 1);
  if (dict.compare(0, kDictBegin.size(), kDictBegin) != 0) {
    throw std::runtime_error("truth pool: unexpected record layout");
  }
  const std::size_t n = r.remaining() / kRecordSize;
  if (r.remaining() % kRecordSize != 0 || dict != npyDict(n)) {
    throw std::runtime_error("truth pool: size mismatch");
  }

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
