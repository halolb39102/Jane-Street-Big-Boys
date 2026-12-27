# SPDX-License-Identifier: Apache-2.0
"""The pad checker, the wires and the recorder."""
import os
import subprocess
from unittest import mock

from cocotb.types import LogicArray

from judges import ChipPads, Recorder, SigrokMissing, judged, now, sigrok, sleep


async def reset(dut, bench, **options):
    dut.uio_oe.value, dut.uio_out.value, dut.uo_out.value, dut.rst_n.value = 0, 0, 0b11, 0
    pads = ChipPads(bench, dut, **options)
    await sleep(20)
    dut.rst_n.value = 1
    await sleep(20)
    return pads


@judged
async def test_good_chip(dut, bench):
    pads = await reset(dut, bench, open_drain=(4, 5), rise_ns=100, fall_ns=20)
    assert int(dut.uio_in.value) == 0xFF and int(dut.ui_in.value) == 0b11, "released pads read 1"
    dut.uio_oe.value, dut.uio_out.value = 0b0001_0101, 0b0000_0001  # P0 high, P2 low, P4 open drain low
    await sleep(100)
    assert int(dut.uio_in.value) == 0b1110_1011
    pads.wire[1].drive("outside", 0)
    pads.wire[9].drive("outside", 0)
    await sleep(1)
    assert int(dut.uio_in.value) == 0b1110_1001 and int(dut.ui_in.value) == 0b01
    dut.uo_out.value = 0b01
    await sleep(1)
    assert pads.out[9].level == 0 and pads.out[8].level == 1


@judged
async def test_x_before_reset_is_allowed(dut, bench):
    unknown = LogicArray("X" * 8)
    dut.rst_n.value, dut.uio_oe.value, dut.uio_out.value, dut.uo_out.value = 1, unknown, unknown, unknown
    ChipPads(bench, dut)
    await sleep(50)
    bench.expect()
    dut.rst_n.value = 0  # a reset that does not reach the outputs
    await sleep(50)
    bench.expect("x_on_pad", "reset_drive")


@judged
async def test_rise_time(dut, bench):
    """30 % to 70 % takes rise_ns, and a line that is pulled low again early never gets to 70 %."""
    w = bench.wire("w", open_drain=True, rise_ns=300, fall_ns=30)
    seen = []
    w.on_cross(lambda percent, up, t: seen.append((percent, up, t)))
    w.drive("a", 0)
    await sleep(500)
    w.drive("a", None)
    await sleep(2000)
    (p1, u1, t1), (p2, u2, t2), (p3, u3, t3), (p4, u4, t4) = seen
    assert (p1, u1, p2, u2) == (70, False, 30, False) and abs(t2 - t1 - 30) < 0.01
    assert (p3, u3, p4, u4) == (30, True, 70, True) and abs(t4 - t3 - 300) < 0.01
    del seen[:]
    w.drive("a", 0)
    await sleep(500)
    w.drive("a", None)
    await sleep(200)
    w.drive("a", 0)
    await sleep(500)
    assert [s[:2] for s in seen] == [(70, False), (30, False), (30, True), (30, False)], seen


@judged
async def test_wired_and(dut, bench):
    w = bench.wire("w", open_drain=True)
    w.drive("a", 0)
    w.drive("b", 0)
    w.drive("a", None)
    assert w.level == 0 and w.holders == {"b"}
    w.drive("b", None)
    assert w.level == 1


# --- planted errors ------------------------------------------------------------------------------------------------


@judged
async def test_planted_open_drain_high(dut, bench):
    await reset(dut, bench, open_drain=(4, 5))
    planted = now()
    dut.uio_oe.value, dut.uio_out.value = 1 << 5, 1 << 5
    await sleep(10)
    (f,) = bench.expect("driven_high")
    assert f.judge == "P5" and abs(f.time - planted) < 0.01, f


@judged
async def test_planted_contention(dut, bench):
    pads = await reset(dut, bench)
    pads.wire[3].drive("outside", 0)
    dut.uio_oe.value, dut.uio_out.value = 1 << 3, 1 << 3
    await sleep(10)
    bench.expect("contention")


@judged
async def test_planted_x(dut, bench):
    await reset(dut, bench)
    for port, value, pad in (("uio_oe", "0000000X", "P0"), ("uio_out", "X0000000", "P7"), ("uo_out", "0000000Z", "uo_out[0]")):
        dut.uio_oe.value = 0x80
        await sleep(5)
        assert not bench.faults, "an unknown value behind a disabled driver is not on the pad"
        old = int(getattr(dut, port).value)
        getattr(dut, port).value = LogicArray(value)
        await sleep(5)
        (f,) = bench.expect("x_on_pad")
        assert f.text.startswith(pad), f
        getattr(dut, port).value = old
        await sleep(5)


@judged
async def test_planted_drive_in_reset(dut, bench):
    await reset(dut, bench)
    dut.uio_oe.value = 1 << 6  # keeps driving when reset comes
    await sleep(10)
    dut.rst_n.value = 0
    await sleep(10)
    assert "P6" in bench.expect("reset_drive")[0].text
    dut.uio_oe.value = 0
    await sleep(5)
    dut.uo_out.value = 0b01
    await sleep(5)
    assert "P9" in bench.expect("reset_drive")[0].text
    dut.uo_out.value = 0b11


@judged
async def test_missing_sigrok_is_a_failure(dut, bench):
    w = bench.wire("w")
    path = Recorder([w]).write_sigrok("sim_build/one.sr", 10**6)
    with mock.patch.dict(os.environ, {"PATH": "/nowhere"}):
        try:
            sigrok(path, "uart", {"rx": "w"}, ["rx-data"])
        except SigrokMissing as e:
            assert "not installed" in str(e)
        else:
            raise AssertionError("a missing sigrok passed in silence")


@judged
async def test_unexpected_fault_fails_a_test(dut, bench):
    """The other tests rely on this: a fault that nobody expected must fail the test."""
    bench.wire("w", open_drain=True).drive("bad", 1)
    try:
        bench.expect()
    except AssertionError as e:
        assert "driven_high" in str(e)
    else:
        raise AssertionError("a fault went unnoticed")


@judged
async def test_vcd(dut, bench):
    """The VCD file says the same as the wires. Read back here without any tool."""
    wires = [bench.wire(n) for n in ("a", "b")]
    rec, want = Recorder(wires), {w.name: [(0.0, 1)] for w in wires}
    for _ in range(50):
        await sleep(bench.rng.uniform(0.01, 30))
        w = bench.rng.choice(wires)
        w.drive("t", 1 - w.level)
        want[w.name].append((now(), w.level))
    names, got, t, t0 = {}, {}, 0, None
    for line in open(rec.write_vcd("sim_build/two.vcd")):
        if line.startswith("$var"):
            _, _, _, code, name, _ = line.split()
            names[code], got[name] = name, []
        elif line[0] == "#":
            t = int(line[1:]) / 1000
            t0 = t if t0 is None else t0
        elif line[0] in "01":
            got[names[line[1]]].append((t, int(line[0])))
    for name in want:
        want[name][0] = (t0, 1)
        assert got[name] == [(round(a, 3), b) for a, b in want[name]], name
