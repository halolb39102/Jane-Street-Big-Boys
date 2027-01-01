# SPDX-License-Identifier: Apache-2.0
"""I2C controller against a 24C02, watched by the checker, with sigrok as a third opinion."""
from dataclasses import replace

from judges import (FAST, FAST_PLUS, STANDARD, Eeprom24C02, I2cChecker, I2cController, I2cTiming, Recorder, judged,
                    now, sigrok, sleep)

SPEED = {STANDARD: (600, 100, 500), FAST: (150, 50, 500), FAST_PLUS: (60, 30, 200)}  # rise, fall, target delay


def bus(bench, limits=FAST, rise=None, fall=None, timing=None, controller=None, **target):
    bench.wires.clear()
    r, f, delay = SPEED[limits]
    lines = [bench.wire(n, open_drain=True, rise_ns=r if rise is None else rise, fall_ns=f if fall is None else fall)
             for n in ("scl", "sda")]
    target = {"out_delay_ns": delay, "write_ns": 20000, **target}
    check = I2cChecker(bench, *lines, limits)
    memory = Eeprom24C02(bench, *lines, **target)
    return I2cController(bench, *lines, limits, timing=timing, **(controller or {})), memory, check, Recorder(lines)


def as_sigrok(events):
    """Our events in the words of sigrok's decoder."""
    lines, address, read = [], False, False
    for e in events:
        if e[0] == "byte":
            if address:
                read = e[1] & 1
                lines.append(f"Address {'read' if read else 'write'}: {e[1] >> 1:02X}")
            else:
                lines.append(f"Data {'read' if read else 'write'}: {e[1]:02X}")
            lines.append("ACK" if e[2] else "NACK")
            address = False
        else:
            address = e[0] != "stop"
            lines.append({"start": "Start", "restart": "Start repeat", "stop": "Stop"}[e[0]])
    return lines


def ask_sigrok(rec, name):
    path = rec.write_sigrok(f"sim_build/{name}.sr", 50_000_000)
    lines = sigrok(path, "i2c", dict(scl="scl", sda="sda"),
                   ["start", "repeat-start", "stop", "ack", "nack", "address-read", "address-write", "data-read", "data-write"])
    return [x for x in lines if x not in ("Read", "Write")]  # the direction bit, which the address line repeats


@judged
async def test_memory(dut, bench):
    """Write a page and read it back in all three speeds. All three observers saw the same traffic."""
    for limits in SPEED:
        c, memory, check, rec = bus(bench, limits)
        await sleep(20000)
        start = bench.rng.randrange(32) * 8
        data = bytes(bench.rng.randrange(256) for _ in range(8))
        assert await c.write_memory(0x50, start, data) == 10
        await sleep(20000)
        assert memory.memory[start : start + 8] == data
        assert await c.read_memory(0x50, start, 8) == data
        bench.expect()
        assert check.events[:3] == [("start",), ("byte", 0xA0, True), ("byte", start, True)]
        assert check.events[-2:] == [("byte", data[-1], False), ("stop",)]
        assert ask_sigrok(rec, "i2c") == as_sigrok(check.events), limits.name
        for symbol in ("tHD;STA", "tLOW", "tHIGH", "tSU;STA", "tHD;DAT", "tSU;DAT", "tr", "tf", "tSU;STO", "tBUF",
                       "1/fSCL", "tVD;DAT", "tVD;ACK"):
            assert symbol in check.measured, f"{symbol} was never measured in {limits.name}"


@judged
async def test_like_the_real_part(dut, bench):
    """Page wrap, reading on past the end, other addresses, and no answer while it writes."""
    c, memory, _, _ = bus(bench, write_ns=60000)
    await c.write_memory(0x50, 6, b"abcd")
    assert await c.read_memory(0x50, 6, 1) is None, "answered while it was writing"
    await sleep(60000)
    assert (memory.memory[6:8], memory.memory[0:2]) == (b"ab", b"cd"), "no wrap inside the page"
    memory.memory[0xFF], memory.memory[0] = 0x12, 0x34
    assert await c.read_memory(0x50, 0xFF, 2) == b"\x12\x34"
    assert await c.write_memory(0x51, 0, b"x") == 0


@judged
async def test_refuse_a_byte(dut, bench):
    for n in range(5):
        c, _, check, rec = bus(bench, refuse=[n])
        await sleep(1000)
        assert await c.write_memory(0x50, 8, b"\x11\x22\x33") == n
        assert [e[2] for e in check.events if e[0] == "byte"] == [True] * n + [False]
        assert ask_sigrok(rec, "refuse") == as_sigrok(check.events)


@judged
async def test_clock_stretching(dut, bench):
    """The target holds SCL after some bytes. The transfer is right, later, and breaks no limit."""
    c, memory, check, _ = bus(bench, stretch_ns={0: 7000, 1: 100, 3: 30000})
    await c.write_memory(0x50, 0, b"\x11\x22\x33")
    await sleep(20000)
    assert memory.memory[:3] == b"\x11\x22\x33"
    assert await c.read_memory(0x50, 0, 3) == b"\x11\x22\x33"
    assert check.measured["tLOW"][1] > 30000


@judged
async def test_target_holds_sda(dut, bench):
    """A target that lost count holds SDA. The controller notices, clocks it free, and goes on."""
    c, memory, _, _ = bus(bench)
    memory.memory[0] = 0x77
    memory.hold_sda(clocks=5)
    await sleep(3000)
    assert not await c.start()
    bench.expect("bus_stuck")
    assert await c.recover()
    bench.expect("start_stop_in_byte")  # the recovery ends with a STOP that belongs to no byte
    assert await c.read_memory(0x50, 0, 1) == b"\x77"


# --- planted errors: one for every limit ---------------------------------------------------------------------------


async def traffic(c):
    """Uses every timing at least once: write, repeated START, read, and a START right after a STOP."""
    await sleep(3000)
    await c.write_memory(0x50, 0, b"\xa5")
    await sleep(20000)
    await c.read_memory(0x50, 0, 2)
    await c.read_memory(0x50, 0, 1)  # at once, for tBUF


@judged
async def test_planted_times(dut, bench):
    """Each limit broken alone, in each speed. The checker names that limit and no other, and says by how much."""
    for limits in SPEED:
        r, f, delay = SPEED[limits]
        lo, hi = 0.3567, 1.2040  # an RC edge reaches 30 % and 70 % after this many time constants
        cr, cf = r / 0.8473, f / 0.8473
        full = I2cTiming.for_mode(limits)
        plan = {
            # field of the controller, value that is 10 % too short once the edges are counted, name of the limit
            "low": ("tLOW", 0.9 * limits.low_min - lo * cr, dict(high=limits.period_min), 0.1 * limits.low_min),
            "high": ("tHIGH", 0.9 * limits.high_min - lo * cf, dict(low=limits.period_min), 0.1 * limits.high_min),
            "hd_sta": ("tHD;STA", 0.9 * limits.hd_sta_min - lo * cf, {}, 0.1 * limits.hd_sta_min),
            "su_sta": ("tSU;STA", 0.9 * limits.su_sta_min - lo * cf, {}, 0.1 * limits.su_sta_min),
            "su_sto": ("tSU;STO", 0.9 * limits.su_sto_min - lo * cr, {}, 0.1 * limits.su_sto_min),
            "buf": ("tBUF", 0.9 * limits.buf_min - lo * cf, {}, 0.1 * limits.buf_min),
        }
        for field, (symbol, value, others, short) in plan.items():
            c, *_ = bus(bench, limits, timing=replace(full, **{field: value}, **others))
            await sleep(3000)
            await traffic(c)
            for fault in bench.expect(symbol):
                by = float(fault.text.split("by ")[1].split()[0])
                # The plan takes each edge to start at the very top. After 540 ns of HIGH in Fast-mode the line is at
                # 98.4 %, so it falls to 70 % 59 ns x ln(1 / 0.984) = 1.0 ns sooner. The other cases are smaller.
                assert abs(by - short) < 1.5, f"{limits.name}: planted {short:.1f} ns, reported: {fault}"


@judged
async def test_planted_frequency(dut, bench):
    """LOW and HIGH are long enough, but together too short."""
    for limits in SPEED:
        c, *_ = bus(bench, limits, rise=limits.rise_min + 5, fall=limits.fall_min + 5,
                    timing=replace(I2cTiming.for_mode(limits), low=limits.low_min + 5, high=limits.high_min + 5))
        await traffic(c)
        bench.expect("1/fSCL")


@judged
async def test_planted_data_too_early(dut, bench):
    """SDA moves together with SCL, before SCL is low."""
    for limits in SPEED:
        c, *_ = bus(bench, limits, timing=replace(I2cTiming.for_mode(limits), data=1))
        await traffic(c)
        bench.expect("tHD;DAT")


@judged
async def test_planted_data_too_late(dut, bench):
    """Set-up time too short: tSU;DAT. The controller holds SCL low itself, so tVD;DAT does not apply to it."""
    for limits in SPEED:
        slow = replace(I2cTiming.for_mode(limits), low=3 * limits.vd_dat_max)
        c, *_ = bus(bench, limits, timing=replace(slow, data=1.2 * limits.vd_dat_max))
        await traffic(c)
        bench.expect()
        c, *_ = bus(bench, limits, timing=replace(I2cTiming.for_mode(limits), data=I2cTiming.for_mode(limits).low))
        await traffic(c)
        assert "tSU;DAT" in {f.kind for f in bench.faults}
        bench.faults.clear()


@judged
async def test_planted_late_target(dut, bench):
    """A target that does not hold SCL, and gives its bits late: tVD;DAT."""
    for limits in SPEED:
        c, *_ = bus(bench, limits, out_delay_ns=1.2 * limits.vd_dat_max,
                    timing=replace(I2cTiming.for_mode(limits), low=3 * limits.vd_dat_max))
        await traffic(c)
        assert {f.kind for f in bench.faults} == {"tVD;DAT", "tVD;ACK"}, bench.faults
        bench.faults.clear()


@judged
async def test_planted_late_acknowledge(dut, bench):
    c, *_ = bus(bench, out_delay_ns=1000, timing=replace(I2cTiming.for_mode(FAST), low=3000))
    await sleep(3000)
    await c.write_memory(0x50, 0, b"\x00")
    kinds = {f.kind for f in bench.faults}
    assert "tVD;ACK" in kinds and kinds <= {"tVD;ACK", "tVD;DAT"}, bench.faults
    bench.faults.clear()


@judged
async def test_planted_edges(dut, bench):
    for limits in SPEED:
        roomy = replace(I2cTiming.for_mode(limits), low=4 * limits.low_min, high=4 * limits.high_min)
        plan = [("tr", dict(rise=1.1 * limits.rise_max)), ("tf", dict(fall=1.1 * limits.fall_max))]
        if limits.rise_min:
            plan.append(("tr", dict(rise=0.5 * limits.rise_min)))
        if limits.fall_min:
            plan.append(("tf", dict(fall=0.5 * limits.fall_min)))
        for symbol, edges in plan:
            for name in ("scl", "sda"):  # one wire at a time, or one check could hide that the other is broken
                c, *_ = bus(bench, limits, timing=replace(roomy, data=1.5 * limits.fall_max))
                for which, ns in edges.items():
                    setattr(bench.wires[name], f"{which}_ns", ns)
                await traffic(c)
                assert symbol in {f.kind for f in bench.faults}, (limits.name, name, edges)
                assert {f.kind for f in bench.faults} <= {symbol, "tVD;DAT", "tVD;ACK"}, bench.faults
                bench.faults.clear()


@judged
async def test_planted_stop_in_byte(dut, bench):
    c, _, check, _ = bus(bench)
    await c.start()
    for bit in (1, 0, 1):
        await c._clock(bit)
    await c.stop()
    assert "after 3 bits" in bench.expect("start_stop_in_byte")[0].text


@judged
async def test_planted_void_message(dut, bench):
    c, *_ = bus(bench)
    c.sda.drive("noise", 0)
    await sleep(2000)
    c.sda.drive("noise", None)
    await sleep(2000)
    bench.expect("void_message")


@judged
async def test_planted_endless_stretch(dut, bench):
    c, *_ = bus(bench, stretch_ns={0: 50000}, controller=dict(stretch_max_ns=20000))
    await c.start()
    await c.write(0xA0)
    await c.write(0x00)
    assert "20000 ns" in bench.expect("scl_stuck")[0].text


@judged
async def test_planted_second_controller(dut, bench):
    c, *_ = bus(bench)
    await c.start()
    c.scl.on_level(lambda level, _: None if level else c.sda.drive("other", 0))
    await c.write(0xA0)
    bench.expect("arbitration_lost")


@judged
async def test_planted_push_pull_driver(dut, bench):
    c, *_ = bus(bench)
    c.sda.drive("wrong chip", 1)
    await sleep(100)
    bench.expect("driven_high")
