#include <cerrno>
#include <csignal>
#include <cstdio>
#include <cstring>
#include <sys/resource.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {

volatile sig_atomic_t g_child_pid = -1;

void forward_signal(int sig) {
    pid_t pid = static_cast<pid_t>(g_child_pid);
    if (pid > 0) {
        kill(pid, sig);
    }
}

double timeval_to_seconds(const timeval& tv) {
    return static_cast<double>(tv.tv_sec) + static_cast<double>(tv.tv_usec) / 1'000'000.0;
}

}  // namespace

int main() {
    std::signal(SIGTERM, forward_signal);
    std::signal(SIGINT, forward_signal);

    pid_t pid = fork();
    if (pid < 0) {
        std::fprintf(stderr, "[supervisor] fork failed: %s\n", std::strerror(errno));
        return 1;
    }

    if (pid == 0) {
        char python[] = "/usr/local/bin/python3";
        char flag_i[] = "-I";
        char flag_b[] = "-B";
        char dash[] = "-";
        char* const argv[] = {python, flag_i, flag_b, dash, nullptr};
        execv(python, argv);
        std::fprintf(stderr, "[supervisor] execv failed: %s\n", std::strerror(errno));
        _exit(127);
    }

    g_child_pid = pid;

    int status = 0;
    struct rusage usage{};
    pid_t waited = -1;
    while (true) {
        waited = wait4(pid, &status, 0, &usage);
        if (waited == -1 && errno == EINTR) {
            continue;
        }
        break;
    }

    g_child_pid = -1;

    if (waited == -1) {
        std::fprintf(stderr, "[supervisor] wait4 failed: %s\n", std::strerror(errno));
        return 1;
    }

    int exit_code = 1;
    int term_signal = 0;
    if (WIFEXITED(status)) {
        exit_code = WEXITSTATUS(status);
    } else if (WIFSIGNALED(status)) {
        term_signal = WTERMSIG(status);
        exit_code = 128 + term_signal;
    }

    std::fprintf(
        stderr,
        "[supervisor] exit_code=%d signal=%d user_cpu_s=%.6f sys_cpu_s=%.6f max_rss_kb=%ld\n",
        exit_code,
        term_signal,
        timeval_to_seconds(usage.ru_utime),
        timeval_to_seconds(usage.ru_stime),
        usage.ru_maxrss
    );
    return exit_code;
}
