"""Hindsight reference model. Architectural behaviour only: how long an instruction takes is a free
parameter (`stall`), because the ISA promises that it does not matter (docs/architecture.md, "The promise")."""
import bisect
from collections import deque
CLOCK_MASK = (1 << 22) - 1
TIME_MASK = (1 << 26) - 1
DEPTH, QD, FD = 1024, 4, 4            # log entries, timed actions per thread, FIFO bytes
REACH = 1 << 20                       # how far behind real time a thread may be, in clocks (17.5 ms at 60 MHz)
AHEAD = 1 << 19                       # how far ahead of real time a thread may run
M16 = 0xffff

class Thread:
    def __init__(s, i):
        s.i = i; s.run = False; s.pc = 0; s.time = 0; s.X = s.Y = s.OSR = s.ISR = s.CNT = s.CRC = s.PER = s.PERF = 0
        s.poly = 0; s.stuffn = 0; s.runl = 0; s.lastb = 0; s.te = 0; s.gap = M16; s.to = s.mis = s.lin = 0; s.ev = 0
        s.too_old = False; s.mark_tracking_lost = False
        s.wait_cursor = None; s.tracking_lost = False; s.mark = None; s.origin = 0; s.seed_edge = None; s.mark_edge = None; s.map = [0, 1, 2, 3]; s.od = 0; s.trk = 1; s.q = deque(); s.tx = deque(); s.rx = []; s.rxlvl = None
        s.late = s.lost = s.illegal = 0; s.drv = [None]*4; s.wout = [None]*4; s.dl = None; s.trace = []; s.retired = 0

    @property
    def T(self):
        return self.time & TIME_MASK

    @T.setter
    def T(self, value):
        self.time = value


class Chip:
    debug = False
    on_retire = None                  # callback: one dict per finished instruction (same fields as the RTL trace port)
    def __init__(s, lat=5, stall=None, watch=0x3ff, npins=10, auto_drain=True):
        s.now = 0; s.lat = lat; s.th = [Thread(i) for i in range(4)]; s.mem = [0]*512
        s.lt = [0]; s.lv = [0x3ff]; s.out = [None]*npins; s.stall = stall or (lambda c, t: False)
        s.can_skip = stall is None
        s.auto_drain = auto_drain
        s.hosterr = s.logdrop = s.irq = s.irq_en = s.logctl = 0
        s.replay_h = s.replay_n = 0
        s.replay_words = [0] * DEPTH
        s.seq = 1
        s.prior_edges = [None] * 10
        s._fault_seen = 0
        s.external_freeze = False
        s.watch = watch; s.wave = []; s.irqs = []; s.frozen = False; s.maxlag = 0
    def load(s, words): 
        for a, w in words.items(): s.mem[a] = w
    def start(s, i, pc, map=None, od=0, trk=1, poly=0):
        t = s.th[i]
        s.stop(i)
        faults = t.late, t.lost, t.illegal
        t.__init__(i)
        t.late, t.lost, t.illegal = faults
        t.run = True
        t.pc = pc & 511
        t.time = ((s.lt[0] if s.replay else s.now + 16) << 4)
        t.origin = s.lt[0] if s.replay else s.now
        t.od, t.trk, t.poly = od, trk, poly
        if map is not None:
            t.map = list(map)

    @property
    def replay(s):
        return bool(s.logctl & 8)

    def stop(s, i):
        t = s.th[i]
        t.run = False
        t.q.clear()
        t.wout = [None] * 4
        for pad in set(t.map):
            s.resolve(pad)

    def resolve(s, pad):
        if pad >= len(s.out):
            return
        drivers = [v for u in s.th for p, v in zip(u.map, u.wout)
                   if p == pad and v is not None]
        value = min(drivers) if drivers and not s.replay else None
        if s.out[pad] != value:
            s.out[pad] = value
            s.wave.append((s.now, pad, value))

    def run(s, n, pins=0x3ff):
        """Run a constant-input interval. Empty clocks have no observer."""
        end = s.now + n
        while s.now < end:
            s.clock(pins)
            events = [end]
            if not s.frozen and not s.replay:
                events.append(s.lt[-1] + AHEAD)
            events.extend(t.q[0][0] for t in s.th if t.q)
            for t in s.th:
                if not t.run:
                    continue
                turn = s.now + ((t.i - s.now) & 3)
                if not s.can_skip:
                    events.append(turn)
                    continue
                if t.wait_cursor is not None and t.wait_cursor >= s.lt[-1]:
                    word = s.mem[t.pc]
                    timeout = 0 if word & (1 << 16) else ((word >> 9 & 15) << (2 * (word >> 13 & 7)))
                    if timeout and not s.replay:
                        events.append((t.time >> 4) + timeout + s.lat)
                    continue
                events.append(turn)
            wake = max(s.now, min(events))
            if wake > s.now:
                for t in s.th:
                    if t.run and t.wait_cursor is not None:
                        last = wake - 1 - ((wake - 1 - t.i) & 3)
                        if last >= s.now:
                            lag = last - (t.time >> 4)
                            if not (s.frozen or s.replay) and lag > REACH:
                                t.too_old = True
                            s.maxlag = max(s.maxlag, lag)
                s.now = wake

    # --- log -------------------------------------------------------------
    def idx(s, clk): return bisect.bisect_right(s.lt, clk) - 1
    def usable(s, k): return k >= max(0, len(s.lt) - DEPTH)
    def pins(s, clk): return s.lv[s.idx(clk)]
    def wires(s, t, v): return sum((1 if t.map[k] > 9 else v >> t.map[k] & 1) << k for k in range(4))
    def last_edge(s, t, clk):
        k = s.idx(clk)
        while k > 0:
            if s.lt[k] <= t.origin: break
            if (s.wires(t, s.lv[k]) ^ s.wires(t, s.lv[k-1])) & t.trk: return s.lt[k]
            k -= 1
        known = [s.prior_edges[p] for i, p in enumerate(t.map)
                 if t.trk & (1 << i) and p < 10 and s.prior_edges[p] is not None
                 and t.origin < s.prior_edges[p] <= clk]
        return max(known, default=t.seed_edge)
    # --- one clock ---------------------------------------------------------
    def clock(s, pins_in=0x3ff):
        c = s.now; v = pins_in & s.watch | (0x3ff & ~s.watch)
        if not s.frozen and not s.replay and (v != s.lv[-1] or c - s.lt[-1] >= AHEAD):
            s.lt.append(c)
            s.lv.append(v)
            s.seq = (s.seq + 1) & 2047
            if len(s.lt) > DEPTH + 128:
                for k in range(1, len(s.lt) - DEPTH + 1):
                    change = s.lv[k] ^ s.lv[k-1]
                    for p in range(10):
                        if change & (1 << p):
                            s.prior_edges[p] = s.lt[k]
                del s.lt[:-DEPTH]
                del s.lv[:-DEPTH]
        for t in s.th:
            if t.q and t.q[0][0] <= c:
                when, acts = t.q.popleft()
                if when < c:                                            # one action per clock: a second one with the same time is late too
                    t.late = 1
                    if s.debug: print('LATE thread', t.i, 'action for', when, 'left at', c)
                for w, val in acts:
                    t.wout[w] = None if val is None or (val and t.od >> w & 1) else val
                for w, _ in acts:
                    s.resolve(t.map[w])
        t = s.th[c & 3]
        if t.run and not (s.frozen or s.replay) and c - (t.time >> 4) > REACH:
            t.too_old = True
        if t.run and not s.stall(c, t.i):
            pc, ir = t.pc, s.mem[t.pc]
            # HALT retires, an illegal instruction stops without a trace.
            halt = ir >> 26 == (6 << 3 | 1)
            if s.execute(t) and (t.run or halt):
                t.wait_cursor = None
                t.retired += 1
                if s.on_retire:
                    record = dict(tid=t.i, pc=pc, ir=ir, T=t.time & 0x3ffffff, X=t.X, Y=t.Y, OSR=t.OSR, ISR=t.ISR, CNT=t.CNT, CRC=t.CRC,
                                                 PER=t.PER << 4 | t.PERF, to=int(t.to), lin=int(t.lin), mis=int(t.mis), ev=t.ev)
                    s.on_retire({"tr_valid": 1, **{"tr_" + k: v for k, v in record.items()}})
            s.maxlag = max(s.maxlag, c - (t.time >> 4))
        if t.lost or t.late or t.illegal or any(u.late for u in s.th):
            s.update_faults()
        s.now += 1

    def faults(s):
        return (sum((t.late | t.lost << 4 | t.illegal << 8) << t.i for t in s.th)
                | s.hosterr << 12 | s.logdrop << 13)

    def update_faults(s):
        faults = s.faults()
        if faults & ~s._fault_seen:
            s.irq |= 16
            if s.logctl & 2:
                s.frozen = True
        s._fault_seen = faults

    def freeze_input(s, high):
        if high and not s.external_freeze and s.logctl & 4:
            s.frozen = True
        s.external_freeze = high
    # --- instruction ---------------------------------------------------------
    def shift_in(s, t, b, lsb):
        t.ISR = (t.ISR >> 1 | b << 15) if lsb else (t.ISR << 1 | b) & M16; t.lin = b
    def crcbit(s, t, b):
        f = (t.CRC >> 15) ^ b; t.CRC = ((t.CRC << 1) & M16) ^ (t.poly if f else 0)
    def runbit(s, t, b):
        t.runl = min(7, t.runl + 1) if b == t.lastb and t.runl else 1; t.lastb = b
    def age(s, t):
        edge = s.last_edge(t, t.time >> 4)
        return M16 if edge is None else min(M16, max(0, (t.time >> 4) - edge))
    def reg(s, t, r): return [t.X, t.Y, t.OSR, t.CNT, t.CRC, t.PER, t.PERF, None, t.gap, t.ISR][r] if r != 7 else s.age(t)
    def setreg(s, t, r, v):
        n = ('X','Y','OSR','CNT','CRC','PER','PERF')[r]; setattr(t, n, v & (0xff if n == 'CNT' else 0xf if n == 'PERF' else M16))
    def per(s, t): return t.PER << 4 | t.PERF
    def execute(s, t):
        w = s.mem[t.pc]; op = w >> 29; H = s.replay_h if s.replay else s.now - s.lat; Tc = t.time >> 4
        npc = (t.pc + 1) & 511
        fn = w >> 26 & 7
        source = w >> 19 & 15
        immediate = w >> 18 & 1
        invalid = (op == 7 or op == 1 and (w >> 22 & 7) > 4
                   or op == 2 and (w >> 24 & 31) > 24
                   or op == 3 and ((w >> 23 & 7) == 7 or not immediate and source > 9)
                   or op in (4, 5) and fn > 4 or op == 6 and fn > 2
                   or op == 4 and fn == 1 and (w & 15) > 9
                   or op == 5 and fn == 1 and (w >> 21 & 7) in (1, 2, 3)
                   or op == 5 and fn in (2, 3) and (w >> 23 & 7) == 7)
        if invalid:
            t.run = False
            t.illegal = 1
            return True
        if not s.replay and Tc > s.now + AHEAD: return False
        if not (s.frozen or s.replay) and s.now - Tc > REACH:
            t.too_old = True
        reads_log = (op == 0 and w & 0x44000 or op == 1
                     or op == 2 and (w >> 24 & 31) in (7, 8, 9, 10, 22)
                     or op == 3 and not immediate and source == 7
                     or op == 4 and fn == 1 and (w & 15) == 7)
        recovered = False
        if op == 0 and (w & 0x1fe00000) and len(t.q) >= QD:
            return False
        reads_gap = (op == 3 and not immediate and source == 8
                     or op == 4 and fn == 1 and (w & 15) == 8)
        needs_tracking = (reads_gap or op == 0 and w & 0x4000
                          or op == 2 and (w >> 24 & 31) == 22
                          or op in (3, 4) and reads_log)
        when = Tc
        if reads_log:
            if op == 0:
                advance = (0, s.per(t), s.per(t) >> 1, ((w >> 6) & 63) << 4)[w >> 12 & 3]
                when = (t.time + advance) >> 4
            place = t.wait_cursor if op == 1 and t.wait_cursor is not None else Tc
            if not s.usable(s.idx(place)) or (op != 1 and t.too_old):
                recovered = True
                t.lost = 1
                t.too_old = t.tracking_lost = False
                t.origin = when = s.lt[-1]
                t.seed_edge = None
                t.time = (when << 4) - (advance if op == 0 else 0)
                Tc = t.time >> 4
                if op == 1:
                    t.ev = t.to = 0
                    t.gap = M16
                    t.pc = npc
                    return True
            elif H < when:
                return False
        if t.tracking_lost and needs_tracking:
            if s.last_edge(t, when) is None:
                t.lost = 1
                t.gap = M16
            else:
                t.tracking_lost = False
        if op == 0:                                                     # STEP
            va, wa, vb, wb = w >> 26 & 7, w >> 24 & 3, w >> 21 & 7, w >> 19 & 3
            ine, ws, crc, trk, adv, imm, loop, back, lsb = w >> 18 & 1, w >> 16 & 3, w >> 15 & 1, w >> 14 & 1, w >> 12 & 3, w >> 6 & 63, w >> 5 & 1, w >> 1 & 15, w & 1
            newT = t.time + [0, s.per(t), s.per(t) >> 1, imm << 4][adv]; Tc = newT >> 4
            if not s.replay and Tc > s.now + AHEAD: return False
            if (va or vb) and len(t.q) >= QD: return False
            if not recovered and (ine or trk) and H < Tc: return False
            t.time = newT
            if (ine or trk) and not s.usable(s.idx(Tc)): t.lost = 1
            if va or vb:
                bit = None; acts = []; prev = None
                for v, wi in ((va, wa), (vb, wb)):
                    if not v or v == 5 and not acts: continue
                    if v in (4, 6) and bit is None:
                        bit = t.OSR & 1 if lsb else t.OSR >> 15; t.OSR = t.OSR >> 1 if lsb else (t.OSR << 1) & M16
                    x = {1: 0, 2: 1, 3: None, 4: bit, 7: t.CRC >> 15}.get(v)
                    if v == 5: x = 1 - (1 if prev is None else prev)
                    if v == 6: x = (1 if t.drv[wi] is None else t.drv[wi]) if bit else 1 - (1 if t.drv[wi] is None else t.drv[wi])
                    prev = x; t.drv[wi] = 1 if x is None else x; acts.append((wi, x))
                if acts and not s.replay:
                    if t.too_old:
                        t.late = 1
                    t.q.append((min(Tc, s.now) if t.too_old else Tc, acts))
                if bit is None and 7 in (va, vb): bit = t.CRC >> 15
                if bit is not None and crc and not ine: s.runbit(t, bit); s.crcbit(t, bit)
            if ine:
                b = s.wires(t, s.pins(Tc)) >> ws & 1; t.mis = int(b != t.drv[ws]) if t.drv[ws] is not None else 0
                s.shift_in(t, b, lsb)
                if crc: s.runbit(t, b); s.crcbit(t, b)
            if trk:
                te = s.last_edge(t, Tc)
                if te is not None and 0 <= t.time - (te << 4) < s.per(t): t.time = (te << 4) + (s.per(t) >> 1)
            if loop:
                t.CNT = (t.CNT - 1) & 255
                if t.CNT: npc = (t.pc - back) & 511
        elif op == 1:                                                   # WAIT
            mask, mode, ine, ws, crc, lsb = w >> 25 & 15, w >> 22 & 7, w >> 21 & 1, w >> 19 & 3, w >> 18 & 1, w >> 17 & 1
            esc = w >> 9 & 15 if w >> 16 & 1 else 0; tm = 0 if w >> 16 & 1 else (w >> 9 & 15) << 2*(w >> 13 & 7); hit = None; escd = False
            if H < Tc: return False
            k = s.idx(Tc if t.wait_cursor is None else t.wait_cursor)
            if not s.usable(k): t.lost = 1
            cur = s.wires(t, s.lv[k]); lv = {3: mask, 4: 0}.get(mode)
            if t.wait_cursor is None and lv is not None and cur & mask == lv: hit, ch = Tc, 0
            while hit is None and k + 1 < len(s.lt) and s.lt[k+1] <= H:
                k += 1; nx = s.wires(t, s.lv[k]); ch = nx ^ cur
                ok = {0: ch & mask, 1: ch & nx & mask, 2: ch & cur & mask, 3: nx & mask == mask, 4: nx & mask == 0}[mode]
                cur = nx
                if ch & esc: hit = s.lt[k]; escd = True
                elif ok: hit = s.lt[k]
            if hit is not None and tm and hit > Tc + tm: hit = None
            if hit is None:
                if tm and H >= Tc + tm: t.time += tm << 4; t.to = 1; t.pc = w & 511; return True
                t.wait_cursor = s.lt[k]
                return False
            if hit > Tc or not ch == 0:
                t.too_old = False
                edge = s.last_edge(t, hit - 1)
                t.gap = M16 if edge is None else min(M16, hit - edge); t.time = hit << 4
            t.ev = ch; t.to = 0
            if escd: npc = w & 511
            elif ine:
                b = cur >> ws & 1; t.mis = int(b != t.drv[ws]) if t.drv[ws] is not None else 0
                s.shift_in(t, b, lsb)
                if crc: s.runbit(t, b); s.crcbit(t, b)
        elif op == 2:                                                   # JMP
            c, neg, imm = w >> 24 & 31, w >> 23 & 1, w >> 15 & 255
            if 7 <= c <= 10 or c == 22:
                if not recovered and H < Tc: return False
            if c == 2: t.CNT = (t.CNT - 1) & 255
            r = [1, t.CNT == 0, t.CNT != 0, t.X == 0, t.Y == 0, t.X == imm, t.ISR & 255 == imm][c] if c < 7 else \
                s.wires(t, s.pins(Tc)) >> (c - 7) & 1 if c < 11 else \
                {11: t.lin, 12: t.mis, 13: t.runl == imm & 7 and (not imm & 8 or t.lastb), 14: t.CRC == t.Y, 15: t.to, 16: t.ev & 1, 17: t.ev >> 1 & 1, 18: t.ev >> 2 & 1,
                 19: t.ev >> 3 & 1, 20: t.X < t.Y, 21: t.X == t.Y, 22: c == 22 and s.age(t) < imm, 23: not t.tx, 24: t.lost}[c]
            if bool(r) ^ neg: npc = w & 511
        elif op == 3:                                                   # ALU
            fn, rd = w >> 26 & 7, w >> 23 & 7; rs = w >> 19 & 15
            if not recovered and not w >> 18 & 1 and rs == 7 and H < Tc: return False
            b = w & M16 if w >> 18 & 1 else s.reg(t, rs); a = s.reg(t, rd)
            s.setreg(t, rd, [b, a + b, a - b, a << (b & 15), a >> (b & 15), a ^ b, a & b, a | b][fn])
        elif op == 4:                                                   # TIME
            fn = w >> 26 & 7
            if fn == 0: t.time += w & 0xfffff
            elif fn == 1: t.time += s.per(t) if w & 15 == 5 else s.reg(t, w & 15) << 4
            elif fn == 2:
                t.mark = t.time if s.usable(s.idx(Tc)) else None
                t.mark_edge = s.last_edge(t, Tc)
                t.mark_tracking_lost = t.tracking_lost
            elif fn == 3:
                owner = s.th[w >> 23 & 3] if w >> 25 & 1 else t
                m = owner.mark
                if m is None or not s.usable(s.idx(m >> 4)) or not s.replay and s.now - (m >> 4) > REACH: t.lost = 1
                else:
                    t.time = m
                    t.origin = m >> 4
                    t.seed_edge = owner.mark_edge
                    t.tracking_lost = owner.mark_tracking_lost
                    t.too_old = False
            elif fn == 4:
                target = (s.now + (w & M16)) << 4
                if t.too_old or not s.usable(s.idx(Tc)):
                    t.origin = s.lt[-1]
                    t.seed_edge = None
                    t.tracking_lost = True
                t.time = target if t.too_old else max(t.time, target)
                t.too_old = False
        elif op == 5:                                                   # IO
            fn, lsb = w >> 26 & 7, w >> 25 & 1
            if fn == 0:
                if not t.tx: return False
                d = t.tx.popleft(); t.OSR = d if lsb else d << 8
            elif fn == 1:
                d = t.X & 255 if w >> 24 & 1 else t.ISR >> 8 if lsb else t.ISR & 255; q = w >> 21 & 7
                if q & 4:
                    if len(s.th[q & 3].tx) >= FD: return False
                    s.th[q & 3].tx.append(d)
                else:
                    if not s.auto_drain and len(t.rx) >= FD: return False
                    t.rx.append(d)
            elif fn == 2: s.setreg(t, w >> 23 & 7, s.mem[(w + s.reg(t, w >> 20 & 1)) & 511])
            elif fn == 3: s.mem[(w + s.reg(t, w >> 20 & 1)) & 511] = s.reg(t, w >> 23 & 7)
            elif fn == 4: s.irqs.append((s.now, w & 3)); s.irq |= 1 << (w & 3)
        elif op == 6:
            fn = w >> 26 & 7
            if fn == 1: t.run = False; return True
            if fn == 2: s.frozen = True
        else: t.run = False; t.illegal = 1; return True
        t.pc = npc; return True
