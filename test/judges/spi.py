# SPDX-License-Identifier: Apache-2.0
"""SPI: a controller and a device, for all four modes.

CPOL is the level of SCK between transfers. With CPHA = 0 both sides sample on the first edge of each clock pulse and
change data on the second. With CPHA = 1 they change on the first edge and sample on the second. Mode = 2 CPOL + CPHA.
"""
import math
from dataclasses import dataclass, field

from .wires import EPS, Judge, after, now, sleep, sleep_until


def bit_of(word, i, bits, lsb_first):
    return word >> (i if lsb_first else bits - 1 - i) & 1


def word_of(samples, lsb_first):
    ordered = samples if not lsb_first else samples[::-1]
    return sum(b << i for i, b in enumerate(reversed(ordered)))


class DataEye(Judge):
    """Faults: <line>_setup, <line>_hold  the data line changed too close to an edge that samples it."""

    def __init__(self, bench, name, line, wire, setup_ns, hold_ns):
        super().__init__(bench, name)
        self.line, self.wire, self.setup, self.hold = line, wire, setup_ns, hold_ns
        self._sampled = -math.inf
        wire.on_level(self._changed)

    def sample(self):
        gap = now() - self.wire.last_change
        if gap < self.setup - EPS:
            self.fault(f"{self.line}_setup", f"stable for {gap:.3f} ns before the edge, needs {self.setup:.3f} ns")
        self._sampled = now()
        return self.wire.level

    def _changed(self, _, t):
        gap = t - self._sampled
        if gap < self.hold - EPS:
            self.fault(f"{self.line}_hold", f"stable for {gap:.3f} ns after the edge, needs {self.hold:.3f} ns")


@dataclass
class SpiTransfer:
    start: float
    words: list = field(default_factory=list)
    partial: tuple = (0, 0)  # (number of bits, their value) of a word that CS cut off
    end: float = None


class SpiDevice(Judge):
    """Answers with reply(index, words received so far), or with the words of a list and then 0.

    out_delay_ns: from the clock edge, or from CS falling, to the new bit on MISO. off_delay_ns: CS high to released.
    Faults: mosi_setup, mosi_hold, sck_idle (wrong SCK level when CS moves), sck_width (a pulse shorter than
    sck_min_ns), cs_setup, cs_hold, cs_high (CS too close to SCK, or high too short), partial_word (CS went high inside
    a word, unless allow_partial).
    """

    def __init__(self, bench, sck, mosi, miso, cs, mode=0, bits=8, lsb_first=False, reply=(), out_delay_ns=0.0,
                 off_delay_ns=0.0, setup_ns=5.0, hold_ns=5.0, sck_min_ns=0.0, cs_setup_ns=0.0, cs_hold_ns=0.0,
                 cs_high_ns=0.0, allow_partial=False, name="spi_device"):
        super().__init__(bench, name)
        self.sck, self.miso, self.cs = sck, miso, cs
        self.cpol, self.cpha = mode >> 1, mode & 1
        self.bits, self.lsb_first = bits, lsb_first
        self.reply = reply if callable(reply) else lambda i, _, words=list(reply): words[i] if i < len(words) else 0
        self.out_delay, self.off_delay, self.allow_partial = out_delay_ns, off_delay_ns, allow_partial
        self.sck_min, self.cs_setup, self.cs_hold, self.cs_high = sck_min_ns, cs_setup_ns, cs_hold_ns, cs_high_ns
        self.eye = DataEye(bench, name, "mosi", mosi, setup_ns, hold_ns)
        self.transfers = []
        self._now = None  # the transfer that is running
        self._cs_up = self._sck_edge = -math.inf
        sck.on_level(self._clock)
        cs.on_level(self._select)

    def _select(self, level, t):
        if level == 0:
            self._now = SpiTransfer(t)
            self.transfers.append(self._now)
            self._in, self._out = [], 0
            if t - self._cs_up < self.cs_high - EPS:
                self.fault("cs_high", f"CS was high for {t - self._cs_up:.3f} ns, needs {self.cs_high:.3f} ns")
            if self.sck.level != self.cpol:
                self.fault("sck_idle", f"SCK is {self.sck.level} when CS falls, CPOL is {self.cpol}")
            if not self.cpha:
                self._shift()
            return
        if self._now is None:
            return
        transfer, self._now = self._now, None
        transfer.end = self._cs_up = t
        transfer.partial = (len(self._in), word_of(self._in, self.lsb_first))
        after(self.off_delay, self._release)
        if self.allow_partial:
            return
        if self._in:
            self.fault("partial_word", f"CS rose after {len(self._in)} of {self.bits} bits")
        elif self.sck.level != self.cpol:
            self.fault("sck_idle", f"SCK is {self.sck.level} when CS rises, CPOL is {self.cpol}")
        if t - self._sck_edge < self.cs_hold - EPS:
            self.fault("cs_hold", f"CS rose {t - self._sck_edge:.3f} ns after SCK, needs {self.cs_hold:.3f} ns")

    def _release(self):
        if self._now is None:
            self.miso.drive(self.name, None)

    def _clock(self, level, t):
        width, self._sck_edge = t - self._sck_edge, t
        if self._now is None:
            return
        if t - self._now.start < self.cs_setup - EPS:
            self.fault("cs_setup", f"SCK moved {t - self._now.start:.3f} ns after CS, needs {self.cs_setup:.3f} ns")
        if width < self.sck_min - EPS:
            self.fault("sck_width", f"SCK pulse of {width:.3f} ns, needs {self.sck_min:.3f} ns")
        first_edge = level != self.cpol
        if first_edge == (self.cpha == 0):
            self._in.append(self.eye.sample())
            if len(self._in) == self.bits:
                self._now.words.append(word_of(self._in, self.lsb_first))
                self._in = []
        else:
            self._shift()

    def _shift(self):
        index, i = divmod(self._out, self.bits)
        if i == 0:
            self._word = self.reply(index, self._now.words)
            assert 0 <= self._word < 1 << self.bits, f"reply 0x{self._word:X} does not fit in {self.bits} bits"
        self._out += 1
        after(self.out_delay, self._put, self._now, bit_of(self._word, i, self.bits, self.lsb_first))

    def _put(self, transfer, bit):
        if transfer is self._now:  # CS may have gone high in the meantime
            self.miso.drive(self.name, bit)


class SpiController(Judge):
    """Faults: miso_setup, miso_hold, miso_floating (nobody drives MISO when it is sampled)."""

    def __init__(self, bench, sck, mosi, miso, cs, mode=0, period_ns=100.0, bits=8, lsb_first=False, lead_ns=None,
                 lag_ns=None, setup_ns=5.0, hold_ns=0.0, name="spi_controller"):
        super().__init__(bench, name)
        self.sck, self.mosi, self.miso, self.cs = sck, mosi, miso, cs
        self.cpol, self.cpha, self.period = mode >> 1, mode & 1, period_ns
        self.bits, self.lsb_first = bits, lsb_first
        self.lead = period_ns / 2 if lead_ns is None else lead_ns
        self.lag = period_ns / 2 if lag_ns is None else lag_ns
        self.eye = DataEye(bench, name, "miso", miso, setup_ns, hold_ns)
        cs.drive(name, 1)
        sck.drive(name, self.cpol)
        mosi.drive(name, 0)

    async def transfer(self, words, cut_ns=None, pause=None):
        """Send words and return the words read. With cut_ns, CS rises that long after it fell, whatever is going on.

        pause = (n, ns): the clock stands still for that long after its first n edges."""
        out = [bit_of(w, i, self.bits, self.lsb_first) for w in words for i in range(self.bits)]
        got, start = [], now()
        put = lambda bit: self.mosi.drive(self.name, bit)
        clock = lambda level: self.sck.drive(self.name, level)

        def sample():
            if not self.miso.driven:
                self.fault("miso_floating", f"nobody drives MISO at bit {len(got)}")
            got.append(self.eye.sample())

        # A list of (time, what to do). Data is sampled just before the clock edge, and moves just after it.
        plan = [(0, lambda: self.cs.drive(self.name, 0))]
        if not self.cpha and out:
            plan.append((0, lambda: put(out[0])))
        for i, bit in enumerate(out):
            first = self.lead + i * self.period
            second = first + self.period / 2
            plan.append((second if self.cpha else first, sample))
            plan.append((first, lambda: clock(1 - self.cpol)))
            plan.append((second, lambda: clock(self.cpol)))
            if self.cpha:
                plan.append((first, lambda bit=bit: put(bit)))
            elif i + 1 < len(out):
                plan.append((second, lambda bit=out[i + 1]: put(bit)))
        end = self.lead + max(len(out) - 0.5, 0) * self.period + self.lag
        if pause:
            edges, ns = pause
            stop = self.lead + (edges - 0.75) * self.period / 2
            plan = [(t + ns if t > stop else t, action) for t, action in plan]
            end += ns
        plan.sort(key=lambda step: step[0])
        if cut_ns is not None:
            plan, end = [step for step in plan if step[0] < cut_ns], cut_ns
        for t, action in plan:
            await sleep_until(start + t)
            action()
        await sleep_until(start + end)
        self.cs.drive(self.name, 1)
        await sleep(self.period / 2)
        clock(self.cpol)
        await sleep(self.period / 2)
        return [word_of(got[i : i + self.bits], self.lsb_first) for i in range(0, len(got) - self.bits + 1, self.bits)]
