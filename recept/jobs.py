"""Long steps run in a background thread, one at a time per project, so pages stay responsive."""

import threading
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Job:
    step: str
    status: str = "running"  # running, done, error
    message: str = ""
    started: datetime = field(default_factory=datetime.now)
    finished: datetime | None = None

    @property
    def running(self) -> bool:
        return self.status == "running"


def describe(error: BaseException) -> str:
    return getattr(error, "message", None) or str(error) or type(error).__name__


class Jobs:
    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}

    def start(self, key: str, step: str, fn) -> bool:
        """Start fn in a thread. Returns False if this project already has a job running."""
        with self._lock:
            current = self._jobs.get(key)
            if current and current.running:
                return False
            job = self._jobs[key] = Job(step)

        def work():
            try:
                job.message = fn() or ""
                job.status = "done"
            except Exception as error:  # every failure must reach the page, never a silent thread death
                job.message, job.status = describe(error), "error"
            finally:
                job.finished = datetime.now()

        threading.Thread(target=work, daemon=True, name=f"recept-{key}-{step}").start()
        return True

    def state(self, key: str) -> Job | None:
        return self._jobs.get(key)
