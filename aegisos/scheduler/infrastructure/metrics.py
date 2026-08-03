"""
Scheduler Prometheus metrics implementation.

Records key scheduler telemetry:
- tasks_queued_total      (counter)   — tasks submitted per algorithm
- tasks_completed_total   (counter)   — tasks completed successfully
- tasks_failed_total      (counter)   — tasks that terminated with error
- task_duration_ms        (histogram) — execution time distribution
- scheduler_queue_size    (gauge)     — current queue depth
"""

from __future__ import annotations

try:
    from prometheus_client import Counter, Gauge, Histogram
    _PROMETHEUS_AVAILABLE = True
except ImportError:
    _PROMETHEUS_AVAILABLE = False

from aegisos.scheduler.application.interfaces import IMetricsRecorder


class _NoOpMetrics(IMetricsRecorder):
    """
    No-op metrics recorder used when prometheus_client is not installed.
    All operations are silently ignored, keeping the application functional.
    """

    def record_task_queued(self, algorithm: str) -> None:
        pass

    def record_task_completed(self, algorithm: str, duration_ms: float) -> None:
        pass

    def record_task_failed(self, algorithm: str) -> None:
        pass

    def set_queue_size(self, size: int) -> None:
        pass


class PrometheusMetrics(IMetricsRecorder):
    """
    Prometheus-backed metrics recorder for the Scheduler subsystem.

    Uses the prometheus_client library to expose runtime telemetry
    on the /metrics endpoint.
    """

    def __init__(self) -> None:
        self._tasks_queued = Counter(
            "aegisos_scheduler_tasks_queued_total",
            "Total number of tasks submitted to the scheduler",
            ["algorithm"],
        )
        self._tasks_completed = Counter(
            "aegisos_scheduler_tasks_completed_total",
            "Total number of tasks completed successfully",
            ["algorithm"],
        )
        self._tasks_failed = Counter(
            "aegisos_scheduler_tasks_failed_total",
            "Total number of tasks that terminated with an error",
            ["algorithm"],
        )
        self._task_duration = Histogram(
            "aegisos_scheduler_task_duration_ms",
            "Task execution duration in milliseconds",
            ["algorithm"],
            buckets=[10, 50, 100, 250, 500, 1000, 5000, 10000],
        )
        self._queue_size = Gauge(
            "aegisos_scheduler_queue_size",
            "Current number of pending tasks in the scheduler queue",
        )

    def record_task_queued(self, algorithm: str) -> None:
        self._tasks_queued.labels(algorithm=algorithm).inc()

    def record_task_completed(self, algorithm: str, duration_ms: float) -> None:
        self._tasks_completed.labels(algorithm=algorithm).inc()
        self._task_duration.labels(algorithm=algorithm).observe(duration_ms)

    def record_task_failed(self, algorithm: str) -> None:
        self._tasks_failed.labels(algorithm=algorithm).inc()

    def set_queue_size(self, size: int) -> None:
        self._queue_size.set(size)


def create_metrics() -> IMetricsRecorder:
    """
    Factory function that returns a PrometheusMetrics instance if
    prometheus_client is installed, otherwise a silent no-op recorder.
    """
    if _PROMETHEUS_AVAILABLE:
        return PrometheusMetrics()
    return _NoOpMetrics()
