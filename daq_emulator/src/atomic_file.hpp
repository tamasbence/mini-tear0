// Write-then-rename file: readers only ever see complete files.
// Data goes to "<path>.tmp"; commit() flushes, fsyncs and renames it to <path>.
// Destroying an uncommitted AtomicFile removes the temporary file.
#pragma once

#include <cstdio>
#include <string>

namespace daq {

class AtomicFile {
 public:
  explicit AtomicFile(std::string finalPath);
  ~AtomicFile();
  AtomicFile(const AtomicFile&) = delete;
  AtomicFile& operator=(const AtomicFile&) = delete;

  void write(const std::string& bytes);
  void commit();

  std::size_t bytesWritten() const { return bytesWritten_; }
  const std::string& tmpPath() const { return tmpPath_; }

 private:
  std::string finalPath_;
  std::string tmpPath_;
  std::FILE* file_ = nullptr;
  std::size_t bytesWritten_ = 0;
};

}  // namespace daq
