# SPDX-License-Identifier: Apache-2.0
"""Our chip's ten pads as wires, and the checker that is always on (docs/interfaces.md, "Pins").

P0 to P7 are uio[0] to uio[7]. P8 and P9 have separate pins: wire "P8" is the input ui_in[0], wire "P8out" is the
output uo_out[0], and the same for P9 with bit 1.
"""
import cocotb
from cocotb.triggers import First, ReadOnly, Timer, ValueChange

from .wires import Judge, after


class PinBank:
    """An input port of the chip that several parties share, one bit each."""

    def __init__(self, handle, value=0):
        self.handle, self.value = handle, value
        handle.value = value

    def set(self, bit, level):
        self.value = self.value & ~(1 << bit) | level << bit
        self.handle.value = self.value


class ChipPads(Judge):
    """Connects a chip to wires. Creating it switches the checker on. There is no way to switch it off.

    Faults: driven_high  an open-drain pad is driven high (also outside of I2C traffic)
            x_on_pad     an output or an output enable is X or Z after the first reset
            reset_drive  a pad is not released during reset
    """

    SETTLE_NS = 1.0  # time to reach the reset state after rst_n falls

    def __init__(self, bench, dut, open_drain=(), rise_ns=0.0, fall_ns=0.0):
        super().__init__(bench, "pads")
        assert set(open_drain) <= set(range(8)), "only P0 to P7 can release a pad"
        self.dut = dut
        self.ui, self._uio = PinBank(dut.ui_in, 0b11), PinBank(dut.uio_in, 0xFF)
        self.wire, self.out = {}, {}
        for p in range(10):
            od = p in open_drain
            wire = self.wire[p] = bench.wire(f"P{p}", open_drain=od, rise_ns=rise_ns if od else 0, fall_ns=fall_ns if od else 0)
            bank, bit = (self._uio, p) if p < 8 else (self.ui, p - 8)
            wire.on_level(lambda level, _, bank=bank, bit=bit: bank.set(bit, level))
        for p in (8, 9):
            self.out[p] = bench.wire(f"P{p}out")
        self._seen_reset = self._settled = False
        self._active = set()
        cocotb.start_soon(self._watch())

    def _sample(self):
        return tuple(str(h.value).lower() for h in (self.dut.rst_n, self.dut.uio_oe, self.dut.uio_out, self.dut.uo_out))

    async def _watch(self):
        d, last = self.dut, None
        while True:
            await ReadOnly()
            state = self._sample()
            if state == last:
                await First(*(ValueChange(h) for h in (d.rst_n, d.uio_oe, d.uio_out, d.uo_out)))
                continue
            # The wires may only be written in a later time step than the one we read.
            await Timer(1, unit="ps")
            self._apply(state)
            last = state

    def _apply(self, state):
        rst_n, oe, out, uo = state
        if rst_n == "0" and not self._seen_reset:
            self._seen_reset = True
        if rst_n == "0" and not self._settled:
            after(self.SETTLE_NS, self._settle)
        if rst_n != "0":
            self._settled = False
        self._check(state)
        for p in range(8):
            enable, value = oe[7 - p], out[7 - p]
            self.wire[p].drive("chip", int(value) if enable == "1" and value in "01" else None)
        for p in (8, 9):
            value = uo[7 - (p - 8)]
            self.out[p].drive("chip", int(value) if value in "01" else None)

    def _settle(self):
        state = self._sample()
        if state[0] == "0":
            self._settled = True
            self._check(state)

    def _check(self, state):
        rst_n, oe, out, uo = state
        if not self._seen_reset or (rst_n == "0" and not self._settled):
            return  # before the first reset, a chip may hold anything
        bad = {}
        for p in range(8):
            enable, value = oe[7 - p], out[7 - p]
            if enable not in "01":
                bad["x_on_pad", p] = f"P{p}: output enable is {enable.upper()}"
            elif enable == "1" and value not in "01":
                bad["x_on_pad", p] = f"P{p} is driven with {value.upper()}"
            if rst_n == "0" and enable != "0":
                bad["reset_drive", p] = f"P{p} is not released in reset, enable = {enable.upper()}"
        for bit in range(8):
            if uo[7 - bit] not in "01":
                bad["x_on_pad", 8 + bit] = f"uo_out[{bit}] is {uo[7 - bit].upper()}"
            elif rst_n == "0" and bit < 2 and uo[7 - bit] != "1":
                bad["reset_drive", 8 + bit] = f"P{8 + bit} output is low in reset"
        for key in bad.keys() - self._active:  # report the start of each problem, not every clock of it
            self.fault(key[0], bad[key])
        self._active = set(bad)
