"""Programs and expected traces for tb_core.sv.   python3 gen_core.py <output folder>

Everything here comes from docs/isa.md. tools/hindsight/ideal.py is not used: only the assembler (isa.py) is.
Two layers:
  1. Numbers worked out by hand: HAND, ALU_HAND and JUMPS below. They check the small reference (class Ref) first, and
     then, through the trace, the RTL.
  2. Sweeps and random programs, where Ref gives the expected trace.
One file per case. Lines: P address word | M thread map trk start od poly | W time pins
  E thread pc ir T X Y OSR ISR CRC CNT PER flags | B thread byte    pushed to the host
  A thread time act    an action that must go into the queue. time -1: late anyway
"""
import importlib.util, pathlib, random, sys
HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("isa", HERE.parent / "tools/hindsight/isa.py")
isa = importlib.util.module_from_spec(spec); sys.modules["isa"] = isa; spec.loader.exec_module(isa)
OUT = pathlib.Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
S = 0x3FFF00                    # NOW in the clock of the start pulse. The 22-bit time wraps 256 clocks later
rnd = random.Random(5)
FIELDS = dict(ISR=1, GAP=2, TO=3, LIN=4, MIS=5, EV=6, RUN=7, GIVE=8, LOST=9)     # GIVE: the host writes this byte into the thread's input FIFO

def poke(field, value):
    """nop ignores its low bits, so they can tell the bench to set state that only STEP, WAIT and the host write."""
    return f".word {6 << 29 | FIELDS[field] << 22 | value}"

# --------------------------------------------------------------------------- reference, from docs/isa.md
class Hang(Exception): pass
class Ref:
    def __init__(s, words, start, mp, trk, wave, od=0, poly=0):
        words = dict(words)     # st changes it
        s.od, s.poly, s.acts, s.drv, s.ever = od, poly, [], [1] * 4, [0] * 4
        s.w, s.pc, s.map, s.trk, s.wave = words, start, mp, trk, wave
        s.T = (S + 16) * 16     # sixteenths, never wraps here
        s.r = dict(X=0, Y=0, OSR=0, CNT=0, CRC=0, PER=0, PERF=0, GAP=65535, ISR=0)
        s.f = dict(TO=0, LIN=0, MIS=0, EV=0, RUN=0, LOST=0)
        s.fifo, s.sent, s.irqs = [], [], []
        s.mark, s.out = None, []
        s.place = max(t for t, _ in wave if t <= S - 4)     # newest entry when the start came
    def wires(s, pins): return [1 if (m := s.map >> 4*k & 15) > 9 else pins >> m & 1 for k in range(4)]
    def at(s): return s.wires([p for t, p in s.wave if t <= s.T >> 4][-1])
    def edge(s, limit):          # the last TRK change at or before limit
        last = None
        for (t0, p0), (t1, p1) in zip(s.wave, s.wave[1:]):
            if s.place < t1 <= limit and any(a != b and s.trk >> k & 1
                                                for k, (a, b) in enumerate(zip(s.wires(p0), s.wires(p1)))): last = t1
        return last
    def age(s):
        last = s.edge(s.T >> 4)
        return 65535 if last is None else min(65535, (s.T >> 4) - last)
    def take_bit(s, bit, lsb):
        s.r['ISR'] = s.r['ISR'] >> 1 | bit << 15 if lsb else s.r['ISR'] << 1 & 65535 | bit
        s.f['LIN'] = bit
    def feed(s, bit):
        c = s.r['CRC']
        s.r['CRC'] = c << 1 & 65535 ^ (s.poly if c >> 15 ^ bit else 0)
        n, v = s.f['RUN'] & 7, s.f['RUN'] >> 3
        s.f['RUN'] = bit << 3 | (min(7, n + 1) if n and v == bit else 1)
    def do_step(s, w):
        r, lsb = s.r, w & 1
        per = r['PER'] << 4 | r['PERF']
        s.T += [0, per, per >> 1, (w >> 6 & 63) << 4][w >> 12 & 3]
        A, wa, B, wb = w >> 26 & 7, w >> 24 & 3, w >> 21 & 7, w >> 19 & 3
        obit, cbit, osr_used = (r['OSR'] & 1 if lsb else r['OSR'] >> 15), r['CRC'] >> 15, False
        def level(code, wire, a):            # None: nothing, 'z': released
            return {0: None, 1: 0, 2: 1, 3: 'z', 4: obit, 5: None if a is None else 0 if a == 'z' else 1 - a,
                    6: s.drv[wire] if obit else 1 - s.drv[wire], 7: cbit}[code]
        la = level(A, wa, None); lb = level(B, wb, la)
        act = 0
        for lv, wire, sh in ((la, wa, 0), (lb, wb, 5)):
            act |= wire << sh
            if lv is not None:
                driven = lv != 'z' and not (lv == 1 and s.od >> wire & 1)
                act |= (16 | driven << 3 | (1 if lv == 'z' else lv) << 2) << sh
        if la is not None or lb is not None: s.acts.append((-1 if w >> 14 & 1 else s.T >> 4 & (1 << 22) - 1, act))
        for lv, wire in ((la, wa), (lb, wb)):
            if lv is not None: s.drv[wire], s.ever[wire] = 1 if lv == 'z' else lv, 1
        fed = None
        if 7 in (A, B): fed = cbit
        if {4, 6} & {A, B}:
            fed = obit
            r['OSR'] = r['OSR'] >> 1 if lsb else r['OSR'] << 1 & 65535
        if w >> 18 & 1:
            k = w >> 16 & 3; fed = s.at()[k]
            s.take_bit(fed, lsb); s.f['MIS'] = int(s.ever[k] and fed != s.drv[k])
        if w >> 15 & 1 and fed is not None: s.feed(fed)
        if w >> 14 & 1:
            e = s.edge(s.T >> 4)
            if e is not None and s.T - e * 16 < per: s.T = e * 16 + (per >> 1)
        if w >> 5 & 1:
            r['CNT'] = r['CNT'] - 1 & 255
            if r['CNT']: return s.pc - (w >> 1 & 15) & 511
        return s.pc + 1 & 511
    def do_wait(s, w):                       # None: it never ends
        W, mode, r = w >> 25 & 15, w >> 22 & 7, s.r
        m = w >> 9 & 15
        esc = m if w >> 16 & 1 else 0
        tmo = 0 if w >> 16 & 1 else m << 2 * (w >> 13 & 7)
        good = lambda p: all(p[k] == (mode == 3) for k in range(4) if W >> k & 1)
        def sample(p):
            if w >> 21 & 1:
                k = w >> 19 & 3
                s.take_bit(p[k], w >> 17 & 1); s.f['MIS'] = int(s.ever[k] and p[k] != s.drv[k])
                if w >> 18 & 1: s.feed(p[k])
        nxt = s.pc + 1 & 511
        if mode > 2 and good(s.at()):
            s.f['EV'] = s.f['TO'] = 0; sample(s.at()); return nxt
        for (_, p0), (t, p1) in zip(s.wave, s.wave[1:]):
            if t <= s.T >> 4: continue
            if tmo and t > (s.T >> 4) + tmo: break
            a, b = s.wires(p0), s.wires(p1)
            ch = [k for k in range(4) if a[k] != b[k]]
            out = any(esc >> k & 1 for k in ch)
            hit = good(b) if mode > 2 else any(W >> k & 1 and (mode == 0 or b[k] == (mode == 1)) for k in ch)
            if out or hit:
                e = s.edge(t - 1)
                r['GAP'] = 65535 if e is None else min(65535, t - e)
                s.T = t * 16; s.f['EV'] = sum(1 << k for k in ch); s.f['TO'] = 0
                if out: return w & 511
                sample(b); return nxt
        if not tmo: return None
        s.T += tmo * 16; s.f['TO'] = 1
        return w & 511
    def src(s, code): return s.age() if code == 7 else s.r[list(isa.REG)[code]]
    def step(s):
        w, pc, r = s.w[s.pc], s.pc, s.r
        g, fn, nxt, go = w >> 29, w >> 26 & 7, pc + 1 & 511, True
        if g == 0: nxt = s.do_step(w)
        elif g == 1:
            nxt = s.do_wait(w)
            if nxt is None: raise Hang
        elif g == 2:
            c, n = w >> 24 & 31, w >> 15 & 255
            if c == 2: r['CNT'] = r['CNT'] - 1 & 255
            t = [lambda: 1, lambda: r['CNT'] == 0, lambda: r['CNT'] != 0, lambda: r['X'] == 0, lambda: r['Y'] == 0,
                 lambda: r['X'] == n, lambda: r['ISR'] & 255 == n, *[lambda k=k: s.at()[k] for k in range(4)],
                 lambda: s.f['LIN'], lambda: s.f['MIS'],
                 lambda: s.f['RUN'] & 7 == n & 7 and (not n & 8 or s.f['RUN'] >> 3), lambda: r['CRC'] == r['Y'],
                 lambda: s.f['TO'], *[lambda k=k: s.f['EV'] >> k & 1 for k in range(4)],
                 lambda: r['X'] < r['Y'], lambda: r['X'] == r['Y'], lambda: s.age() < n, lambda: not s.fifo,
                 lambda: s.f['LOST']][c]()
            if bool(t) != bool(w >> 23 & 1): nxt = w & 511
        elif g == 3:
            d = list(isa.REG)[w >> 23 & 7]
            a, b = r[d], (w & 65535 if w >> 18 & 1 else s.src(w >> 19 & 15))
            v = [b, a + b, a - b, a << (b & 15), a >> (b & 15), a ^ b, a & b, a | b][fn]
            r[d] = v & {'CNT': 255, 'PERF': 15}.get(d, 65535)
        elif g == 4:
            if fn == 0: s.T += w & 0xFFFFF
            elif fn == 1: s.T += s.src(w & 15) * 16 + (r['PERF'] if w & 15 == 5 else 0)
            elif fn == 2: s.mark = s.T
            elif fn == 3: s.T = s.mark
            else: raise SystemExit("sync is tested in tb_core.sv")
        elif g == 5:
            hi, x, reg = w >> 25 & 1, w >> 24 & 1, list(isa.REG)[w >> 23 & 7]
            at = (w & 511) + r['Y' if w >> 20 & 1 else 'X'] & 511
            if fn == 0:
                if not s.fifo: raise Hang
                r['OSR'] = s.fifo.pop(0) << (0 if hi else 8)
            elif fn == 1: s.sent.append(r['X'] & 255 if x else r['ISR'] >> 8 if hi else r['ISR'] & 255)
            elif fn == 2: r[reg] = s.w.get(at, 0) & {'CNT': 255, 'PERF': 15}.get(reg, 65535)
            elif fn == 3: s.w[at] = r[reg]
            else: s.irqs.append(w & 3)
        elif g == 6:
            if fn == 1: go = False
            f, v = w >> 22 & 15, w & 65535
            if f:
                name = [k for k in FIELDS if FIELDS[k] == f][0]
                s.pending = name, v
        else: raise SystemExit(f"not for this reference: {w:08x}")
        s.pc = nxt
        s.out.append((pc, w, s.T & (1 << 26) - 1, r['X'], r['Y'], r['OSR'], r['ISR'], r['CRC'], r['CNT'],
                      r['PER'] << 4 | r['PERF'], s.f['TO'] << 6 | s.f['LIN'] << 5 | s.f['MIS'] << 4 | s.f['EV']))
        if g == 6 and f == 8:
            if len(s.fifo) < 4: s.fifo.append(v & 255)
        elif g == 6 and f:                  # the bench sets it after it has seen the trace of the nop
            (s.r if name in s.r else s.f)[name] = v
        return go
    def run(s, limit=6000):
        while s.step():
            if len(s.out) > limit: return None
        return s.out

# --------------------------------------------------------------------------- writing cases
ncase, nins = 0, 0
def wave_random(n, gap, span_start=S - 40):
    t, p, w = S - 200, 0x3FF, [(S - 200, 0x3FF)]
    t = span_start
    for _ in range(n):
        t += rnd.randint(1, gap)
        q = p ^ (1 << rnd.randrange(10) if rnd.random() < .8 else rnd.randrange(1, 1024)); w.append((t, q)); p = q
    return w
def case(texts, wave, maps=None, trks=None, limit=30000, ods=None, polys=None, data=False):
    """texts: up to 4 programs, one per thread, 128 words each"""
    global ncase, nins
    f, refs = [], []
    image = {}
    asm = [isa.assemble_source(t + "\nhalt", org=128 * i) for i, t in enumerate(texts)]
    for i, a in enumerate(asm):
        if max(a.words) >= 128 * i + (120 if data else 128): return None         # the last 8 words are the thread's data
        image |= a.words
    for a, w in sorted(image.items()): f.append(f"P {a:x} {w:x}")
    for i, a in enumerate(asm):
        mp = maps[i] if maps else 0x3210; tk = trks[i] if trks else 1
        od, poly = ods[i] if ods else 0, polys[i] if polys else 0
        f.append(f"M {i} {mp:x} {tk:x} {128*i:x} {od:x} {poly:x}")
        ref = Ref(image, 128 * i, mp, tk, wave, od, poly); refs.append(ref)
        try: out = ref.run()
        except Hang: return None
        if out is None or ref.T > (S + limit) * 16: return None
        for o in out: f.append(f"E {i} " + " ".join(f"{v:x}" for v in o))
        for t, act in ref.acts: f.append(f"A {i} {t & 0xFFFFFFFF:x} {act:x}")
        for b in ref.sent: f.append(f"B {i} {b:x}")
        for b in ref.irqs: f.append(f"I {i} {b}")
        nins += len(out)
    for t, p in wave: f.append(f"W {t:x} {p:x}")
    (OUT / f"case{ncase}.txt").write_text("\n".join(f) + "\n"); ncase += 1
    return asm, refs

# --------------------------------------------------------------------------- 1. by hand
# ";=" gives values after the instruction. T is in clocks after the start value of T (which is NOW + 16).
# Pads: P0 falls at start + 26 (T = 10), rises at start + 56 (T = 40). P1 toggles at T = 20. W0 = P0, W1 = P1, W2 = nothing
HAND_WAVE = [(S - 200, 0x3FF), (S + 26, 0x3FE), (S + 36, 0x3FC), (S + 56, 0x3FD)]
HAND = """
 mov X, 0xFFFF       ;= X=65535 Y=0 T=0
 add X, 1            ;= X=0
 sub X, 2            ;= X=65534
 mov Y, X            ;= Y=65534
 shr Y, 17           ;= Y=32767      shift by 17 & 15 = 1
 shl Y, 4            ;= Y=65520
 xor Y, 0x00FF       ;= Y=65295      FFF0 ^ 00FF = FF0F
 and Y, 0x1234       ;= Y=4612       FF0F & 1234 = 1204
 or  Y, 0x0030       ;= Y=4660       1234
 mov CNT, 0x1FF      ;= CNT=255      cut to 8 bits
 add CNT, 2          ;= CNT=1
 mov PER, 520        ;= PER=520 PERF=0
 mov PERF, 29        ;= PERF=13      cut to 4 bits
 mov X, PER          ;= X=520        whole clocks only
 mov X, GAP          ;= X=65535      no pulse yet
 mov X, AGE          ;= X=65535      no TRK change yet
 jmp agelt 255 no    ;= T=0
 adv 9.9375          ;= T=9.9375     one sixteenth before the edge
 jmp !pin0 no        ;= T=9.9375     still 1
 adv 0.0625          ;= T=10
 jmp pin0 no         ;= T=10         the edge at T counts
 mov X, AGE          ;= X=0
 adv 3.5             ;= T=13.5
 mov X, AGE          ;= X=3          whole clocks
 mark                ;= T=13.5
 jmp !agelt 4 no     ;= T=13.5       3 < 4
 jmp agelt 3 no      ;= T=13.5
 jmp !pin2 no        ;= T=13.5       not connected reads 1
 adv 10.5            ;= T=24
 mov X, AGE          ;= X=14         W1 is not a TRK wire
 jmp pin1 no         ;= T=24
 mov PER, 20         ;= PER=20 PERF=13
 adv PER             ;= T=44.8125    PER brings its sixteenths
 jmp !pin0 no        ;= T=44.8125
 mov X, AGE          ;= X=4
 adv X               ;= T=48.8125
 adv AGE             ;= T=56.8125    AGE is 48 - 40 = 8
 back                ;= T=13.5 X=4
 jmp pin0 no         ;= T=13.5       back in the past, the wire is low again
 mov X, AGE          ;= X=3
 mov CNT, 0          ;= CNT=0
 jmp !decnz no       ;= CNT=255      0 - 1 = 255, not 0
 halt
no: mov OSR, 0xDEAD
"""
# STEP and WAIT. W0 = P0 (TRK), W1 = P1, W2 = P2, W3 = P3 (open drain). POLY = 0x8005. Edges, as values of T:
#   10 W0 falls   20 W1 falls   40 W0 rises   50 W0 and W2 fall together   70 W2 rises   100 W1 rises
HAND2_WAVE = [(S - 200, 0x3FF)] + [(S + 16 + t, p) for t, p in ((10, 0x3FE), (20, 0x3FC), (40, 0x3FD), (50, 0x3F8), (70, 0x3FC), (100, 0x3FE))]
HAND2 = """
 wait fall W0 in=W1 lsb      ;= T=10 EV=1 TO=0 ISR=32768 LIN=1 MIS=0
 mov X, GAP                  ;= X=65535      no TRK change before this one
 wait any W1 tmo=10 -> no    ;= T=20 EV=2 TO=0      an event exactly at T + timeout counts
 mov X, GAP                  ;= X=10
 wait rise W0 tmo=12 -> l1   ;= T=32 EV=2 TO=1      EV stays
 mov OSR, 0xDEAD
l1: wait high W0 W2          ;= T=40 EV=1 TO=0
 mov X, GAP                  ;= X=30
 wait high W0 in=W1          ;= T=40 EV=0 ISR=0 LIN=0       true at once
 wait fall W0 in=W2 esc=W2 -> l2 ;= T=50 EV=5 ISR=0 TO=0    same entry: the escape wins, nothing is sampled
 mov OSR, 0xDEAD
l2: mov X, GAP               ;= X=10
 mov PER, 8
 mov PERF, 5
 step adv=per                ;= T=58.3125
 wait low W0 tmo=1 -> no     ;= T=58.3125 EV=0 TO=0         true at once: the sixteenths stay
 step adv=half               ;= T=62.4375    133 / 2 = 66 sixteenths
 step adv=3 in=W2            ;= T=65.4375 LIN=0
 mov CRC, 0xA000
 step adv=5 in=W2 lsb chk    ;= T=70.4375 LIN=1 ISR=32768 CRC=16384   1 xor 1: only the shift
 step chk in=W0              ;= CRC=32768 LIN=0 ISR=0        4000: top bit 0, bit 0
 step chk in=W0              ;= CRC=32773    top bit 1, bit 0: 0 xor 8005
 jmp !run 2 no
 jmp run 10 no               ; those two were zeros
 step trk                    ;= T=70.4375    AGE 20.4375 is not below 8.3125
 mov PER, 21
 step trk                    ;= T=60.625     50 + 341 / 2 sixteenths
 step in=W2                  ;= T=60.625 LIN=0 MIS=0         back before the edge at 70, wire never driven
 mov OSR, 0xA001
 step adv=2 a=W1:bit         ;= OSR=16386 T=62.625
 step a=W2:bit b=W0:inv lsb  ;= OSR=8193     bit 0, so W0 gets 1
 step in=W0                  ;= LIN=0 MIS=1  the wire is low, this thread drove 1
 step in=W2                  ;= LIN=0 MIS=0
 step a=W2:nrzi              ;= OSR=16386    0 flips W2 from 0 to 1
 step a=W2:nrzi              ;= OSR=32772    0 flips it back
 step a=W2:nrzi b=W3:1       ;= OSR=8        1 keeps it. W3 is open drain
 mov CRC, 0xA000
 mov CNT, 3
l4: step a=W1:crc chk loop=l4 ;              sends 1, 0, 1 and shifts
 mov X, CRC                  ;= X=0 CNT=0
 step a=W0:z b=W1:inv        ;               released counts as 1, so W1 goes low
 step a=W0:- b=W1:inv        ;               nothing at all
 wait any W1 tmo=12 -> l3    ;= T=74.625 TO=1
l3: wait any W1 in=W1        ;= T=100 LIN=1 MIS=1
 halt
no: mov OSR, 0xDEAD
"""
# Actions, as (T, B, A). Each side is enable, driven, value, wire
HAND2_ACTS = [(62, 0, 0b11101), (62, 0b11100, 0b11010), (62, 0, 0b11110), (62, 0, 0b11010), (62, 0b10111, 0b11010),
              (62, 0, 0b11101), (62, 0, 0b11001), (62, 0, 0b11101), (62, 0b11001, 0b10100)]
def check_hand(text, wave, **kw):
    asm, refs = case([text], wave, **kw)
    ref, seen = refs[0], 0
    for (pc, w, T, X, Y, OSR, ISR, CRC, CNT, PER, fl) in ref.out:
        src = asm[0].entries[pc].source
        assert "0xDEAD" not in src, "hand program took a wrong jump"
        have = dict(OSR=OSR, ISR=ISR, CRC=CRC, TO=fl >> 6, LIN=fl >> 5 & 1, MIS=fl >> 4 & 1, EV=fl & 15, X=X, Y=Y, CNT=CNT, PER=PER >> 4, PERF=PER & 15, T=((T - (S + 16) * 16) % (1 << 26)) / 16)
        for item in src.partition(";=")[2].split():
            if "=" in item and item.split("=")[0] in have:
                k, v = item.split("=")
                assert have[k] == float(v), f"by hand {src!r}, reference says {have}"
                seen += 1
    return seen, ref

# The edge is at T = 10. AGE stops at 65,535, also one clock later, where 16 bits would read 0.
def check_age():
    asm, refs = case(["adv 65544\nmov X,AGE\nadv 1\nmov Y,AGE\nadv 1\nmov OSR,AGE\nadv 40000\nadv 40000\nmov CRC,AGE\n"
                      "jmp !agelt 255 l\nmov PER,1\nl:".replace("adv 65544", "adv 60000\nadv 5544")], [(S - 200, 0x3FF), (S + 26, 0x3FE)], limit=200000)
    o = refs[0].out[-2]
    assert (o[3], o[4], o[5], o[7], o[9]) == (65534, 65535, 65535, 65535, 0), o

# op, a, b, result of "op a, b" on 16 bits. 0x9A3C = 1001 1010 0011 1100
ALU_HAND = [("mov", 1, 0x9A3C, 0x9A3C), ("add", 0xFFFF, 1, 0), ("add", 0x9A3C, 0xFFFF, 0x9A3B), ("add", 0, 0, 0),
  ("add", 0xFFFF, 0xFFFF, 0xFFFE), ("sub", 0, 1, 0xFFFF), ("sub", 1, 0x9A3C, 0x65C5), ("sub", 0x9A3C, 1, 0x9A3B),
  ("sub", 0, 0xFFFF, 1), ("shl", 0x9A3C, 1, 0x3478), ("shl", 1, 0xFFFF, 0x8000), ("shl", 0x9A3C, 0, 0x9A3C),
  ("shl", 0x9A3C, 0x9A3C, 0xC000), ("shr", 0x9A3C, 1, 0x4D1E), ("shr", 0xFFFF, 0xFFFF, 1), ("shr", 0x9A3C, 0x9A3C, 9),
  ("shr", 1, 1, 0), ("xor", 0x9A3C, 0xFFFF, 0x65C3), ("xor", 0x9A3C, 0x9A3C, 0), ("xor", 1, 0, 1),
  ("and", 0x9A3C, 0xFFFF, 0x9A3C), ("and", 0x9A3C, 1, 0), ("and", 0xFFFF, 1, 1), ("or", 0x9A3C, 1, 0x9A3D),
  ("or", 0, 0x9A3C, 0x9A3C), ("or", 0xFFFF, 1, 0xFFFF)]
def check_alu_hand():
    asm, refs = case(["\n".join(f"mov X,{a}\nmov Y,{b}\n{op} X,Y" for op, a, b, _ in ALU_HAND)], HAND_WAVE)
    got = [o[3] for o in refs[0].out[2::3]]
    assert got[:len(ALU_HAND)] == [r for *_, r in ALU_HAND], got

# setup, condition, is it true? P0 = 0 and P1 = 1 from T = 10 on, P2 = 0, P3 = 1 (JWAVE). TRK is W0, its edge is at T = 10.
JWAVE = [(S - 200, 0x3FB), (S + 26, 0x3FA)]
J = []
def j(cond, true=(), false=()):
    for t in true: J.append((t, cond, 1))
    for t in false: J.append((t, cond, 0))
j("always", [""])
j("cnt0", ["mov CNT,0", "mov CNT,256"], ["mov CNT,1", "mov CNT,128"])
j("decnz", ["mov CNT,2", "mov CNT,0", "mov CNT,255"], ["mov CNT,1"])
j("x0", ["mov X,0\nmov Y,1"], ["mov X,1", "mov X,0x100", "mov X,0x8000\nmov Y,0"])
j("y0", ["mov Y,0\nmov X,1"], ["mov Y,1", "mov Y,0x8000\nmov X,0"])
j("xeq 0x3C", ["mov X,0x3C"], ["mov X,0x13C", "mov X,0x3D", "mov X,0"])
j("isreq 0x3C", [poke("ISR", 0x3C), poke("ISR", 0x9A3C)], [poke("ISR", 0x3C00), poke("ISR", 0x3D)])
j("pin0", [], [""]); j("pin1", [""]); j("pin2", [], [""]); j("pin3", [""])
j("lin", [poke("LIN", 1)], [poke("LIN", 0)]); j("mis", [poke("MIS", 1)], [poke("MIS", 0)])
j("run 5", [poke("RUN", 5), poke("RUN", 13)], [poke("RUN", 4), poke("RUN", 7), poke("RUN", 12)])
j("run 13", [poke("RUN", 13)], [poke("RUN", 5), poke("RUN", 12)])
j("crcy", ["mov CRC,0x9A3C\nmov Y,0x9A3C"], ["mov CRC,0x9A3C\nmov Y,0x9A3D", "mov CRC,0x1A3C\nmov Y,0x9A3C"])
j("to", [poke("TO", 1)], [poke("TO", 0)])
for k in range(4): j(f"ev{k}", [poke("EV", 1 << k), poke("EV", 15)], [poke("EV", 15 - (1 << k)), poke("EV", 0)])
j("xlty", ["mov X,1\nmov Y,2", "mov X,0x7FFF\nmov Y,0x8000", "mov X,0\nmov Y,0xFFFF"],
  ["mov X,2\nmov Y,2", "mov X,0xFFFF\nmov Y,0", "mov X,0x8000\nmov Y,0x7FFF"])
j("xeqy", ["mov X,0x9A3C\nmov Y,0x9A3C"], ["mov X,0x9A3C\nmov Y,0x8A3C", "mov X,1\nmov Y,0"])
j("agelt 11", [""]); j("agelt 10", [], [""]); j("agelt 0", [], [""]); j("agelt 255", [""])        # AGE is 10
j("txempty", ["", poke("GIVE", 7) + "\npull"], [poke("GIVE", 7)]); j("lost", [poke("LOST", 1)], [poke("LOST", 0)])
def check_jumps():
    assert {c.split()[0] for _, c, _ in J} == set(isa.COND) and len(isa.COND) == 25
    items = [(s, ("!" if inv else "") + c, t ^ inv) for s, c, t in J for inv in (0, 1)]
    parts = [items[k::8] for k in range(8)]
    for q in range(0, 8, 4):
        texts = ["adv 20\n" + "\n".join(f"{s}\njmp {c} l{n}\nmov OSR,{n}\nl{n}:" for n, (s, c, _) in enumerate(p))
                 for p in parts[q:q+4]]
        asm, refs = case(texts, JWAVE)
        for i, p in enumerate(parts[q:q+4]):
            jumps = [n for n, o in enumerate(refs[i].out) if o[1] >> 29 == 2]
            assert len(jumps) == len(p)
            for n, (s, c, t) in zip(jumps, p):
                taken = refs[i].out[n+1][0] != refs[i].out[n][0] + 1
                assert taken == bool(t), f"by hand: {s!r} jmp {c} should be {t}"
    return len(items)

# --------------------------------------------------------------------------- 2. sweeps and random programs
VALUES = [0, 1, 0xFFFF]
DST = ["X", "Y", "OSR", "CNT", "CRC", "PER", "PERF"]
def sweep():
    todo = []
    for op in isa.ALU:
        for d in DST:
            for a in VALUES + [rnd.randrange(65536)]:
                for b in VALUES + [rnd.randrange(65536)]:
                    s = rnd.choice([r for r in ["X", "Y", "OSR", "CRC", "PER"] if r != d])
                    todo.append([f"mov {d},{a}", f"{op} {d},{b}"] if rnd.random() < .5 else
                                [f"mov {s},{b}", f"mov {d},{a}", f"{op} {d},{s}"])
        for r in isa.REG:                       # every source, also the destination itself
            for d in ("X", "PERF", "CRC"): todo.append([poke("ISR", rnd.randrange(65536)), poke("GAP", rnd.randrange(65536)), f"{op} {d},{r}"])
    rnd.shuffle(todo)
    texts, cur = [], []
    for t in todo:
        if len(cur) + len(t) > 120: texts.append("\n".join(cur)); cur = []
        cur += t
    texts.append("\n".join(cur))
    for q in range(0, len(texts), 4): assert case(texts[q:q+4], wave_random(200, 12))
    return len(todo)

def raw_step(loop=None):             # any field, also what the assembler refuses
    w = rnd.randrange(1 << 29) & ~(1 << 5)
    a, wa, b, wb = w >> 26 & 7, w >> 24 & 3, w >> 21 & 7, w >> 19 & 3
    if b == 6 and wa == wb and a: w &= ~(7 << 21)         # NRZI of a wire that A drives in the same STEP: not defined
    if rnd.random() < .5: w &= ~(7 << 26 | 7 << 21)       # often no drive, because a drive with a sample is always late
    elif rnd.random() < .7: w &= ~(1 << 18 | 1 << 14)
    if loop is not None: w |= 1 << 5; w = w & ~30 | loop << 1
    return w
def raw_wait():                      # target 0, to be added
    w = 1 << 29 | rnd.randrange(16) << 25 | rnd.randrange(5) << 22 | rnd.randrange(32) << 17
    k = rnd.random()
    if k < .7: return w | rnd.randrange(4) << 13 | rnd.randint(1, 15) << 9
    if k < .85: return w | 1 << 16 | rnd.randrange(16) << 9 | rnd.randrange(8) << 13
    return w
def random_program(steps=False, io=-1):
    lines = ["mark", f"mov PER,{rnd.randint(1, 40)}", f"mov PERF,{rnd.randrange(16)}"]
    def one(loop):
        k = rnd.randrange(20)
        if io >= 0 and rnd.random() < .4:
            r, i = rnd.choice([r for r in DST if not (loop and r == "CNT")]), rnd.choice("XY")
            return rnd.choice([[poke("GIVE", rnd.randrange(256)), rnd.choice(["pull", "pull lsb"])],
                               [rnd.choice(["push", "push lsb", "push x", "push lsb x"])], [f"irq {rnd.randrange(4)}"],
                               [f"and {i},7", f"{rnd.choice(['ld', 'st'])} {r},{i},{128 * io + 120}"],
                               [f"mov {i},{rnd.randrange(65536) & ~511 | 511}", f"{rnd.choice(['ld', 'st'])} {r},{i},{128 * io + 121}"]])
        if steps and rnd.random() < .6:
            if rnd.random() < .6: return [f".word {raw_step()}"]
            return [("T", raw_wait())]
        d = rnd.choice([r for r in DST if r != "PER" and not (loop and r == "CNT")])
        if k < 7:
            src = rnd.choice(list(isa.REG)) if rnd.random() < .7 else str(rnd.choice(VALUES + [rnd.randrange(65536)]))
            return [f"{rnd.choice(list(isa.ALU))} {d},{src}"]
        if k < 10: return [f"adv {rnd.randrange(16 * 40) / 16}"]
        if k == 10: return ["adv PER"]
        if k == 11: return ["and X,63", "adv X"]
        if k == 12: return ["adv PERF"]
        if k == 13: return ["mark"]
        if k == 14 and not loop: return ["back"]
        if k == 15:
            f = rnd.choice(["ISR", "GAP", "TO", "LIN", "MIS", "EV", "RUN", "GIVE", "LOST"])
            return [poke(f, rnd.randrange({"ISR": 65536, "GAP": 65536, "EV": 16, "RUN": 16, "GIVE": 256}.get(f, 2)))]
        c = rnd.choice([c for c in isa.COND if not (loop and c == "decnz")] + [f"pin{rnd.randrange(4)}"] * 6 + ["agelt"] * 4)
        n = f" {rnd.randrange(256)}" if c in isa.IMM_COND else ""
        return [("J", f"jmp {'!' if rnd.random() < .5 else ''}{c}{n}")]
    units = []
    for _ in range(38):
        if rnd.random() < .12:
            body = sum((one(True) for _ in range(rnd.randint(1, 5))), [])
            body = [("adv 1.0625" if b[0] == "J" else f".word {b[1]}+NEXT") if isinstance(b, tuple) else b for b in body]
            if steps:                                    # a STEP that loops, over itself or the whole body
                n = min(15, len(body)) if rnd.random() < .7 else 0
                units.append([f"mov CNT,{rnd.randint(1, 6)}", ("L", body), f".word {raw_step(n)}"]); continue
            units.append([f"mov CNT,{rnd.randint(1, 6)}", ("L", body), "jmp decnz LOOP"])
        else: units.append(one(False))
    n = len(units)
    for u, unit in enumerate(units):
        lines.append(f"u{u}:")
        for item in unit:
            if isinstance(item, tuple) and item[0] == "J": lines.append(f"{item[1]} u{min(n, u + rnd.randint(1, 4))}")
            elif isinstance(item, tuple) and item[0] == "T": lines.append(f".word {item[1]}+u{min(n, u + rnd.randint(1, 4))}")
            elif isinstance(item, tuple): lines += [f"b{u}:"] + [x.replace("NEXT", f"b{u}e") for x in item[1]] + [f"b{u}e:"]
            else: lines.append(item.replace("LOOP", f"b{u}"))
    return "\n".join(lines + [f"u{n}:"])
def randoms(n, steps=False, io=False):
    done = 0
    while done < n:
        maps = [sum((rnd.randrange(10) if rnd.random() < .9 else rnd.randrange(10, 16)) << 4*k for k in range(4)) for _ in range(4)]
        if case([random_program(steps, i if io else -1) for i in range(4)], wave_random(rnd.choice([20, 200, 800]), rnd.choice([1, 3, 10, 60])),
                maps, [rnd.randrange(16) for _ in range(4)], ods=[rnd.randrange(16) for _ in range(4)], polys=[rnd.randrange(65536) for _ in range(4)], data=io): done += 1

h, _ = check_hand(HAND, HAND_WAVE, maps=[0xF210], trks=[1])
h2, ref = check_hand(HAND2, HAND2_WAVE, ods=[8], polys=[0x8005])
assert ref.acts == [(t + S + 16 & (1 << 22) - 1, b << 5 | a) for t, b, a in HAND2_ACTS], [(hex(t), bin(a)) for t, a in ref.acts]
h += h2; assert h > 100
# IO. Addresses wrap at 512. st writes 16 bits and clears the upper half: the word at "code" becomes a nop that way
h_io, ref = check_hand(f"""
 jmp !txempty no
 {poke("GIVE", 0xA5)}
 jmp txempty no
 {poke("GIVE", 0x3C)}
 pull                 ;= OSR=42240       A500
 pull lsb             ;= OSR=60          003C
 jmp !txempty no
 {poke("ISR", 0x1234)}
 mov X, 0x5678
 push                 ;                  34
 push lsb             ;                  12
 push x               ;                  78
 push lsb x           ;                  78, x wins
 mov Y, 0xBEEF
 mov X, 7
 st Y, X, 505         ;                  505 + 7 = 0 after the wrap: the first instruction is gone, and is not needed again
 mov X, 0
 ld OSR, X, 0         ;= OSR=48879
 ld CNT, X, 0         ;= CNT=239
 mov Y, 1
 st PERF, Y, 510      ;= PERF=0          word 511
 mov PER, 0x7777
 st PER, Y, 510
 mov X, 511
 ld PERF, X, 0        ;= PERF=7 PER=30583
 ld PER, X, 1         ;= PER=48879       511 + 1 = 0
 mov X, 0
 ld Y, X, code        ;= Y=9             the low half of mov X, 9
 mov Y, 0
 st Y, X, code
 mov X, 5
code: mov X, 9        ;= X=5             now a word of all zeros: does nothing
 irq 2
 halt
no: mov OSR, 0xDEAD
""", HAND_WAVE)
assert ref.sent == [0x34, 0x12, 0x78, 0x78] and len(ref.irqs) == 1
h += h_io
# RUN stops at 7. W3 is not connected and reads 1. W0 is 0 from T = 10 on
h += check_hand("""
 mov CNT, 9
ones: step in=W3 chk loop=ones
 jmp !run 15 no
 step in=W3 chk
 jmp !run 7 no
 step adv=12 in=W0 chk       ;= T=12 LIN=0
 jmp !run 1 no
 jmp run 9 no
 mov CNT, 7
zeros: step in=W0 chk loop=zeros
 jmp !run 7 no
 jmp run 15 no
 halt
no: mov OSR, 0xDEAD
""", HAND_WAVE, maps=[0xF210])[0]
check_alu_hand(); check_age(); nj = check_jumps(); na = sweep(); randoms(60); randoms(180, True); randoms(100, True, True)
(OUT / "count.txt").write_text(f"{ncase}\n")

# --------------------------------------------------------------------------- 3. words for the illegal test
# The list "Illegal words" of docs/isa.md, spelled out. 1 = illegal, 0 = legal and finishes, 3 = legal, may have to wait
L = []
def words(kind, base, free, n=3):
    for _ in range(n): L.append((base | rnd.randrange(1 << 32) & free, kind))
for m in range(8): words(1 if m > 4 else 3, 1 << 29 | m << 22, 0x1E3FFFFF)
for c in range(32): words(1 if c > 24 else 0, 2 << 29 | c << 24, 0x00FFFFFF)
for op in range(8):
    for d in range(8):
        words(1 if d == 7 else 0, 3 << 29 | op << 26 | d << 23 | 1 << 18, 0x007BFFFF, 1)
        for r in range(16): words(1 if d == 7 or r > 9 else 0, 3 << 29 | op << 26 | d << 23 | r << 19, 0x0003FFFF, 1)
words(0, 4 << 29, 0x03FFFFFF)
for r in range(16): words(1 if r > 9 else 0, 4 << 29 | 1 << 26 | r, 0x03FFFFF0)
for fn in (2, 3, 4): words(0, 4 << 29 | fn << 26, 0x03FFFFFF)
for fn in (5, 6, 7): words(1, 4 << 29 | fn << 26, 0x03FFFFFF); words(1, 5 << 29 | fn << 26, 0x03FFFFFF)
words(3, 5 << 29, 0x03FFFFFF)
for t in range(8): words(1 if t in (1, 2, 3) else 3, 5 << 29 | 1 << 26 | t << 21, 0x031FFFFF)
for fn in (2, 3):
    for r in range(8): words(1 if r == 7 else 0, 5 << 29 | fn << 26 | r << 23, 0x007FFFFF)
words(0, 5 << 29 | 4 << 26, 0x03FFFFFF); words(3, 0, 0x1FFFFFFF, 40)
for fn in range(8): words(1 if fn > 2 else 0, 6 << 29 | fn << 26, 0x003FFFFF)      # bits 25:22 are for the bench's pokes
words(1, 7 << 29, 0x1FFFFFFF, 20)
(OUT / "words.txt").write_text("".join(f"{w:x} {k}\n" for w, k in L))

# --------------------------------------------------------------------------- 4. programs for the directed tests in tb_core.sv
D = """
ahead: adv 65535
 jmp ahead
ahead_ill: adv 65535
 adv 65535
 adv 65535
 adv 65535
 adv 65535
 adv 65535
 adv 65535
 adv 65535
 adv 65535
 .word 0xE0000000
; after a long sleep
s_sync: jmp txempty s_sync
 sync 100
 jmp pin0 s1
s1: mov X, AGE
 mov Y, 7
 halt
s_pin: jmp txempty s_pin
 jmp pin0 s2
s2: jmp pin0 s3
s3: jmp lost s4
 halt
s4: mov Y, 2
 halt
s_mark: jmp txempty s_mark
 mov X, GAP
 adv 8
 mark
 back
 mov Y, 3
 halt
s_adv: jmp txempty s_adv
 adv 100
 adv 100.5
 mov Y, 4
 halt
s_gap: jmp txempty s_gap
 sync 100
 mov X, GAP
 mov Y, AGE
 halt
s_advage: jmp txempty s_advage
 adv AGE
 halt
; overtaken
o_mark: mark
o_m1: jmp txempty o_m1
 back
 jmp pin0 o_m2
o_m2: halt
o_sync: jmp txempty o_sync
 sync 40
 jmp pin0 o_s2
o_s2: halt
o_late: jmp txempty o_late
 mark
 sync 40
 back
 halt
; marks
m_own: adv 5.25
 mark
m_o1: jmp txempty m_o1
 sync 10
 back
 halt
m_t0: adv 20.5
 mark
 halt
m_b0: jmp txempty m_b0
 back 0
 mov X, AGE
 halt
m_b3: adv 3
m_b4: jmp txempty m_b4
 back 3
 halt
m_loop: back 0
 jmp m_loop
m_never: adv 7
 back
 halt
; frozen
f_read: jmp txempty f_read
 jmp pin0 f_r1
 mov Y, 1
f_r1: mov X, AGE
 halt
f_pin: jmp pin0 f_p1
f_p1: halt
f_back: mark
 adv 5
 back
 jmp pin0 f_b1
f_b1: halt
; start and stop
count: add X, 1
 adv 3
 jmp count
st_back: nop
 mov X, GAP
 back
 mov Y, 9
 halt
"""
D += """
; waiting for long, falling behind
w_long: wait fall W0
 mov X, GAP
 wait rise W0
 mov Y, GAP
 halt
w_tmo: wait fall W0 tmo=245760 -> w_t1
 halt
w_t1: wait low W0
 halt
w_high: wait low W0 esc=W1 -> w_h1
 halt
w_h1: mov Y, 5
 halt
w_catch: jmp txempty w_catch
 wait fall W0
 mov X, GAP
 mov Y, 6
 wait rise W0
 halt
w_step: jmp txempty w_step
 step adv=4 in=W0
 mov Y, 7
 halt
w_drive: step a=W1:0
w_d1: jmp txempty w_d1
 step adv=8 a=W1:1 b=W2:0
 halt
w_gone: jmp txempty w_gone
 wait any W0
 mov X, GAP
 mov Y, 8
 halt
w_trk: jmp txempty w_trk
 mov PER, 100
 sync 100
 step trk
 mov Y, 9
 halt
react: wait rise W0
 step adv=1 a=W1:1
 halt
read: jmp txempty read
 mov CNT, 100
 step adv=8 in=W0
read1: step adv=8 in=W0 loop=read1
 halt
"""
D += """
; FIFOs and memory
c_0: pull lsb
 mov X, OSR
 push x t1
 jmp c_0
c_1: pull lsb
 mov X, OSR
 push x t2
 jmp c_1
c_2: pull
 step in=W0          ; ISR moves, so the byte must come from OSR through X
 mov X, OSR
 shr X, 8
 push x
 jmp c_2
c_n0: mov X, 0       ; 0 to 63, again and again
c_n1: push x t2
 add X, 1
 and X, 63
 jmp c_n1
c_m0: mov X, 64
c_m1: push x t2
 add X, 1
 and X, 63
 or X, 64
 jmp c_m1
c_self: push x t3
 add X, 1
 pull lsb
 mov Y, OSR
 jmp c_self
m_mem: ld Y, X, 0
 ld OSR, X, 0
 st Y, X, 500
 jmp m_mem
h_echo: pull lsb
 mov X, OSR
 push x
 jmp h_echo
"""
a = isa.assemble_source(D)
(OUT / "directed.txt").write_text("".join(f"P {k:x} {w:x}\n" for k, w in sorted(a.words.items())) +
                                  "".join(f"L {n} {k:x}\n" for n, k in a.labels.items()))

# --------------------------------------------------------------------------- 5. real programs
def real(name, out, **defs):
    a = isa.assemble_source((HERE.parent / "programs" / f"{name}.hs").read_text(), defs=defs)
    (OUT / f"{out}.txt").write_text("".join(f"P {k:x} {w:x}\n" for k, w in sorted(a.words.items())))
real("uart_tx", "uart_tx_slow"); real("uart_tx", "uart_tx_fast", P=20, F=0)
real("uart_rx", "uart_rx_slow"); real("uart_rx", "uart_rx_fast", P=20, F=0)
real("spi_ctrl", "spi_fast"); real("spi_ctrl", "spi_slow", H=30)
real("uart_autobaud", "autobaud")
print(f"gen_core: {ncase} cases, {nins} instructions expected. By hand: {h} values, {len(ALU_HAND)} ALU results, {nj} jumps. "
      f"{na} ALU sweeps, {len(L)} words for the illegal test")
