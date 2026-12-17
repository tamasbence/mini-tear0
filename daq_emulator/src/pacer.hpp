// Token-bucket pacing of event emission. The clock and sleep functions are
// injectable so tests can run against a fake clock.
#pragma once

#include <algorithm>
#include <chrono>
#include <functional>
#include <thread>

namespace daq {

class Pacer {
 public:
  using NowFn = std::function<double()>;        // seconds, monotonic
  using SleepFn = std::function<void(double)>;  // seconds

  static double steadyNow() {
    using namespace std::chrono;
    return duration<double>(steady_clock::now().time_since_epoch()).count();
  }
  static void realSleep(double seconds) {
    std::this_thread::sleep_for(std::chrono::duration<double>(seconds));
  }

  // rate <= 0 disables pacing. burst = bucket capacity in events.
  explicit Pacer(double rate, double burst = 1.0, NowFn now = steadyNow, SleepFn sleep = realSleep)
      : rate_(rate),
        burst_(std::max(1.0, burst)),
        tokens_(std::max(1.0, burst)),
        now_(std::move(now)),
        sleep_(std::move(sleep)),
        last_(now_()) {}

  // Blocks until one event may be emitted.
  void acquire() {
    if (rate_ <= 0) return;
    refill();
    if (tokens_ < 1.0) {
      sleep_((1.0 - tokens_) / rate_);
      refill();
    }
    tokens_ = std::max(0.0, tokens_ - 1.0);
  }

  double rate() const { return rate_; }

 private:
  void refill() {
    const double t = now_();
    tokens_ = std::min(burst_, tokens_ + (t - last_) * rate_);
    last_ = t;
  }

  double rate_;
  double burst_;
  double tokens_;
  NowFn now_;
  SleepFn sleep_;
  double last_;
};

}  // namespace daq
