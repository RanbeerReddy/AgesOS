#include <cerrno>
#include <csignal>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <poll.h>
#include <string>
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

double timespec_diff_seconds(const timespec& start, const timespec& end) {
    return static_cast<double>(end.tv_sec - start.tv_sec) +
           static_cast<double>(end.tv_nsec - start.tv_nsec) / 1'000'000'000.0;
}

void write_all(int fd, const char* data, size_t len) {
    while (len > 0) {
        ssize_t n = write(fd, data, len);
        if (n < 0) {
            if (errno == EINTR) continue;
            break;
        }
        data += n;
        len -= static_cast<size_t>(n);
    }
}

void flush_child_stderr_line(std::string& line) {
    static const char kPrefix[] = "child: ";
    write_all(STDERR_FILENO, kPrefix, sizeof(kPrefix) - 1);
    write_all(STDERR_FILENO, line.data(), line.size());
    line.clear();
}

}  // namespace

int main() {
    std::signal(SIGTERM, forward_signal);
    std::signal(SIGINT, forward_signal);

    int out_pipe[2]{-1, -1};
    int err_pipe[2]{-1, -1};
    if (pipe(out_pipe) != 0 || pipe(err_pipe) != 0) {
        std::fprintf(stderr, "[supervisor] pipe failed: %s\n", std::strerror(errno));
        return 1;
    }

    timespec t_start{};
    bool has_start = (clock_gettime(CLOCK_MONOTONIC, &t_start) == 0);

    pid_t pid = fork();
    if (pid < 0) {
        std::fprintf(stderr, "[supervisor] fork failed: %s\n", std::strerror(errno));
        return 1;
    }

    if (pid == 0) {
        // Redirect child stdout/stderr to supervisor-controlled pipes so the child
        // can never write directly to the supervisor's reporting channel.
        if (dup2(out_pipe[1], STDOUT_FILENO) < 0 || dup2(err_pipe[1], STDERR_FILENO) < 0) {
            _exit(126);
        }
        close(out_pipe[0]);
        close(out_pipe[1]);
        close(err_pipe[0]);
        close(err_pipe[1]);

        char python[] = "/usr/local/bin/python3";
        char flag_i[] = "-I";
        char flag_b[] = "-B";
        char dash[] = "-";
        char* const argv[] = {python, flag_i, flag_b, dash, nullptr};
        execv(python, argv);
        const char msg[] = "execv failed\n";
        write_all(STDERR_FILENO, msg, sizeof(msg) - 1);
        _exit(127);
    }

    close(out_pipe[1]);
    close(err_pipe[1]);
    g_child_pid = pid;

    pollfd fds[2];
    fds[0] = {out_pipe[0], POLLIN, 0};
    fds[1] = {err_pipe[0], POLLIN, 0};
    int open_fds = 2;
    char buf[4096];
    std::string err_line;

    while (open_fds > 0) {
        int rc = poll(fds, 2, -1);
        if (rc < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (fds[0].fd >= 0 && (fds[0].revents & (POLLIN | POLLHUP | POLLERR))) {
            ssize_t n = read(fds[0].fd, buf, sizeof(buf));
            if (n > 0) {
                write_all(STDOUT_FILENO, buf, static_cast<size_t>(n));
            } else {
                close(fds[0].fd);
                fds[0].fd = -1;
                --open_fds;
            }
        }
        if (fds[1].fd >= 0 && (fds[1].revents & (POLLIN | POLLHUP | POLLERR))) {
            ssize_t n = read(fds[1].fd, buf, sizeof(buf));
            if (n > 0) {
                for (ssize_t i = 0; i < n; ++i) {
                    err_line.push_back(buf[i]);
                    if (buf[i] == '\n') {
                        flush_child_stderr_line(err_line);
                    }
                }
            } else {
                if (!err_line.empty()) {
                    flush_child_stderr_line(err_line);
                    write_all(STDERR_FILENO, "\n", 1);
                }
                close(fds[1].fd);
                fds[1].fd = -1;
                --open_fds;
            }
        }
    }

    int status = 0;
    struct rusage usage{};
    pid_t waited = -1;
    while (true) {
        waited = wait4(pid, &status, 0, &usage);
        if (waited == -1 && errno == EINTR) continue;
        break;
    }

    timespec t_end{};
    bool has_end = (clock_gettime(CLOCK_MONOTONIC, &t_end) == 0);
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

    double wall_s = (has_start && has_end) ? timespec_diff_seconds(t_start, t_end) : -1.0;
    std::fprintf(
        stderr,
        "[supervisor] exit_code=%d signal=%d wall_s=%.6f user_cpu_s=%.6f sys_cpu_s=%.6f max_rss_kb=%ld\n",
        exit_code,
        term_signal,
        wall_s,
        timeval_to_seconds(usage.ru_utime),
        timeval_to_seconds(usage.ru_stime),
        usage.ru_maxrss
    );
    return exit_code;
}
