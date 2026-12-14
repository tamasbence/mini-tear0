// Little-endian encoding independent of host byte order.
#pragma once

#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>

namespace daq {

class ByteWriter {
 public:
  void u8(std::uint8_t v) { buf_.push_back(static_cast<char>(v)); }
  void i8(std::int8_t v) { u8(static_cast<std::uint8_t>(v)); }
  void u16(std::uint16_t v) { putLE(v, 2); }
  void u32(std::uint32_t v) { putLE(v, 4); }
  void u64(std::uint64_t v) { putLE(v, 8); }
  void f32(float v) {
    std::uint32_t bits;
    std::memcpy(&bits, &v, 4);
    u32(bits);
  }
  void zeros(std::size_t n) { buf_.append(n, '\0'); }
  // Fixed-width field, NUL-padded (truncated if too long).
  void fixedString(const std::string& s, std::size_t width) {
    const std::size_t n = s.size() < width ? s.size() : width;
    buf_.append(s, 0, n);
    zeros(width - n);
  }

  const std::string& data() const { return buf_; }
  void clear() { buf_.clear(); }

 private:
  void putLE(std::uint64_t v, int nBytes) {
    for (int i = 0; i < nBytes; ++i) buf_.push_back(static_cast<char>((v >> (8 * i)) & 0xff));
  }
  std::string buf_;
};

class ByteReader {
 public:
  ByteReader(const char* data, std::size_t size) : data_(data), size_(size) {}
  explicit ByteReader(const std::string& s) : ByteReader(s.data(), s.size()) {}

  std::uint8_t u8() { return static_cast<std::uint8_t>(take(1)[0]); }
  std::int8_t i8() { return static_cast<std::int8_t>(u8()); }
  std::uint16_t u16() { return static_cast<std::uint16_t>(getLE(2)); }
  std::uint32_t u32() { return static_cast<std::uint32_t>(getLE(4)); }
  std::uint64_t u64() { return getLE(8); }
  float f32() {
    const std::uint32_t bits = u32();
    float v;
    std::memcpy(&v, &bits, 4);
    return v;
  }
  void skip(std::size_t n) { take(n); }
  std::string fixedString(std::size_t width) {
    const char* p = take(width);
    return std::string(p, strnlen(p, width));
  }

  std::size_t offset() const { return pos_; }
  std::size_t remaining() const { return size_ - pos_; }

 private:
  const char* take(std::size_t n) {
    if (n > remaining()) throw std::runtime_error("unexpected end of data");
    const char* p = data_ + pos_;
    pos_ += n;
    return p;
  }
  std::uint64_t getLE(int nBytes) {
    const char* p = take(static_cast<std::size_t>(nBytes));
    std::uint64_t v = 0;
    for (int i = 0; i < nBytes; ++i) {
      v |= static_cast<std::uint64_t>(static_cast<unsigned char>(p[i])) << (8 * i);
    }
    return v;
  }
  const char* data_;
  std::size_t size_;
  std::size_t pos_ = 0;
};

}  // namespace daq
