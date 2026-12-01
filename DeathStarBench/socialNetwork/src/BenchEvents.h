#ifndef SOCIAL_NETWORK_BENCH_EVENTS_H
#define SOCIAL_NETWORK_BENCH_EVENTS_H
#include <chrono>
#include <cstdlib>
#include <cstdio>
#include <fcntl.h>
#include <unistd.h>
#include <time.h>
#include <map>
#include <string>
namespace social_network {
inline long long BenchNow() {
  return std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::system_clock::now().time_since_epoch()).count();
}
inline long long BenchCpu() {
  timespec ts;
  clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts);
  return ts.tv_sec * 1000000LL + ts.tv_nsec / 1000;
}
class BenchScope {
 public:
  std::string id;
  explicit BenchScope(const std::map<std::string,std::string>& carrier, const char* name)
      : id(carrier.count("bench-id") ? carrier.at("bench-id") : ""), name_(name), begin_(BenchNow()), cpu_(BenchCpu()), ended_(false) {}
  void Finish() {
    if (ended_) return;
    ended_ = true;
    if (id.empty()) return;
    static int fd = [] { const char* p = std::getenv("BENCH_METRICS_FILE"); return p ? open(p, O_CREAT | O_WRONLY | O_APPEND, 0666) : -1; }();
    if (fd < 0) return;
    char line[512];
    int n = snprintf(line, sizeof(line), "%s,%s,%lld,%lld,%lld\n", id.c_str(), name_, begin_, BenchNow(), BenchCpu()-cpu_);
    if (n > 0 && n < static_cast<int>(sizeof(line))) { ssize_t ignored = write(fd, line, n); (void)ignored; }
  }
  ~BenchScope() { Finish(); }
 private:
  const char* name_;
  long long begin_, cpu_;
  bool ended_;
};
}
#endif
