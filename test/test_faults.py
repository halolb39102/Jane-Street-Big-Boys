# SPDX-License-Identifier: Apache-2.0
"""Long random runs and an unfriendly world. Pins only.

    BACKEND=model python3 test/parallel.py test_faults        all of them, side by side
    python3 test/fault_table.py                               the table: fault, expected, seen, result

What the program has to do is written down here before the fault happens (the `expected` of each row). After each fault
the next good transfer must work. A row that does not match fails its test, and all rows go into the table.
"""
import json
import os
from pathlib import Path

import cocotb

import hs_host as hs
from chip import CLOCK, chip_test
from judges import FAST, Eeprom24C02, I2cController, SpiController, SpiDevice, UartFormat, UartRx, UartTx, now, sleep
from test_chip import I2C, READ, SPI, START, STOP, WRITE, Traffic, i2c_memory, i2c_write, per
from tools.hindsight.isa import assemble

SCALE = float(os.environ.get("SCALE", "1"))  # 0.1 runs a tenth of the random transfers
BUS = dict(open_drain=I2C, rise_ns=250, fall_ns=50)


class Rows:
    """The rows of one test. close() writes them and fails the test if one is wrong."""

    def __init__(self, name):
        self.name, self.rows = name, []

    def check(self, fault, expected, seen, text=None):
        """expected and seen are compared. text says in words what is expected."""
        self.rows.append(dict(test=self.name, fault=fault, expected=text or str(expected), seen=str(seen), ok=expected == seen))

    def note(self, fault, text):
        """Something measured, with no right or wrong."""
        self.rows.append(dict(test=self.name, fault=fault, expected="measured", seen=text, ok=True))

    def close(self):
        folder = Path(__file__).parent / "sim_build" / "faults"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{self.name}.json").write_text(json.dumps(self.rows, indent=1))
        wrong = [f"{r['fault']}: expected {r['expected']}, seen {r['seen']}" for r in self.rows if not r["ok"]]
        assert self.rows and not wrong, f"{len(wrong)} of {len(self.rows)} rows are wrong: " + " | ".join(wrong[:4])


async def drain(chip, thread, wait_us=0):
    """Everything that the thread has sent."""
    await sleep(wait_us * 1000)
    got = bytearray()
    while (await chip.host.status()).has_data >> thread & 1:
        got += await chip.host.fifo_read(thread, 1)
        await sleep(100)
    return bytes(got)


def times(n):
    return max(1, round(n * SCALE))


# --- UART ---------------------------------------------------------------------------------------------------------------


async def uart_formats(chip, n, out):
    """n random bytes in blocks of 25, each block with its own rate and format."""
    rng, done = chip.rng, 0
    while done < n:
        fmt = UartFormat(10 ** rng.uniform(5, 6.4), rng.choice((7, 8)), rng.choice(("none", "even", "odd")), rng.choice((1, 2)))
        k = min(25, n - done)
        data = bytes(rng.randrange(1 << fmt.bits) for _ in range(k))
        options = dict(poly=0x8000, **per(fmt.baud), DATA=fmt.bits, STOPS=fmt.stop, PARITY=("none", "even", "odd").index(fmt.parity))
        if out:
            await chip.run_program(0, "uart_tx", [6], **options)
            await chip.clocks(300)
            rx = judge = UartRx(chip.bench, chip.pads.wire[6], fmt, edge_tolerance=0.1, name=f"rx{done}")
            await chip.host.send(0, data)
            await sleep(6 * 12 * fmt.bit_ns)
            got = rx.data
        else:
            tx = judge = UartTx(chip.bench, chip.pads.wire[7], fmt, rng.uniform(-0.01, 0.01), 0.02 * fmt.bit_ns, name=f"tx{done}")
            await chip.run_program(0, "uart_rx", [7], **options)
            await chip.clocks(100)
            sending = cocotb.start_soon(tx.send(data))
            got = await chip.host.receive(0, k)
            await sending
            await sleep(2 * fmt.bit_ns)
        assert got == data, f"{fmt}: sent {data.hex(' ')}, got {got.hex(' ')}"
        assert await chip.host.irq() == 0
        await chip.check_clean()
        await chip.host.stop(0)
        chip.let_go(judge)
        done += k


@chip_test(300)
async def test_uart_1000_out(chip):
    await uart_formats(chip, times(1000), True)


@chip_test(300)
async def test_uart_1000_in(chip):
    await uart_formats(chip, times(1000), False)


@chip_test(40)
async def test_uart_faults(chip):
    rows, h = Rows("uart"), chip.host
    for baud in (115200, 1e6):
        fmt = UartFormat(baud, 8, "even", 1)
        name = f"{baud / 1000:g} kbaud"
        await chip.run_program(1, "uart_rx", [7], poly=0x8000, **per(baud), PARITY=1)
        await chip.clocks(100)
        number = 0

        async def good(error=0.0, jitter=0.0, n=1):
            nonlocal number
            number += 1
            chip.pads.wire[7].drive(f"bad{baud:.0f}", None)     # one sender at a time on this wire
            tx = UartTx(chip.bench, chip.pads.wire[7], fmt, error, jitter * fmt.bit_ns, name=f"tx{baud:.0f}_{number}")
            data = chip.rng.randbytes(n)
            sending = cocotb.start_soon(tx.send(data))
            got = bytearray()
            while not sending.done():
                got += await drain(chip, 1)
                await sleep(fmt.bit_ns)
            got += await drain(chip, 1, 3 * fmt.bit_ns / 1000)
            chip.let_go(tx)
            return ("all right" if got == data else f"sent {data.hex(' ')}, got {got.hex(' ')}"), await h.irq()

        nothing = ("all right", 0)
        for error in (-0.03, 0.03):
            rows.check(f"UART {name}: sender's clock is {error:+.0%} off", nothing, await good(error, n=20), "20 bytes right, no IRQ")
        rows.check(f"UART {name}: every edge moves by up to 5 % of a bit", nothing, await good(jitter=0.05, n=20), "20 bytes right, no IRQ")
        tx = UartTx(chip.bench, chip.pads.wire[7], fmt, name=f"bad{baud:.0f}")
        faults = {
            "stop bit is low": (lambda: tx.frame(0x55, missing_stop=True), 2, "no byte, IRQ 1"),
            "parity bit is wrong": (lambda: tx.frame(0xA7, bad_parity=True), 2, "no byte, IRQ 1"),
            "false start, low for 0.3 bits": (lambda: tx.low(0.3 * fmt.bit_ns), 0, "no byte, no IRQ"),
            "break, low for 30 bits": (lambda: tx.low(30 * fmt.bit_ns), 2, "no byte, IRQ 1 once"),
        }
        for fault, (cause, irq, text) in faults.items():
            await h.irq()
            await cause()
            seen = await drain(chip, 1, 12 * fmt.bit_ns / 1000), await h.irq()
            rows.check(f"UART {name}: {fault}", (b"", irq), seen, text)
            rows.check(f"UART {name}: good byte after: {fault}", nothing, await good(), "right, no IRQ")
        await chip.check_clean()
        sending = cocotb.start_soon(tx.frame(0x0F))
        await sleep(4.5 * fmt.bit_ns)
        await chip.reset()
        await sending
        await chip.run_program(1, "uart_rx", [7], poly=0x8000, **per(baud), PARITY=1)
        await chip.clocks(100)
        rows.check(f"UART {name}: chip reset in the middle of a byte", (b"", 0), (await drain(chip, 1, 15 * fmt.bit_ns / 1000), await h.irq()), "no byte, no IRQ")
        rows.check(f"UART {name}: good byte after the reset", nothing, await good(), "right, no IRQ")
        await h.stop(1)
        chip.let_go(tx)
    rows.close()


# --- SPI ----------------------------------------------------------------------------------------------------------------


@chip_test(200)
async def test_spi_1000(chip):
    """The chip is the controller: 1,000 words in blocks of 25, random mode, rate and answer time."""
    rng, wires, done, total = chip.rng, [chip.pads.wire[p] for p in SPI], 0, times(1000)
    while done < total:
        mode, half, late = rng.randrange(4), rng.choice((4, 5, 8, 13)), rng.uniform(0, 40)
        out, back = rng.randbytes(25), rng.randbytes(25)
        await chip.run_program(0, "spi_ctrl", SPI, CPOL=mode >> 1, CPHA=mode & 1, H=half)
        await chip.clocks(200)
        device = SpiDevice(chip.bench, *wires, mode, reply=lambda i, _: back[len(device.transfers) - 1], out_delay_ns=late, setup_ns=10,
                           hold_ns=10, sck_min_ns=0.9 * half * CLOCK, name=f"device{done}")
        sending = cocotb.start_soon(chip.host.send(0, out))
        got = await chip.host.receive(0, 25)
        await sending
        await chip.clocks(300)
        text = f"mode {mode}, H={half}, answer after {late:.0f} ns"
        assert got == back, f"{text}: the device sent {back.hex(' ')}, the program read {got.hex(' ')}"
        assert [t.words for t in device.transfers] == [[b] for b in out], text
        await chip.check_clean()
        await chip.host.stop(0)
        chip.let_go(device)
        done += 25


async def target_transfer(chip, controller, out, **how):
    """One transfer to the program spi_target. Returns (what the bus read, what the program read)."""
    back = chip.rng.randbytes(len(out) + 1)
    await chip.host.send(3, back)
    await chip.clocks(150)
    task = cocotb.start_soon(controller.transfer(list(out), **how))
    got = bytearray()
    while not task.done():
        got += await drain(chip, 3)
        await sleep(200)
    got += await drain(chip, 3, 2)
    return bytes(task.result()) == back[: len(out)], bytes(got) == bytes(out)


@chip_test(300)
async def test_spi_target_1000(chip):
    """The chip is the device: 1,000 words in transfers of 1 to 4."""
    wires, done, total, mode = [chip.pads.wire[p] for p in SPI], 0, times(1000), 0
    while done < total:
        controller = SpiController(chip.bench, *wires, mode, period_ns=chip.rng.uniform(715, 1500), lead_ns=1500, lag_ns=1500, name=f"controller{done}")
        await chip.clocks(100)
        await chip.run_program(3, "spi_target", SPI, CPOL=mode >> 1, CPHA=mode & 1)
        for _ in range(12):
            out = chip.rng.randbytes(chip.rng.randint(1, 4))
            assert await target_transfer(chip, controller, out) == (True, True), f"mode {mode}, word {done}"
            done += len(out)
        await chip.check_clean()
        await chip.host.stop(3)
        chip.let_go(controller)
        mode = (mode + 1) % 4


@chip_test(150)
async def test_spi_faults(chip):
    rows, wires = Rows("spi"), [chip.pads.wire[p] for p in SPI]
    right = (True, True)
    for mode in range(4):
        controller = SpiController(chip.bench, *wires, mode, period_ns=1e9 / 1.4e6, lead_ns=1500, lag_ns=1500, name=f"controller{mode}")
        await chip.clocks(100)
        await chip.run_program(3, "spi_target", SPI, CPOL=mode >> 1, CPHA=mode & 1)
        await chip.clocks(100)
        wrong = []
        for bits in range(17):              # CS rises a quarter of a clock after so many bits were sampled
            out = chip.rng.randbytes(3)
            sampled = controller.lead + (bits - (0.5 if not controller.cpha else 0) + 0.25) * controller.period
            await chip.host.send(3, chip.rng.randbytes(bits // 8 + 1))      # what the program takes before it notices
            await chip.clocks(150)
            await controller.transfer(list(out), cut_ns=sampled if bits else controller.lead / 2)
            got = await drain(chip, 3, 3)
            if got != out[: bits // 8]:
                wrong.append(f"{bits} bits: got {got.hex(' ') or 'nothing'}, whole bytes sent: {out[:bits // 8].hex(' ') or 'none'}")
            if (after := await target_transfer(chip, controller, chip.rng.randbytes(2))) != right:
                wrong.append(f"{bits} bits, next transfer: {after}")
        rows.check(f"SPI target, mode {mode}: CS rises after 0, 1, ... 16 bits", [], wrong, "only whole bytes arrive, the next transfer is right")
        wrong = [e for e in range(1, 17) if await target_transfer(chip, controller, chip.rng.randbytes(2), pause=(e, 1e6 if e in (1, 8, 16) else 2e4)) != right]
        rows.check(f"SPI target, mode {mode}: SCK stops for 1 ms after 1, 8 and 16 edges, 20 us after the others", [], wrong, "all bytes right")
        await chip.check_clean()
        await chip.host.stop(3)
        chip.let_go(controller)
    for mode in range(4):
        limit = None
        for late in (0, 10, 20, 30, 40, 50, 60, 70, 80, 100, 120):
            out, back = chip.rng.randbytes(4), chip.rng.randbytes(4)
            await chip.run_program(0, "spi_ctrl", SPI, CPOL=mode >> 1, CPHA=mode & 1, H=4)
            await chip.clocks(200)
            device = SpiDevice(chip.bench, *wires, mode, reply=lambda i, _: back[len(device.transfers) - 1], out_delay_ns=late, name=f"device{mode}_{late}")
            sending = cocotb.start_soon(chip.host.send(0, out))
            got = await chip.host.receive(0, 4)
            await sending
            await chip.clocks(100)
            silent = (await chip.host.status()).faults == 0 and await chip.host.irq() == 0
            if late <= 40:
                rows.check(f"SPI controller, mode {mode}, 7.5 MHz: the device answers {late} ns late", back.hex(" "), got.hex(" "), "all bytes right")
            elif got != back and limit is None:
                limit = f"right up to {last} ns, wrong at {late} ns, {'silent: no flag and no IRQ' if silent else 'reported'}"
            last = late
            await chip.host.stop(0)
            chip.let_go(device)
        rows.note(f"SPI controller, mode {mode}, 7.5 MHz: where a late device goes wrong", limit or "right up to 120 ns")
    rows.close()


# --- I2C ----------------------------------------------------------------------------------------------------------------


async def i2c_random(chip, n):
    """Transfers of 1 to 4 bytes against a 24C02. Each is a write or a read, compared with our own copy of the memory."""
    memory = Eeprom24C02(chip.bench, chip.pads.wire[4], chip.pads.wire[5], write_ns=5000)
    h, rng, copy = chip.host, chip.rng, bytearray(b"\xff" * 256)
    await chip.run_program(1, "i2c_ctrl", I2C, open_drain=3, FULL=1)
    for i in range(n):
        address, k = 8 * rng.randrange(32) + rng.randrange(4), rng.randint(1, 4)
        await h.send(1, [START])
        if rng.random() < 0.5:
            data = rng.randbytes(k)
            assert await i2c_write(h, 1, [0xA0, address, *data]) == [0] * (2 + k), f"transfer {i}: no acknowledge"
            copy[address:address + k] = data
            await h.send(1, [STOP])
            await sleep(15_000)
        else:
            assert await i2c_write(h, 1, [0xA0, address]) == [0, 0], f"transfer {i}: no acknowledge"
            await h.send(1, [START])
            assert await i2c_write(h, 1, [0xA1]) == [0], f"transfer {i}: no acknowledge"
            await h.send(1, [READ, k])
            got = await h.receive(1, k, timeout_us=5000)
            await h.send(1, [STOP])
            assert got == copy[address:address + k], f"transfer {i}: read {got.hex(' ')}, the memory has {copy[address:address + k].hex(' ')}"
            await sleep(8000)
            assert not memory._acknowledged, f"transfer {i}: the last byte of a read was acknowledged, so the memory goes on sending"
    assert memory.memory == copy
    await chip.check_clean()


@chip_test(600, **BUS)
async def test_i2c_500_a(chip):
    await i2c_random(chip, times(500))


@chip_test(600, **BUS)
async def test_i2c_500_b(chip):
    chip.rng.seed(chip.rng.random() + 1)
    await i2c_random(chip, times(500))


async def target_random(chip, n):
    """The chip is the memory. Transfers of 1 to 4 bytes from our controller."""
    controller = I2cController(chip.bench, chip.pads.wire[4], chip.pads.wire[5], FAST)
    await chip.run_program(2, "i2c_target", I2C, open_drain=3, FULL=1)
    await chip.clocks(100)
    copy = {}
    for i in range(n):
        address, k = chip.rng.randrange(250), chip.rng.randint(1, 4)
        if copy and chip.rng.random() < 0.5:
            address = chip.rng.choice(list(copy))
            got = await controller.read_memory(0x50, address, 1)
            assert got == bytes([copy[address]]), f"transfer {i}: read {got} from {address}, written was {copy[address]:02X}"
        else:
            data = chip.rng.randbytes(k)
            assert await controller.write_memory(0x50, address, data) == 2 + k, f"transfer {i}: no acknowledge"
            copy.update(zip(range(address, address + k), data))
    await chip.check_clean()


@chip_test(300, **BUS)
async def test_i2c_target_500_a(chip):
    await target_random(chip, times(500))


@chip_test(300, **BUS)
async def test_i2c_target_500_b(chip):
    chip.rng.seed(chip.rng.random() + 1)
    await target_random(chip, times(500))


class Meddler:
    """Counts the falling edges of SCL since the last START and calls a function at one of them, once."""

    def __init__(self, chip, at, action):
        self.scl, self.sda, self.at, self.action, self.n, self.done = chip.pads.wire[4], chip.pads.wire[5], at, action, 0, False
        self.scl.on_level(self._scl)
        self.sda.on_level(self._sda)

    def _sda(self, level, _):
        if level == 0 and self.scl.level == 1:
            self.n = 0

    def _scl(self, level, _):
        if level == 0:
            self.n += 1
            if self.n == self.at and not self.done:
                self.done = True
                cocotb.start_soon(self.action())


@chip_test(100, **BUS)
async def test_i2c_faults(chip):
    rows, h, scl, sda = Rows("i2c"), chip.host, chip.pads.wire[4], chip.pads.wire[5]
    memory = Eeprom24C02(chip.bench, scl, sda, write_ns=5000)
    await chip.run_program(1, "i2c_ctrl", I2C, open_drain=3, FULL=1)

    async def good():
        """A write and a read, with a repeated START."""
        try:
            await i2c_memory(h, 1, 8 * chip.rng.randrange(32), chip.rng.randbytes(2))
            return "right" if await h.irq() == 0 else "IRQ"
        except AssertionError as e:
            return f"wrong: {str(e)[:120]}"

    for n in range(5):                      # byte 0 is the address
        memory.refuse = {n}
        await h.send(1, [START])
        acks = await i2c_write(h, 1, [0xA0, 0x20, 1, 2, 3])
        memory.refuse = set()
        await sleep(20_000)
        rows.check(f"I2C: byte {n} is not acknowledged" + (" (the address)" if n == 0 else ""), ([0] * n + [1], True, True), (acks, bool(scl.level), bool(sda.level)),
                   "the program reports 1 for this byte, sends a STOP and frees the bus")
        rows.check(f"I2C: good transfer after a NACK at byte {n}", "right", await good())
    wrong = []
    for k in range(1, 29):                  # START's falling edge, then 9 for each of three bytes
        async def hold():
            scl.drive("slow device", 0)
            await sleep(chip.rng.uniform(3_000, 30_000))
            scl.drive("slow device", None)
        Meddler(chip, k, hold)
        if (seen := await good()) != "right":
            wrong.append(f"edge {k}: {seen}")
    rows.check("I2C: a device stretches the clock by 3 to 30 us, at each of the first 28 falling edges", [], wrong, "every transfer right")
    for clocks in (1, 5, 9):
        memory.hold_sda(clocks)
        rows.check(f"I2C: SDA is stuck low and comes free after {clocks} clocks", "right", await good(), "the program sends clocks, then the transfer is right")
    memory.hold_sda()
    await h.send(1, [START])
    status = await h.receive(1, 1, timeout_us=5000)
    rows.check("I2C: SDA stays stuck low", (b"\x04", 1 << 2), (status, await h.irq()), "status 4 and IRQ 2")
    sda.drive(f"{memory.name} stuck", None)
    memory._stuck = None
    await sleep(20_000)
    rows.check("I2C: good transfer after SDA came free", "right", await good())
    for bit in (1, 3, 8):                   # 0xA0 is 1 0 1 0 0 0 0 0. Another controller sends 0 where we send 1
        if not 0xA0 >> 8 - bit & 1:
            byte = 0xA1
        else:
            byte = 0xA0

        async def win():
            await sleep(400)
            sda.drive("other controller", 0)
            await sleep(8_000)
            sda.drive("other controller", None)   # SCL is high: a STOP
        Meddler(chip, bit, win)
        await h.send(1, [START])
        await h.send(1, [WRITE, 1, byte])
        status = await h.receive(1, 1, timeout_us=5000)
        rows.check(f"I2C: another controller wins at bit {bit} of the address", (b"\x03", 1 << 2, True), (status, await h.irq(), scl.level == 1 and not scl.holders),
                   "status 3, IRQ 2, and both wires are released")
        await sleep(20_000)
        rows.check(f"I2C: good transfer after losing at bit {bit}", "right", await good())
    await chip.check_clean()
    await h.stop(1)
    rows.close()


@chip_test(50, **BUS)
async def test_i2c_target_faults(chip):
    """The chip is the memory. The outside breaks off a byte after every number of bits."""
    rows, controller = Rows("i2c_target"), I2cController(chip.bench, chip.pads.wire[4], chip.pads.wire[5], FAST)
    await chip.run_program(2, "i2c_target", I2C, open_drain=3, FULL=1)
    await chip.clocks(100)
    for how in ("STOP", "repeated START"):
        wrong = []
        for bits in range(9 * 3):           # address byte, word address, data
            if bits % 9 == 8:
                continue                    # between the byte and its acknowledge nobody can do this: the target holds SDA
            base = await controller.write_memory(0x50, 0x20, b"\x11")
            await controller.start()
            whole = [0xA0, 0x20, 0xEE]
            for b in whole[: bits // 9]:
                assert await controller.write(b)
            for i in range(bits % 9):
                await controller._clock(whole[bits // 9] >> 7 - i & 1)
            if how == "STOP":
                await controller.stop()
            got = await controller.read_memory(0x50, 0x20, 1)
            if (base, got) != (3, b"\x11"):
                wrong.append(f"{bits // 9} bytes and {bits % 9} bits: read {got}")
        rows.check(f"I2C target: {how} after 0 to 7 bits of each of three bytes", [], wrong, "the memory is unchanged, and the next transfer is right")
    rows.check("I2C target: another address", 0, await controller.write_memory(0x51, 0, b"x"), "no acknowledge")
    rows.check("I2C target: good transfer after another address", 3, await controller.write_memory(0x50, 9, b"z"))
    await chip.check_clean()
    rows.close()


# --- what only this chip does ---------------------------------------------------------------------------------------------


async def bauds(chip, n):
    for i in range(n):
        baud = 9600 * (10e6 / 9600) ** chip.rng.random()
        tx = UartTx(chip.bench, chip.pads.wire[7], UartFormat(baud), name=f"tx{i}")
        await chip.run_program(2, "uart_autobaud", [7])
        await chip.clocks(100)
        data = chip.rng.randbytes(1) + b"\x55\x55\x55" + chip.rng.randbytes(1)
        sending = cocotb.start_soon(tx.send(data))
        got = await chip.host.receive(2, len(data), timeout_us=20000)
        assert got == data, f"rate {i}, {baud:.0f} baud: sent {data.hex(' ')}, received {got.hex(' ')}"
        await sending
        await chip.check_clean()
        await chip.host.stop(2)
        chip.let_go(tx)


@chip_test(400)
async def test_bauds_a(chip):
    await bauds(chip, times(67))


@chip_test(400)
async def test_bauds_b(chip):
    chip.rng.seed(chip.rng.random() + 1)
    await bauds(chip, times(67))


@chip_test(400)
async def test_bauds_c(chip):
    chip.rng.seed(chip.rng.random() + 2)
    await bauds(chip, times(66))


@chip_test(20)
async def test_burst_until_lost(chip):
    """The program stands still while the pad goes on. 1,024 entries fit, so its place is gone after 1,024 more."""
    rows, h, wire = Rows("burst"), chip.host, chip.pads.wire[0]
    text = "wait any W0\npull\nmov X, 0\nloop: wait any W0 tmo=960 -> done\njmp lost done\nadd X, 1\njmp loop\ndone: halt"
    await h.load(assemble(text))
    await h.configure(0, [0])
    for edges in (1, 100, 1015, 1024, 1025, 1500):
        await h.clear()
        wire.drive("outside", 1)
        await chip.clocks(50)
        await h.start(0)
        await chip.clocks(60)
        level = 0
        wire.drive("outside", level)            # the place of the program
        for _ in range(edges):
            await chip.clocks(2)
            level ^= 1
            wire.drive("outside", level)
        await h.fifo_write(0, [0])
        while await h.get(hs.RUN):
            await chip.clocks(500)
        state, lost = await h.state(0), (await h.status()).lost
        if edges < 1024:
            rows.check(f"burst of {edges} edges while the program waits for a byte", (edges, 0), (state["X"], lost), "every edge is counted, no LOST")
        else:
            rows.check(f"burst of {edges} edges while the program waits for a byte", 1, lost, "LOST")
    rows.close()


@chip_test(20)
async def test_freeze_and_replay(chip):
    """A fault freezes the log. The same program over the same log, on the chip, ends in the same state."""
    rows, h = Rows("replay"), chip.host
    fmt = UartFormat(1e6)
    tx = UartTx(chip.bench, chip.pads.wire[7], fmt, 0.01, 0.03 * fmt.bit_ns)
    await h.set(hs.LOGCTL, 2)
    await chip.run_program(1, "uart_rx", [7], **per(1e6))
    await h.load(assemble("sync 0\n" + "nop\n" * 8 + "step a=W0:0\nhalt", 300))
    await h.configure(2, [0], 300)
    await chip.clocks(100)
    data = chip.rng.randbytes(20)
    sending = cocotb.start_soon(tx.send(data))
    live = await h.receive(1, 20)
    await sending
    await sleep(3 * fmt.bit_ns)
    await h.start(2)
    await chip.clocks(200)
    status = await h.status()
    rows.check("a LATE action with LOGCTL bit 1 set", (4, 1), (status.late, status.frozen), "the log freezes")
    before = await h.state(1)
    log = await h.history(min(1024, await h.get(hs.LOG_SEQ)))   # not one full round yet
    assert 100 < len(log) < 1024, len(log)
    await h.stop(1)
    await h.clear()
    await h.set(hs.LOGCTL, 8)
    await h.write(hs.LOG, 0, [t % (1 << 22) << 10 | pins for t, pins in log])
    await h.set(hs.REPLAY_N, len(log))
    await h.set(hs.REPLAY_H, (log[-1][0] + 2000) % (1 << 22))
    await h.start(1)
    again = await h.receive(1, 20)
    await chip.clocks(500)
    after = await h.state(1)
    rows.check("the frozen log, replayed on the chip", (data, data), (live, again), "the same 20 bytes")
    rows.check("all registers of the thread after the replay", before, after, "the same as before the freeze")
    await chip.check_clean()
    rows.close()


@chip_test(20)
async def test_another_threads_mark(chip):
    """Thread 0 marks an edge. Much later thread 3 goes to that mark and reads 16 bits that are long over."""
    rows, h, wire = Rows("mark"), chip.host, chip.pads.wire[2]
    await h.load(assemble("wait fall W0\nmark\nhold: jmp hold"))
    await h.load(assemble("back 0\nmov CNT, 16\nstep adv=10\nhere: step adv=20 in=W1 loop=here\nhalt", 50))
    await h.configure(0, [2])
    await h.configure(3, [5, 2], 50)
    wire.drive("outside", 1)
    await chip.clocks(50)
    await h.start(0)
    await chip.clocks(50)
    word = chip.rng.randrange(1 << 16)
    for i in range(17):                         # a low start, then 16 bits of 20 clocks, first bit on top
        wire.drive("outside", 0 if i == 0 else word >> 16 - i & 1)
        await chip.clocks(20)
    await chip.clocks(5000)
    await h.start(3)
    await chip.clocks(400)
    a, b = await h.state(0), await h.state(3)
    rows.check("thread 3 reads from the mark of thread 0, 5,000 clocks later", f"{word:04X}", f"{b['ISR']:04X}")
    rows.check("thread 3 stands 330 clocks after the mark", 330 << 4, b["T"] - a["MARK"] & 0x3FFFFFF)
    await chip.check_clean()
    rows.close()


@chip_test(40)
async def test_reaction_time(chip):
    """The smallest distance between an edge and its answer that is never LATE, for edges at every turn position."""
    rows, h, wire = Rows("reaction"), chip.host, chip.pads.wire
    good, answer = {}, {}
    for distance in range(8, 27):
        await h.load(assemble(f"wait fall W0\nstep adv={distance} a=W1:0\nhalt"))
        await h.configure(0, [0, 1])
        good[distance] = set()
        for offset in range(8):
            wire[0].drive("outside", 1)
            await h.clear()
            await h.start(0)
            clock = await h.get(hs.NOW)
            await chip.clocks(60 + (offset - clock) % 8)     # NOW modulo 8 is the turn, so all positions come up
            wire[0].drive("outside", 0)
            start = now()
            await chip.clocks(60)
            assert wire[1].level == 0, "no answer"
            late = (await h.status()).late
            if not late:
                good[distance].add(offset)
                answer.setdefault(distance, []).append((wire[1].last_change - start) / CLOCK)
            await h.stop(0)
    never = min(d for d in good if all(len(good[e]) == 8 for e in good if e >= d))
    some = min(d for d in good if good[d])
    rows.note("reaction time: WAIT, then a drive", f"never LATE from {never} clocks after the edge on, the best turn position manages {some}. "
              f"Pad to pad {min(answer[never]):.1f} to {max(answer[never]):.1f} clocks")
    rows.check("docs/isa.md says about 18 clocks", True, never <= 20, "20 or less")
    rows.close()


async def traffic(chip, ms):
    t = Traffic(chip)
    await t.load()
    end, rounds = now() + ms * 1e6, 0
    while now() < end:
        t.device.transfers.clear()
        t.rx.frames.clear()
        await t.all()
        rounds += 1
        await sleep(chip.rng.uniform(0, 3000))      # so that the threads meet at other clocks in each round
    cocotb.log.info(f"{rounds} rounds of 12 SPI words, 5 I2C transfers and 6 UART bytes each way in {ms:g} ms of chip time")


@chip_test(300, **BUS)
async def test_four_threads_a(chip):
    await traffic(chip, 100 * SCALE)


@chip_test(300, **BUS)
async def test_four_threads_b(chip):
    chip.rng.seed(chip.rng.random() + 1)
    await traffic(chip, 100 * SCALE)
