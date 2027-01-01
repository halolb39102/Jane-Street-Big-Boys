# SPDX-License-Identifier: Apache-2.0
"""What every chip test starts with: a clock, wires, the pad checker, a host, and a reset chip.

BACKEND decides who is behind the pins. A test cannot see it: rtl (src/ or the netlist), model, or empty.
"""
import functools
import os
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock

import hs_host
from judges import ChipPads, judged, sleep
from judges.wires import Judge

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.hindsight.isa import assemble  # noqa: E402

CLOCK_PS = 16666  # 60 MHz
CLOCK = CLOCK_PS / 1000
PROGRAMS = Path(__file__).resolve().parents[1] / "programs"
BACKEND = os.environ.get("BACKEND", "rtl")


def program(name, org=0, **defines):
    return assemble((PROGRAMS / f"{name}.hs").read_text(), org, {k: str(v) for k, v in defines.items()})


class Pads(ChipPads):
    """The pads, and the host's pins as wires too."""

    SETTLE_NS = 4 * CLOCK  # the top synchronizes rst_n, so a reset may take a few clocks

    INPUTS = {"freeze": (3, 0), "sck": (4, 0), "mosi": (5, 0), "cs": (6, 1)}
    OUTPUTS = {"frozen": 2, "running": 3, "miso": 4, "irq": 5, "fault": 6}

    def __init__(self, bench, dut, **options):
        super().__init__(bench, dut, **options)
        self.host = {n: bench.wire(n) for n in (*self.INPUTS, *self.OUTPUTS)}
        for name, (bit, idle) in self.INPUTS.items():
            self.ui.set(bit, 1)
            self.host[name].on_level(lambda level, _, bit=bit: self.ui.set(bit, level))
            self.host[name].drive("idle", idle)
            self.host[name].drivers.clear()

    def _apply(self, state):
        super()._apply(state)
        for name, bit in self.OUTPUTS.items():
            value = state[3][7 - bit]
            self.host[name].drive("chip", int(value) if value in "01" else None)


class ChipBench(Judge):
    def __init__(self, dut, bench, options):
        super().__init__(bench, "chip")
        self.dut, self.rng = dut, bench.rng
        self.pads = Pads(bench, dut, **options)
        h = self.pads.host
        self.host = hs_host.HsHost(bench, h["sck"], h["mosi"], h["miso"], h["cs"], CLOCK)

    def pad(self, p):
        """Where a listener attaches: P0 to P7 as they are, P8 and P9 on their output pins."""
        return self.pads.wire[p] if p < 8 else self.pads.out[p]

    def let_go(self, *judges):
        """The judge leaves: it stops driving and listening."""
        for judge in judges:
            for w in self.bench.wires.values():
                for who in list(w.drivers):
                    if who.split(" ")[0] == judge.name.split(" ")[0]:
                        w.drive(who, None)
                for calls in (w._level_listeners, w._cross_listeners):
                    calls[:] = [f for f in calls if getattr(f, "__self__", None) not in (judge, getattr(judge, "eye", judge))]

    async def clocks(self, n):
        await sleep(n * CLOCK)

    async def reset(self):
        self.dut.rst_n.value = 0
        await self.clocks(10)
        self.dut.rst_n.value = 1
        await self.clocks(10)
        got = await self.host.get(hs_host.ID)
        assert got == hs_host.ID_VALUE, f"the chip does not answer: ID is 0x{got:08X}, expected 0x{hs_host.ID_VALUE:08X}"

    async def run_program(self, thread, name, pads, org=0, open_drain=0, poly=0, start=True, **defines):
        await self.host.load(program(name, org, **defines))
        await self.host.configure(thread, pads, org, open_drain, poly=poly)
        if start:
            await self.host.start(thread)

    async def check_clean(self):
        status = await self.host.status()
        assert status.faults == 0, f"a fault flag is up: STATUS = {status}"


def chip_test(timeout_ms=100, **options):
    """options go to ChipPads: open_drain, rise_ns, fall_ns. The test gets a ChipBench after a reset."""

    def wrap(fn):
        @functools.wraps(fn)
        async def run(dut, bench):
            cocotb.start_soon(Clock(dut.clk, CLOCK_PS, unit="ps").start())
            dut.ena.value = 1
            dut.rst_n.value = 0
            chip = ChipBench(dut, bench, options)
            if BACKEND == "model":
                from model_chip import ModelChip
                chip.model = ModelChip(dut)
            await chip.reset()
            await fn(chip)

        return judged(run, timeout_time=timeout_ms, timeout_unit="ms")

    return wrap
