// Raw lumi-block format (formats/FORMAT.md §2).
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "raw_event.hpp"

namespace daq {

struct BlockHeader {
  std::uint32_t run = 0;
  std::uint32_t lb = 0;
  std::uint32_t nEvents = 0;
  std::uint32_t lbsInRun = 0;
  std::uint64_t detectorHash = 0;
  std::string emulatorVersion;
};

struct RawBlock {
  BlockHeader header;
  std::vector<RawEvent> events;
};

constexpr std::size_t kBlockHeaderSize = 56;
constexpr std::size_t kEventHeaderSize = 24;
constexpr std::size_t kTrackerHitSize = 16;
constexpr std::size_t kCaloCellSize = 8;
constexpr std::size_t kMuonHitSize = 16;
constexpr std::size_t kTrailerSize = 16;

std::string encodeBlockHeader(const BlockHeader& h);
std::string encodeEvent(const RawEvent& ev);
std::string encodeTrailer(std::uint32_t nEvents);
std::size_t encodedEventSize(const RawEvent& ev);

// Full decode, used by tests and tools; the pipeline decodes in Python.
RawBlock decodeBlock(const std::string& bytes);

// "run000001_lb0001.raw"
std::string blockFileName(std::uint32_t run, std::uint32_t lb);

}  // namespace daq
