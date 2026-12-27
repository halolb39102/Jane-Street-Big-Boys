"""Independent I²C wire peers and digital-threshold timing checks for UM10204."""

from ..bench import Bench


# Values in 60 MHz clocks, rounded upward for minimum times.
LIMITS = {
    100: dict(period=600, low=282, high=240, start=240, restart=282,
              setup=15, hold=0, stop=240, free=282),
    400: dict(period=150, low=78, high=36, start=36, restart=36,
              setup=6, hold=0, stop=36, free=78),
}


def check_timing(record, rate):
    """Measure minima at digital capture thresholds on both bus lines."""
    minima = {}

    def measured(kind, interval):
        minima[kind] = min(interval, minima.get(kind, interval))

    active = False
    start = stop = fall = rise = None
    data_change = 0
    old = record[0] & 3
    for clock, value in enumerate(record[1:], 1):
        value &= 3
        changed = old ^ value
        if changed & 2:
            data_change = clock
            if old & value & 1:
                if value & 2:
                    if active and rise is not None:
                        measured('stop', clock - rise)
                    active, stop = False, clock
                else:
                    if active and rise is not None:
                        measured('restart', clock - rise)
                    elif stop is not None:
                        measured('free', clock - stop)
                    active, start = True, clock
                    fall = rise = None
            elif active and not value & 1 and fall is not None:
                measured('hold', clock - fall)
        if active and changed & 1:
            if value & 1:
                if fall is not None:
                    measured('low', clock - fall)
                if rise is not None:
                    measured('period', clock - rise)
                measured('setup', clock - data_change)
                rise = clock
            else:
                if start is not None:
                    measured('start', clock - start)
                    start = None
                elif rise is not None:
                    measured('high', clock - rise)
                fall = clock
        old = value
    margins = {kind: interval - LIMITS[rate][kind] for kind, interval in minima.items()}
    assert all(margin >= 0 for margin in margins.values()), (minima, margins)
    return margins


class I2CBench(Bench):
    """Wire-AND with configurable rise to the digital capture threshold."""

    def __init__(self, rise=0, **kwargs):
        super().__init__(**kwargs)
        self.rise = rise
        self.release_at = [0, 0]  # Idle pull-ups settled before the first drive.
        self.readers = []

    def run(self, n):
        for _ in range(n):
            clock = self.chip.now
            pad = self.chip.out
            external = [device(clock, self.pins) for device in self.dev]
            pins = 0x3ff
            for wire in (0, 1):
                if pad[wire] == 1 or any(d.get(wire) == 1 for d in external):
                    raise AssertionError(f'open-drain wire {wire} driven high at clock {clock}')
                low = pad[wire] == 0 or any(d.get(wire) == 0 for d in external)
                if low:
                    self.release_at[wire] = None
                elif self.release_at[wire] is None:
                    self.release_at[wire] = clock + self.rise
                if low or clock < self.release_at[wire]:
                    pins &= ~(1 << wire)
            self.pins = pins
            self.rec.append(pins)
            self.chip.clock(pins)
            for reader in self.readers:
                reader()


class Eeprom24C02:
    """I²C framing and byte memory, with selectable clock stretching."""

    def __init__(self, address=0x50, stretch_at=(), stretch=0):
        self.address = address
        self.memory = bytearray(256)
        self.pointer = 0
        self.mode = 'idle'
        self.previous = 3
        self.data = self.next_data = None
        self.change_at = 0
        self.falling = 0
        self.stretch_at = set(stretch_at)
        self.stretch = stretch
        self.stretch_until = 0
        self.events = []

    def __call__(self, clock, pins):
        pins &= 3
        scl, sda = pins & 1, pins >> 1
        old_scl, old_sda = self.previous & 1, self.previous >> 1
        if clock >= self.change_at:
            self.data = self.next_data
        if old_scl and scl and old_sda != sda:
            self.events.append('start' if not sda else 'stop')
            self.mode = 'address' if not sda else 'idle'
            self.count = self.byte = 0
            self.data = self.next_data = None
        elif scl and not old_scl:
            if self.mode in ('address', 'pointer', 'write'):
                self.byte = self.byte << 1 | sda
                self.count += 1
                if self.count == 8:
                    self._receive_byte()
            elif self.mode == 'read':
                self.count += 1
            elif self.mode == 'read_ack':
                self.mode = 'idle' if sda else 'new_read'
        elif old_scl and not scl and self.mode != 'idle':
            self.falling += 1
            if self.falling in self.stretch_at:
                self.stretch_until = clock + self.stretch
            self._prepare_data()
            self.change_at = clock + 18
        self.previous = pins
        return {0: 0 if clock < self.stretch_until else None, 1: self.data}

    def _receive_byte(self):
        self.events.append(self.byte)
        if self.mode == 'address':
            self.after_ack = ('read' if self.byte & 1 else 'pointer') if self.byte >> 1 == self.address else 'idle'
        elif self.mode == 'pointer':
            self.pointer = self.byte
            self.after_ack = 'write'
        else:
            self.memory[self.pointer] = self.byte
            self.pointer = (self.pointer + 1) & 255
            self.after_ack = 'write'
        self.mode = 'ack_setup'

    def _prepare_data(self):
        if self.mode == 'ack_setup':
            self.next_data = None if self.after_ack == 'idle' else 0
            self.mode = 'ack'
            return
        if self.mode == 'ack':
            self.mode = self.after_ack
            self.count = self.byte = 0
        if self.mode == 'new_read':
            self.mode, self.count = 'read', 0
        if self.mode == 'read':
            if self.count < 8:
                self.next_data = None if self.memory[self.pointer] & (0x80 >> self.count) else 0
                return
            self.pointer = (self.pointer + 1) & 255
            self.mode = 'read_ack'
        self.next_data = None


class I2CMaster:
    """Transaction script driven by GPIO levels and observed bus edges."""

    def __init__(self, rate, commands, start_at=1000):
        self.low = LIMITS[rate]['low'] + (18 if rate == 100 else 4)
        self.high = LIMITS[rate]['period'] - self.low
        self.first = start_at
        self.outputs = [None, None]
        self.pins = 3
        self.received = []
        self.done = False
        self.pending = ('time', start_at)
        self.script = self._commands(commands)

    def __call__(self, clock, pins):
        self.pins = pins
        mode, when = self.pending
        if not self.done and (mode == 'time' and clock >= when or mode == 'high' and pins & 1):
            try:
                mode, delay = next(self.script)
                self.pending = mode, clock + delay
            except StopIteration:
                self.done = True
        return dict(enumerate(self.outputs))

    def _commands(self, commands):
        for command, value in commands:
            if command == 'start':
                self.outputs[1] = None
                yield 'time', self.low
                self.outputs[0] = None
                yield 'high', 0
                yield 'time', self.low
                self.outputs[1] = 0
                yield 'time', self.high
                self.outputs[0] = 0
            elif command == 'stop':
                yield 'time', 18
                self.outputs[1] = 0
                yield 'time', self.low - 18
                self.outputs[0] = None
                yield 'high', 0
                yield 'time', self.high
                self.outputs[1] = None
                yield 'time', self.low
            elif command == 'write':
                for shift in reversed(range(8)):
                    yield from self._bit((value >> shift) & 1)
                self.received.append((yield from self._bit(1)))
            elif command == 'read':
                byte = 0
                for _ in range(8):
                    byte = byte << 1 | (yield from self._bit(1))
                self.received.append(byte)
                yield from self._bit(value)
            elif command == 'bit':
                yield from self._bit(value)
            else:
                raise AssertionError(f'unknown reference command {command}')

    def _bit(self, value):
        yield 'time', 18
        self.outputs[1] = None if value else 0
        yield 'time', self.low - 18
        self.outputs[0] = None
        yield 'high', 0
        yield 'time', self.high // 2
        read = (self.pins >> 1) & 1
        yield 'time', self.high - self.high // 2
        self.outputs[0] = 0
        return read
