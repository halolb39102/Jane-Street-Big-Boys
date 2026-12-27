"""Word transactions on the Hindsight host interface (docs/interfaces.md)."""
from .ideal import Chip, CLOCK_MASK, DEPTH, FD, TIME_MASK


class Host:
    def __init__(self, chip=None):
        self.chip = chip if chip is not None else Chip(auto_drain=False)
        self.chip.auto_drain = False
        self.maps = [0x103210] * 4
        self.polys = [0] * 4
        self.starts = [0] * 4

    def reset(self):
        chip = self.chip
        chip.__init__(lat=chip.lat, stall=chip.stall, auto_drain=False)
        self.__init__(chip)

    def tick(self, n=1):
        self.chip.run(n)

    def read(self, space, addr, count=1):
        return [self._read(space, addr if space == 3 else addr + i)
                for i in range(count)]

    def write(self, space, addr, values):
        for i, value in enumerate(values):
            self._write(space, addr if space == 3 else addr + i, value & 0xffffffff)

    def _error(self):
        self.chip.hosterr = 1
        self.chip.update_faults()
        return 0

    def _read(self, space, addr):
        c = self.chip
        if space == 1 and 0 <= addr < 512:
            return c.mem[addr]
        if space == 2 and 0 <= addr < DEPTH and (c.replay or c.frozen):
            if c.replay:
                return c.replay_words[addr]
            distance = (c.seq - 1 - addr) & (DEPTH - 1)
            if distance < len(c.lt):
                return ((c.lt[-1-distance] & CLOCK_MASK) << 10) | c.lv[-1-distance]
            return 0
        if space == 3:
            fifo = c.th[addr & 3].rx
            return fifo.pop(0) if fifo else self._error()
        if space == 4 and 0 <= addr < 64:
            t = c.th[addr >> 4]
            flags = ((t.runl << 7) | (t.ev << 3) | (t.mis << 2) | (t.lin << 1) | t.to)
            values = [t.X, t.Y, t.OSR, t.ISR, t.CNT, t.CRC, c.per(t),
                      t.T, (t.mark or 0) & TIME_MASK, t.pc, flags, t.gap]
            return values[addr & 15] if addr & 15 < len(values) else self._error()
        if space != 0:
            return self._error()
        if 16 <= addr < 32:
            t, reg = divmod(addr - 16, 4)
            return [self.maps, self.polys, self.starts][reg][t] if reg < 3 else self._error()
        if addr == 2:
            return (c.faults() | int(c.frozen) << 16 |
                    sum(bool(t.rx) << (20 + t.i) for t in c.th) |
                    sum((len(t.tx) < FD) << (24 + t.i) for t in c.th))
        regs = (0x48534431, sum(int(t.run) << t.i for t in c.th), 0, 0, c.irq,
                c.irq_en, c.now & CLOCK_MASK, c.seq, c.watch, c.logctl,
                c.replay_h & CLOCK_MASK, c.replay_n)
        return regs[addr] if 0 <= addr < len(regs) else self._error()

    def _replay_log(self):
        c = self.chip
        if not c.replay:
            return
        times, levels = [], []
        for word in c.replay_words[:c.replay_n]:
            stamp = word >> 10
            if times:
                stamp = times[-1] + ((stamp - times[-1]) & CLOCK_MASK)
            times.append(stamp)
            levels.append(word & 1023)
        c.prior_edges = [None] * 10
        c.lt, c.lv = times or [0], levels or [1023]
        c.replay_h = c.lt[0] + ((c.replay_h - c.lt[0]) & CLOCK_MASK)

    def _write(self, space, addr, value):
        c = self.chip
        if space == 1 and 0 <= addr < 512:
            c.mem[addr] = value
            return
        if space == 2 and c.replay and 0 <= addr < DEPTH:
            c.replay_words[addr] = value
            if addr < c.replay_n:
                self._replay_log()
            return
        if space == 3:
            fifo = c.th[addr & 3].tx
            if len(fifo) == FD:
                self._error()
            else:
                fifo.append(value & 255)
            return
        if space != 0:
            self._error()
            return
        if 16 <= addr < 32:
            t, reg = divmod(addr - 16, 4)
            if reg == 3:
                self._error()
            else:
                [self.maps, self.polys, self.starts][reg][t] = value & [0xffffff, 65535, 511][reg]
                thread = c.th[t]
                if reg == 0:
                    old = thread.map
                    thread.map = [(value >> (4 * j)) & 15 for j in range(4)]
                    thread.od, thread.trk = value >> 16 & 15, value >> 20 & 15
                    for pad in set(old + thread.map):
                        c.resolve(pad)
                elif reg == 1:
                    thread.poly = value & 65535
            return
        if addr == 1:
            for i in range(4):
                if value & (16 << i):
                    c.stop(i)
                elif value & (1 << i):
                    config = self.maps[i]
                    c.start(i, self.starts[i], [(config >> (4 * j)) & 15 for j in range(4)],
                            config >> 16 & 15, config >> 20 & 15, self.polys[i])
        elif addr == 3:
            for t in c.th:
                if value & (1 << t.i):
                    t.late = 0
                if value & (16 << t.i):
                    t.lost = 0
                if value & (256 << t.i):
                    t.illegal = 0
            if value & 4096:
                c.hosterr = 0
            if value & 8192:
                c.logdrop = 0
            c.update_faults()
        elif addr == 4:
            c.irq &= ~(value & 31)
        elif addr == 5:
            c.irq_en = value & 31
        elif addr == 8:
            c.watch = value & 1023
        elif addr == 9:
            was_replay = c.replay
            c.logctl = value & 15
            c.frozen = bool(value & 1 or c.replay)
            if c.replay and not was_replay:
                for t in c.th:
                    t.q.clear()
                    t.wout = [None] * 4
                for pad in range(len(c.out)):
                    c.resolve(pad)
                self._replay_log()
            elif was_replay and not c.replay:
                c.lt, c.lv, c.seq = [c.now], [1023], 1
        elif addr == 10:
            c.replay_h = value & CLOCK_MASK
            self._replay_log()
        elif addr == 11:
            c.replay_n = min(value & 2047, DEPTH)
            self._replay_log()
        else:
            self._error()
