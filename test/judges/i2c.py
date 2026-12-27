# SPDX-License-Identifier: Apache-2.0
"""I2C: a controller, a 24C02 memory as target, and a checker that measures the bus.

Limits: NXP UM10204 Rev. 7.0 (1 October 2021), Table 11. Levels are 30 % and 70 % of VDD.
"""
import math
from dataclasses import dataclass

from .wires import EPS, Judge, after, now, sleep, sleep_until

INF = math.inf


@dataclass(frozen=True)
class I2cLimits:
    """In ns. Fields end in _min or _max."""

    name: str
    period_min: float  # 1 / fSCL
    hd_sta_min: float
    low_min: float
    high_min: float
    su_sta_min: float
    hd_dat_min: float
    su_dat_min: float
    rise_min: float
    rise_max: float
    fall_min: float  # 20 ns x VDD / 5.5 V, here for VDD = 3.3 V
    fall_max: float
    su_sto_min: float
    buf_min: float
    vd_dat_max: float
    vd_ack_max: float


STANDARD = I2cLimits("Standard-mode", 10000, 4000, 4700, 4000, 4700, 0, 250, 0, 1000, 0, 300, 4000, 4700, 3450, 3450)
FAST = I2cLimits("Fast-mode", 2500, 600, 1300, 600, 600, 0, 100, 20, 300, 12, 300, 600, 1300, 900, 900)
FAST_PLUS = I2cLimits("Fast-mode Plus", 1000, 260, 500, 260, 260, 0, 50, 0, 120, 12, 120, 260, 500, 450, 450)


class I2cChecker(Judge):
    """Measures every time in Table 11 on the two wires, and decodes the traffic into events.

    Each fault is named like its symbol in the table and says the measured time, the limit and the difference.
    Faults that are not times: start_stop_in_byte, void_message (START then STOP with no clock between).
    events: ("start",), ("restart",), ("byte", value, acknowledged), ("stop",)

    tVD;DAT and tVD;ACK do not count for a target that stretches the clock (note 3 of the table): tSU;DAT does.
    tSP, Cb and the noise margins cannot be seen on the pads, so they are not checked.
    """

    def __init__(self, bench, scl, sda, limits=FAST, name="i2c_checker"):
        super().__init__(bench, name)
        self.scl, self.sda, self.limits = scl, sda, limits
        self.events = []
        self.measured = {}  # symbol -> [smallest, largest]
        self._scl_down70 = self._scl_down30 = self._scl_up30 = self._scl_up70 = -INF
        self._sda_down70 = self._sda_down30 = self._sda_up30 = self._sda_up70 = -INF
        self._scl_is = "high"  # high, falling, low, rising
        self._active = False
        self._bits, self._period_from = [], None
        self._after_start = False  # waiting for the first clock after a START
        self._stop_at = None  # when SDA was high again after the last STOP
        self._stopping = False
        self._sda_early = None  # SDA started to move while SCL was still falling
        self._sda_pending = False  # SDA is still moving
        self._late = None  # SCL rose past 30 % while SDA was still moving
        self._puller, self._stretchers = None, set()
        scl.on_cross(self._on_scl)
        sda.on_cross(self._on_sda)

    def _measure(self, symbol, value, minimum=None, maximum=None):
        low, high = self.measured.get(symbol, (INF, -INF))
        self.measured[symbol] = [min(low, value), max(high, value)]
        if minimum is not None and value < minimum - EPS:
            self.fault(symbol, f"{value:.1f} ns, {self.limits.name} needs at least {minimum:.1f} ns, short by {minimum - value:.1f} ns")
        if maximum is not None and value > maximum + EPS:
            self.fault(symbol, f"{value:.1f} ns, {self.limits.name} allows at most {maximum:.1f} ns, over by {value - maximum:.1f} ns")

    # --- SCL -----------------------------------------------------------------------------------------------------

    def _on_scl(self, percent, up, t):
        lim = self.limits
        self._stretchers |= self.scl.holders - {self._puller}
        if not up and percent == 70:
            self._scl_is, self._scl_down70 = "falling", t
            self._puller, self._stretchers = min(self.scl.holders, default=None), set()
            if self._active and not self._after_start:
                self._measure("tHIGH", t - self._scl_up70, lim.high_min)
        elif not up:
            self._scl_is, self._scl_down30 = "low", t
            if self._scl_down70 > self._scl_up30:  # else it turned back between 30 and 70 %, which is no full edge
                self._measure("tf", t - self._scl_down70, lim.fall_min, lim.fall_max)
            if self._active and self._after_start:
                self._measure("tHD;STA", self._scl_down70 - self._sda_down30, lim.hd_sta_min)
                self._after_start = False
            if self._sda_early is not None:
                self._measure("tHD;DAT", self._sda_early - t, lim.hd_dat_min)
                self._sda_early = None
        elif percent == 30:
            self._scl_is, self._scl_up30 = "rising", t
            if self._active:
                self._measure("tLOW", t - self._scl_down30, lim.low_min)
                if self._sda_pending:
                    self._late = t
                else:
                    changed = max(self._sda_down30, self._sda_up70)
                    if changed > self._scl_down70:
                        self._measure("tSU;DAT", t - changed, lim.su_dat_min)
        else:
            self._scl_is, self._scl_up70 = "high", t
            if self._scl_up30 > self._scl_down70:
                self._measure("tr", t - self._scl_up30, lim.rise_min, lim.rise_max)
            if self._active:
                if self._period_from is not None:
                    self._measure("1/fSCL", t - self._period_from, lim.period_min)
                self._period_from = t
                self._bits.append(self.sda.level)
                if len(self._bits) == 9:
                    byte = sum(b << 7 - i for i, b in enumerate(self._bits[:8]))
                    self.events.append(("byte", byte, self._bits[8] == 0))
                    self._bits = []

    # --- SDA -----------------------------------------------------------------------------------------------------

    def _on_sda(self, percent, up, t):
        lim = self.limits
        leaving = percent == (30 if up else 70)
        if leaving:
            self._sda_pending = True
            if self._scl_is == "falling":
                self._sda_early = t
            elif self._scl_is == "low" and self._active:
                self._measure("tHD;DAT", t - self._scl_down30, lim.hd_dat_min)
            elif self._scl_is == "high":
                self._stop(t) if up else self._start(t)
        if up and percent == 30:
            self._sda_up30 = t
        elif up:
            self._sda_up70 = t
            if self._sda_up30 > self._sda_down70:
                self._measure("tr", t - self._sda_up30, lim.rise_min, lim.rise_max)
            if self._stopping:
                self._stop_at, self._stopping = t, False
        elif percent == 70:
            self._sda_down70 = t
        else:
            self._sda_down30 = t
            if self._sda_down70 > self._sda_up30:
                self._measure("tf", t - self._sda_down70, lim.fall_min, lim.fall_max)
        if not leaving:
            self._sda_pending = False
            if self._late is not None:
                self._measure("tSU;DAT", self._late - t, lim.su_dat_min)
                self._late = None
            if self._active and self._scl_is in ("low", "rising") and self.sda.last_driver not in self._stretchers:
                ack = len(self._bits) == 8
                self._measure("tVD;ACK" if ack else "tVD;DAT", t - self._scl_down30, None, lim.vd_ack_max if ack else lim.vd_dat_max)

    # --- START and STOP --------------------------------------------------------------------------------------------

    def _between_bytes(self, what):
        # The clock pulse that carries a START or STOP was counted as one bit.
        if len(self._bits) != 1:
            self.fault("start_stop_in_byte", f"{what} after {max(len(self._bits) - 1, 0)} bits of a byte")

    def _start(self, t):
        lim = self.limits
        if self._active:
            if self._after_start is False:
                self._between_bytes("START")
            self._measure("tSU;STA", t - self._scl_up70, lim.su_sta_min)
            self.events.append(("restart",))
        else:
            if self._stop_at is not None:
                self._measure("tBUF", t - self._stop_at, lim.buf_min)
            self.events.append(("start",))
        self._active, self._after_start = True, True
        self._bits, self._period_from = [], None

    def _stop(self, t):
        if not self._active:
            return
        if self._after_start:
            self.fault("void_message", "STOP right after START")
        else:
            self._between_bytes("STOP")
            self._measure("tSU;STO", t - self._scl_up70, self.limits.su_sto_min)
        self.events.append(("stop",))
        self._active, self._stopping, self._bits, self._period_from = False, True, [], None


@dataclass
class I2cTiming:
    """What a controller aims for. data is the time from pulling SCL low to changing SDA."""

    low: float
    high: float
    hd_sta: float
    su_sta: float
    su_sto: float
    buf: float
    data: float

    @classmethod
    def for_mode(cls, limits):
        spare = 1.1
        times = [limits.low_min, limits.high_min, limits.hd_sta_min, limits.su_sta_min, limits.su_sto_min, limits.buf_min]
        t = cls(*(spare * x for x in times), data=limits.fall_max + 20)
        t.high = max(t.high, spare * limits.period_min - t.low)
        return t


class I2cController(Judge):
    """Faults: scl_stuck (stretched for longer than stretch_max_ns), bus_stuck (SDA is low when it wants to start),
    arbitration_lost (it released SDA for a 1, and somebody holds it low).
    """

    def __init__(self, bench, scl, sda, limits=FAST, timing=None, stretch_max_ns=1e6, name="i2c_controller"):
        super().__init__(bench, name)
        self.scl, self.sda, self.stretch_max = scl, sda, stretch_max_ns
        self.timing = timing or I2cTiming.for_mode(limits)
        self._low_at = 0.0
        self._running = False

    def _put(self, bit):
        """SDA for this clock pulse. Runs beside the clock, so that a test can make it late."""
        after(self._low_at + self.timing.data - now(), self.sda.drive, self.name, None if bit else 0)

    async def _pull_low(self):
        self.scl.drive(self.name, 0)
        self._low_at = now()

    async def _rise(self):
        await self.scl.wait(0, 30)
        await sleep(self.timing.low)
        self.scl.drive(self.name, None)
        if not await self.scl.wait(1, 70, self.stretch_max):
            self.fault("scl_stuck", f"SCL is still low after {self.stretch_max:.0f} ns")
            return False
        return True

    async def start(self):
        """START, or a repeated START if a transfer is running."""
        t = self.timing
        if self._running:
            self._put(1)
            if not await self._rise():
                return False
            await sleep(t.su_sta)
        if not self.sda.level:
            self.fault("bus_stuck", "SDA is low, so no START is possible")
            return False
        self.sda.drive(self.name, 0)
        await self.sda.wait(0, 30)
        await sleep(t.hd_sta)
        await self._pull_low()
        self._running = True
        return True

    async def stop(self):
        self._put(0)
        if await self._rise():
            await sleep(self.timing.su_sto)
        self.sda.drive(self.name, None)
        self._running = False
        await self.sda.wait(1, 70, self.stretch_max)
        await sleep(self.timing.buf)

    async def _clock(self, bit):
        self._put(bit)
        if not await self._rise():
            return None
        level = self.sda.level
        await sleep(self.timing.high)
        await self._pull_low()
        return level

    async def write(self, byte):
        """True if the target acknowledged."""
        for i in range(8):
            bit = byte >> 7 - i & 1
            seen = await self._clock(bit)
            if seen is None:
                return False
            if seen != bit:
                self.fault("arbitration_lost", f"sent {bit}, SDA is {seen}, bit {i} of 0x{byte:02X}")
                return False
        return await self._clock(1) == 0

    async def read(self, acknowledge):
        value = 0
        for _ in range(8):
            value = value << 1 | (await self._clock(1) or 0)
        await self._clock(0 if acknowledge else 1)
        return value

    async def recover(self, clocks=9):
        """UM10204 3.1.16: up to nine clocks until the target lets go of SDA, then a STOP."""
        await self._pull_low()
        for _ in range(clocks):
            if await self._clock(1):
                break
        self._running = True
        await self.stop()
        return bool(self.sda.level)

    async def write_memory(self, device, address, data):
        """Bytes acknowledged, device address and word address included."""
        count = 0
        await self.start()
        for byte in [device << 1, address, *data]:
            if not await self.write(byte):
                break
            count += 1
        await self.stop()
        return count

    async def read_memory(self, device, address, n):
        """n bytes from address, or None if the target does not answer."""
        await self.start()
        if not (await self.write(device << 1) and await self.write(address)):
            await self.stop()
            return None
        await self.start()
        if not await self.write(device << 1 | 1):
            await self.stop()
            return None
        data = bytes([await self.read(i < n - 1) for i in range(n)])
        await self.stop()
        return data


class Eeprom24C02:
    """256 bytes, pages of 8, written after STOP. Like the real part it answers to no address while it writes.

    refuse       byte numbers in a transfer that it does not acknowledge, 0 is the address byte
    stretch_ns   {byte number: time}: holds SCL low that long after that byte
    """

    PAGE = 8

    def __init__(self, bench, scl, sda, device=0x50, out_delay_ns=500.0, write_ns=5e6, refuse=(), stretch_ns=None, name="24C02"):
        self.scl, self.sda, self.device, self.name = scl, sda, device, name
        self.out_delay, self.write_time = out_delay_ns, write_ns
        self.refuse, self.stretch = set(refuse), dict(stretch_ns or {})
        self.memory = bytearray(b"\xff" * 256)
        self.pointer = 0
        self._ready_at = -INF
        self._state = "idle"
        self._stuck = None
        scl.on_level(self._on_scl)
        sda.on_level(self._on_sda)

    def hold_sda(self, clocks=None):
        """Hold SDA low until this many more clock pulses are over, or for ever."""
        self._stuck = INF if clocks is None else clocks
        self.sda.drive(f"{self.name} stuck", 0)

    def _on_sda(self, level, _):
        if self.scl.level == 0:
            return
        if level == 0:
            self._state, self._count, self._shift, self._bytes, self._page = "address", 0, 0, 0, {}
        else:
            if self._state == "data" and self._page and self._count <= 1:
                for address, value in self._page.items():
                    self.memory[address] = value
                self._ready_at = now() + self.write_time
            self._state = "idle"

    def _put(self, bit):
        after(self.out_delay, self.sda.drive, self.name, None if bit else 0)

    def _on_scl(self, level, _):
        if self._stuck is not None and not level:
            self._stuck -= 1
            if self._stuck <= 0:
                self._stuck = None
                after(self.out_delay, self.sda.drive, f"{self.name} stuck", None)
        if self._state == "idle":
            return
        if level:
            self._count += 1
            if self._count <= 8:
                self._shift = (self._shift << 1 | self.sda.level) & 0xFF
            else:
                self._acknowledged = self.sda.level == 0
        elif self._count == 8:
            self._put(1 if self._state == "read" else 0 if self._take(self._shift) else 1)
        elif self._count == 9:
            self._next_byte()
        elif self._state == "read":
            self._put(self._out >> 7 - self._count & 1)

    def _take(self, byte):
        """A whole byte is in. Is it acknowledged?"""
        if self._bytes in self.refuse:
            self._after = "idle"
            return False
        if self._state == "address":
            if byte >> 1 != self.device or now() < self._ready_at:
                self._after = "idle"
                return False
            self._after = "read" if byte & 1 else "word"
        elif self._state == "word":
            self.pointer, self._after = byte, "data"
        else:
            self._page[self.pointer] = byte
            self.pointer = self.pointer & ~(self.PAGE - 1) | (self.pointer + 1) % self.PAGE
            self._after = "data"
        return True

    def _next_byte(self):
        """The acknowledge clock is over."""
        if self._state == "read":
            self._after = "read" if self._acknowledged else "idle"
        self._state, self._count, self._shift = self._after, 0, 0
        hold = self.stretch.get(self._bytes)
        if hold:
            self.scl.drive(self.name, 0)
            after(hold, self.scl.drive, self.name, None)
        self._bytes += 1
        if self._state == "read":
            self._out = self.memory[self.pointer]
            self.pointer = (self.pointer + 1) % 256
            self._put(self._out >> 7)
        else:
            self._put(1)
