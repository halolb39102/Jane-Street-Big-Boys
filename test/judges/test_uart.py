# SPDX-License-Identifier: Apache-2.0
"""UART sender against receiver, and sigrok as a third opinion."""
from judges import Recorder, UartFormat, UartRx, UartTx, judged, sigrok, sleep


def pair(bench, fmt, **options):
    line = bench.wire("line")
    return line, UartTx(bench, line, fmt, **options), UartRx(bench, line, fmt)


def ask_sigrok(rec, fmt, name):
    path = rec.write_sigrok(f"sim_build/{name}.sr", max(round(fmt.baud * 40), 10**6))
    options = dict(rx="line", baudrate=round(fmt.baud), data_bits=fmt.bits, parity=fmt.parity)
    return sigrok(path, "uart", options, ["rx-data", "rx-parity-err", "rx-warnings", "rx-break"])


@judged
async def test_all_formats(dut, bench):
    """Every format, slow and fast, with clock error and jitter. Our receiver and sigrok read what was sent."""
    n = 0
    for bits in (7, 8):
        for parity in ("none", "even", "odd"):
            for stop in (1, 2):
                n += 1
                fmt = UartFormat(bench.rng.choice((9600, 115200, 1e6, 3e6)), bits, parity, stop)
                error, jitter = bench.rng.uniform(-0.015, 0.015), 0.04 * fmt.bit_ns
                bench.wires.clear()
                line = bench.wire("line")
                rec = Recorder([line])
                tx = UartTx(bench, line, fmt, clock_error=error, jitter_ns=jitter)
                rx = UartRx(bench, line, fmt)
                data = bytes([0, (1 << bits) - 1, 0x55, 0x2A] + [bench.rng.randrange(1 << bits) for _ in range(12)])
                await sleep(2 * fmt.bit_ns)
                await tx.send(data)
                await sleep(2 * fmt.bit_ns)
                assert rx.data == data, f"{fmt}: {rx.data.hex()} instead of {data.hex()}"
                bench.expect()
                assert ask_sigrok(rec, fmt, f"uart{n}") == [f"{b:02X}" for b in data], fmt
    assert n == 12


@judged
async def test_gaps_and_back_to_back(dut, bench):
    fmt = UartFormat(1e6)
    _, tx, rx = pair(bench, fmt)
    data = bytes(bench.rng.randrange(256) for _ in range(40))
    for b in data:
        await tx.frame(b)
        await sleep(bench.rng.choice((0, 0, 1, 700, 5000)))
    await sleep(2000)
    assert rx.data == data


# --- planted errors ------------------------------------------------------------------------------------------------


@judged
async def test_planted_bad_parity(dut, bench):
    for parity in ("even", "odd"):
        fmt = UartFormat(115200, 8, parity)
        bench.wires.clear()
        line, tx, rx = pair(bench, fmt)
        rec = Recorder([line])
        await sleep(2 * fmt.bit_ns)
        await tx.frame(0x41)
        bench.expect()
        await tx.frame(0x42, bad_parity=True)
        await tx.frame(0x43)
        await sleep(2 * fmt.bit_ns)
        (f,) = bench.expect("parity")
        assert "0x42" in f.text and [x.parity_ok for x in rx.frames] == [True, False, True]
        assert "Parity error" in ask_sigrok(rec, fmt, "parity")


@judged
async def test_planted_missing_stop(dut, bench):
    fmt = UartFormat(115200)
    line, tx, rx = pair(bench, fmt)
    rec = Recorder([line])
    await sleep(2 * fmt.bit_ns)
    await tx.frame(0x55)
    await tx.frame(0xA5, missing_stop=True)
    await tx.frame(0x33)
    await sleep(2 * fmt.bit_ns)
    assert "0xA5" in bench.expect("missing_stop")[0].text
    assert rx.data == b"\x55\x33"
    assert "Frame error" in ask_sigrok(rec, fmt, "stop")


@judged
async def test_planted_missing_second_stop(dut, bench):
    """A sender with one stop bit, a format that wants two."""
    line = bench.wire("line")
    tx, rx = UartTx(bench, line, UartFormat(1e6, stop=1)), UartRx(bench, line, UartFormat(1e6, stop=2))
    await tx.send(b"\x01\x02")
    await sleep(20000)
    assert rx.data != b"\x01\x02"
    bench.expect("missing_stop")


@judged
async def test_planted_short_stop(dut, bench):
    _, tx, rx = pair(bench, UartFormat(1e6))
    await tx.frame(0x0F, cut_stop=0.4)
    await tx.frame(0x10)
    await sleep(3000)
    assert "0.40 bits early" in bench.expect("short_stop")[0].text
    assert rx.data == b"\x0f\x10"


@judged
async def test_planted_false_start(dut, bench):
    fmt = UartFormat(115200)
    _, tx, rx = pair(bench, fmt)
    await tx.low(0.3 * fmt.bit_ns)
    await tx.frame(0x7E)
    await sleep(2 * fmt.bit_ns)
    assert "2604.2 ns" in bench.expect("false_start")[0].text
    assert rx.data == b"\x7e"


@judged
async def test_planted_break(dut, bench):
    fmt = UartFormat(115200)
    line, tx, rx = pair(bench, fmt)
    rec = Recorder([line])
    await sleep(2 * fmt.bit_ns)
    await tx.low(15 * fmt.bit_ns)
    await tx.frame(0x7E)
    await sleep(2 * fmt.bit_ns)
    (f,) = bench.expect("break")
    assert "130208.3" in f.text and rx.data == b"\x7e", f
    assert any("Break" in x for x in ask_sigrok(rec, fmt, "break"))


@judged
async def test_planted_clock_error(dut, bench):
    for error in (-0.04, 0.04):
        bench.wires.clear()
        _, tx, _ = pair(bench, UartFormat(1e6), clock_error=error)
        await tx.send(b"\x00\x00")
        await sleep(3000)
        # A fast sender also starts its second frame inside our stop bit.
        bench.expect(*["edge_time", "short_stop"][: 2 if error > 0 else 1])


@judged
async def test_planted_jitter(dut, bench):
    _, tx, _ = pair(bench, UartFormat(1e6), jitter_ns=330)
    await tx.send(bytes([0x55] * 20))
    await sleep(3000)
    assert "edge_time" in {f.kind for f in bench.faults}
    bench.faults.clear()
