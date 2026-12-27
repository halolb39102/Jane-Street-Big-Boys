# SPDX-License-Identifier: Apache-2.0
"""SPI controller against device, and sigrok as a third opinion."""
from judges import Recorder, SpiController, SpiDevice, judged, sigrok, sleep


def bus(bench):
    bench.wires.clear()
    return [bench.wire(n) for n in ("sck", "mosi", "miso", "cs")]


def words(bench, bits, n):
    return [bench.rng.randrange(1 << bits) for _ in range(n)]


@judged
async def test_all_modes(dut, bench):
    """Four modes, both bit orders, several word lengths, a slow device. Both sides and sigrok agree."""
    for mode in range(4):
        for lsb_first in (False, True):
            bits = bench.rng.choice((4, 5, 7, 8, 9, 12, 16, 24, 32))
            wires = bus(bench)
            rec = Recorder(wires)
            out, back = words(bench, bits, 6), words(bench, bits, 6)
            device = SpiDevice(bench, *wires, mode=mode, bits=bits, lsb_first=lsb_first, reply=back,
                               out_delay_ns=bench.rng.uniform(0, 40), off_delay_ns=10)
            controller = SpiController(bench, *wires, mode=mode, bits=bits, lsb_first=lsb_first, period_ns=100)
            await sleep(100)
            got = await controller.transfer(out)
            await sleep(100)
            where = f"mode {mode}, {bits} bits, lsb first {lsb_first}"
            assert device.transfers[-1].words == out, where
            assert got == back, where
            bench.expect()
            path = rec.write_sigrok("sim_build/spi.sr", 500_000_000)
            options = dict(clk="sck", mosi="mosi", miso="miso", cs="cs", cpol=mode >> 1, cpha=mode & 1, wordsize=bits,
                           bitorder="lsb-first" if lsb_first else "msb-first")
            assert [int(x, 16) for x in sigrok(path, "spi", options, ["mosi-data"])] == out, where
            assert [int(x, 16) for x in sigrok(path, "spi", options, ["miso-data"])] == back, where


@judged
async def test_all_word_lengths(dut, bench):
    for bits in range(1, 33):
        wires, mode = bus(bench), bench.rng.randrange(4)
        out, back = words(bench, bits, 3), words(bench, bits, 3)
        device = SpiDevice(bench, *wires, mode=mode, bits=bits, reply=back)
        assert await SpiController(bench, *wires, mode=mode, bits=bits).transfer(out) == back, (bits, mode)
        assert device.transfers[-1].words == out, (bits, mode)


@judged
async def test_reply_depends_on_command(dut, bench):
    wires = bus(bench)
    SpiDevice(bench, *wires, reply=lambda i, seen: 0 if i == 0 else seen[0] ^ i)
    assert await SpiController(bench, *wires).transfer([0x9F, 0, 0]) == [0, 0x9E, 0x9D]


@judged
async def test_cs_rises_at_any_moment(dut, bench):
    """Cut a transfer at many moments. The device keeps whole words only, lets go of MISO, and the next one works."""
    for mode in range(4):
        wires = bus(bench)
        device = SpiDevice(bench, *wires, mode=mode, reply=[0x81, 0x42, 0x24], out_delay_ns=15, allow_partial=True)
        controller = SpiController(bench, *wires, mode=mode)
        for _ in range(60):
            cut = bench.rng.uniform(1, 2400)
            await controller.transfer([0xC3, 0x5A, 0x96], cut_ns=cut)
            t = device.transfers[-1]
            edge = 50 + (50 if mode & 1 else 0)  # the first sampling edge
            sampled = max(0, int((cut - edge) // 100) + 1) if cut > edge else 0
            assert len(t.words) * 8 + t.partial[0] == sampled, (mode, cut, t)
            stream = 0xC35A96 >> 24 - sampled if sampled else 0
            seen = 0
            for w in t.words:
                seen = seen << 8 | w
            assert seen << t.partial[0] | t.partial[1] == stream, (mode, cut, t)
            assert not wires[2].driven, "MISO is still driven after CS rose"
        assert await controller.transfer([1, 2, 3]) == [0x81, 0x42, 0x24]


# --- planted errors ------------------------------------------------------------------------------------------------


async def one(bench, controller=None, device=None, cut=None):
    wires = bus(bench)
    d = SpiDevice(bench, *wires, reply=[0x55, 0xAA], **{"mode": 0, **(device or {})})
    c = SpiController(bench, *wires, **{"mode": 0, **(controller or {})})
    await sleep(100)
    got = await c.transfer([0xA5, 0x5A], cut_ns=cut)
    return wires, c, d, got


@judged
async def test_planted_slow_device(dut, bench):
    """The answer arrives 2 ns before the edge, and the controller needs 5. Then after the edge: also wrong data."""
    await one(bench, device=dict(out_delay_ns=48))
    assert "stable for 2.000 ns" in bench.expect("miso_setup")[0].text
    *_, got = await one(bench, device=dict(out_delay_ns=60))
    assert got != [0x55, 0xAA]
    bench.expect("miso_floating")  # even the first bit is not there yet


@judged
async def test_planted_miso_hold(dut, bench):
    await one(bench, controller=dict(hold_ns=60), device=dict(out_delay_ns=5))
    bench.expect("miso_hold")


@judged
async def test_planted_wrong_mode(dut, bench):
    """Same CPOL, other CPHA: data moves on the edge that samples."""
    *_, d, _ = await one(bench, controller=dict(mode=1), device=dict(mode=0))
    assert d.transfers[-1].words != [0xA5, 0x5A]
    kinds = {f.kind for f in bench.faults}
    assert "mosi_hold" in kinds or "mosi_setup" in kinds, kinds
    bench.faults.clear()


@judged
async def test_planted_wrong_idle_level(dut, bench):
    await one(bench, controller=dict(mode=3), device=dict(mode=0))
    assert "sck_idle" in {f.kind for f in bench.faults}
    bench.faults.clear()
    # Only when CS rises: right after the last sampling edge, SCK is still high.
    await one(bench, cut=50 + 100 * 7 + 20)
    assert "when CS rises" in bench.expect("sck_idle")[0].text
    # Only when CS falls.
    sck, mosi, miso, cs = bus(bench)
    SpiDevice(bench, sck, mosi, miso, cs)
    for wire, level in ((sck, 1), (cs, 0), (sck, 0), (cs, 1)):
        wire.drive("bad controller", level)
        await sleep(50)
    assert "when CS falls" in bench.expect("sck_idle")[0].text


@judged
async def test_planted_partial_word(dut, bench):
    await one(bench, cut=50 + 100 * 10 + 20)
    assert "after 3 of 8 bits" in bench.expect("partial_word")[0].text


@judged
async def test_planted_mosi_timing(dut, bench):
    await one(bench, device=dict(setup_ns=51))
    bench.expect("mosi_setup")
    await one(bench, device=dict(hold_ns=51))
    bench.expect("mosi_hold")


@judged
async def test_planted_clock_and_select_timing(dut, bench):
    await one(bench, device=dict(sck_min_ns=51))
    bench.expect("sck_width")
    await one(bench, controller=dict(lead_ns=20), device=dict(cs_setup_ns=30))
    bench.expect("cs_setup")
    await one(bench, controller=dict(lag_ns=20), device=dict(cs_hold_ns=30))
    bench.expect("cs_hold")
    _, c, _, _ = await one(bench, device=dict(cs_high_ns=150))
    bench.expect()
    await c.transfer([1])
    assert "high for 100.000 ns" in bench.expect("cs_high")[0].text


@judged
async def test_planted_nobody_answers(dut, bench):
    await SpiController(bench, *bus(bench)).transfer([0])
    bench.expect("miso_floating")
