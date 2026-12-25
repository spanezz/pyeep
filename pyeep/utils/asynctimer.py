import asyncio
import logging
import time as tm
from collections.abc import AsyncGenerator

log = logging.getLogger(__name__)


async def beat_timer(interval_ns: int) -> AsyncGenerator[int]:
    """
    Generate a value every ``interval_ns``.

    Timer is driftless, overruns are logged and missing steps are skipped while
    trying to stick to the beat.

    Generates the number of ticks passed since the last element. This will be
    1, or 1 plus the number of ticks skipped in case of overruns.

    :param interval_ns: interval in nanoseconds between ticks
    """
    last_ns = tm.monotonic_ns()
    while True:
        next_ns = last_ns + interval_ns
        now_ns = tm.monotonic_ns()
        skipped: int = 1
        while next_ns < now_ns:
            next_ns += interval_ns
            skipped += 1
        await asyncio.sleep((next_ns - now_ns) / 1_000_000_000)
        yield skipped
        last_ns = next_ns


class NondriftingWait:
    """
    Jump through a sequence of timestamped events, without clock drift.
    """

    def __init__(self) -> None:
        self.initial_ns: int = tm.monotonic_ns()

    def skip_until(self, next_time_ns: int) -> None:
        self.initial_ns -= next_time_ns

    async def sleep_until(self, next_time_ns: int) -> None:
        next_ns = self.initial_ns + next_time_ns
        now_ns = tm.monotonic_ns()
        if next_ns > now_ns:
            await asyncio.sleep((next_ns - now_ns) / 1_000_000_000)
