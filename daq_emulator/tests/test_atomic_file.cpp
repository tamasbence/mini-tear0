#include <gtest/gtest.h>

#include <unistd.h>

#include "atomic_file.hpp"
#include "config.hpp"
#include "test_helpers.hpp"

using namespace daq;

namespace {
bool exists(const std::string& p) { return ::access(p.c_str(), F_OK) == 0; }
}  // namespace

TEST(AtomicFile, FinalFileAppearsOnlyAfterCommit) {
  test::TempDir dir;
  const std::string path = dir.path() + "/block.raw";
  AtomicFile f(path);
  f.write("hello ");
  f.write("world");
  EXPECT_FALSE(exists(path));
  EXPECT_TRUE(exists(path + ".tmp"));
  f.commit();
  EXPECT_TRUE(exists(path));
  EXPECT_FALSE(exists(path + ".tmp"));
  EXPECT_EQ(readFile(path), "hello world");
  EXPECT_EQ(f.bytesWritten(), 11u);
}

TEST(AtomicFile, AbandonedWriteLeavesNothing) {
  test::TempDir dir;
  const std::string path = dir.path() + "/block.raw";
  {
    AtomicFile f(path);
    f.write("partial");
  }
  EXPECT_FALSE(exists(path));
  EXPECT_FALSE(exists(path + ".tmp"));
}

TEST(AtomicFile, CommitReplacesExistingFile) {
  test::TempDir dir;
  const std::string path = dir.path() + "/block.raw";
  {
    AtomicFile f(path);
    f.write("old");
    f.commit();
  }
  AtomicFile f(path);
  f.write("new");
  EXPECT_EQ(readFile(path), "old");
  f.commit();
  EXPECT_EQ(readFile(path), "new");
}

TEST(AtomicFile, MisuseThrows) {
  test::TempDir dir;
  AtomicFile f(dir.path() + "/x");
  f.commit();
  EXPECT_THROW(f.write("late"), std::logic_error);
  EXPECT_THROW(f.commit(), std::logic_error);
  EXPECT_THROW(AtomicFile(dir.path() + "/no/such/dir/file"), std::runtime_error);
}
