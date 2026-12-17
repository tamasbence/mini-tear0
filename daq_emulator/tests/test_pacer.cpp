#include <gtest/gtest.h>

#include "pacer.hpp"

using namespace daq;

namespace {

// Fake monotonic clock: sleeping advances time instantly.
struct FakeClock {
  double now = 1000.0;
  double slept = 0.0;
  Pacer::NowFn nowFn() {
    return [this] { return now; };
  }
  Pacer::SleepFn sleepFn() {
    return [this](double s) {
      now += s;
      slept += s;
    };
  }
};

}  // namespace

TEST(Pacer, EmitsAtConfiguredRate) {
  FakeClock clock;
  Pacer pacer(200.0, 1.0, clock.nowFn(), clock.sleepFn());
  const double start = clock.now;
  for (int i = 0; i < 1001; ++i) pacer.acquire();
  // First event uses the initial token; 1000 more take 5 s at 200 ev/s.
  EXPECT_NEAR(clock.now - start, 5.0, 1e-6);
}

TEST(Pacer, BurstAllowsImmediateEvents) {
  FakeClock clock;
  Pacer pacer(10.0, 5.0, clock.nowFn(), clock.sleepFn());
  for (int i = 0; i < 5; ++i) pacer.acquire();
  EXPECT_DOUBLE_EQ(clock.slept, 0.0);
  pacer.acquire();
  EXPECT_NEAR(clock.slept, 0.1, 1e-9);
}

TEST(Pacer, IdleTimeRefillsOnlyUpToBurst) {
  FakeClock clock;
  Pacer pacer(10.0, 3.0, clock.nowFn(), clock.sleepFn());
  for (int i = 0; i < 3; ++i) pacer.acquire();
  clock.now += 100.0;  // long idle period
  for (int i = 0; i < 3; ++i) pacer.acquire();
  EXPECT_DOUBLE_EQ(clock.slept, 0.0);
  pacer.acquire();
  EXPECT_NEAR(clock.slept, 0.1, 1e-9);
}

TEST(Pacer, ZeroRateNeverSleeps) {
  FakeClock clock;
  Pacer pacer(0.0, 1.0, clock.nowFn(), clock.sleepFn());
  for (int i = 0; i < 100000; ++i) pacer.acquire();
  EXPECT_DOUBLE_EQ(clock.slept, 0.0);
}

TEST(Pacer, RealClockNeverRunsAhead) {
  // Precision is covered by the fake-clock tests; with the real clock only the lower
  // bound is load-independent (a busy machine can only make us slower).
  Pacer pacer(500.0, 1.0);
  const double start = Pacer::steadyNow();
  for (int i = 0; i < 101; ++i) pacer.acquire();
  const double elapsed = Pacer::steadyNow() - start;
  EXPECT_GE(elapsed, 0.199);
  EXPECT_LT(elapsed, 2.0);
}
