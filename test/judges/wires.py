# SPDX-License-Identifier: Apache-2.0
"""Wires in real time, and the bench that collects what the judges find.

All times are in ns of simulated time. Nothing here knows our clock.
"""
import functools
import math
import os
import random
from dataclasses import dataclass

import cocotb
from cocotb.triggers import Event, First, Timer
from cocotb.utils import get_sim_time

EPS = 0.002  # ns. The simulator counts in ps, so smaller differences mean nothing


def now():
    return float(get_sim_time("ns"))


async def sleep(ns):
    ps = round(ns * 1000)
    if ps > 0:
        await Timer(ps, unit="ps")


async def sleep_until(t):
    await sleep(t - now())


def after(ns, fn, *args):
    """Call fn(*args) in ns. At once if ns is 0 or less."""
    if round(ns * 1000) <= 0:
        fn(*args)
        return

    async def later():
        await sleep(ns)
        fn(*args)

    cocotb.start_soon(later())


@dataclass(frozen=True)
class Fault:
    time: float
    judge: str
    kind: str
    text: str

    def __str__(self):
        return f"{self.time:.3f} ns  {self.judge}  {self.kind}: {self.text}"


class Judge:
    """Base of everything that may object. A fault stays until the test takes it or fails."""

    def __init__(self, bench, name):
        self.bench, self.name = bench, name

    def fault(self, kind, text, time=None):
        self.bench.faults.append(Fault(now() if time is None else time, self.name, kind, text))


class Bench:
    def __init__(self, seed):
        self.seed, self.rng, self.faults, self.wires = seed, random.Random(seed), [], {}

    def wire(self, name, **options):
        assert name not in self.wires, f"two wires called {name}"
        self.wires[name] = Wire(self, name, **options)
        return self.wires[name]

    def expect(self, *kinds):
        """Exactly these kinds of fault happened, each at least once. Returns them and forgets them."""
        found, self.faults[:] = list(self.faults), []
        got, want = {f.kind for f in found}, set(kinds)
        listing = "\n  ".join(map(str, found)) or "none"
        assert got == want, f"expected faults {sorted(want)}, got {sorted(got)}. Seed {self.seed}. All faults:\n  {listing}"
        return found


def judged(fn, **options):
    """A cocotb test that gets a Bench, and fails if any judge still has a fault at the end. options: cocotb.test()."""

    @functools.wraps(fn)
    async def run(dut):
        seed = int(os.environ.get("SEED") or random.SystemRandom().randrange(1 << 31))
        backend = os.environ.get("BACKEND")
        again = f"SEED={seed} COCOTB_TEST_FILTER={fn.__name__} make" + (f" BACKEND={backend}" if backend else "")
        cocotb.log.info(f"SEED={seed}   run again: {again}")
        bench = Bench(seed)
        await fn(dut, bench)
        bench.expect()

    return cocotb.test(**options)(run)


class Wire:
    """One pad or bus line. Anybody may drive 0, 1 or None (let go).

    Low wins. A line that nobody drives goes high if it has a pull-up, else it keeps its level.
    rise_ns and fall_ns are the times between 30 % and 70 %, as in the I2C specification. The voltage follows
    an RC curve, so a line that is let go only briefly does not reach the top. Push-pull edges take no time.
    """

    def __init__(self, bench, name, open_drain=False, pull=True, rise_ns=0.0, fall_ns=0.0):
        self.judge = Judge(bench, name)
        self.name, self.open_drain, self.pull = name, open_drain, pull or open_drain
        self.rise_ns, self.fall_ns = rise_ns, fall_ns
        self.drivers, self.last_driver = {}, None
        self.above = {30: True, 50: True, 70: True}  # is the voltage above this many percent?
        self.last_change = -math.inf  # of the 50 % level
        self._t0, self._v0, self._target, self._tau = 0.0, 1.0, 1.0, 0.0
        self._generation = 0
        self._level_listeners, self._cross_listeners, self._waiters = [], [], []

    @property
    def level(self):
        """What a digital input sees."""
        return int(self.above[50])

    @property
    def driven(self):
        return any(v is not None for v in self.drivers.values())

    @property
    def holders(self):
        """Who pulls the line low."""
        return {who for who, v in self.drivers.items() if v == 0}

    def on_level(self, fn):
        """fn(level, time) at every change of the digital level."""
        self._level_listeners.append(fn)

    def on_cross(self, fn):
        """fn(percent, up, time) whenever the voltage crosses 30 or 70 %."""
        self._cross_listeners.append(fn)

    def drive(self, who, value):
        if self.drivers.get(who) == value:
            return
        self.drivers[who], self.last_driver = value, who
        values = [v for v in self.drivers.values() if v is not None]
        ones = sorted(w for w, v in self.drivers.items() if v == 1)
        if ones and self.open_drain:
            self.judge.fault("driven_high", f"open-drain wire {self.name} is driven high by {', '.join(ones)}")
        elif ones and 0 in values:
            self.judge.fault("contention", f"{', '.join(ones)} drives {self.name} high, {', '.join(sorted(self.holders))} low")
        if not values and not self.pull:
            return
        target = 0.0 if 0 in values else 1.0
        slow = self.open_drain or not values  # only a pull-up or an open-drain driver has slow edges
        time = (self.rise_ns if target else self.fall_ns) if slow else 0.0
        self._move(target, time / math.log(7 / 3))

    def _voltage(self):
        if self._tau == 0:
            return self._target
        return self._target + (self._v0 - self._target) * math.exp((self._t0 - now()) / self._tau)

    def _move(self, target, tau):
        if target == self._target and tau == self._tau:
            return
        v = self._voltage()
        self._t0, self._v0, self._target, self._tau = now(), v, target, tau
        self._generation += 1
        up = target == 1.0
        steps = []
        for percent in (30, 50, 70) if up else (70, 50, 30):
            if self.above[percent] != up:
                ratio = (v - target) / (percent / 100 - target)
                steps.append((self._t0 + (tau * math.log(ratio) if tau and ratio > 1 else 0.0), percent))
        if tau == 0:
            for _, percent in steps:
                self._cross(percent, up)
        elif steps:
            cocotb.start_soon(self._ramp(steps, up, self._generation))

    async def _ramp(self, steps, up, generation):
        for t, percent in steps:
            await sleep_until(t)
            if generation != self._generation:
                return
            self._cross(percent, up)

    def _cross(self, percent, up):
        self.above[percent] = up
        t = now()
        if percent == 50:
            self.last_change = t
            for fn in self._level_listeners:
                fn(int(up), t)
        else:
            for fn in self._cross_listeners:
                fn(percent, up, t)
        ready = [w for w in self._waiters if w[:2] == (percent, up)]
        self._waiters = [w for w in self._waiters if w[:2] != (percent, up)]
        for _, _, event in ready:
            event.set()

    async def wait(self, level, percent=50, timeout_ns=None):
        """Wait until the line is on this side of percent. False if it takes longer than timeout_ns."""
        if self.above[percent] == bool(level):
            return True
        event = Event()
        waiter = (percent, bool(level), event)
        self._waiters.append(waiter)
        if timeout_ns is None:
            await event.wait()
            return True
        await First(event.wait(), Timer(round(timeout_ns * 1000), unit="ps"))
        if not event.is_set():
            self._waiters.remove(waiter)
        return event.is_set()
