# SPDX-License-Identifier: Apache-2.0
"""The host's side of the link in docs/interfaces.md, "Host link". Talks to the pins only.

Uses the SPI controller of the judges, so the chip's MISO timing is judged in every test.
"""
from cocotb.triggers import Lock

from judges import SpiController, now, sleep

REG, PROG, LOG, FIFO, STATE = range(5)
ID, RUN, STATUS, CLEAR, IRQ, IRQ_EN, NOW, LOG_SEQ, WATCH, LOGCTL, REPLAY_H, REPLAY_N = range(12)
MAP, POLY, START = 0x10, 0x11, 0x12
ID_VALUE = 0x48534431
STATE_NAMES = ("X", "Y", "OSR", "ISR", "CNT", "CRC", "PER", "T", "MARK", "PC", "flags", "GAP")


class Status(int):
    late = property(lambda s: s & 15)
    lost = property(lambda s: s >> 4 & 15)
    illegal = property(lambda s: s >> 8 & 15)
    hosterr = property(lambda s: s >> 12 & 1)
    logdrop = property(lambda s: s >> 13 & 1)
    frozen = property(lambda s: s >> 16 & 1)
    has_data = property(lambda s: s >> 20 & 15)
    has_room = property(lambda s: s >> 24 & 15)
    faults = property(lambda s: s & 0x3FFF)

    def __str__(self):
        names = ("late", "lost", "illegal", "hosterr", "logdrop", "frozen", "has_data", "has_room")
        return f"0x{int(self):08X} ({', '.join(f'{n}={getattr(self, n):04b}' for n in names if getattr(self, n))})"


class HsHost:
    def __init__(self, bench, sck, mosi, miso, cs, clock_ns, clocks_per_bit=8):
        self.spi = SpiController(bench, sck, mosi, miso, cs, period_ns=clocks_per_bit * clock_ns, name="host")
        self.spi.eye.hold = 0
        self.clock_ns = clock_ns
        self._lock = Lock()

    # --- the link ---------------------------------------------------------------------------------------------------

    async def transfer(self, data, bits=None):
        """Bytes out, bytes in. With bits, CS rises a quarter period after that many bits were sampled."""
        cut = None
        if bits is not None:
            cut = self.spi.lead + (bits - 0.75) * self.spi.period if bits else self.spi.lead / 2
        async with self._lock:
            return bytes(await self.spi.transfer(list(data), cut_ns=cut))

    @staticmethod
    def header(space, addr, write):
        return bytes([write << 7 | space << 4 | addr >> 8, addr & 255])

    async def write(self, space, addr, words):
        await self.transfer(self.header(space, addr, 1) + b"".join((w & 0xFFFFFFFF).to_bytes(4, "big") for w in words))

    async def read(self, space, addr, n=1):
        got = await self.transfer(self.header(space, addr, 0) + bytes(1 + 4 * n))
        return [int.from_bytes(got[3 + 4 * i : 7 + 4 * i], "big") for i in range(n)]

    async def fifo_write(self, thread, data):
        """Without a look at STATUS."""
        await self.transfer(self.header(FIFO, thread, 1) + bytes(data))

    async def fifo_read(self, thread, n):
        return (await self.transfer(self.header(FIFO, thread, 0) + bytes(1 + n)))[3:]

    # --- registers --------------------------------------------------------------------------------------------------

    async def get(self, reg):
        return (await self.read(REG, reg))[0]

    async def set(self, reg, value):
        await self.write(REG, reg, [value])

    async def status(self):
        return Status(await self.get(STATUS))

    async def clear(self):
        await self.set(CLEAR, 0x3FFF)
        await self.set(IRQ, 0x1F)

    async def state(self, thread):
        return dict(zip(STATE_NAMES, await self.read(STATE, thread << 4, len(STATE_NAMES))))

    # --- programs ---------------------------------------------------------------------------------------------------

    async def load(self, words):
        """words: {address: word}. Loads and reads back. Wrong words fail here and not later in a strange way."""
        runs = []
        for a in sorted(words):
            if runs and runs[-1][0] + len(runs[-1][1]) == a:
                runs[-1][1].append(words[a])
            else:
                runs.append((a, [words[a]]))
        for a, run in runs:
            await self.write(PROG, a, run)
        for a, run in runs:
            back = await self.read(PROG, a, len(run))
            for i, (want, got) in enumerate(zip(run, back)):
                assert want == got, f"program memory {a + i}: wrote 0x{want:08X}, read 0x{got:08X}"

    async def configure(self, thread, pads, start=0, open_drain=0, trk=1, poly=0):
        """pads: the pad of W0, W1, ... Wires that are not named are not connected."""
        pads = list(pads) + [15] * (4 - len(pads))
        word = sum(p << 4 * i for i, p in enumerate(pads)) | open_drain << 16 | trk << 20
        await self.write(REG, MAP + 4 * thread, [word, poly, start])

    async def start(self, *threads):
        await self.set(RUN, sum(1 << t for t in threads))

    async def stop(self, *threads):
        await self.set(RUN, sum(16 << t for t in threads))

    # --- bytes ------------------------------------------------------------------------------------------------------

    async def _until(self, what, ok, timeout_us):
        deadline = now() + timeout_us * 1000
        while True:
            status = await self.status()
            if ok(status):
                return status
            assert now() < deadline, f"no {what} within {timeout_us} us. STATUS = {status}"
            await sleep(4 * self.clock_ns)

    async def send(self, thread, data, timeout_us=2000):
        for byte in bytes(data):
            await self._until(f"room in the input FIFO of thread {thread}", lambda s: s.has_room >> thread & 1, timeout_us)
            await self.fifo_write(thread, [byte])

    async def receive(self, thread, n, timeout_us=2000):
        got = bytearray()
        while len(got) < n:
            await self._until(f"byte {len(got) + 1} of {n} from thread {thread}, so far {got.hex(' ') or 'nothing'}",
                              lambda s: s.has_data >> thread & 1, timeout_us)
            got += await self.fifo_read(thread, 1)
        return bytes(got)

    async def irq(self):
        """Read and clear the interrupts."""
        value = await self.get(IRQ)
        await self.set(IRQ, value)
        return value

    # --- history ----------------------------------------------------------------------------------------------------

    async def history(self, n=1024):
        """The newest n entries as (time, pins), oldest first. The log must be frozen. Times do not wrap here."""
        assert (await self.status()).frozen, "the log is not frozen"
        seq = await self.get(LOG_SEQ)
        first = (seq - n) % 1024
        words = await self.read(LOG, first, min(n, 1024 - first))
        if len(words) < n:
            words += await self.read(LOG, 0, n - len(words))
        out, t = [], None
        for w in words:
            stamp = w >> 10
            t = stamp if t is None else t + (stamp - t) % (1 << 22)
            out.append((t, w & 1023))
        return out
