// Minimal key/value configuration: the flat YAML subset used by detector.yaml
// (`key: value`, inline lists `[a, b]`) and `key = value` files such as emulator.conf.
#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace daq {

class KeyValueConfig {
 public:
  static KeyValueConfig parse(const std::string& text);
  static KeyValueConfig load(const std::string& path);

  bool has(const std::string& key) const;
  const std::string& getString(const std::string& key) const;
  double getDouble(const std::string& key) const;
  long getInt(const std::string& key) const;
  std::vector<double> getDoubleList(const std::string& key) const;
  const std::map<std::string, std::string>& entries() const { return entries_; }

 private:
  std::map<std::string, std::string> entries_;
};

std::string readFile(const std::string& path);

// FNV-1a 64-bit hash; identical implementation in services/common/detector.py.
std::uint64_t fnv1a64(const std::string& bytes);

}  // namespace daq
