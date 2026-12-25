import asyncio
import time as tm
import unittest

from pyeep.utils.asynctimer import beat_timer, NondriftingWait


class BeatTimerTests(unittest.IsolatedAsyncioTestCase):
    async def test_ticks(self) -> None:
        count = 0
        start = tm.monotonic_ns()
        async for steps in beat_timer(2_000_000):
            end = tm.monotonic_ns()
            count += 1
            self.assertEqual(steps, 1)
            if count == 3:
                break

        elapsed = end - start
        self.assertGreaterEqual(elapsed, 2_000_000 * 3)
        self.assertLess(elapsed, 2_000_000 * 4)

    async def test_ticks_beat_overrun(self) -> None:
        count = 0
        start = tm.monotonic_ns()
        steps_list: list[int] = []
        async for steps in beat_timer(2_000_000):
            end = tm.monotonic_ns()
            count += 1
            steps_list.append(steps)
            # TODO: this depends on system speed and load: redo the test with
            # mocking of timers to make it deterministic
            await asyncio.sleep(0.0019)
            if count == 3:
                break

        self.assertEqual(steps_list, [1, 2, 2])
        elapsed = end - start
        self.assertGreaterEqual(elapsed, 2_000_000 * 5)
        self.assertLess(elapsed, 2_000_000 * 6)


class NondriftingWaitTests(unittest.IsolatedAsyncioTestCase):
    async def test_sleep_until(self):
        waiter = NondriftingWait()
        start = waiter.initial_ns
        await waiter.sleep_until(10_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 10_000_000)
        self.assertLessEqual(elapsed, 14_000_000)

        await waiter.sleep_until(20_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 20_000_000)
        self.assertLessEqual(elapsed, 24_000_000)

        await waiter.sleep_until(30_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 30_000_000)
        self.assertLessEqual(elapsed, 34_000_000)

        await waiter.sleep_until(40_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 40_000_000)
        self.assertLessEqual(elapsed, 44_000_000)

        await waiter.sleep_until(50_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 50_000_000)
        self.assertLessEqual(elapsed, 54_000_000)

    async def test_skip_until(self):
        waiter = NondriftingWait()
        start = waiter.initial_ns
        waiter.skip_until(10_000_000)

        await waiter.sleep_until(20_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 10_000_000)
        self.assertLessEqual(elapsed, 14_000_000)

        await waiter.sleep_until(30_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 20_000_000)
        self.assertLessEqual(elapsed, 24_000_000)

        await waiter.sleep_until(40_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 30_000_000)
        self.assertLessEqual(elapsed, 34_000_000)

        await waiter.sleep_until(50_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 40_000_000)
        self.assertLessEqual(elapsed, 44_000_000)

    async def test_sleep_until_consecutive_steps(self):
        waiter = NondriftingWait()
        start = waiter.initial_ns
        await waiter.sleep_until(10_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 10_000_000)
        self.assertLessEqual(elapsed, 14_000_000)

        await waiter.sleep_until(10_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 10_000_000)
        self.assertLessEqual(elapsed, 14_000_000)

        await waiter.sleep_until(10_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 10_000_000)
        self.assertLessEqual(elapsed, 14_000_000)

        await waiter.sleep_until(10_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 10_000_000)
        self.assertLessEqual(elapsed, 14_000_000)

        await waiter.sleep_until(10_000_000)
        elapsed = tm.monotonic_ns() - start
        self.assertGreaterEqual(elapsed, 10_000_000)
        self.assertLessEqual(elapsed, 14_000_000)
