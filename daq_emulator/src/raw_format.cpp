#include "raw_format.hpp"

#include <cstdio>
#include <stdexcept>

#include "bytes.hpp"

namespace daq {
namespace {

constexpr char kMagic[] = "T0RAW001";
constexpr char kTrailerMagic[] = "T0RAWEND";
constexpr std::uint32_t kVersion = 1;

}  // namespace

std::string encodeBlockHeader(const BlockHeader& h) {
  ByteWriter w;
  w.fixedString(kMagic, 8);
  w.u32(kVersion);
  w.u32(h.run);
  w.u32(h.lb);
  w.u32(h.nEvents);
  w.u32(h.lbsInRun);
  w.u32(0);
  w.u64(h.detectorHash);
  w.fixedString(h.emulatorVersion, 16);
  return w.data();
}

std::string encodeEvent(const RawEvent& ev) {
  ByteWriter w;
  w.u64(ev.eventNumber);
  w.u32(static_cast<std::uint32_t>(ev.tracker.size()));
  w.u32(static_cast<std::uint32_t>(ev.calo.size()));
  w.u32(static_cast<std::uint32_t>(ev.muon.size()));
  w.u32(0);
  for (const auto& h : ev.tracker) {
    w.u8(h.layer);
    w.u8(h.label);
    w.u16(0);
    w.f32(h.x);
    w.f32(h.y);
    w.f32(h.z);
  }
  for (const auto& c : ev.calo) {
    w.u16(c.ieta);
    w.u16(c.iphi);
    w.f32(c.energy);
  }
  for (const auto& h : ev.muon) {
    w.u8(h.station);
    w.u8(h.label);
    w.u16(0);
    w.f32(h.x);
    w.f32(h.y);
    w.f32(h.z);
  }
  return w.data();
}

std::string encodeTrailer(std::uint32_t nEvents) {
  ByteWriter w;
  w.fixedString(kTrailerMagic, 8);
  w.u32(nEvents);
  w.u32(0);
  return w.data();
}

std::size_t encodedEventSize(const RawEvent& ev) {
  return kEventHeaderSize + ev.tracker.size() * kTrackerHitSize + ev.calo.size() * kCaloCellSize +
         ev.muon.size() * kMuonHitSize;
}

RawBlock decodeBlock(const std::string& bytes) {
  ByteReader r(bytes);
  RawBlock block;
  if (r.fixedString(8) != kMagic) throw std::runtime_error("raw block: bad magic");
  if (r.u32() != kVersion) throw std::runtime_error("raw block: unsupported version");
  auto& h = block.header;
  h.run = r.u32();
  h.lb = r.u32();
  h.nEvents = r.u32();
  h.lbsInRun = r.u32();
  r.skip(4);
  h.detectorHash = r.u64();
  h.emulatorVersion = r.fixedString(16);

  block.events.resize(h.nEvents);
  for (auto& ev : block.events) {
    ev.eventNumber = r.u64();
    ev.tracker.resize(r.u32());
    ev.calo.resize(r.u32());
    ev.muon.resize(r.u32());
    r.skip(4);
    for (auto& t : ev.tracker) {
      t.layer = r.u8();
      t.label = r.u8();
      r.skip(2);
      t.x = r.f32();
      t.y = r.f32();
      t.z = r.f32();
    }
    for (auto& c : ev.calo) {
      c.ieta = r.u16();
      c.iphi = r.u16();
      c.energy = r.f32();
    }
    for (auto& m : ev.muon) {
      m.station = r.u8();
      m.label = r.u8();
      r.skip(2);
      m.x = r.f32();
      m.y = r.f32();
      m.z = r.f32();
    }
  }
  if (r.fixedString(8) != kTrailerMagic) throw std::runtime_error("raw block: bad trailer");
  if (r.u32() != h.nEvents) throw std::runtime_error("raw block: trailer event count mismatch");
  r.skip(4);
  if (r.remaining() != 0) throw std::runtime_error("raw block: trailing bytes");
  return block;
}

std::string blockFileName(std::uint32_t run, std::uint32_t lb) {
  char name[64];
  std::snprintf(name, sizeof(name), "run%06u_lb%04u.raw", run, lb);
  return name;
}

}  // namespace daq
