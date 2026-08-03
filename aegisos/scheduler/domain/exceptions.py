"""
Scheduler domain exceptions.

All business-rule violations within the Scheduler bounded context
are represented as typed exceptions defined here. These are caught
at the Application or Presentation layer and mapped to appropriate
API error responses.
"""


class SchedulerError(Exception):
    """Base class for all Scheduler domain errors."""


class TaskNotFoundError(SchedulerError):
    """Raised when a requested task does not exist in the scheduler."""

    def __init__(self, task_id: str) -> None:
        super().__init__(f"Task '{task_id}' not found.")
        self.task_id = task_id


class TaskAlreadyExistsError(SchedulerError):
    """Raised when a task with the same ID is submitted more than once."""

    def __init__(self, task_id: str) -> None:
        super().__init__(f"Task '{task_id}' already exists.")
        self.task_id = task_id


class QueueFullError(SchedulerError):
    """Raised when the scheduler queue has reached its capacity limit."""

    def __init__(self, capacity: int) -> None:
        super().__init__(f"Scheduler queue is full (capacity={capacity}).")
        self.capacity = capacity


class InvalidTaskTransitionError(SchedulerError):
    """Raised when an illegal state transition is attempted on a task."""

    def __init__(self, task_id: str, from_status: str, to_status: str) -> None:
        super().__init__(
            f"Invalid transition for task '{task_id}': {from_status} -> {to_status}."
        )
        self.task_id = task_id
        self.from_status = from_status
        self.to_status = to_status


class UnsupportedAlgorithmError(SchedulerError):
    """Raised when an unrecognized scheduling algorithm is requested."""

    def __init__(self, algorithm: str) -> None:
        super().__init__(f"Unsupported scheduling algorithm: '{algorithm}'.")
        self.algorithm = algorithm
