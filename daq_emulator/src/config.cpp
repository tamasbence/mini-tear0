#include "config.hpp"

#include <fstream>
#include <sstream>
#include <stdexcept>

namespace daq {
namespace {

std::string trim(const std::string& s) {
  const auto first = s.find_first_not_of(" \t\r\n");
  if (first == std::string::npos) return "";
  const auto last = s.find_last_not_of(" \t\r\n");
  return s.substr(first, last - first + 1);
}

std::string stripComment(const std::string& line) {
  const auto pos = line.find('#');
  return pos == std::string::npos ? line : line.substr(0, pos);
}

double toDouble(const std::string& key, const std::string& value) {
  try {
    std::size_t used = 0;
    const double v = std::stod(value, &used);
    if (used != value.size()) throw std::invalid_argument("trailing characters");
    return v;
  } catch (const std::exception&) {
    throw std::runtime_error("config key '" + key + "': not a number: '" + value + "'");
  }
}

}  // namespace

KeyValueConfig KeyValueConfig::parse(const std::string& text) {
  KeyValueConfig cfg;
  std::istringstream in(text);
  std::string raw;
  int lineNo = 0;
  while (std::getline(in, raw)) {
    ++lineNo;
    const std::string line = trim(stripComment(raw));
    if (line.empty()) continue;
    const auto sep = line.find_first_of(":=");
    if (sep == std::string::npos) {
      throw std::runtime_error("config line " + std::to_string(lineNo) + ": expected 'key: value'");
    }
    const std::string key = trim(line.substr(0, sep));
    const std::string value = trim(line.substr(sep + 1));
    if (key.empty()) {
      throw std::runtime_error("config line " + std::to_string(lineNo) + ": empty key");
    }
    cfg.entries_[key] = value;
  }
  return cfg;
}

KeyValueConfig KeyValueConfig::load(const std::string& path) { return parse(readFile(path)); }

bool KeyValueConfig::has(const std::string& key) const { return entries_.count(key) > 0; }

const std::string& KeyValueConfig::getString(const std::string& key) const {
  const auto it = entries_.find(key);
  if (it == entries_.end()) throw std::runtime_error("missing config key '" + key + "'");
  return it->second;
}

double KeyValueConfig::getDouble(const std::string& key) const {
  return toDouble(key, getString(key));
}

long KeyValueConfig::getInt(const std::string& key) const {
  const double v = getDouble(key);
  if (v != static_cast<double>(static_cast<long>(v))) {
    throw std::runtime_error("config key '" + key + "': not an integer");
  }
  return static_cast<long>(v);
}

std::vector<double> KeyValueConfig::getDoubleList(const std::string& key) const {
  const std::string& value = getString(key);
  if (value.size() < 2 || value.front() != '[' || value.back() != ']') {
    throw std::runtime_error("config key '" + key + "': expected an inline list [a, b, ...]");
  }
  std::vector<double> out;
  std::istringstream items(value.substr(1, value.size() - 2));
  std::string item;
  while (std::getline(items, item, ',')) {
    const std::string t = trim(item);
    if (!t.empty()) out.push_back(toDouble(key, t));
  }
  return out;
}

std::string readFile(const std::string& path) {
  std::ifstream in(path, std::ios::binary);
  if (!in) throw std::runtime_error("cannot open '" + path + "'");
  std::ostringstream ss;
  ss << in.rdbuf();
  return ss.str();
}

std::uint64_t fnv1a64(const std::string& bytes) {
  std::uint64_t hash = 0xcbf29ce484222325ULL;
  for (const unsigned char c : bytes) {
    hash ^= c;
    hash *= 0x100000001b3ULL;
  }
  return hash;
}

}  // namespace daq
