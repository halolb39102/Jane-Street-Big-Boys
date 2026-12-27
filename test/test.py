# SPDX-License-Identifier: Apache-2.0
"""Phase 0: read the fixed UART message back from the pins. Uses pins only, so it also runs on the gate-level netlist."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

BIT = 434                       # clocks per bit: 50 MHz / 115200
MESSAGE = b"Hindsight\r\n"


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)


def tx(dut):
    return int(dut.uo_out.value) & 1


async def uart_byte(dut):
    while tx(dut):
        await FallingEdge(dut.clk)
    await ClockCycles(dut.clk, BIT // 2)
    assert tx(dut) == 0, "start bit is not low in its middle"
    value = 0
    for i in range(8):
        await ClockCycles(dut.clk, BIT)
        value |= tx(dut) << i
    await ClockCycles(dut.clk, BIT)
    assert tx(dut) == 1, "stop bit is not high"
    return value


@cocotb.test()
async def test_reset_state(dut):
    await start(dut)
    assert int(dut.uo_out.value) == 1, "TX must idle high in reset"
    assert int(dut.uio_oe.value) == 0, "all bidirectional pins must be inputs"
    assert int(dut.uio_out.value) == 0


@cocotb.test()
async def test_message(dut):
    await start(dut)
    dut.rst_n.value = 1
    got = bytes([await uart_byte(dut) for _ in range(len(MESSAGE) + 1)])
    assert got == MESSAGE + MESSAGE[:1], f"got {got!r}"
