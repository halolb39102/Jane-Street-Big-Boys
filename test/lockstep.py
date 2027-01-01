#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Random programs on two sides, compared instruction by instruction and pad change by pad change.

One side is the device under test (DUT): the RTL with its trace port (test_lockstep.py), or, until that exists, Kaan's
model with random stalls (ModelDut). The other side is always Kaan's model, as a Follower: it never decides when an
instruction runs. It executes one exactly when the DUT finished one, and then all fields must be equal. So clocks are
not compared, only results. The pads are compared on every clock, because outputs are timed.

The two sides touch in three places only, because these are the doors through which real time enters a program:
the T that a thread starts with, the NOW that a sync read, and the answer of `txempty`. The Follower takes them from
the DUT and checks that the first two are plausible.

    python3 test/lockstep.py --n 1000 [--seed 1]       many programs, then the coverage
    python3 test/lockstep.py --seed 77 --n 1 --show     one program
A mismatch is shrunk to the shortest program and the shortest pad activity.
"""
import argparse
import os
import random
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.hindsight import ideal  # noqa: E402
from tools.hindsight.isa import disassemble  # noqa: E402

CLOCKS = 3000
EARLY = 8       # entries that the hardware may stand behind
GRACE = 4       # clocks between the two sides until LATE must show on both
DATA = 448      # 64 words at the end of program memory for ld and st
SLOT = 112      # words per thread
FIELDS = ("pc", "ir", "T", "X", "Y", "OSR", "ISR", "CNT", "CRC", "PER", "to", "lin", "mis", "ev")
STEP, WAIT, JMP, ALU, TIME, IO, CTL = range(7)


# --- programs -----------------------------------------------------------------------------------------------------------
# Encoded here from docs/isa.md and not with the assembler, so that words that the assembler refuses are tested too.


@dataclass(frozen=True)
class Ins:
    word: int
    to: str = None      # a label, for the target in bits 8:0
    label: str = None   # this place has a name


def step(va=0, wa=0, vb=0, wb=0, smp=None, chk=0, trk=0, adv=0, n=0, loop=None, lsb=0):
    w = va << 26 | wa << 24 | vb << 21 | wb << 19 | chk << 15 | trk << 14 | adv << 12 | n << 6 | lsb
    w |= 0 if smp is None else 1 << 18 | smp << 16
    return Ins(w | (0 if loop is None else 1 << 5 | loop << 1))


def wait(mask, mode, to, tmo=None, esc=None, smp=None, chk=0, lsb=0):
    w = WAIT << 29 | mask << 25 | mode << 22 | chk << 18 | lsb << 17
    w |= 0 if smp is None else 1 << 21 | smp << 19
    w |= esc << 9 | 1 << 16 if esc is not None else (tmo[0] << 13 | tmo[1] << 9 if tmo else 0)
    return Ins(w, to)


def jmp(cond, to, inv=0, n=0):
    return Ins(JMP << 29 | cond << 24 | inv << 23 | n << 15, to)


def alu(fn, rd, rs=None, imm=0):
    return Ins(ALU << 29 | fn << 26 | rd << 23 | (1 << 18 | imm if rs is None else rs << 19))


def tim(fn, low=0):
    return Ins(TIME << 29 | fn << 26 | low)


def io(fn, low=0):
    return Ins(IO << 29 | fn << 26 | low)


NOP, HALT, FREEZE = (Ins(CTL << 29 | n << 26) for n in range(3))


@dataclass
class Case:
    seed: int
    code: dict                      # thread -> list of Ins
    config: dict                    # thread -> (map, od, trk, poly)
    pads: list                      # (clock, pad, level) from outside, sorted
    bytes_in: list                  # (clock, thread, byte)
    stall: float = 0.0
    drain: float = 0.2              # chance per clock that the host takes a byte
    clocks: int = CLOCKS
    stops: list = field(default_factory=list)       # (clock, thread): the host stops it

    def words(self):
        out = {}
        for t, code in self.code.items():
            labels = {i.label: t * SLOT + a for a, i in enumerate(code) if i.label}
            assert len(code) < SLOT
            for a, i in enumerate(code):
                assert i.to is None or i.to in labels
                out[t * SLOT + a] = i.word | (labels[i.to] if i.to else 0)
        rng = random.Random(self.seed)
        out.update({a: rng.getrandbits(32) for a in range(DATA, 512)})
        return out

    def show(self):
        words, lines = self.words(), []
        for t, code in self.code.items():
            m, od, trk, poly = self.config[t]
            lines.append(f"thread {t}: pads {m}, open drain {od:04b}, trk {trk:04b}, poly {poly:04X}")
            lines += [f"  {t * SLOT + a:3}  {disassemble(words[t * SLOT + a], t * SLOT + a)}" for a in range(len(code))]
        lines.append("pads from outside: " + (" ".join(f"{c}:P{p}={v}" for c, p, v in self.pads[:40]) or "none") + (" ..." if len(self.pads) > 40 else ""))
        lines.append("bytes: " + (" ".join(f"{c}:t{t}={b:02X}" for c, t, b in self.bytes_in[:20]) or "none"))
        return "\n".join(lines)


class Generator:
    """Programs that do something. Each seed turns single features up or down."""

    def __init__(self, seed):
        self.rng = r = random.Random(seed)
        self.seed, self.n = seed, 0
        # Most weights are near 1, some are 20 times larger: runs that are nearly all WAIT, or all STEP.
        names = ("alu", "jump", "wait", "drive", "sample", "both", "rewind", "crc", "fifo", "talk", "memory", "time", "loop", "wide", "rare", "old", "stuck")
        self.weight = {n: 20 ** r.uniform(-1, 1) for n in names}
        self.weight["rare"] *= 0.05
        self.weight["both"] *= 0.05
        self.tight = r.choice((0, 0.002, 0.02, 0.3))
        self.threads = sorted(r.sample(range(4), r.choice((1, 1, 2, 3, 4))))

    def name(self):
        self.n += 1
        return f"L{self.n}"

    def case(self):
        r = self.rng
        code, config = {}, {}
        shared = r.sample(range(10), 4)
        for t in self.threads:
            pads = [r.choice(shared + list(range(16))) if r.random() < 0.6 else r.randrange(10) for _ in range(4)]
            config[t] = (pads, r.choice((0, 0, 15, r.randrange(16))), r.choice((1, 1, r.randrange(16))), r.choice((0x8000, 0x1021, 0x8005, r.getrandbits(16))))
            code[t] = self.thread()
        kinds = [r.choice(("quiet", "slow", "fast", "burst", "always")) for _ in range(10)]
        if r.random() < 0.8:
            kinds = ["quiet" if k == "always" else k for k in kinds]
        pads = sorted(e for p, k in enumerate(kinds) for e in self.activity(p, k))
        pace = 10 ** r.uniform(0.5, 3)
        bytes_in, c = [], 0
        while c < CLOCKS and len(bytes_in) < 200:
            c += int(r.expovariate(1 / pace)) + 1
            bytes_in.append((c, r.choice(self.threads), r.randrange(256)))
        return Case(self.seed, code, config, pads, bytes_in, stall=r.choice((0, 0.1, 0.3, 0.7)), drain=r.choice((0.005, 0.2)),
                    stops=[(r.randrange(50, CLOCKS), r.choice(self.threads))] if r.random() < 0.15 else [])

    def activity(self, pad, kind):
        r, out, c, level = self.rng, [], 0, 1
        while kind != "quiet":
            c += {"slow": lambda: r.randint(100, 1500), "fast": lambda: r.randint(1, 25), "always": lambda: 1,
                  "burst": lambda: r.choice((1, 2, 3, 8, 8, 8, 8, 8, 8, 8, 8, 8, 400))}[kind]()
            if c >= CLOCKS:
                break
            level = 1 - level
            out.append((c, pad, level))
        return out

    def thread(self):
        r = self.rng
        code = [NOP, alu(0, 5, imm=r.choice((r.randint(1, 12), r.randint(1, 60), 0))), alu(0, 6, imm=r.randrange(16))]
        code += [alu(0, d, imm=r.getrandbits(16)) for d in (0, 1, 2, 4)]
        while len(code) < 90:
            piece = r.choices(list(self.weight), self.weight.values())[0]
            code += getattr(self, "p_" + piece)()
        code = code[: SLOT - 4]
        labels = {i.label for i in code if i.label}
        code = [i if i.to is None or i.to in labels else replace(i, to=None, word=NOP.word) for i in code]
        return code + [HALT]

    # Each piece returns a list of instructions.

    def small(self):
        """The advance of a STEP."""
        r = self.rng
        k = r.randrange(4)
        return dict(adv=k, n=r.choice((r.randrange(64), r.randrange(8))) if k == 3 else 0)

    def lead(self):
        """How far ahead a sync goes. LATE ends the comparison, so most drives are in time, and some just miss it."""
        r = self.rng
        return r.randint(0, 12) if r.random() < self.tight else r.randint(60, 200)

    def gap(self):
        """The advance between two drives."""
        r = self.rng
        return self.small() if r.random() < self.tight else dict(adv=3, n=r.randint(4, 63))

    def drive(self):
        r = self.rng
        return dict(va=r.randrange(8), wa=r.randrange(4), vb=r.choice((0, r.randrange(8))), wb=r.randrange(4))

    def p_alu(self):
        r = self.rng
        return [alu(r.randrange(8), r.choice((0, 1, 2, 3, 4)), r.choice((None, *range(10))), r.choice((r.getrandbits(16), r.randrange(17))))
                for _ in range(r.randint(1, 4))]

    def p_jump(self):
        r, l = self.rng, self.name()
        cond = r.choice((*range(25), 0))
        n = r.randrange(256) if cond not in (13, 22) else r.choice((r.randrange(16), r.randrange(256)))
        prep = {5: [alu(0, 0, imm=n)], 6: [step(smp=0)] * 2, 14: [alu(0, 1, 4)], 21: [alu(0, 0, 1)], 1: [alu(0, 3, imm=0)], 3: [alu(0, 0, imm=0)],
                4: [alu(0, 1, imm=0)]}.get(cond, []) if r.random() < 0.5 else []
        return prep + [jmp(cond, l, r.randrange(2), n), alu(1, 0, imm=1), Ins(NOP.word, label=l)]

    def p_wait(self):
        r, out = self.rng, []
        for _ in range(r.randint(1, 3)):
            l = self.name()
            options = dict(smp=r.choice((None, r.randrange(4))), chk=r.randrange(2), lsb=r.randrange(2))
            if r.random() < 0.3:
                options["esc"] = r.randrange(1, 16)
            else:
                options["tmo"] = (r.choice((0, 0, 1, 1, 2, 3, r.randrange(8))), r.randrange(1, 16))
            out += [wait(r.choice((1, 2, 4, 8, r.randrange(16))), r.randrange(5), l, **options), alu(5, 1, imm=r.getrandbits(16)), Ins(NOP.word, label=l)]
        return out

    def p_drive(self):
        r = self.rng
        out = [tim(4, self.lead())]
        for _ in range(r.randint(1, 6)):
            out.append(step(**self.drive(), chk=r.randrange(2), lsb=r.randrange(2), **self.gap()))
        return out

    def p_sample(self):
        r = self.rng
        out = [step(smp=r.choice((None, 0, 1, 2, 3)), chk=r.randrange(2), trk=r.randrange(2), lsb=r.randrange(2), **self.small()) for _ in range(r.randint(1, 5))]
        return out + ([alu(0, r.randrange(2), r.choice((7, 8, 9)))] if r.random() < 0.5 else [])

    def p_both(self):
        """Drive with a sample or trk in one STEP: always LATE, but defined."""
        return [step(**self.drive(), smp=self.rng.randrange(4), trk=self.rng.randrange(2), **self.small())]

    def p_rewind(self):
        r = self.rng
        inner = self.p_sample() + r.choice((self.p_wait, self.p_alu, self.p_sample))()
        who = r.choice((0, 0, 0, 1 << 25 | r.choice(self.threads) << 23))
        return ([tim(2)] if r.random() < 0.95 else []) + inner + [tim(3, who)] + self.p_sample()

    def p_crc(self):
        r = self.rng
        l = self.name()
        return [alu(0, 4, imm=r.getrandbits(16)), tim(4, self.lead()), *[step(va=7, wa=r.randrange(4), chk=1, **self.gap()) for _ in range(r.randint(1, 5))],
                jmp(13, l, r.randrange(2), r.randrange(16)), NOP, Ins(NOP.word, label=l)]

    def p_fifo(self):
        r = self.rng
        return r.choice(([io(0, r.randrange(2) << 25), tim(4, 20)], [io(1, r.randrange(4) << 24)], [io(0), io(1, r.randrange(4) << 24)]))

    def p_talk(self):
        """A byte to a thread that runs, or to itself, and now and then one more pull."""
        r = self.rng
        return [io(1, r.randrange(4) << 24 | (4 | r.choice(self.threads)) << 21), *([io(0)] if r.random() < 0.6 else [])]

    def p_memory(self):
        r = self.rng
        x = r.randrange(2)
        return [alu(0, x, imm=r.randrange(32)), io(r.choice((2, 3)), r.choice((0, 1, 2, 3, 4)) << 23 | x << 20 | DATA + r.randrange(32))]

    def p_time(self):
        r = self.rng
        return [r.choice((tim(0, r.randrange(3000)), tim(1, r.choice((3, 5, 6, 5))), tim(4, r.randrange(200)), tim(2)))]

    def p_loop(self):
        r = self.rng
        l = self.name()
        if r.random() < 0.5:
            return [alu(0, 3, imm=r.randint(1, 16)), step(smp=r.randrange(4), adv=r.choice((1, 3)), n=r.randint(1, 20), chk=1, trk=r.randrange(2), loop=0)]
        body = [i for i in self.p_alu() + self.p_sample() if i.word >> 23 & 63 not in [fn << 3 | 3 for fn in range(8)] or i.word >> 29 != ALU]
        n = len(body)
        end = jmp(2, l) if r.random() < 0.5 or n > 15 else step(loop=n)
        return [alu(0, 3, imm=r.randint(1, 5)), replace(body[0], label=l), *body[1:], replace(end, to=l if end.to else None)]

    def p_wide(self):
        """T far ahead, or far behind."""
        r = self.rng
        return r.choice(([tim(0, r.randrange(300, 900) << 4), step(smp=0)], [io(0), step(smp=0, adv=3, n=1)], [alu(0, 0, imm=r.randrange(600)), tim(1, 0)]))

    def p_old(self):
        """More than 1,024 entries can come between a mark and its back, if the pads are busy enough."""
        r = self.rng
        inner = [tim(4, r.randrange(1000, 1500)), step(smp=r.randrange(4))]
        return [tim(2), *(inner if r.random() < 0.5 else [io(0)]), tim(3), step(smp=r.randrange(4), adv=2), jmp(24, l := self.name()), NOP, Ins(NOP.word, label=l)]

    def p_stuck(self):
        """The thread waits for bytes while the pads go on. If they are busy, its place in the log is gone after that."""
        r, l = self.rng, self.name()
        needs = r.choice((wait(r.randrange(1, 16), r.randrange(5), l, tmo=(3, 9)), jmp(r.randint(7, 10), l), jmp(22, l, 0, 9), step(smp=0, trk=1), step(smp=1, **self.small()), alu(0, 0, 7)))
        return [io(0)] * r.randint(2, 5) + [needs, jmp(24, l), Ins(NOP.word, label=l)]

    def p_rare(self):
        r = self.rng
        illegal = (7 << 29 | r.getrandbits(29), WAIT << 29 | r.randint(5, 7) << 22, JMP << 29 | r.randint(25, 31) << 24, ALU << 29 | 7 << 23,
                   ALU << 29 | r.randint(10, 15) << 19, TIME << 29 | 5 << 26, IO << 29 | 7 << 26, CTL << 29 | 3 << 26, IO << 29 | 1 << 26 | 2 << 21)
        return [r.choice((io(4, r.randrange(4)), io(4, r.randrange(4)), HALT, Ins(r.choice(illegal))))]


# --- the two sides ------------------------------------------------------------------------------------------------------


@dataclass
class Mismatch:
    clock: int
    what: str
    kind: str


@dataclass
class Result:
    seed: int
    mismatch: Mismatch = None
    retired: int = 0
    edges: int = 0
    ended: Counter = field(default_factory=Counter)
    cover: Counter = field(default_factory=Counter)


def signed(x, bits):
    x &= (1 << bits) - 1
    return x - (1 << bits) if x >> bits - 1 else x


class Follower:
    def __init__(self, case):
        self.case = case
        self.chip = c = ideal.Chip(lat=0, stall=lambda clock, thread: True)
        c.load(case.words())
        c.on_retire = None
        self.alive, self.first, self.fork, self.ready = set(), set(), {}, {}

    def start(self, thread):
        m, od, trk, poly = self.case.config[thread]
        self.chip.start(thread, thread * SLOT, m, od, trk, poly)
        self.alive.add(thread)
        self.first.add(thread)

    def stop(self, thread):
        self.chip.stop(thread)
        self.alive.discard(thread)

    WAITED = "time pc to ev gap ISR lin mis runl lastb CRC lost too_old origin seed_edge tracking_lost wait_cursor".split()

    def clock(self, pins):
        """A waiting WAIT walks along the log, so its place does not get old. Its result is kept until the DUT has it too."""
        c = self.chip
        c.clock(pins)
        tid = (c.now - 1) & 3
        t = c.th[tid]
        if tid in self.alive and tid not in self.first and tid not in self.fork and tid not in self.ready and t.run and c.mem[t.pc] >> 29 == WAIT:
            old = {k: getattr(t, k) for k in self.WAITED}
            c.now -= 1
            if c.execute(t) and not t.illegal:
                self.ready[tid] = {k: getattr(t, k) for k in self.WAITED}
                self.restore(t, old)
            t.illegal, t.run = 0, True
            c.now += 1

    def restore(self, t, values):
        for k, v in values.items():
            setattr(t, k, v)

    def finish(self, r, clock, lost):
        """The DUT finished an instruction. Do the same one, and say what differs. lost: the DUT raised LOST with it."""
        c, t, tid = self.chip, self.chip.th[r["tid"]], r["tid"]
        w = r["ir"]
        fn = w >> 26
        if tid in self.fork:                                       # `txempty` was asked: both ways are right
            ways = self.fork.pop(tid)
            t.pc = r["pc"] if r["pc"] in ways else ways[0]
        if t.pc != r["pc"]:
            return f"pc is {r['pc']}, expected {t.pc}"
        if tid in self.first:                                      # T of a start is NOW + 16
            self.first.discard(tid)
            behind = clock + 16 - (r["T"] >> 4)
            if not 0 <= signed(behind, 22) <= 200:
                return f"started with T = {r['T'] >> 4} at clock {clock}"
            t.time = (clock + 16 - signed(behind, 22)) << 4
        now, limit = c.now, ideal.QD
        c.now = clock
        if fn == TIME << 3 | 4:                                    # sync: take the NOW that the DUT saw
            t_new = t.time + signed(r["T"] - t.time, 26)
            if t_new != t.time:
                seen = (t_new >> 4) - (w & 0xFFFF)
                if not clock - 8 <= seen <= clock + 1:
                    c.now = now
                    return f"sync read NOW = {seen} at clock {clock}"
                c.now = seen
        ideal.QD = 64                                              # how full the DUT's queue is, is its own affair
        pc, before = t.pc, t.T
        # docs/isa.md: LOST may come early, because the hardware may stand a few entries behind. It never comes late.
        oldest = max(0, len(c.lt) - ideal.DEPTH)
        nearly = c.idx(t.time >> 4) - oldest < EARLY or t.mark is not None and c.idx(t.mark >> 4) - oldest < EARLY
        try:
            if tid in self.ready:
                self.restore(t, self.ready.pop(tid))
                done = True
            else:
                done = c.execute(t)
        finally:
            ideal.QD, c.now = limit, now
            t.wait_cursor = None
        if t.lost and not lost:
            return "LOST is missing"
        if lost and not t.lost:
            return None if nearly else "LOST without a reason"
        if lost:                                                   # T became the time of the newest entry, or did not move
            if t.T != before and (r["T"] & 15 or r["T"] >> 4 not in [x & 0x3FFFFF for x in c.lt[-EARLY:]]) and r["T"] != t.T:
                return f"T is 0x{r['T']:X} after a LOST, which is not the time of a new entry"
            return None
        if not done:
            return "finished, but docs/isa.md says it has to wait"
        if t.illegal:
            return "finished, but it is an illegal word"
        if w >> 24 == JMP << 5 | 23:
            self.fork[tid] = (w & 511, (pc + 1) & 511)
        mine = dict(pc=pc, ir=c.mem[pc] if fn != IO << 3 | 3 else w, T=t.T, X=t.X, Y=t.Y, OSR=t.OSR, ISR=t.ISR, CNT=t.CNT, CRC=t.CRC, PER=c.per(t),
                    to=int(t.to), lin=int(t.lin), mis=int(t.mis), ev=t.ev)
        bad = [f"{k} is 0x{r[k]:X}, expected 0x{mine[k]:X}" for k in FIELDS if r[k] != mine[k]]
        return ", ".join(bad) or None


class ModelDut:
    """Kaan's model as the device under test, with stalls. module: another version of ideal.py, for planted bugs."""

    def __init__(self, case, module=ideal):
        rng = random.Random(case.seed ^ 0x5A5A)
        self.records = []
        self.chip = c = module.Chip(stall=(lambda clock, thread: rng.random() < case.stall) if case.stall else None, auto_drain=False)
        c.load(case.words())
        c.on_retire = lambda r: self.records.append({k[3:]: v for k, v in r.items() if k != "tr_valid"})
        self.case = case
        self.probe = None

    def start(self, thread):
        m, od, trk, poly = self.case.config[thread]
        self.chip.start(thread, thread * SLOT, m, od, trk, poly)

    def stop(self, thread):
        self.chip.stop(thread)

    def room(self, thread):
        return len(self.chip.th[thread].tx) < 4

    def give(self, thread, byte):
        self.chip.th[thread].tx.append(byte)

    def take(self, thread):
        fifo = self.chip.th[thread].rx
        return fifo.pop(0) if fifo else None

    def clock(self, pins):
        """One clock. Returns the finished instructions, and (LATE, LOST, ILLEGAL) per thread."""
        if self.probe:
            self.probe(self.chip)
        self.records.clear()
        self.chip.clock(pins)
        return list(self.records), [(t.late, t.lost, t.illegal) for t in self.chip.th]

    @property
    def out(self):
        return list(self.chip.out)


def run(case, make=ModelDut, cover=True):
    dut, ref, result = make(case), Follower(case), Result(case.seed)
    probe = Coverage(result.cover) if cover else None
    if cover and isinstance(dut, ModelDut):
        dut.probe = probe.attempt
    host = random.Random(case.seed ^ 0x1234)
    pads, bytes_in = iter(case.pads), {t: [] for t in case.code}
    next_pad, sent = next(pads, None), 0
    outside, out_dut, out_ref = [1] * 10, [None] * 10, [None] * 10
    taken, lost_before = {t: [] for t in case.code}, set()
    late_before = set()
    unequal = {}                        # thread -> clock since which only one side says LATE
    blind = set()                       # pads that can no longer be compared
    together = len(case.code) > 1 and any(
        i.word >> 29 == IO and (i.word >> 26 & 7) in (1, 2, 3) or i.word >> 26 == TIME << 3 | 3 for code in case.code.values() for i in code)
    for clock in range(case.clocks):
        while next_pad and next_pad[0] <= clock:
            outside[next_pad[1]] = next_pad[2]
            next_pad = next(pads, None)
        if clock == 10:
            for t in case.code:
                dut.start(t)
                ref.start(t)
        for when, t in case.stops:
            if when == clock:
                dut.stop(t)
                ref.stop(t)
                result.ended["stopped"] += 1
        while sent < len(case.bytes_in) and case.bytes_in[sent][0] <= clock:
            bytes_in[case.bytes_in[sent][1]].append(case.bytes_in[sent][2])
            sent += 1
        for t, waiting in bytes_in.items():
            if clock > 10 and waiting and dut.room(t):
                byte = waiting.pop(0)
                dut.give(t, byte)
                ref.chip.th[t].tx.append(byte)
            if host.random() < case.drain:
                byte = dut.take(t)
                if byte is not None:
                    taken[t].append(byte)
        pins = sum((o & (1 if d is None else d)) << p for p, (o, d) in enumerate(zip(outside, out_dut)))
        ref.clock(pins)
        records, flags = dut.clock(pins)
        for r in records:
            t = r["tid"]
            if t not in ref.alive:
                continue
            late, lost, illegal = flags[t]
            if t in late_before or t in lost_before:     # docs/interfaces.md: from here on the two may differ
                continue
            what = ref.finish(r, clock, lost)
            if lost:
                lost_before.add(t)
            if what:
                result.mismatch = Mismatch(clock, f"clock {clock}, thread {t}, pc {r['pc']}: {disassemble(r['ir'], r['pc'])}: {what}", what.split(" ")[0])
                return result
            result.retired += 1
            if probe and lost:
                probe.lost(r, ref.chip.th[t], ref.chip)
            elif probe:
                probe.record(r, ref.chip.th[t], ref.chip)
        for t in list(ref.alive):
            late, lost, illegal = flags[t]
            if late or ref.chip.th[t].late:
                late_before.add(t)
            mine = ref.chip.th[t]
            if bool(late) != bool(mine.late) and not lost and clock - unequal.setdefault(t, clock) < GRACE:
                continue
            if bool(late) != bool(mine.late) and not lost:
                result.mismatch = Mismatch(clock, f"clock {clock}, thread {t}: LATE is {int(late)}, expected {int(mine.late)}", "LATE")
                return result
            if late or lost or mine.late or mine.lost:
                ref.alive.discard(t)
                if late and mine.late:
                    result.cover["LATE seen on both sides"] += 1
                result.ended["LATE" if late or mine.late else "LOST"] += 1
                blind |= set(mine.map)
                if together:            # what it sends and stores reaches the others
                    return result
            elif illegal:
                ref.alive.discard(t)
                result.ended["ILLEGAL"] += 1
                group = ref.chip.mem[mine.pc]
                ref.chip.now, now = clock, ref.chip.now
                ref.chip.execute(mine)
                ref.chip.now = now
                if not mine.illegal:
                    result.mismatch = Mismatch(clock, f"clock {clock}, thread {t}: ILLEGAL for the legal word {group:08X}", "ILLEGAL")
                    return result
                if together:
                    return result
        out_dut, out_ref = dut.out, ref.chip.out
        for p in range(10):
            if out_dut[p] != out_ref[p] and p not in blind:
                names = {None: "released", 0: "low", 1: "high"}
                result.mismatch = Mismatch(clock, f"clock edge {clock}: P{p} is {names[out_dut[p]]}, expected {names[out_ref[p]]}", "pad")
                return result
    for t in case.code:                 # bytes to the host, in order
        while (byte := dut.take(t)) is not None:
            taken[t].append(byte)
        if t in ref.alive and taken[t] != ref.chip.th[t].rx[: len(taken[t])]:
            result.mismatch = Mismatch(case.clocks, f"thread {t} sent {bytes(taken[t]).hex(' ')}, expected {bytes(ref.chip.th[t].rx).hex(' ')}", "byte")
    result.edges = len(ref.chip.wave)
    for t in ref.alive:
        result.ended["still running" if ref.chip.th[t].run else "halt"] += 1
    return result


# --- coverage -----------------------------------------------------------------------------------------------------------


class Coverage:
    """Counts what really happened. ALL lists what has to happen."""

    ALU_NAMES = "mov add sub shl shr xor and or".split()

    def __init__(self, counter):
        self.c = counter
        self.flags = {}
        self.last = {}
        self.pushed_by = {}

    @staticmethod
    def all():
        out = [f"step {n}={v}" for n, k in (("va", 8), ("wa", 4), ("vb", 8), ("wb", 4), ("in", 5), ("adv", 4), ("chk", 2), ("trk", 2), ("lsb", 2)) for v in range(k)]
        out += ["step loop jumps", "step loop ends"]
        out += [f"wait {n}={v}" for n, k in (("mode", 5), ("in", 5), ("chk", 2), ("lsb", 2), ("tmo exponent", 8)) for v in range(k)]
        out += [f"wait mode {m} ends by event" for m in range(5)] + ["wait already true", "wait times out", "wait escapes"]
        out += [f"jmp {c} {'taken' if k else 'not taken'}" for c in range(1, 25) for k in (0, 1)] + ["jmp 0 taken"]
        out += [f"alu {f} from {'register' if k else 'number'}" for f in Coverage.ALU_NAMES for k in (0, 1)]
        out += [f"alu to {r}" for r in range(7)] + [f"alu from {r}" for r in range(10)]
        out += ["adv number", *(f"adv register {r}" for r in (0, 3, 5, 6)), "mark", "back own", "back other", "sync moves T", "sync keeps T"]
        out += [f"pull lsb={v}" for v in (0, 1)] + [f"push lsb={a} x={b}" for a in (0, 1) for b in (0, 1)] + ["push to host", "push to thread", "ld", "st", "irq"]
        out += ["nop", "halt", "flag LATE", "flag LOST", "flag ILLEGAL"]
        out += [f"{f} {k}" for f in ("TO", "LIN", "MIS", "EV0", "EV1", "EV2", "EV3") for k in ("raised", "cleared")]
        out += ["pair: STEP waits for queue and horizon at once", "pair: escape and event in one entry", "pair: timeout exactly on an event",
                "pair: drive at T = NOW", "pair: drive at T = NOW + 1", "pair: two threads push into one FIFO", "pair: back right after T moved",
                "pair: read while the log is written"]
        out += ["LOST by STEP", "LOST by WAIT", "LOST by JMP", "LOST by ALU", "LOST by back", "back to a dead mark", "LATE seen on both sides"]
        return out

    def attempt(self, chip):
        """Before the DUT's turn. Only the model can be looked at like this."""
        t = chip.th[chip.now & 3]
        if t.late:
            self.c["flag LATE"] += 1
        if t.lost:
            self.c["flag LOST"] += 1
        if t.illegal:
            self.c["flag ILLEGAL"] += 1
        if not t.run:
            return
        w = chip.mem[t.pc]
        if w >> 29 == STEP:
            move = (0, chip.per(t), chip.per(t) >> 1, (w >> 6 & 63) << 4)[w >> 12 & 3]
            tc, h = (t.time + move) >> 4, chip.now - chip.lat
            if w & 0x1CE00000 and w & 0x44000 and len(t.q) >= 4 and h < tc:
                self.c["pair: STEP waits for queue and horizon at once"] += 1
            if w & 0x1CE00000 and len(t.q) < 4 and tc - chip.now in (0, 1):
                self.c[f"pair: drive at T = NOW{' + 1' if tc > chip.now else ''}"] += 1
            if w & 0x44000 and h >= tc and chip.lt[-1] == chip.now - 1:
                self.c["pair: read while the log is written"] += 1

    def lost(self, r, t, chip):
        op = r["ir"] >> 29
        name = ("STEP", "WAIT", "JMP", "ALU", "back", "", "")[op]
        self.c[f"LOST by {name}"] += 1
        if name == "back" and t.mark is not None:
            self.c["back to a dead mark"] += 1

    def record(self, r, t, chip):
        c, w = self.c, r["ir"]
        op, fn = w >> 29, w >> 26 & 7
        before = self.last.get(r["tid"])
        if op == STEP:
            for n, hi, k in (("va", 26, 7), ("vb", 21, 7), ("adv", 12, 3), ("chk", 15, 1), ("trk", 14, 1), ("lsb", 0, 1)):
                c[f"step {n}={w >> hi & k}"] += 1
            if w >> 26 & 7:
                c[f"step wa={w >> 24 & 3}"] += 1
            if w >> 21 & 7:
                c[f"step wb={w >> 19 & 3}"] += 1
            c[f"step in={w >> 16 & 3 if w >> 18 & 1 else 4}"] += 1
            if w & 32:
                c["step loop ends" if r["CNT"] == 0 else "step loop jumps"] += 1
        elif op == WAIT:
            mode, esc = w >> 22 & 7, w >> 9 & 15 if w >> 16 & 1 else 0
            tm = 0 if w >> 16 & 1 else (w >> 9 & 15) << 2 * (w >> 13 & 7)
            c[f"wait mode={mode}"] += 1
            c[f"wait in={w >> 19 & 3 if w >> 21 & 1 else 4}"] += 1
            c[f"wait chk={w >> 18 & 1}"] += 1
            c[f"wait lsb={w >> 17 & 1}"] += 1
            if tm:
                c[f"wait tmo exponent={w >> 13 & 7}"] += 1
            if r["to"]:
                c["wait times out"] += 1
            elif r["ev"] & esc:
                c["wait escapes"] += 1
                if r["ev"] & (w >> 25 & 15) and mode == 0:
                    c["pair: escape and event in one entry"] += 1
            elif r["ev"] == 0:
                c["wait already true"] += 1
            else:
                c[f"wait mode {mode} ends by event"] += 1
                if tm and before and (r["T"] >> 4) - (before["T"] >> 4) == tm:
                    c["pair: timeout exactly on an event"] += 1
        elif op == JMP:
            c[f"jmp {w >> 24 & 31} {'taken' if t.pc == w & 511 else 'not taken'}"] += 1
        elif op == ALU:
            c[f"alu {self.ALU_NAMES[fn]} from {'number' if w >> 18 & 1 else 'register'}"] += 1
            c[f"alu to {w >> 23 & 7}"] += 1
            if not w >> 18 & 1:
                c[f"alu from {w >> 19 & 15}"] += 1
        elif op == TIME:
            moved = before and before["T"] != r["T"]
            c[("adv number", f"adv register {w & 15}", "mark", "back other" if w >> 25 & 1 else "back own", "sync moves T" if moved else "sync keeps T")[fn]] += 1
            if fn == 3 and before and before["ir"] >> 29 in (STEP, WAIT):
                c["pair: back right after T moved"] += 1
        elif op == IO:
            if fn == 0:
                c[f"pull lsb={w >> 25 & 1}"] += 1
            elif fn == 1:
                c[f"push lsb={w >> 25 & 1} x={w >> 24 & 1}"] += 1
                c["push to thread" if w >> 23 & 1 else "push to host"] += 1
                if w >> 23 & 1:
                    who = self.pushed_by.setdefault(w >> 21 & 3, set())
                    who.add(r["tid"])
                    if len(who) > 1:
                        c["pair: two threads push into one FIFO"] += 1
            else:
                c[("ld", "st", "irq")[fn - 2]] += 1
        else:
            c[("nop", "halt", "freeze")[fn]] += 1
        now = {"TO": r["to"], "LIN": r["lin"], "MIS": r["mis"], **{f"EV{i}": r["ev"] >> i & 1 for i in range(4)}}
        for k, v in now.items():
            if v != self.flags.get((r["tid"], k), 0):
                c[f"{k} {'raised' if v else 'cleared'}"] += 1
            self.flags[r["tid"], k] = v
        self.last[r["tid"]] = r


# --- shrink -------------------------------------------------------------------------------------------------------------


def shrink(case, fails, seconds=20):
    """The shortest case that still fails. fails(case) -> bool."""
    end = time.time() + seconds

    def attempt(c):
        try:
            return time.time() < end and fails(c)
        except (AssertionError, IndexError, KeyError):
            return False                # no longer a program, for example a jump without its label

    def without(items, build):
        size = max(1, len(items) // 2)
        while size:
            i = 0
            while i < len(items):
                fewer = items[:i] + items[i + size:]
                if attempt(build(fewer)):
                    items = fewer
                else:
                    i += size
            size //= 2
        return items

    for _ in range(3):
        before = sum(map(len, case.code.values())), len(case.pads)
        for t in list(case.code):
            if len(case.code) > 1:
                fewer = replace(case, code={k: v for k, v in case.code.items() if k != t}, bytes_in=[b for b in case.bytes_in if b[1] != t])
                if attempt(fewer):
                    case = fewer
        for t in case.code:
            code = without(case.code[t], lambda c, t=t: replace(case, code={**case.code, t: c}))
            case = replace(case, code={**case.code, t: code})
        case = replace(case, pads=without(case.pads, lambda p: replace(case, pads=p)))
        case = replace(case, bytes_in=without(case.bytes_in, lambda b: replace(case, bytes_in=b)))
        for simpler in (replace(case, stall=0.0), replace(case, drain=1.0)):
            if attempt(simpler):
                case = simpler
        if (sum(map(len, case.code.values())), len(case.pads)) == before:
            break
    return case


# --- limits that need a million clocks ------------------------------------------------------------------------------------


def long_cases():
    """name -> (case, how it must end). 1,060,000 clocks is a little more than 2^20."""
    byte, wide = (1_060_000, 0, 0x5A), [tim(0, 60_000 << 4)] * 10
    pads = [(700, 0, 0), (900, 0, 1), (1_059_000, 0, 0), (1_059_500, 0, 1), (1_062_000, 0, 0), (1_063_000, 0, 1)]
    end = [Ins(NOP.word, label="end"), io(1), HALT]
    code = {
        "a STEP that samples, too old": ([io(0), step(smp=0)], "LOST"),
        "reading AGE, too old": ([io(0), alu(0, 0, 7)], "LOST"),
        "pin, too old": ([io(0), jmp(7, "end")], "LOST"),
        "a WAIT catches up": ([io(0), *[wait(1, 0, "end")] * 4, step(smp=0), step(trk=1)], "halt"),
        "a mark of more than 2^20 clocks": ([tim(2), io(0), tim(4, 20), tim(3), step(smp=0)], "LOST"),
        "sync makes a thread young again": ([io(0), tim(4, 100), step(smp=0), alu(0, 0, 0)], "halt"),
        "sync, then trk without a TRK change": ([io(0), tim(4, 100), step(trk=1)], "LOST"),
        "a drive, too old": ([io(0), step(va=1)], "LATE"),
        "only counting, too old": ([io(0), alu(1, 0, imm=3), tim(1, 0), io(1, 1 << 24)], "halt"),
        "more than 2^19 ahead": ([*wide, step(va=1), step(smp=0), tim(4, 50), step(va=3)], "halt"),
    }
    return {n: (Case(1, {0: [NOP] + c + end}, {0: ([0, 1, 2, 3], 0, 1, 0x8000)}, pads, [byte], stall=0.2, clocks=1_066_000), ends) for n, (c, ends) in code.items()}


def _long(name):
    case, ends = long_cases()[name]
    r = run(case, cover=False)
    if not r.mismatch and set(r.ended) != {ends}:
        return name, f"ended by {dict(r.ended)}, expected {ends}"
    return name, r.mismatch and r.mismatch.what


def long_campaign():
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) - 2)) as pool:
        results = list(pool.map(_long, long_cases()))
    for name, what in results:
        print(f"{'FAIL' if what else 'ok  '} {name}{': ' + what if what else ''}")
    return any(w for _, w in results)


def _one(seed):
    r = run(Generator(seed).case())
    return r


def campaign(first, n, jobs=None, quiet=False):
    start, total = time.time(), Result(first)
    bad = []
    with ProcessPoolExecutor(jobs or max(1, (os.cpu_count() or 2) - 2)) as pool:
        for r in pool.map(_one, range(first, first + n), chunksize=20):
            total.retired += r.retired
            total.edges += r.edges
            total.ended += r.ended
            total.cover += r.cover
            if r.mismatch:
                bad.append(r)
    if not quiet:
        print(f"seeds {first} to {first + n - 1}: {n} programs, {total.retired} instructions and {total.edges} pad changes compared, "
              f"{len(bad)} mismatches, {time.time() - start:.0f} s")
        print("threads ended by: " + ", ".join(f"{k} {v}" for k, v in total.ended.most_common()))
        want = Coverage.all()
        holes = [w for w in want if not total.cover[w]]
        print(f"coverage: {len(want) - len(holes)} of {len(want)}. Holes: {', '.join(holes) or 'none'}")
    return total, bad, [w for w in Coverage.all() if not total.cover[w]]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--n", type=int, default=1000)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--show", action="store_true")
    p.add_argument("--allow-holes", action="store_true")
    p.add_argument("--long", action="store_true", help="the cases that need a million clocks")
    a = p.parse_args()
    if a.long:
        sys.exit(long_campaign())
    seed = random.SystemRandom().randrange(1 << 30) if a.seed is None else a.seed
    print(f"SEED={seed}   run again: python3 test/lockstep.py --seed {seed} --n {a.n}")
    if a.show:
        print(Generator(seed).case().show())
    _, bad, holes = campaign(seed, a.n)
    for r in bad[:3]:
        case = shrink(Generator(r.seed).case(), lambda c: (m := run(c, cover=False).mismatch) and m.kind == r.mismatch.kind)
        print(f"\nseed {r.seed}: {r.mismatch.what}\nshortest: {run(case, cover=False).mismatch.what}\n{case.show()}")
    sys.exit(bool(bad) or bool(holes and a.n >= 1000 and not a.allow_holes))


if __name__ == "__main__":
    main()
