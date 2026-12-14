#include <gtest/gtest.h>

#include "raw_format.hpp"

using namespace daq;

namespace {

RawEvent sampleEvent() {
  RawEvent ev;
  ev.eventNumber = 123456789012ULL;
  ev.tracker = {{0, 1, 0.05f, 0.001f, 0.02f}, {9, 0, -0.7f, 0.7f, -3.0f}};
  ev.calo = {{10, 20, 12.5f}, {99, 127, 0.01f}};
  ev.muon = {{2, 1, 9.0f, 4.0f, 1.0f}};
  return ev;
}

std::string encodeBlock(const RawBlock& block) {
  std::string out = encodeBlockHeader(block.header);
  for (const auto& ev : block.events) out += encodeEvent(ev);
  return out + encodeTrailer(block.header.nEvents);
}

}  // namespace

TEST(RawFormat, HeaderLayout) {
  const std::string h = encodeBlockHeader({7, 3, 2000, 20, 0x1122334455667788ULL, "0.1.0"});
  ASSERT_EQ(h.size(), kBlockHeaderSize);
  EXPECT_EQ(h.substr(0, 8), "T0RAW001");
  EXPECT_EQ(static_cast<unsigned char>(h[12]), 7);   // run, little-endian
  EXPECT_EQ(static_cast<unsigned char>(h[16]), 3);   // lb
  EXPECT_EQ(static_cast<unsigned char>(h[32]), 0x88);  // hash LSB first
  EXPECT_EQ(h.substr(40, 5), "0.1.0");
  EXPECT_EQ(h[45], '\0');
}

TEST(RawFormat, EventSizeMatchesLayout) {
  const RawEvent ev = sampleEvent();
  EXPECT_EQ(encodeEvent(ev).size(), 24u + 2 * 16 + 2 * 8 + 1 * 16);
  EXPECT_EQ(encodedEventSize(ev), encodeEvent(ev).size());
  EXPECT_EQ(encodeTrailer(5).size(), kTrailerSize);
}

TEST(RawFormat, BlockRoundTrip) {
  RawBlock block;
  block.header = {42, 7, 2, 20, 0xdeadbeefULL, "1.2.3"};
  block.events = {sampleEvent(), RawEvent{}};
  const RawBlock decoded = decodeBlock(encodeBlock(block));
  EXPECT_EQ(decoded.header.run, 42u);
  EXPECT_EQ(decoded.header.lb, 7u);
  EXPECT_EQ(decoded.header.lbsInRun, 20u);
  EXPECT_EQ(decoded.header.detectorHash, 0xdeadbeefULL);
  EXPECT_EQ(decoded.header.emulatorVersion, "1.2.3");
  ASSERT_EQ(decoded.events.size(), 2u);
  const auto& ev = decoded.events[0];
  EXPECT_EQ(ev.eventNumber, 123456789012ULL);
  ASSERT_EQ(ev.tracker.size(), 2u);
  EXPECT_EQ(ev.tracker[1].layer, 9);
  EXPECT_FLOAT_EQ(ev.tracker[1].z, -3.0f);
  ASSERT_EQ(ev.calo.size(), 2u);
  EXPECT_EQ(ev.calo[1].iphi, 127);
  EXPECT_FLOAT_EQ(ev.calo[0].energy, 12.5f);
  ASSERT_EQ(ev.muon.size(), 1u);
  EXPECT_EQ(ev.muon[0].station, 2);
  EXPECT_TRUE(decoded.events[1].tracker.empty());
}

TEST(RawFormat, DetectsTruncationAndBadTrailer) {
  RawBlock block;
  block.header = {1, 1, 1, 1, 0, "x"};
  block.events = {sampleEvent()};
  const std::string bytes = encodeBlock(block);
  EXPECT_THROW(decodeBlock(bytes.substr(0, bytes.size() - 1)), std::runtime_error);
  std::string badTrailer = bytes;
  badTrailer[bytes.size() - 16] = 'X';
  EXPECT_THROW(decodeBlock(badTrailer), std::runtime_error);
  EXPECT_THROW(decodeBlock(bytes + "junk"), std::runtime_error);
}

TEST(RawFormat, FileName) {
  EXPECT_EQ(blockFileName(1, 1), "run000001_lb0001.raw");
  EXPECT_EQ(blockFileName(284500, 20), "run284500_lb0020.raw");
}
