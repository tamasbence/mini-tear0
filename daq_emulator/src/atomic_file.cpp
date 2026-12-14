#include "atomic_file.hpp"

#include <unistd.h>

#include <cerrno>
#include <cstring>
#include <stdexcept>

namespace daq {
namespace {

std::runtime_error ioError(const std::string& what, const std::string& path) {
  return std::runtime_error(what + " '" + path + "': " + std::strerror(errno));
}

}  // namespace

AtomicFile::AtomicFile(std::string finalPath)
    : finalPath_(std::move(finalPath)), tmpPath_(finalPath_ + ".tmp") {
  file_ = std::fopen(tmpPath_.c_str(), "wb");
  if (!file_) throw ioError("cannot create", tmpPath_);
}

AtomicFile::~AtomicFile() {
  if (file_) {
    std::fclose(file_);
    std::remove(tmpPath_.c_str());
  }
}

void AtomicFile::write(const std::string& bytes) {
  if (!file_) throw std::logic_error("AtomicFile: write after commit");
  if (std::fwrite(bytes.data(), 1, bytes.size(), file_) != bytes.size()) {
    throw ioError("write failed", tmpPath_);
  }
  bytesWritten_ += bytes.size();
}

void AtomicFile::commit() {
  if (!file_) throw std::logic_error("AtomicFile: double commit");
  if (std::fflush(file_) != 0 || ::fsync(fileno(file_)) != 0) throw ioError("fsync failed", tmpPath_);
  if (std::fclose(file_) != 0) {
    file_ = nullptr;
    throw ioError("close failed", tmpPath_);
  }
  file_ = nullptr;
  if (std::rename(tmpPath_.c_str(), finalPath_.c_str()) != 0) throw ioError("rename failed", tmpPath_);
}

}  // namespace daq
