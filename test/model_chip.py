# SPDX-License-Identifier: Apache-2.0
"""Backend 2: Kaan's model (tools/hindsight) behind the pins of the chip.

This file only translates between pins and the model: one model clock per clock edge, and the host link of
docs/interfaces.md, "Host link". All behaviour of the chip is the model's. The tests do not know which one they talk to.
"""
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.hindsight.host import Host  # noqa: E402
from tools.hindsight.ideal import Chip  # noqa: E402


class HostLink:
    """The chip's end of the host SPI link, mode 0, called with the pins once per clock."""

    def __init__(self, host):
        self.host = host
        self.sck, self.cs, self.miso = 0, 1, 0
        self.n = self.shift = 0

    def clock(self, sck, mosi, cs):
        if cs:
            self.n, self.miso = 0, 0
        elif self.cs:
            self.n = self.shift = 0
        elif sck and not self.sck:
            self._rise(mosi)
        elif self.sck and not sck:
            self._fall()
        self.sck, self.cs = sck, cs

    def _rise(self, mosi):
        if self.n >= 24 and not self.write and (self.n - 24) % self.width == 0:
            self._taken()
        self.shift = self.shift << 1 | mosi
        self.n += 1
        if self.n == 16:
            head, self.shift = self.shift, 0
            self.write, self.space, self.addr = head >> 15, head >> 12 & 7, head & 0xFFF
            self.width = 8 if self.space == 3 else 32
        elif self.n > 16 and self.write and (self.n - 16) % self.width == 0:
            self.host.write(self.space, self.addr, [self.shift])
            self._next()

    def _fall(self):
        if self.n < 24 or self.write:
            return
        i = (self.n - 24) % self.width
        if i == 0:
            self.word = self._look()
        self.miso = self.word >> (self.width - 1 - i) & 1

    def _look(self):
        """The next word is prepared before anyone knows if the host wants it. So this must not change anything."""
        chip = self.host.chip
        if self.space == 3:
            fifo = chip.th[self.addr & 3].rx
            return fifo[0] if fifo else 0
        before = chip.hosterr, chip.irq, chip.frozen, chip._fault_seen
        word = self.host.read(self.space, self.addr)[0]
        chip.hosterr, chip.irq, chip.frozen, chip._fault_seen = before
        return word

    def _taken(self):
        """The host takes the first bit of a word: now it counts as read, with its errors."""
        self.host.read(self.space, self.addr)
        self._next()

    def _next(self):
        if self.space != 3:
            self.addr = (self.addr + 1) & 0xFFF
        self.shift = 0


class ModelChip:
    def __init__(self, dut):
        self.dut = dut
        self.pins = dut.user_project
        p = float(os.environ.get("STALL", "0"))  # chance that a thread loses its turn
        rng = random.Random(1)
        self.host = Host(Chip(stall=(lambda c, t: rng.random() < p) if p else None, auto_drain=False))
        self._out = None
        cocotb.start_soon(self._resets())
        cocotb.start_soon(self._run())

    def _write(self, uo, value, enable):
        if (uo, value, enable) != self._out:
            self._out = uo, value, enable
            self.pins.uo_out.value, self.pins.uio_out.value, self.pins.uio_oe.value = uo, value, enable

    async def _resets(self):
        while True:
            if self.dut.rst_n.value != 1:
                self.host.reset()
                self._write(0b11, 0, 0)
                await RisingEdge(self.dut.rst_n)
            await FallingEdge(self.dut.rst_n)

    async def _run(self):
        dut, clk, host = self.dut, RisingEdge(self.dut.clk), self.host
        link, held = HostLink(host), 0
        while True:
            await clk
            if dut.rst_n.value != 1:
                link, held = HostLink(host), 3  # the reset synchronizer
                continue
            if held:
                held -= 1
                continue
            chip = host.chip
            ui, uio = int(dut.ui_in.value), int(dut.uio_in.value)
            link.clock(ui >> 4 & 1, ui >> 5 & 1, ui >> 6 & 1)
            chip.freeze_input(ui >> 3 & 1)
            chip.clock((ui & 3) << 8 | uio)
            value = enable = 0
            for p, level in enumerate(chip.out[:8]):
                if level is not None:
                    enable |= 1 << p
                    value |= level << p
            uo = (chip.out[8] != 0) | (chip.out[9] != 0) << 1 | chip.frozen << 2 | any(t.run for t in chip.th) << 3
            uo |= link.miso << 4 | bool(chip.irq & chip.irq_en) << 5 | bool(chip.faults()) << 6
            self._write(int(uo), value, enable)
