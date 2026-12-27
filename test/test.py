# SPDX-License-Identifier: Apache-2.0
"""SRAM trial: write both memories over the host pins and read them back. Uses pins only, so it also runs on the netlist.

Run one seed again:  SEED=1234 make
"""
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer

PERIOD = 16670                  # ps, 60 MHz
HALF = 4 * PERIOD               # half an SCK period: SCK = clk / 8, the fastest that docs/interfaces.md allows
SCK, MOSI, CS = 1 << 4, 1 << 5, 1 << 6
PROG, LOG = 1, 2
WORDS = {PROG: 512, LOG: 1024}
SEED = int(os.environ.get("SEED") or random.randrange(1 << 32))


async def start(dut):
    dut._log.info(f"SEED={SEED}")
    cocotb.start_soon(Clock(dut.clk, PERIOD, unit="ps").start())
    dut.ena.value = 1
    dut.uio_in.value = 0
    dut.ui_in.value = CS
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 10)
    await Timer(PERIOD // 3, unit="ps")     # host edges are not on clock edges


async def bits(dut, value, n):
    """Send n bits, most significant first, and return the n bits that came back."""
    got = 0
    for i in reversed(range(n)):
        d = MOSI if value >> i & 1 else 0
        dut.ui_in.value = d
        await Timer(HALF, unit="ps")
        got = got << 1 | int(dut.uo_out.value[4])   # an X raises an error here
        dut.ui_in.value = d | SCK
        await Timer(HALF, unit="ps")
    return got


async def begin(dut, write, space, addr):
    dut.ui_in.value = 0
    await Timer(HALF, unit="ps")
    await bits(dut, write << 15 | space << 12 | addr, 16)


async def end(dut):
    dut.ui_in.value = 0
    await Timer(HALF, unit="ps")
    dut.ui_in.value = CS
    await Timer(2 * HALF, unit="ps")


async def write(dut, space, addr, words):
    await begin(dut, 1, space, addr)
    for w in words:
        await bits(dut, w, 32)
    await end(dut)


async def read(dut, space, addr, n):
    await begin(dut, 0, space, addr)
    await bits(dut, 0, 8)
    out = [await bits(dut, 0, 32) for _ in range(n)]
    await end(dut)
    return out


def check(space, addr, got, want):
    bad = [f"space {space} addr {addr + i}: got {g:08x}, want {w:08x}" for i, (g, w) in enumerate(zip(got, want)) if g != w]
    assert len(got) == len(want) and not bad, f"SEED={SEED}, {len(bad)} wrong words, first: {bad[:3]}"


@cocotb.test()
async def test_reset_state(dut):
    await start(dut)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    assert int(dut.uo_out.value) == 0b00000011
    assert int(dut.uio_oe.value) == 0, "all bidirectional pins must be inputs"


@cocotb.test()
async def test_every_word(dut):
    """Fill both memories with random words, then read all of both. A stuck or swapped address or data line leaves a
    wrong word behind."""
    await start(dut)
    rng = random.Random(SEED)
    data = {s: [rng.getrandbits(32) for _ in range(n)] for s, n in WORDS.items()}
    for s in WORDS:
        await write(dut, s, 0, data[s])
    for s in WORDS:
        check(s, 0, await read(dut, s, 0, WORDS[s]), data[s])


@cocotb.test()
async def test_write_stays_in_its_memory(dut):
    """Write one memory after the other is filled, then read the other: it must not have changed. In both directions,
    because the second write of a plain fill would cover up a stray write of the first."""
    await start(dut)
    rng = random.Random(SEED + 2)
    for victim, other in ((LOG, PROG), (PROG, LOG)):
        keep = [rng.getrandbits(32) for _ in range(32)]
        await write(dut, victim, 0, keep)
        await write(dut, other, 0, [w ^ 0xFFFFFFFF for w in keep])
        check(victim, 0, await read(dut, victim, 0, 32), keep)


@cocotb.test()
async def test_data_lines_and_single_words(dut):
    """Each data line alone, then single words in random order, switching between the memories."""
    await start(dut)
    walk = [1 << i for i in range(32)] + [0xFFFFFFFF ^ 1 << i for i in range(32)]
    for s in WORDS:
        await write(dut, s, 0, walk)
    for s in WORDS:
        check(s, 0, await read(dut, s, 0, 64), walk)
    rng = random.Random(SEED + 1)
    ref = {}
    for _ in range(40):
        s = rng.choice([PROG, LOG])
        a = rng.randrange(WORDS[s])
        ref[s, a] = rng.getrandbits(32)
        await write(dut, s, a, [ref[s, a]])
    for (s, a), w in rng.sample(sorted(ref.items()), len(ref)):
        check(s, a, await read(dut, s, a, 1), [w])
