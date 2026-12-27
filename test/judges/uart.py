# SPDX-License-Identifier: Apache-2.0
"""UART: a sender that can make mistakes, and a receiver that notices them.

A frame is a low start bit, the data bits from bit 0 up, a parity bit if there is one, and high stop bits. The
receiver finds the start by its falling edge and samples each bit in its middle.
"""
from dataclasses import dataclass

import cocotb

from .wires import Judge, now, sleep, sleep_until


@dataclass(frozen=True)
class UartFormat:
    baud: float = 115200
    bits: int = 8
    parity: str = "none"  # none, even, odd
    stop: int = 1

    def __post_init__(self):
        assert self.bits in (7, 8) and self.parity in ("none", "even", "odd") and self.stop in (1, 2)

    @property
    def bit_ns(self):
        return 1e9 / self.baud

    def parity_bit(self, value):
        """Even parity makes the number of ones even, parity bit included."""
        return bin(value).count("1") % 2 ^ (self.parity == "odd")


class UartTx:
    """Sends with its own clock: clock_error 0.02 is 2 % too fast. Each edge moves by up to +-jitter_ns."""

    def __init__(self, bench, wire, fmt, clock_error=0.0, jitter_ns=0.0, name="uart_tx"):
        self.wire, self.fmt, self.name, self.rng = wire, fmt, name, bench.rng
        self.bit = fmt.bit_ns / (1 + clock_error)
        self.jitter = jitter_ns
        self._free = 0.0  # when the last frame ends
        wire.drive(name, 1)

    async def frame(self, value, bad_parity=False, missing_stop=False, cut_stop=0.0):
        """cut_stop: end the frame this many bits early."""
        f = self.fmt
        assert 0 <= value < 1 << f.bits
        levels = [0] + [value >> i & 1 for i in range(f.bits)]
        if f.parity != "none":
            levels.append(f.parity_bit(value) ^ bad_parity)
        else:
            assert not bad_parity, "this format has no parity bit"
        levels += [0 if missing_stop else 1] * f.stop
        if missing_stop:
            levels.append(1)  # the line has to go high before the next start bit
        start = max(now(), self._free)
        for i, level in enumerate(levels):
            await sleep_until(start + i * self.bit + self.rng.uniform(-self.jitter, self.jitter))
            self.wire.drive(self.name, level)
        self._free = start + (len(levels) - cut_stop) * self.bit
        await sleep_until(self._free - self.jitter)

    async def send(self, data):
        for value in data:
            await self.frame(value)

    async def low(self, ns):
        """A false start if this is short, a break if it is longer than a frame."""
        await sleep_until(self._free)
        self.wire.drive(self.name, 0)
        await sleep(ns)
        self.wire.drive(self.name, 1)
        self._free = now() + self.bit


@dataclass(frozen=True)
class UartFrame:
    time: float
    value: int
    parity_ok: bool


class UartRx(Judge):
    """Faults: false_start   the line was high again in the middle of the start bit
               parity        the parity bit is wrong
               missing_stop  a stop bit is low
               short_stop    the next start bit came before the stop bits were over
               break         the line was low for a whole frame
               edge_time     an edge is more than edge_tolerance bits away from where the format puts it
    """

    def __init__(self, bench, wire, fmt, edge_tolerance=0.25, name="uart_rx"):
        super().__init__(bench, name)
        self.wire, self.fmt, self.tolerance = wire, fmt, edge_tolerance
        self.frames = []
        self.worst_edge = 0.0  # in bits, over all frames
        self._edges, self._busy, self._stop_end = [], False, 0.0
        wire.on_level(self._edge)

    @property
    def data(self):
        return bytes(f.value for f in self.frames)

    def _edge(self, level, t):
        if self._busy:
            self._edges.append(t)
        elif level == 0:
            early = (self._stop_end - t) / self.fmt.bit_ns
            if early > self.tolerance:
                self.fault("short_stop", f"next start bit is {early:.2f} bits early")
            self._busy, self._edges = True, []
            cocotb.start_soon(self._frame(t))

    async def _frame(self, start):
        f, bit = self.fmt, self.fmt.bit_ns
        await sleep_until(start + bit / 2)
        if self.wire.level:
            self.fault("false_start", f"low for only {self._edges[0] - start:.1f} ns, a bit is {bit:.1f} ns", start)
            self._busy = False
            return
        samples = []
        for i in range(1, 1 + f.bits + (f.parity != "none") + f.stop):
            await sleep_until(start + (i + 0.5) * bit)
            samples.append(self.wire.level)
        self._check_edges(start, len(samples) + 1)
        self._stop_end = start + (len(samples) + 1) * bit
        value = sum(b << i for i, b in enumerate(samples[: f.bits]))
        if not all(samples[-f.stop :]):
            is_break = not any(samples)
            await self.wire.wait(1)
            if is_break:
                self.fault("break", f"low for {now() - start:.1f} ns", start)
            else:
                self.fault("missing_stop", f"stop bit after 0x{value:02X} is low", start)
            self._stop_end = 0.0
        else:
            parity_ok = f.parity == "none" or samples[f.bits] == f.parity_bit(value)
            if not parity_ok:
                self.fault("parity", f"parity bit of 0x{value:02X} is {samples[f.bits]}", start)
            self.frames.append(UartFrame(start, value, parity_ok))
        self._busy = False

    def _check_edges(self, start, length):
        worst = (0.0, start)
        for t in self._edges:
            position = (t - start) / self.fmt.bit_ns
            if position < length:
                worst = max(worst, (abs(position - round(position)), t))
        self.worst_edge = max(self.worst_edge, worst[0])
        if worst[0] > self.tolerance:
            self.fault("edge_time", f"edge {(worst[1] - start) / self.fmt.bit_ns:.2f} bits after the start bit began, "
                                    f"{worst[0]:.2f} bits from the nearest bit border", worst[1])
