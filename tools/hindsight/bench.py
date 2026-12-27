"""Test bench for the reference model: wires with pull-ups and outside devices.
The devices are plain Python and know nothing about the ISA, so they judge the programs independently."""
import bisect, pathlib, random
from .ideal import Chip
from .isa import assemble
ROOT = pathlib.Path(__file__).resolve().parents[2]

def prog(name, org=0, **defs):
    return assemble((ROOT / 'programs' / f'{name}.hs').read_text(), org, {k: str(v) for k, v in defs.items()})

class Bench:
    """p = chance that a thread loses its turn. dev = functions (clock, pins) -> {pin: level}."""
    def __init__(s, seed=None, p=0.0, lat=5, delay=1):
        r = random.Random(seed)
        s.chip = Chip(lat=lat, stall=(lambda c, t: r.random() < p) if p else None)
        s.dev, s.delay, s.hist, s.rec, s.pins = [], delay, [[None]*10]*4, [], 0x3ff
    def run(s, n):
        for _ in range(n):
            c, v, o = s.chip.now, 0, s.hist[-s.delay]
            ext = [d(c, s.pins) for d in s.dev]
            for p in range(10):
                lv = [x for x in [o[p]] + [e.get(p) for e in ext] if x is not None]
                v |= (0 if 0 in lv else 1) << p
            s.pins = v; s.rec.append(v); s.chip.clock(v); s.hist = s.hist[-3:] + [list(s.chip.out)]

def edges(ev, pin=0, idle=1):
    """A device that plays a list of (time, level) on one pin."""
    keys = [e[0] for e in ev]
    def dev(c, _):
        k = bisect.bisect_right(keys, c) - 1
        return {pin: ev[k][1] if k >= 0 else idle}
    return dev
def uart_wave(data, bit, t0, gap=0):
    ev, t = [], t0
    for b in data:
        for x in [0] + [b >> i & 1 for i in range(8)] + [1]: ev.append((t, x)); t += bit
        t += gap
    return edges(ev), t
def uart_decode(rec, pin, bit):
    out, i = [], 1
    while i < len(rec):
        if rec[i-1] >> pin & 1 and not rec[i] >> pin & 1:
            if i + 9.5*bit >= len(rec): break
            out.append(sum((rec[int(i + (1.5 + k)*bit)] >> pin & 1) << k for k in range(8))); i = int(i + 9.5*bit)
        i += 1
    return out
def manchester_wave(data, t0, ppm=0, jitter=0, seed=0):
    r = random.Random(seed); ev, cur, t, h = [], None, t0, 3*(1 + ppm*1e-6)
    for b in [by >> i & 1 for by in [0x55]*7 + [0xD5] + data for i in range(8)]:
        for x in (1 - b, b):
            if x != cur: ev.append((t + r.uniform(-jitter, jitter), x)); cur = x
            t += h
    if cur: ev.append((t + 1, 0))
    return edges(ev, idle=0), t
class SpiDevice:
    """Mode 0 target: samples MOSI on the rising edge, changes MISO after the falling edge."""
    def __init__(s, reply): s.r, s.rx, s.out, s.prev = list(reply), [], None, None
    def __call__(s, c, v):
        sck, mosi, cs = v & 1, v >> 1 & 1, v >> 3 & 1
        if s.prev:
            psck, pcs = s.prev
            if cs: s.out = None
            else:
                if pcs: s.cur = s.r.pop(0) if s.r else 0; s.out = s.cur >> 7; s.n = s.sh = 0
                if sck and not psck:
                    s.sh = s.sh << 1 & 255 | mosi; s.n += 1
                    if s.n == 8: s.rx.append(s.sh)
                if not sck and psck and s.n < 8: s.out = s.cur >> (7 - s.n) & 1
        s.prev = sck, cs
        return {} if s.out is None else {2: s.out}
class SpiHost:
    """Mode 0 controller. half = clocks per half bit."""
    def __init__(s, tx, half, t0): s.tx, s.h, s.t0, s.rx, s.sh = tx, half, t0, [], 0
    def __call__(s, c, v):
        k = c - s.t0; i, ph = divmod(k - 4*s.h, 2*s.h)
        if k < 0: return {0: 0, 1: 0, 3: 1}
        if k < 4*s.h: return {0: 0, 1: s.tx[0] >> 7, 3: 0}
        if i >= len(s.tx)*8: return {0: 0, 1: 0, 3: int(i > len(s.tx)*8)}
        if ph == s.h:
            s.sh = s.sh << 1 & 255 | (v >> 2 & 1)
            if i % 8 == 7: s.rx.append(s.sh)
        return {0: int(ph >= s.h), 1: s.tx[i//8] >> (7 - i % 8) & 1, 3: 0}
def i2c_decode(rec):
    """START..STOP frames as lists of (byte, ack bit) from pins 0=SCL 1=SDA."""
    out, cur, on = [], [], False
    for a, c in zip(rec, rec[1:]):
        if a & c & 1 and (a ^ c) & 2:
            if not c & 2: on, cur = True, []
            else: on = False; out.append(cur)
        elif on and c & 1 and not a & 1: cur.append(c >> 1 & 1)
    return [[(int(''.join(map(str, f[i:i+8])), 2), f[i+8]) for i in range(0, len(f)//9*9, 9)] for f in out]
