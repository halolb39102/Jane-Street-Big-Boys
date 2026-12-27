"""Hindsight reference model. Architectural behaviour only: how long an instruction takes is a free
parameter (`stall`), because the ISA promises that it does not matter (docs/architecture.md, "The promise")."""
import bisect
from collections import deque
from .isa import VAL
DEPTH, QD, FD = 1024, 4, 4            # log entries, timed actions per thread, FIFO bytes
REACH = 1 << 20                       # how far behind real time a thread may be, in clocks (17.5 ms at 60 MHz)
AHEAD = 1 << 19                       # how far ahead of real time a thread may run
M16 = 0xffff

class Thread:
    def __init__(s, i):
        s.i = i; s.run = False; s.pc = 0; s.T = 0; s.X = s.Y = s.OSR = s.ISR = s.CNT = s.CRC = s.PER = s.PERF = 0
        s.poly = 0; s.stuffn = 0; s.runl = 0; s.lastb = 0; s.te = 0; s.gap = 0; s.to = s.mis = s.lin = 0; s.ev = 0
        s.mark = None; s.map = [0, 1, 2, 3]; s.od = 0; s.trk = 1; s.q = deque(); s.tx = deque(); s.rx = []; s.rxlvl = None
        s.late = s.lost = s.illegal = 0; s.drv = [None]*4; s.wout = [None]*4; s.dl = None; s.trace = []; s.retired = 0

class Chip:
    debug = False
    on_retire = None                  # callback: one dict per finished instruction (same fields as the RTL trace port)
    def __init__(s, lat=5, stall=None, watch=0x3ff, npins=10):
        s.now = 0; s.lat = lat; s.th = [Thread(i) for i in range(4)]; s.mem = [0]*512
        s.lt = [0]; s.lv = [0x3ff]; s.out = [None]*npins; s.stall = stall or (lambda c, t: False)
        s.watch = watch; s.wave = []; s.irqs = []; s.frozen = False; s.maxlag = 0
    def load(s, words): 
        for a, w in words.items(): s.mem[a] = w
    def start(s, i, pc, map=None, od=0, trk=1, poly=0):
        t = s.th[i]; t.run = True; t.pc = pc; t.T = (s.now + 16) << 4; t.od = od; t.trk = trk; t.poly = poly
        if map: t.map = map
    # --- log -------------------------------------------------------------
    def idx(s, clk): return bisect.bisect_right(s.lt, clk) - 1
    def usable(s, k): return k >= len(s.lt) - DEPTH
    def pins(s, clk): return s.lv[s.idx(clk)]
    def wires(s, t, v): return sum((1 if t.map[k] > 9 else v >> t.map[k] & 1) << k for k in range(4))
    def last_edge(s, t, clk):
        k = s.idx(clk)
        while k > 0 and s.usable(k - 1):
            if (s.wires(t, s.lv[k]) ^ s.wires(t, s.lv[k-1])) & t.trk: return s.lt[k]
            k -= 1
        return s.lt[k]
    # --- one clock ---------------------------------------------------------
    def clock(s, pins_in):
        c = s.now; v = pins_in & s.watch | (0x3ff & ~s.watch)
        if v != s.lv[-1] and not s.frozen: s.lt.append(c); s.lv.append(v)
        for t in s.th:
            if t.q and t.q[0][0] <= c:
                when, acts = t.q.popleft()
                if when < c:                                            # one action per clock: a second one with the same time is late too
                    t.late = 1
                    if s.debug: print('LATE thread', t.i, 'action for', when, 'left at', c)
                for w, val in acts:
                    t.wout[w] = None if val is None or (val and t.od >> w & 1) else val
                    p = t.map[w]; lv = [u.wout[k] for u in s.th for k in range(4) if u.map[k] == p and u.wout[k] is not None]
                    new = None if not lv else 0 if 0 in lv else 1          # low wins, then high, then released
                    if p < 10 and s.out[p] != new: s.out[p] = new; s.wave.append((c, p, new))
        t = s.th[c & 3]
        if t.run and not s.stall(c, t.i):
            pc, ir = t.pc, s.mem[t.pc]
            if s.execute(t):
                t.retired += 1
                if s.on_retire: s.on_retire(dict(tid=t.i, pc=pc, ir=ir, T=t.T & 0x3ffffff, X=t.X, Y=t.Y, OSR=t.OSR, ISR=t.ISR, CNT=t.CNT, CRC=t.CRC,
                                                 PER=t.PER << 4 | t.PERF, to=int(t.to), lin=int(t.lin), mis=int(t.mis), ev=t.ev))
            s.maxlag = max(s.maxlag, c - (t.T >> 4))
        s.now += 1
    # --- instruction ---------------------------------------------------------
    def shift_in(s, t, b, lsb):
        t.ISR = (t.ISR >> 1 | b << 15) if lsb else (t.ISR << 1 | b) & M16; t.lin = b
    def crcbit(s, t, b):
        f = (t.CRC >> 15) ^ b; t.CRC = ((t.CRC << 1) & M16) ^ (t.poly if f else 0)
    def runbit(s, t, b):
        t.runl = min(7, t.runl + 1) if b == t.lastb and t.runl else 1; t.lastb = b
    def age(s, t): return min(M16, (t.T >> 4) - s.last_edge(t, t.T >> 4))
    def reg(s, t, r): return [t.X, t.Y, t.OSR, t.CNT, t.CRC, t.PER, t.PERF, None, t.gap, t.ISR][r] if r != 7 else s.age(t)
    def setreg(s, t, r, v):
        n = ('X','Y','OSR','CNT','CRC','PER','PERF')[r]; setattr(t, n, v & (0xff if n == 'CNT' else 0xf if n == 'PERF' else M16))
    def per(s, t): return t.PER << 4 | t.PERF
    def execute(s, t):
        w = s.mem[t.pc]; op = w >> 29; H = s.now - s.lat; Tc = t.T >> 4
        if Tc > s.now + AHEAD: return False
        if s.now - Tc > REACH:
            if op == 5 and w >> 26 & 7 < 2: t.T = (s.now - REACH) << 4; Tc = t.T >> 4      # blocked on a FIFO: T follows along
            elif op == 1: pass                                                             # WAIT may be old, it is catching up
            else: t.lost = 1
        npc = (t.pc + 1) & 511
        if op == 0:                                                     # STEP
            va, wa, vb, wb = w >> 26 & 7, w >> 24 & 3, w >> 21 & 7, w >> 19 & 3
            ine, ws, crc, trk, adv, imm, loop, back, lsb = w >> 18 & 1, w >> 16 & 3, w >> 15 & 1, w >> 14 & 1, w >> 12 & 3, w >> 6 & 63, w >> 5 & 1, w >> 1 & 15, w & 1
            newT = t.T + [0, s.per(t), s.per(t) >> 1, imm << 4][adv]; Tc = newT >> 4
            if Tc > s.now + AHEAD: return False
            if (va or vb) and len(t.q) >= QD: return False
            if (ine or trk) and H < Tc: return False
            t.T = newT
            if (ine or trk) and not s.usable(s.idx(Tc)): t.lost = 1
            if va or vb:
                bit = None; acts = []; prev = None
                for v, wi in ((va, wa), (vb, wb)):
                    if not v: continue
                    if v in (4, 6) and bit is None:
                        bit = t.OSR & 1 if lsb else t.OSR >> 15; t.OSR = t.OSR >> 1 if lsb else (t.OSR << 1) & M16
                    x = {1: 0, 2: 1, 3: None, 4: bit, 7: t.CRC >> 15}.get(v)
                    if v == 5: x = 1 - (prev or 0)
                    if v == 6: x = (t.drv[wi] or 0) if bit else 1 - (t.drv[wi] or 0)
                    prev = x; t.drv[wi] = 1 if x is None else x; acts.append((wi, x))
                t.q.append((Tc, acts))
                if bit is not None and crc and not ine: s.runbit(t, bit); s.crcbit(t, bit)
            if ine:
                b = s.wires(t, s.pins(Tc)) >> ws & 1; t.mis = int(b != t.drv[ws]) if t.drv[ws] is not None else 0
                s.shift_in(t, b, lsb)
                if crc: s.runbit(t, b); s.crcbit(t, b)
            if trk:
                te = s.last_edge(t, Tc)
                if Tc - te < t.PER and te <= Tc: t.T = (te << 4) + (s.per(t) >> 1)
            if loop:
                t.CNT = (t.CNT - 1) & 255
                if t.CNT: npc = (t.pc - back) & 511
        elif op == 1:                                                   # WAIT
            mask, mode, ine, ws, crc, lsb = w >> 25 & 15, w >> 22 & 7, w >> 21 & 1, w >> 19 & 3, w >> 18 & 1, w >> 17 & 1
            esc = w >> 9 & 15 if w >> 16 & 1 else 0; tm = 0 if w >> 16 & 1 else (w >> 9 & 15) << 2*(w >> 13 & 7); hit = None; escd = False
            if H < Tc: return False
            k = s.idx(Tc)
            if not s.usable(k): t.lost = 1
            cur = s.wires(t, s.lv[k]); lv = {3: mask, 4: 0}.get(mode)
            if lv is not None and cur & mask == lv: hit, ch = Tc, 0
            while hit is None and k + 1 < len(s.lt) and s.lt[k+1] <= H:
                k += 1; nx = s.wires(t, s.lv[k]); ch = nx ^ cur
                ok = {0: ch & mask, 1: ch & nx & mask, 2: ch & cur & mask, 3: nx & mask == mask, 4: nx & mask == 0}[mode]
                cur = nx
                if ch & esc: hit = s.lt[k]; escd = True
                elif ok: hit = s.lt[k]
            if hit is not None and tm and hit > Tc + tm: hit = None
            if hit is None:
                if tm and H >= Tc + tm: t.T += tm << 4; t.to = 1; t.pc = w & 511; return True
                return False
            if hit > Tc or not ch == 0:
                t.gap = min(M16, hit - s.last_edge(t, hit - 1)); t.T = hit << 4
            t.ev = ch; t.to = 0
            if escd: npc = w & 511
            elif ine:
                b = cur >> ws & 1; t.mis = int(b != t.drv[ws]) if t.drv[ws] is not None else 0
                s.shift_in(t, b, lsb)
                if crc: s.runbit(t, b); s.crcbit(t, b)
        elif op == 2:                                                   # JMP
            c, neg, imm = w >> 24 & 31, w >> 23 & 1, w >> 15 & 255
            if 7 <= c <= 10 or c == 22:
                if H < Tc: return False
            if c == 2: t.CNT = (t.CNT - 1) & 255
            r = [1, t.CNT == 0, t.CNT != 0, t.X == 0, t.Y == 0, t.X == imm, t.ISR & 255 == imm][c] if c < 7 else \
                s.wires(t, s.pins(Tc)) >> (c - 7) & 1 if c < 11 else \
                {11: t.lin, 12: t.mis, 13: t.runl == imm & 7 and (imm < 8 or t.lastb), 14: t.CRC == t.Y, 15: t.to, 16: t.ev & 1, 17: t.ev >> 1 & 1, 18: t.ev >> 2 & 1,
                 19: t.ev >> 3 & 1, 20: t.X < t.Y, 21: t.X == t.Y, 22: c == 22 and s.age(t) < imm, 23: not t.tx, 24: t.lost}[c]
            if bool(r) ^ neg: npc = w & 511
        elif op == 3:                                                   # ALU
            fn, rd = w >> 26 & 7, w >> 23 & 7; rs = w >> 19 & 15
            if not w >> 18 & 1 and rs == 7 and H < Tc: return False
            b = w & M16 if w >> 18 & 1 else s.reg(t, rs); a = s.reg(t, rd)
            s.setreg(t, rd, [b, a + b, a - b, a << (b & 15), a >> (b & 15), a ^ b, a & b, a | b][fn])
        elif op == 4:                                                   # TIME
            fn = w >> 26 & 7
            if fn == 0: t.T += w & 0xfffff
            elif fn == 1: t.T += s.per(t) if w & 15 == 5 else s.reg(t, w & 15) << 4
            elif fn == 2: t.mark = t.T
            elif fn == 3:
                m = s.th[w >> 23 & 3].mark if w >> 25 & 1 else t.mark
                if m is None or not s.usable(s.idx(m >> 4)) or s.now - (m >> 4) > REACH: t.lost = 1
                else: t.T = m
            elif fn == 4: t.T = max(t.T, (s.now + (w & M16)) << 4)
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
                else: t.rx.append(d)
            elif fn == 2: s.setreg(t, w >> 23 & 7, s.mem[(w + s.reg(t, w >> 20 & 1)) & 511])
            elif fn == 3: s.mem[(w + s.reg(t, w >> 20 & 1)) & 511] = s.reg(t, w >> 23 & 7)
            elif fn == 4: s.irqs.append((s.now, w & 3))
        elif op == 6:
            fn = w >> 26 & 7
            if fn == 1: t.run = False; return True
            if fn == 2: s.frozen = True
        else: t.run = False; t.illegal = 1; return True
        t.pc = npc; return True
