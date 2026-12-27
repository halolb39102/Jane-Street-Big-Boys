"""Programs and expected traces for tb_core.sv.   python3 gen_core.py <output folder>

Everything here comes from docs/isa.md. tools/hindsight/ideal.py is not used: only the assembler (isa.py) is.
Two layers:
  1. Numbers worked out by hand: HAND, ALU_HAND and JUMPS below. They check the small reference (class Ref) first, and
     then, through the trace, the RTL.
  2. Sweeps and random programs, where Ref gives the expected trace.
One file per case. Lines: P address word | M thread map trk start | W time pins | E thread pc ir T X Y OSR ISR CRC CNT PER flags
"""
import importlib.util, pathlib, random, sys
HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("isa", HERE.parent / "tools/hindsight/isa.py")
isa = importlib.util.module_from_spec(spec); sys.modules["isa"] = isa; spec.loader.exec_module(isa)
OUT = pathlib.Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
S = 0x3FFF00                    # NOW in the clock of the start pulse. The 22-bit time wraps 256 clocks later
rnd = random.Random(5)
FIELDS = dict(ISR=1, GAP=2, TO=3, LIN=4, MIS=5, EV=6, RUN=7, EMPTY=8, LOST=9)

def poke(field, value):
    """nop ignores its low bits, so they can tell the bench to set state that only STEP, WAIT and the host write."""
    return f".word {6 << 29 | FIELDS[field] << 22 | value}"

# --------------------------------------------------------------------------- reference, from docs/isa.md
class Ref:
    def __init__(s, words, start, mp, trk, wave):
        s.w, s.pc, s.map, s.trk, s.wave = words, start, mp, trk, wave
        s.T = (S + 16) * 16     # sixteenths, never wraps here
        s.r = dict(X=0, Y=0, OSR=0, CNT=0, CRC=0, PER=0, PERF=0, GAP=65535, ISR=0)
        s.f = dict(TO=0, LIN=0, MIS=0, EV=0, RUN=0, EMPTY=1, LOST=0)
        s.mark, s.out = None, []
        s.place = max(t for t, _ in wave if t <= S - 4)     # newest entry when the start came
    def wires(s, pins): return [1 if (m := s.map >> 4*k & 15) > 9 else pins >> m & 1 for k in range(4)]
    def at(s): return s.wires([p for t, p in s.wave if t <= s.T >> 4][-1])
    def age(s):
        last = None
        for (t0, p0), (t1, p1) in zip(s.wave, s.wave[1:]):
            if s.place < t1 <= s.T >> 4 and any(a != b and s.trk >> k & 1
                                                for k, (a, b) in enumerate(zip(s.wires(p0), s.wires(p1)))): last = t1
        return 65535 if last is None else min(65535, (s.T >> 4) - last)
    def src(s, code): return s.age() if code == 7 else s.r[list(isa.REG)[code]]
    def step(s):
        w, pc, r = s.w[s.pc], s.pc, s.r
        g, fn, nxt, go = w >> 29, w >> 26 & 7, pc + 1 & 511, True
        if g == 2:
            c, n = w >> 24 & 31, w >> 15 & 255
            if c == 2: r['CNT'] = r['CNT'] - 1 & 255
            t = [lambda: 1, lambda: r['CNT'] == 0, lambda: r['CNT'] != 0, lambda: r['X'] == 0, lambda: r['Y'] == 0,
                 lambda: r['X'] == n, lambda: r['ISR'] & 255 == n, *[lambda k=k: s.at()[k] for k in range(4)],
                 lambda: s.f['LIN'], lambda: s.f['MIS'],
                 lambda: s.f['RUN'] & 7 == n & 7 and (not n & 8 or s.f['RUN'] >> 3), lambda: r['CRC'] == r['Y'],
                 lambda: s.f['TO'], *[lambda k=k: s.f['EV'] >> k & 1 for k in range(4)],
                 lambda: r['X'] < r['Y'], lambda: r['X'] == r['Y'], lambda: s.age() < n, lambda: s.f['EMPTY'],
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
        if g == 6 and f:                    # the bench sets it after it has seen the trace of the nop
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
def case(texts, wave, maps=None, trks=None, limit=30000):
    """texts: up to 4 programs, one per thread, 128 words each"""
    global ncase, nins
    f, refs = [], []
    image = {}
    asm = [isa.assemble_source(t + "\nhalt", org=128 * i) for i, t in enumerate(texts)]
    for i, a in enumerate(asm):
        assert max(a.words) < 128 * (i + 1), "program too long"
        image |= a.words
    for a, w in sorted(image.items()): f.append(f"P {a:x} {w:x}")
    for i, a in enumerate(asm):
        mp = maps[i] if maps else 0x3210; tk = trks[i] if trks else 1
        f.append(f"M {i} {mp:x} {tk:x} {128*i:x}")
        ref = Ref(image, 128 * i, mp, tk, wave); refs.append(ref)
        out = ref.run()
        if out is None or ref.T > (S + limit) * 16: return None
        for o in out: f.append(f"E {i} " + " ".join(f"{v:x}" for v in o))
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
def check_hand():
    asm, refs = case([HAND], HAND_WAVE, [0xF210], [1])
    ref, seen = refs[0], 0
    for (pc, w, T, X, Y, OSR, ISR, CRC, CNT, PER, fl) in ref.out:
        src = asm[0].entries[pc].source
        assert "0xDEAD" not in src, "hand program took a wrong jump"
        have = dict(X=X, Y=Y, CNT=CNT, PER=PER >> 4, PERF=PER & 15, T=((T - (S + 16) * 16) % (1 << 26)) / 16)
        for item in src.partition(";=")[2].split():
            if "=" in item and item.split("=")[0] in have:
                k, v = item.split("=")
                assert have[k] == float(v), f"by hand {src!r}, reference says {have}"
                seen += 1
    assert seen > 45, seen
    return seen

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
j("txempty", [poke("EMPTY", 1)], [poke("EMPTY", 0)]); j("lost", [poke("LOST", 1)], [poke("LOST", 0)])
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

def random_program():
    lines = ["mark", f"mov PER,{rnd.randint(1, 40)}", f"mov PERF,{rnd.randrange(16)}"]
    def one(loop):
        k = rnd.randrange(20)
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
            f = rnd.choice(["ISR", "GAP", "TO", "LIN", "MIS", "EV", "RUN", "EMPTY", "LOST"])
            return [poke(f, rnd.randrange({"ISR": 65536, "GAP": 65536, "EV": 16, "RUN": 16}.get(f, 2)))]
        c = rnd.choice([c for c in isa.COND if not (loop and c == "decnz")] + [f"pin{rnd.randrange(4)}"] * 6 + ["agelt"] * 4)
        n = f" {rnd.randrange(256)}" if c in isa.IMM_COND else ""
        return [("J", f"jmp {'!' if rnd.random() < .5 else ''}{c}{n}")]
    units = []
    for _ in range(38):
        if rnd.random() < .12:
            body = sum((one(True) for _ in range(rnd.randint(1, 5))), [])
            body = ["adv 1.0625" if isinstance(b, tuple) else b for b in body]
            units.append([f"mov CNT,{rnd.randint(1, 6)}", ("L", body), "jmp decnz LOOP"])
        else: units.append(one(False))
    n = len(units)
    for u, unit in enumerate(units):
        lines.append(f"u{u}:")
        for item in unit:
            if isinstance(item, tuple) and item[0] == "J": lines.append(f"{item[1]} u{min(n, u + rnd.randint(1, 4))}")
            elif isinstance(item, tuple): lines += [f"b{u}:"] + item[1]
            else: lines.append(item.replace("LOOP", f"b{u}"))
    return "\n".join(lines + [f"u{n}:"])
def randoms(n):
    done = 0
    while done < n:
        maps = [sum((rnd.randrange(10) if rnd.random() < .9 else rnd.randrange(10, 16)) << 4*k for k in range(4)) for _ in range(4)]
        if case([random_program() for _ in range(4)], wave_random(rnd.choice([20, 200, 800]), rnd.choice([1, 3, 10, 60])),
                maps, [rnd.randrange(16) for _ in range(4)]): done += 1

h = check_hand(); check_alu_hand(); check_age(); nj = check_jumps(); na = sweep(); randoms(60)
(OUT / "count.txt").write_text(f"{ncase}\n")

# --------------------------------------------------------------------------- 3. words for the illegal test
# The list "Illegal words" of docs/isa.md, spelled out. 1 = illegal, 0 = legal and finishes, 2 = legal, but not built yet
L = []
def words(kind, base, free, n=3):
    for _ in range(n): L.append((base | rnd.randrange(1 << 32) & free, kind))
for m in range(8): words(1 if m > 4 else 2, 1 << 29 | m << 22, 0x1E3FFFFF)
for c in range(32): words(1 if c > 24 else 0, 2 << 29 | c << 24, 0x00FFFFFF)
for op in range(8):
    for d in range(8):
        words(1 if d == 7 else 0, 3 << 29 | op << 26 | d << 23 | 1 << 18, 0x007BFFFF, 1)
        for r in range(16): words(1 if d == 7 or r > 9 else 0, 3 << 29 | op << 26 | d << 23 | r << 19, 0x0003FFFF, 1)
words(0, 4 << 29, 0x03FFFFFF)
for r in range(16): words(1 if r > 9 else 0, 4 << 29 | 1 << 26 | r, 0x03FFFFF0)
for fn in (2, 3, 4): words(0, 4 << 29 | fn << 26, 0x03FFFFFF)
for fn in (5, 6, 7): words(1, 4 << 29 | fn << 26, 0x03FFFFFF); words(1, 5 << 29 | fn << 26, 0x03FFFFFF)
words(2, 5 << 29, 0x03FFFFFF)
for t in range(8): words(1 if t in (1, 2, 3) else 2, 5 << 29 | 1 << 26 | t << 21, 0x031FFFFF)
for fn in (2, 3):
    for r in range(8): words(1 if r == 7 else 2, 5 << 29 | fn << 26 | r << 23, 0x007FFFFF)
words(2, 5 << 29 | 4 << 26, 0x03FFFFFF); words(2, 0, 0x1FFFFFFF, 6)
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
a = isa.assemble_source(D)
(OUT / "directed.txt").write_text("".join(f"P {k:x} {w:x}\n" for k, w in sorted(a.words.items())) +
                                  "".join(f"L {n} {k:x}\n" for n, k in a.labels.items()))
print(f"gen_core: {ncase} cases, {nins} instructions expected. By hand: {h} values, {len(ALU_HAND)} ALU results, {nj} jumps. "
      f"{na} ALU sweeps, {len(L)} words for the illegal test")
