# SPDX-License-Identifier: Apache-2.0
"""The first test set for the whole chip. Pins only, so it also runs on the gate-level netlist.

Every expectation comes from docs/isa.md and docs/interfaces.md. What the documents leave open is not tested here:
see "Open questions" in docs/verification.md.
"""
import cocotb
from cocotb.triggers import Combine

import hs_host as hs
from chip import CLOCK, chip_test
from judges import (FAST, STANDARD, Eeprom24C02, I2cChecker, I2cController, SpiController, SpiDevice, UartFormat, UartRx,
                    UartTx, now, sleep)
from tools.hindsight.isa import assemble

SPI, I2C, UART = (0, 1, 2, 3), (4, 5), (6, 7)  # the pads in docs/interfaces.md, "Pins"
ECHO = "loop: pull lsb\nmov X, OSR\npush x\njmp loop\n"


def per(baud):
    """PER and PERF of the UART programs for this rate."""
    sixteenths = round(16e9 / CLOCK / baud)
    return dict(P=sixteenths >> 4, F=sixteenths & 15)


# --- registers and memories -------------------------------------------------------------------------------------------


@chip_test()
async def test_reset_values(chip):
    """Every register after reset, and every pad released."""
    h = chip.host
    regs = await h.read(hs.REG, 0, 12)
    want = {hs.ID: 0x48534431, hs.RUN: 0, hs.STATUS: 0x0F000000, hs.IRQ: 0, hs.IRQ_EN: 0, hs.WATCH: 0x3FF, hs.LOGCTL: 0,
            hs.REPLAY_H: 0, hs.REPLAY_N: 0}
    for reg, value in want.items():
        assert regs[reg] == value, f"register 0x{reg:02X} is 0x{regs[reg]:08X} after reset, expected 0x{value:08X}"
    for t in range(4):
        word, poly, start = await h.read(hs.REG, hs.MAP + 4 * t, 3)
        assert (word >> 16, poly, start) == (0x10, 0, 0), f"thread {t}: OD, TRK, POLY or START is wrong: 0x{word:08X} 0x{poly:X} 0x{start:X}"
    for p in range(10):
        assert not (chip.pads.wire[p].driven if p < 8 else chip.pads.out[p].level == 0), f"P{p} is driven after reset"
    levels = {n: chip.pads.host[n].level for n in ("frozen", "running", "irq", "fault")}
    assert not any(levels.values()), levels
    assert int(chip.dut.uo_out.value) >> 7 == 0


@chip_test()
async def test_now_counts_clocks(chip):
    """NOW goes up by one per clock."""
    h = chip.host
    a, t0 = await h.get(hs.NOW), now()
    await chip.clocks(5000)
    b, t1 = await h.get(hs.NOW), now()
    assert abs((b - a) % (1 << 22) - (t1 - t0) / CLOCK) <= 2


@chip_test()
async def test_registers_read_back(chip):
    """Each writable register keeps what was written, and no other register changes with it."""
    h, rng = chip.host, chip.rng
    masks = {hs.IRQ_EN: 0x1F, hs.WATCH: 0x3FF, hs.REPLAY_H: 0x3FFFFF, hs.REPLAY_N: 1024}  # the largest legal values
    for t in range(4):
        masks.update({hs.MAP + 4 * t: 0xFFFFFF, hs.POLY + 4 * t: 0xFFFF, hs.START + 4 * t: 0x1FF})

    async def everything():
        return dict(zip(range(8, 12), await h.read(hs.REG, 8, 4))) | {hs.IRQ_EN: await h.get(hs.IRQ_EN)} | {
            a: v for t in range(4) for a, v in zip(range(hs.MAP + 4 * t, hs.MAP + 4 * t + 3), await h.read(hs.REG, hs.MAP + 4 * t, 3))}

    values = await everything()
    for reg in rng.sample(sorted(masks), len(masks)):
        for value in (masks[reg], 0, rng.randrange(masks[reg] + 1)):
            await h.set(reg, value)
            values[reg] = value
            got = await everything()
            assert got == values, f"after writing 0x{value:X} to 0x{reg:02X}: " + ", ".join(
                f"0x{r:02X} reads 0x{got[r]:X} instead of 0x{values[r]:X}" for r in values if got[r] != values[r])


@chip_test()
async def test_memories_read_back(chip):
    """All 512 + 1024 words, then again with every bit flipped, in long transfers. Then single words in random order."""
    h, rng = chip.host, chip.rng
    await h.set(hs.LOGCTL, 8)  # replay mode: the log can be written
    for space, size in ((hs.PROG, 512), (hs.LOG, 1024)):
        words = [rng.getrandbits(32) for _ in range(size)]
        for data in (words, [w ^ 0xFFFFFFFF for w in words]):
            await h.write(space, 0, data)
            got = await h.read(space, 0, size)
            bad = [i for i in range(size) if got[i] != data[i]]
            assert not bad, f"space {space}: {len(bad)} wrong words, first at {bad[0]}: wrote 0x{data[bad[0]]:08X}, read 0x{got[bad[0]]:08X}"
        for _ in range(20):
            a, w = rng.randrange(size), rng.getrandbits(32)
            await h.write(space, a, [w])
            data[a] = w
            a = rng.randrange(size)
            assert (await h.read(space, a)) == [data[a]], f"space {space} word {a}"
    await h.set(hs.LOGCTL, 0)
    await chip.check_clean()


@chip_test()
async def test_cs_rises_after_every_bit(chip):
    """A transfer may end anywhere. Whole words before the cut are written, and the next transfer works."""
    h, rng = chip.host, chip.rng
    for bits in range(16 + 64 + 1):
        a = rng.randrange(510)
        old, new = [rng.getrandbits(32) for _ in range(2)], [rng.getrandbits(32) for _ in range(2)]
        await h.write(hs.PROG, a, old)
        await h.transfer(h.header(hs.PROG, a, 1) + b"".join(w.to_bytes(4, "big") for w in new), bits=bits)
        want = [new[i] if bits >= 16 + 32 * (i + 1) else old[i] for i in range(2)]
        got = await h.read(hs.PROG, a, 2)
        assert got == want, f"write cut after {bits} bits: read {got[0]:08X} {got[1]:08X}, expected {want[0]:08X} {want[1]:08X}"
    for bits in range(24 + 33):
        await h.transfer(h.header(hs.REG, hs.ID, 0) + bytes(5), bits=bits)
        got = await h.get(hs.ID)
        assert got == hs.ID_VALUE, f"after a read that was cut after {bits} bits, ID reads 0x{got:08X}"
    await chip.check_clean()


@chip_test()
async def test_fifo_and_cut_transfers(chip):
    """Bytes through a program that sends back what it gets. Cut transfers lose nothing that was complete."""
    h = chip.host
    await h.load(assemble(ECHO))
    await h.configure(0, [])
    await h.start(0)
    for bits in range(16, 16 + 24 + 1):
        await h.transfer(h.header(hs.FIFO, 0, 1) + b"\xa1\xb2\xc3", bits=bits)
        done = (bits - 16) // 8
        assert await h.receive(0, done) == b"\xa1\xb2\xc3"[:done], f"write cut after {bits} bits"
        await chip.clocks(100)
        assert not (await h.status()).has_data & 1, f"write cut after {bits} bits: one byte too many"
    for bits in range(24, 24 + 24 + 1):
        await h.send(0, b"\x11\x22\x33\x44")
        await chip.clocks(200)
        await h.transfer(h.header(hs.FIFO, 0, 0) + bytes(4), bits=bits)
        first = (await h.receive(0, 1))[0]
        whole, begun = (bits - 24) // 8, (bits - 24 + 7) // 8
        assert first in (0x11 * (whole + 1), 0x11 * (begun + 1)), f"read cut after {bits} bits: next byte is 0x{first:02X}"
        left = first // 0x11 + 1
        assert await h.receive(0, 5 - left) == bytes(0x11 * i for i in range(left, 5))
    await chip.check_clean()


@chip_test()
async def test_fifo_errors(chip):
    """Writing a full FIFO and reading an empty one set HOSTERR. The bytes that fit are kept."""
    h = chip.host
    await h.load(assemble("wait: jmp txempty wait\nsync 60000\nstep adv=1\njmp pin0 loop\nloop: pull lsb\nmov X, OSR\npush x\njmp loop\n"))
    await h.configure(0, [])
    await h.start(0)
    await h.fifo_read(0, 1)
    status = await h.status()
    assert status.hosterr and chip.pads.host["fault"].level, f"no HOSTERR after reading an empty FIFO: {status}"
    assert (await h.irq()) & 16, "no fault interrupt"
    await h.clear()
    await chip.check_clean()
    await h.fifo_write(0, b"\x01\x02\x03\x04")
    await chip.check_clean()
    assert not (await h.status()).has_room & 1
    await h.fifo_write(0, b"\x05")
    assert (await h.status()).hosterr, "no HOSTERR after writing a full FIFO"
    await h.clear()
    assert await h.receive(0, 4) == b"\x01\x02\x03\x04"


@chip_test()
async def test_thread_state_after_start(chip):
    """docs/isa.md, "State of a thread". The thread waits for a byte, so nothing but PC and T has moved."""
    h = chip.host
    await h.load(assemble("mov X, 1\nmov Y, 2\nmov OSR, 3\nmov CNT, 4\nmov CRC, 5\nmov PER, 6\nmov PERF, 7\nmark\npull\n"
                          "pull\nhere: jmp here", org=100))
    for t in range(4):
        await h.configure(t, [], 100)
        await h.start(t)
        await chip.clocks(200)
        s = await h.state(t)
        want = dict(X=1, Y=2, OSR=3, ISR=0, CNT=4, CRC=5, PER=0x67, PC=108, flags=0, GAP=65535)
        assert {k: s[k] for k in want} == want, f"thread {t}: {s}"
        assert s["MARK"] == s["T"], s
        await h.configure(t, [], 109)
        await h.start(t)
        await chip.clocks(200)
        s = await h.state(t)
        want = dict(X=0, Y=0, OSR=0, ISR=0, CNT=0, CRC=0, PER=0, PC=109, flags=0, GAP=65535)
        assert {k: s[k] for k in want} == want, f"thread {t} after a second start: {s}"
        assert await h.get(hs.RUN) == (1 << t + 1) - 1
    await h.stop(1, 2)
    assert await h.get(hs.RUN) == 0b1001
    await chip.check_clean()


@chip_test()
async def test_history(chip):
    """Freeze from the host, and read back edges that we made, each at the right clock."""
    h, wire = chip.host, chip.pads.wire
    marks = []
    await chip.clocks(100)
    for _ in range(40):
        p = chip.rng.randrange(10)
        wire[p].drive("outside", 1 - wire[p].level)
        marks.append((now(), p, wire[p].level))
        await sleep(CLOCK * chip.rng.randint(1, 60))
    await chip.clocks(20)
    before = await h.get(hs.LOG_SEQ)
    await h.set(hs.LOGCTL, 1)
    assert (await h.status()).frozen and chip.pads.host["frozen"].level
    wire[0].drive("outside", 1 - wire[0].level)
    await chip.clocks(50)
    assert await h.get(hs.LOG_SEQ) == before, "the frozen log still grows"
    got = await h.history(41)
    pins, t0 = got[0][1], None
    for (t, p, level), (stamp, entry) in zip(marks, got[1:]):
        pins = pins & ~(1 << p) | level << p
        assert entry == pins, f"entry {entry:010b}, expected {pins:010b}"
        t0 = stamp - t / CLOCK if t0 is None else t0
        assert abs(stamp - t / CLOCK - t0) < 1.01, f"P{p} moved {t / CLOCK + t0:.1f} clocks after the first, the log says {stamp}"


@chip_test()
async def test_watch_and_freeze_pin(chip):
    """A pad that is not watched makes no entry. ui_in[3] freezes when LOGCTL says so."""
    h, wire = chip.host, chip.pads.wire
    await h.set(hs.WATCH, 0x3FE)
    await chip.clocks(20)
    seq = await h.get(hs.LOG_SEQ)
    for level in (0, 1, 0, 1):
        wire[0].drive("outside", level)
        await chip.clocks(20)
    assert await h.get(hs.LOG_SEQ) == seq, "P0 is not watched, but was logged"
    wire[1].drive("outside", 0)
    await chip.clocks(20)
    assert await h.get(hs.LOG_SEQ) == seq + 1
    chip.pads.host["freeze"].drive("outside", 1)
    await chip.clocks(20)
    assert not (await h.status()).frozen, "frozen by ui_in[3] although LOGCTL is 0"
    chip.pads.host["freeze"].drive("outside", 0)
    await h.set(hs.LOGCTL, 4)
    await chip.clocks(20)
    chip.pads.host["freeze"].drive("outside", 1)
    await chip.clocks(20)
    assert (await h.status()).frozen, "ui_in[3] did not freeze the log"


@chip_test()
async def test_faults_reach_the_host(chip):
    """LATE, LOST and ILLEGAL, each with its thread: STATUS, IRQ bit 4, both pins, and gone after CLEAR."""
    h, pins = chip.host, chip.pads.host
    # After sync 0 and eight more instructions the clock of the drive has passed. No thread has a mark. 0xE0000000 is an unused operation.
    causes = {"late": "sync 0\n" + "nop\n" * 8 + "step a=W0:0\nhalt", "lost": "back\nhalt", "illegal": ".word 0xE0000000"}
    await h.set(hs.IRQ_EN, 0x10)
    for t, (name, text) in zip(chip.rng.sample(range(4), 3), causes.items()):
        await h.clear()
        await chip.clocks(10)
        assert not pins["fault"].level and not pins["irq"].level, f"before {name}: a fault pin is high after CLEAR"
        await h.load(assemble(text, 100))
        await h.configure(t, [0], start=100)
        await h.start(t)
        await chip.clocks(100)
        status = await h.status()
        assert (status.late, status.lost, status.illegal) == tuple(1 << t if n == name else 0 for n in causes), f"thread {t}, {name}: STATUS is {status}"
        assert await h.get(hs.IRQ) == 0x10, f"{name}: IRQ is 0x{await h.get(hs.IRQ):X}"
        assert pins["fault"].level == 1 and pins["irq"].level == 1, f"{name}: fault pin {pins['fault'].level}, irq pin {pins['irq'].level}"
        assert await h.get(hs.RUN) == 0
    await h.clear()


@chip_test()
async def test_stop_releases_the_wires(chip):
    """A stop releases the wires, drops the actions that still wait, and leaves other threads alone."""
    h, wire = chip.host, chip.pads.wire
    text = "sync 60\nstep a=W0:0 b=W1:1\nadv 30000\nstep a=W0:1 b=W1:0\nhold: jmp hold"
    await h.load(assemble(text))
    await h.configure(0, [0, 1])
    await h.configure(1, [2, 3])
    await h.start(0, 1)
    await chip.clocks(200)
    assert [wire[p].drivers.get("chip") for p in range(4)] == [0, 1, 0, 1], [wire[p].drivers for p in range(4)]
    await h.stop(0)
    await chip.clocks(20)
    assert [wire[p].drivers.get("chip") for p in range(4)] == [None, None, 0, 1], [wire[p].drivers for p in range(4)]
    assert await h.get(hs.RUN) == 2
    await chip.clocks(30_000)
    assert [wire[p].drivers.get("chip") for p in range(4)] == [None, None, 1, 0], "the second action: only thread 1 may still have it"
    await h.stop(1)
    await chip.check_clean()


# --- every program with its judge ----------------------------------------------------------------------------------------


@chip_test()
async def test_uart_tx(chip):
    """Every format at four rates. P8 once, because it has its own pins."""
    for i, (baud, bits, parity, stop) in enumerate(((115200, 8, "none", 1), (921600, 7, "even", 2), (3e6, 8, "odd", 1),
                                                    (3e6, 8, "even", 2), (9600, 8, "none", 1))):
        fmt, pad = UartFormat(baud, bits, parity, stop), 8 if i == 2 else 6
        await chip.run_program(0, "uart_tx", [pad], poly=0x8000, **per(baud), DATA=bits, STOPS=stop,
                               PARITY=("none", "even", "odd").index(parity))
        await chip.clocks(200)
        rx = UartRx(chip.bench, chip.pad(pad), fmt, edge_tolerance=0.1, name=f"rx{i}")
        data = [chip.rng.randrange(1 << bits) for _ in range(1 if baud < 1e4 else 3 if baud < 2e5 else 12)]
        await chip.host.send(0, data)
        await sleep(6 * 12 * fmt.bit_ns)
        assert rx.data == bytes(data), f"{fmt}: sent {bytes(data).hex(' ')}, the line says {rx.data.hex(' ')}"
        await chip.check_clean()
        await chip.host.stop(0)
        chip.let_go(rx)


@chip_test()
async def test_uart_rx(chip):
    """Senders that are 1.5 % off and jitter. Bad parity and a missing stop bit are reported, and the next byte is right."""
    for i, (baud, bits, parity, stop) in enumerate(((115200, 8, "none", 1), (921600, 7, "even", 2), (3e6, 8, "odd", 1))):
        fmt, pad = UartFormat(baud, bits, parity, stop), 9 if i == 2 else 7
        tx = UartTx(chip.bench, chip.pads.wire[pad], fmt, chip.rng.choice((-0.015, 0.015)), 0.03 * fmt.bit_ns, name=f"tx{i}")
        await chip.run_program(1, "uart_rx", [pad], poly=0x8000, **per(baud), DATA=bits, STOPS=stop,
                               PARITY=("none", "even", "odd").index(parity))
        await chip.clocks(100)
        data = bytes(chip.rng.randrange(1 << bits) for _ in range(4 if baud < 2e5 else 16))
        sending = cocotb.start_soon(tx.send(data))
        got = await chip.host.receive(1, len(data))
        assert got == data, f"{fmt}: sent {data.hex(' ')}, received {got.hex(' ')}"
        await sending
        await sleep(3 * fmt.bit_ns)
        assert await chip.host.irq() == 0
        await tx.frame(0x55, **({"bad_parity": True} if parity != "none" else {"missing_stop": True}))
        await sleep(3 * fmt.bit_ns)
        assert await chip.host.irq() == 2, "no IRQ 1 for the bad frame"
        await tx.frame(0x2A)
        assert await chip.host.receive(1, 1) == b"\x2a", "the byte after the bad frame"
        await chip.check_clean()
        await chip.host.stop(1)
        chip.let_go(tx)


@chip_test()
async def test_uart_echo(chip):
    """One thread with gaps between the bytes, then two threads and bytes back to back."""
    fmt = UartFormat(1e6)
    for two in (0, 1):
        tx = UartTx(chip.bench, chip.pads.wire[7], fmt, 0.01, name=f"tx{two}")
        rx = UartRx(chip.bench, chip.pads.wire[6], fmt, name=f"rx{two}")
        await chip.run_program(0, "uart_echo", [7, 6], start=False, **per(1e6), TWO=two)
        await chip.host.configure(1, [7, 6], 32)
        await chip.host.start(*range(1 + two))
        await chip.clocks(100)
        data = bytes(chip.rng.randrange(256) for _ in range(10))
        for b in data:
            await tx.frame(b)
            if not two:
                await sleep(13 * fmt.bit_ns)
        await sleep(25 * fmt.bit_ns)
        assert rx.data == data, f"TWO={two}: sent {data.hex(' ')}, came back {rx.data.hex(' ')}"
        await chip.check_clean()
        await chip.host.stop(0, 1)
        chip.let_go(tx, rx)


@chip_test()
async def test_uart_unknown_baud(chip):
    """The program does not know the rate, and still gets the first byte."""
    for i, baud in enumerate((9600, 115200, 10e6, chip.rng.uniform(2e4, 5e6))):
        fmt = UartFormat(baud)
        tx = UartTx(chip.bench, chip.pads.wire[7], fmt, name=f"tx{i}")
        await chip.run_program(2, "uart_autobaud", [7])
        await chip.clocks(100)
        data = b"U" + bytes(chip.rng.randrange(256) for _ in range(5)) if baud > 1e4 else b"\x55\xa5\x55"
        # 24 edges must come before the program goes back. 0x55 has ten.
        data = data[:1] + b"\x55\x35\x55" + data[1:]
        sending = cocotb.start_soon(tx.send(data))
        got = await chip.host.receive(2, len(data), timeout_us=20000)
        assert got == data, f"{baud:.0f} baud: sent {data.hex(' ')}, received {got.hex(' ')}"
        await sending
        await chip.check_clean()
        await chip.host.stop(2)
        chip.let_go(tx)


@chip_test()
async def test_spi_controller(chip):
    """Four modes, 1 to 7.5 MHz, a device that answers 20 ns late, one byte and several bytes per CS."""
    sck, mosi, miso, cs = (chip.pads.wire[p] for p in SPI)
    for mode in range(4):
        half, length = (4, 8, 30, 4)[mode], mode % 2
        out = [chip.rng.randrange(256) for _ in range(5)]
        back = [chip.rng.randrange(256) for _ in range(5)]
        await chip.run_program(0, "spi_ctrl", SPI, start=False, CPOL=mode >> 1, CPHA=mode & 1, H=half, LENGTH=length)
        await chip.host.start(0)
        await chip.clocks(200)
        device = SpiDevice(chip.bench, sck, mosi, miso, cs, mode, reply=back if length else lambda i, _: back[len(device.transfers) - 1],
                           out_delay_ns=20, setup_ns=10, hold_ns=10, sck_min_ns=0.9 * half * CLOCK, name=f"device{mode}")
        sending = cocotb.start_soon(chip.host.send(0, ([len(out)] if length else []) + out))
        got = await chip.host.receive(0, len(out))
        await sending
        await chip.clocks(300)
        assert list(got) == back, f"mode {mode}: the device sent {bytes(back).hex(' ')}, the program read {got.hex(' ')}"
        want = [out] if length else [[b] for b in out]
        assert [t.words for t in device.transfers] == want, f"mode {mode}: {device.transfers}"
        await chip.check_clean()
        await chip.host.stop(0)
        chip.let_go(device)


@chip_test()
async def test_spi_flash_id(chip):
    device = SpiDevice(chip.bench, *(chip.pads.wire[p] for p in SPI), reply=[0, 0xEF, 0x40, 0x18], out_delay_ns=7, setup_ns=5, hold_ns=5)
    chip.pads.wire[3].drive("pull-up", 1)
    chip.pads.wire[3].drive("pull-up", None)
    device.transfers.clear()
    await chip.run_program(0, "spi_flash_id", SPI)
    got = await chip.host.receive(0, 4)
    assert got[1:] == b"\xef\x40\x18", got.hex(" ")
    await chip.clocks(200)
    assert device.transfers[-1].words[0] == 0x9F
    await chip.check_clean()


@chip_test()
async def test_spi_target(chip):
    """The chip is the device. 1.5 MHz, all modes. The host keeps one spare reply ready, as the program asks."""
    sck, mosi, miso, cs = (chip.pads.wire[p] for p in SPI)
    for mode in range(4):
        controller = SpiController(chip.bench, sck, mosi, miso, cs, mode, period_ns=1e9 / 1.4e6, lead_ns=1500, lag_ns=1500, name=f"controller{mode}")
        await chip.clocks(100)
        await chip.run_program(3, "spi_target", SPI, CPOL=mode >> 1, CPHA=mode & 1)
        for _ in range(3):
            out = [chip.rng.randrange(256) for _ in range(3)]
            back = [chip.rng.randrange(256) for _ in range(4)]
            await chip.host.send(3, back)
            await chip.clocks(100)
            got = await controller.transfer(out)
            assert got == back[:3], f"mode {mode}: the program sent {bytes(back[:3]).hex(' ')}, the bus says {bytes(got).hex(' ')}"
            received = await chip.host.receive(3, 3)
            assert list(received) == out, f"mode {mode}: the bus sent {bytes(out).hex(' ')}, the program read {received.hex(' ')}"
        await chip.check_clean()
        await chip.host.stop(3)
        chip.let_go(controller)


START, WRITE, READ, STOP = range(1, 5)


async def i2c_write(h, thread, data):
    """One command WRITE, fed byte by byte. Returns the ACK bits (0 = acknowledged)."""
    await h.send(thread, [WRITE, len(data)])
    acks = []
    for b in data:
        await h.send(thread, [b])
        acks += await h.receive(thread, 1, timeout_us=5000)
        if acks[-1]:
            break
    return acks


async def i2c_memory(h, thread, address, data):
    """Writes data to a 24C02 with the program i2c_ctrl, and reads it back."""
    await h.send(thread, [START])
    assert await i2c_write(h, thread, [0xA0, address, *data]) == [0] * (2 + len(data)), "the memory did not acknowledge"
    await h.send(thread, [STOP])
    await sleep(150_000)
    await h.send(thread, [START])
    assert await i2c_write(h, thread, [0xA0, address]) == [0, 0]
    await h.send(thread, [START])
    assert await i2c_write(h, thread, [0xA1]) == [0]
    await h.send(thread, [READ, len(data)])
    got = await h.receive(thread, len(data), timeout_us=5000)
    await h.send(thread, [STOP])
    assert got == bytes(data), f"wrote {bytes(data).hex(' ')}, read {got.hex(' ')}"


@chip_test(open_drain=I2C, rise_ns=250, fall_ns=50)
async def test_i2c_controller(chip):
    """Against a 24C02 that stretches the clock, 400 and 100 kHz. The checker measures every limit of the standard."""
    scl, sda = chip.pads.wire[4], chip.pads.wire[5]
    for slow, limits in ((0, FAST), (1, STANDARD)):
        check = I2cChecker(chip.bench, scl, sda, limits, name=limits.name)
        memory = Eeprom24C02(chip.bench, scl, sda, write_ns=100_000, stretch_ns={1: 20_000}, name=f"24C02 {slow}")
        await chip.run_program(1, "i2c_ctrl", I2C, open_drain=3, FULL=1, SLOW=slow)
        await i2c_memory(chip.host, 1, 8 * chip.rng.randrange(32), chip.rng.randbytes(3))
        await sleep(100_000)
        assert check.events[-1] == ("stop",) and [e[0] for e in check.events].count("restart") == 1
        # A byte that is refused: the program reports it and sends a STOP.
        await chip.host.send(1, [START])
        assert await i2c_write(chip.host, 1, [0x42]) == [1]
        await sleep(100_000)
        assert check.events[-2:] == [("byte", 0x42, False), ("stop",)], check.events[-3:]
        await chip.check_clean()
        await chip.host.stop(1)
        chip.let_go(memory, check)


@chip_test(open_drain=I2C, rise_ns=250, fall_ns=50)
async def test_i2c_controller_short(chip):
    """The short program without FULL: a count, then that many bytes."""
    scl, sda = chip.pads.wire[4], chip.pads.wire[5]
    memory = Eeprom24C02(chip.bench, scl, sda, write_ns=1000)
    await chip.run_program(0, "i2c_ctrl", I2C, open_drain=3)
    await chip.host.fifo_write(0, [3, 0xA0, 0x10, 0x12])  # all at once: the program does not wait for a slow host
    assert [b & 1 for b in await chip.host.receive(0, 3)] == [0] * 3
    await sleep(20_000)
    assert memory.memory[0x10] == 0x12
    await chip.check_clean()


@chip_test(open_drain=I2C, rise_ns=250, fall_ns=50)
async def test_i2c_target(chip):
    """The chip is a 256-byte memory. Our controller writes and reads it at 400 and 100 kHz."""
    scl, sda = chip.pads.wire[4], chip.pads.wire[5]
    for limits in (FAST, STANDARD):
        check = I2cChecker(chip.bench, scl, sda, limits, name=limits.name)
        controller = I2cController(chip.bench, scl, sda, limits, name=f"controller {limits.name}")
        await chip.run_program(2, "i2c_target", I2C, open_drain=3, FULL=1)
        await chip.clocks(100)
        address, data = chip.rng.randrange(250), chip.rng.randbytes(4)
        assert await controller.write_memory(0x50, address, data) == 6, "the program did not acknowledge every byte"
        assert await controller.read_memory(0x50, address, 4) == data
        assert await controller.write_memory(0x51, 0, b"x") == 0, "the program answered to another address"
        assert await controller.read_memory(0x50, address + 1, 2) == data[1:3]
        await chip.check_clean()
        await chip.host.stop(2)
        chip.let_go(controller, check)


@chip_test(open_drain=I2C, rise_ns=250, fall_ns=50)
async def test_i2c_target_short(chip):
    """The short program without FULL: write only, and the bytes go to the host."""
    controller = I2cController(chip.bench, chip.pads.wire[4], chip.pads.wire[5], FAST)
    await chip.run_program(2, "i2c_target", I2C, open_drain=3)
    await chip.clocks(100)
    writing = cocotb.start_soon(controller.write_memory(0x50, 0x77, b"\x01\xfe"))
    assert await chip.host.receive(2, 3) == b"\x77\x01\xfe"
    assert await writing == 4
    irq, status = await chip.host.irq(), await chip.host.status()
    assert irq == 1 << 3, f"IRQ is {irq:05b} after the STOP, expected only bit 3. STATUS = {status}"


@chip_test()
async def test_manchester(chip):
    """10BASE-T line code as IEEE 802.3 draws it: a 1 rises in the middle of the bit, a 0 falls. 7 x 0x55, 0xD5, data."""
    wire = chip.pads.wire[0]
    wire.drive("line", 0)
    await chip.run_program(0, "manchester_rx", [0])
    await chip.clocks(100)
    data = chip.rng.randbytes(24)
    receiving = cocotb.start_soon(chip.host.receive(0, len(data)))
    t = now()
    for byte in b"\x55" * 7 + b"\xd5" + data:
        for i in range(8):
            bit = byte >> i & 1
            for half, level in enumerate((1 - bit, bit)):
                await sleep(t + 50 * half - now() + chip.rng.uniform(0, 4))
                wire.drive("line", level)
            t += 100
    await sleep(t - now())
    wire.drive("line", 0)
    got = await receiving
    assert got == data, f"sent {data.hex(' ')}, received {got.hex(' ')}"
    await chip.clocks(300)
    assert await chip.host.irq() == 1, "no IRQ 0 at the end of the frame"
    await chip.check_clean()


# --- everything at once --------------------------------------------------------------------------------------------------


class Traffic:
    """SPI on thread 0, I2C on thread 1, UART out and in on threads 2 and 3."""

    def __init__(self, chip):
        self.chip = chip
        w = chip.pads.wire
        self.spi_reply = [chip.rng.randrange(256) for _ in range(200)]
        self.device = SpiDevice(chip.bench, *(w[p] for p in SPI), reply=lambda i, _: self.spi_reply[len(self.device.transfers) - 1],
                                out_delay_ns=20, setup_ns=10, hold_ns=10)
        self.memory = Eeprom24C02(chip.bench, w[4], w[5], write_ns=100_000)
        self.fmt = UartFormat(115200)
        self.rx = UartRx(chip.bench, w[6], self.fmt)
        self.tx = UartTx(chip.bench, w[7], self.fmt, 0.01)

    async def load(self):
        c = self.chip
        await c.run_program(1, "i2c_ctrl", I2C, 0, 3, start=False, FULL=1)
        await c.run_program(0, "spi_ctrl", SPI, 200, start=False, H=8)
        await c.run_program(2, "uart_tx", UART[:1], 240, poly=0x8000, start=False)
        await c.run_program(3, "uart_rx", UART[1:], 260, poly=0x8000, start=False)
        await c.host.start(0, 1, 2, 3)
        await c.clocks(200)
        self.device.transfers.clear()
        self.rx.frames.clear()

    async def spi(self, n):
        out = self.chip.rng.randbytes(n)
        sending = cocotb.start_soon(self.chip.host.send(0, out))
        got = await self.chip.host.receive(0, n, timeout_us=5000)
        await sending
        await self.chip.clocks(100)
        assert bytes(t.words[0] for t in self.device.transfers) == out, "SPI: the device got something else"
        assert got == bytes(self.spi_reply[:n]), "SPI: the program read something else"

    async def i2c(self):
        await i2c_memory(self.chip.host, 1, 0x20, self.chip.rng.randbytes(4))

    async def uart_out(self, n):
        out = self.chip.rng.randbytes(n)
        await self.chip.host.send(2, out)
        await sleep(6 * 10 * self.fmt.bit_ns)
        assert self.rx.data == out, f"UART out: sent {out.hex(' ')}, the line says {self.rx.data.hex(' ')}"

    async def uart_in(self, n):
        data = self.chip.rng.randbytes(n)
        sending = cocotb.start_soon(self.tx.send(data))
        got = await self.chip.host.receive(3, n, timeout_us=5000)
        await sending
        assert got == data, f"UART in: sent {data.hex(' ')}, received {got.hex(' ')}"

    async def all(self):
        await Combine(*(cocotb.start_soon(c) for c in (self.spi(12), self.i2c(), self.uart_out(6), self.uart_in(6))))
        await self.chip.check_clean()


@chip_test(open_drain=I2C, rise_ns=250, fall_ns=50)
async def test_uart_spi_i2c_at_once(chip):
    traffic = Traffic(chip)
    I2cChecker(chip.bench, chip.pads.wire[4], chip.pads.wire[5], FAST)
    await traffic.load()
    await traffic.all()


@chip_test(open_drain=I2C, rise_ns=250, fall_ns=50)
async def test_reset_in_traffic(chip):
    """Reset while all four threads drive pads. Everything is released at once, and after a load everything runs."""
    traffic = Traffic(chip)
    await traffic.load()
    await chip.host.send(1, [START, WRITE, 1])
    await chip.host.send(0, chip.rng.randbytes(3))
    await chip.host.send(2, b"\x00\x00")
    await chip.host.send(1, [0xA0])
    await sleep(chip.rng.uniform(12_000, 18_000))
    assert any(chip.pads.wire[p].driven for p in range(8)), "nothing was driven, so the test shows nothing"
    chip.dut.rst_n.value = 0
    await chip.clocks(5)
    for p in range(8):
        assert not {"chip"} & {w for w, v in chip.pads.wire[p].drivers.items() if v is not None}, f"P{p} is driven in reset"
    # The devices saw a transfer that broke off. That is what we did, so only the pad checker counts here.
    await sleep(12 * traffic.fmt.bit_ns)
    chip.let_go(traffic.device, traffic.memory, traffic.rx, traffic.tx)
    pads = [f for f in chip.bench.faults if f.judge == "pads" or f.kind == "driven_high"]
    assert not pads, pads
    chip.bench.faults.clear()
    await chip.reset()
    assert await chip.host.get(hs.RUN) == 0
    chip.pads.wire[3].drive("pull-up", 1)
    chip.pads.wire[3].drive("pull-up", None)
    traffic = Traffic(chip)
    await traffic.load()
    await traffic.all()
