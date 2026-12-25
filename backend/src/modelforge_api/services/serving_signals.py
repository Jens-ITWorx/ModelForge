"""In-process wake-ups for serving long-polls.

The database stays the only source of truth: a waiter always re-reads it after waking. A signal
only shortens the wait when the change happened in this API process; a change made by another
process is still picked up by the bounded fallback poll. A missed or spurious wake-up therefore
costs latency, never correctness.
"""

from __future__ import annotations

import threading


class ServingSignal:
    """A generation counter that waiters can block on without losing a notification."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._generation = 0

    def generation(self) -> int:
        with self._condition:
            return self._generation

    def notify(self) -> None:
        with self._condition:
            self._generation += 1
            self._condition.notify_all()

    def wait(self, seen: int, timeout: float) -> bool:
        """Block until the generation moves past ``seen`` or ``timeout`` elapses."""

        if timeout <= 0:
            return False
        with self._condition:
            return self._condition.wait_for(lambda: self._generation != seen, timeout)


# A job became claimable: a worker long-poll should re-check its queue.
SERVING_JOB_QUEUED = ServingSignal()
# A job reached a terminal state: a gateway request waiting on it should re-check.
SERVING_JOB_FINISHED = ServingSignal()

# Fallback poll intervals for changes made by another process (or a lease that expired). Jobs are
# queued in this API process, whose signal wakes a claim at once; the fallback only bounds the
# delay for an expired lease or another process, so it can be slow and cheap while idle.
CLAIM_FALLBACK_SECONDS = 1.0
RESULT_FALLBACK_SECONDS = 0.1
