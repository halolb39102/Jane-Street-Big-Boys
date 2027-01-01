#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The promise, by simulation: the same program twice, with different stalls, gives the same results.

    python3 test/pairs.py --n 100000 [--seed 1]
    python3 test/pairs.py --plant                 three planted bugs, each must be found
    ... --fix-mark                                with bug K-c of docs/verification.md corrected in our copy of the model

Both copies get the same pads and the same host bytes at the same clocks. Copy A never stalls. In copy B a thread loses
each of its turns with a chance of 10 to 90 %. For each thread the finished instructions are compared one by one, with
all fields of the trace port. At every turn that does not finish, nothing may have changed. If both copies finish everything without a flag, all pad changes are compared too, with
their clocks.

What may differ, and how it is kept out (docs/verification.md says why this is fair):
- `sync` reads NOW, which is real time. Copy B gets the NOW that copy A read at the same sync.
- `jmp txempty` asks how fast the host is. The programs do not use it here.
- Two writers on one FIFO, st with several threads, and back to another thread's mark race. Not used.
- After LOST or LATE nothing is promised. The comparison of that thread ends just before the first flag.
"""
import argparse
import random
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import lockstep as ls
from lockstep import CTL, IO, JMP, STEP, TIME, Generator, ideal

NOP = ls.NOP.word


def make(seed):
    case = Generator(seed).case()
    alone = len(case.code) == 1

    def allowed(i):
        op, fn = i.word >> 29, i.word >> 26 & 7
        if op == JMP and i.word >> 24 & 31 == 23:
            return False
        if op == IO and fn == 1 and i.word >> 23 & 1:   # the host writes into every input FIFO
            return False
        if alone:
            return True
        return not (op == IO and fn == 3 or op == TIME and fn == 3 and i.word >> 25 & 1)

    return replace(case, code={t: [i if allowed(i) else replace(i, word=NOP, to=None) for i in code] for t, code in case.code.items()})


class Copy(ideal.Chip):
    """One copy. syncs: the NOW values that each thread's syncs read, written by copy A and used by copy B."""

    fix_mark, plant, trace_of_waiting = False, None, None

    def __init__(self, stall, syncs, write, lat=5):
        super().__init__(lat=lat, stall=stall)
        self.syncs, self.write, self.count = syncs, write, Counter()

    @staticmethod
    def seen(t):
        """What an instruction can change, except the walker's own place."""
        return (t.pc, t.time, t.X, t.Y, t.OSR, t.ISR, t.CNT, t.CRC, t.PER, t.PERF, t.to, t.lin, t.mis, t.ev, t.gap, t.runl, t.mark, len(t.q), len(t.tx), len(t.rx))

    def execute(self, t):
        """An instruction that does not finish must leave no trace. This is checked at every turn."""
        before = self.seen(t)
        done = self.turn(t)
        if not done and self.trace_of_waiting is None and self.seen(t) != before:
            self.trace_of_waiting = f"clock {self.now}, thread {t.i}, pc {before[0]}: an instruction that waits changed {before} to {self.seen(t)}"
        return done

    def turn(self, t):
        w = self.mem[t.pc]
        op, fn = w >> 29, w >> 26 & 7
        if op == TIME and fn == 4 and not (not self.replay and (t.time >> 4) > self.now + ideal.AHEAD):
            k, now = (t.i, self.count[t.i]), self.now
            if self.write:
                self.syncs[k] = now
            elif k not in self.syncs:
                return False                        # copy A did not come this far
            self.now = self.syncs[k]
            try:
                done = super().execute(t)
            finally:
                self.now = now
            self.count[t.i] += done
            return done
        if self.plant == "jump" and op == JMP and 1 <= w >> 24 & 31 <= 24:
            t.pc = w & 511 if t.q else t.pc + 1 & 511       # taken while an action waits in the queue
            return True
        if self.plant == "drive" and op == STEP and w & 0x1CE00000 and w & 0x44000 and len(t.q) < ideal.QD and self.driven.get(t.i) != t.retired:
            self.driven[t.i] = t.retired                    # the drive goes into the queue at the first turn, the sample may still wait
            advance = (0, self.per(t), self.per(t) >> 1, (w >> 6 & 63) << 4)[w >> 12 & 3]
            t.q.append((t.time + advance >> 4, []))
        done = super().execute(t)
        if self.fix_mark and op == TIME and fn in (2, 3):   # changes that arrive after the mark count too
            if fn == 2:
                t.mark_from = t.origin, t.seed_edge
            elif not t.lost:
                t.origin, t.seed_edge = t.mark_from
        return done


def simulate(case, chance, syncs, write, plant=None, fix=False):
    rng = random.Random(case.seed * 2 + 1)
    chip = Copy(lambda clock, thread: rng.random() < chance, syncs, write, lat=-1 if plant == "settled" else 5)
    chip.fix_mark = fix
    chip.plant, chip.driven = plant, {}
    chip.load(case.words())
    traces = {t: [] for t in case.code}
    end = {}                                            # thread -> instructions before its first flag

    def retire(r):
        t = chip.th[r["tr_tid"]]
        if t.i not in end:
            traces[t.i].append(tuple(r.values()))

    chip.on_retire = retire
    outside, pads, bytes_in = [1] * 10, iter(case.pads), iter(case.bytes_in)
    pad, byte = next(pads, None), next(bytes_in, None)
    for clock in range(case.clocks):
        while pad and pad[0] <= clock:
            outside[pad[1]] = pad[2]
            pad = next(pads, None)
        if clock == 10:
            for t, (m, od, trk, poly) in case.config.items():
                chip.start(t, t * ls.SLOT, m, od, trk, poly)
        while byte and byte[0] <= clock:
            if clock > 10:
                chip.th[byte[1]].tx.append(byte[2])
            byte = next(bytes_in, None)
        chip.clock(sum(v << p for p, v in enumerate(outside)))      # our own outputs do not come back: a late one would be real time too
        for t in case.code:
            th = chip.th[t]
            if t not in end and (th.lost or th.late or th.illegal):
                end[t] = max(0, len(traces[t]) - 1)
    finished = all(not chip.th[t].run and not chip.th[t].q for t in case.code)
    return {t: traces[t][: end.get(t)] for t in case.code}, chip.wave, finished and not end, [chip.th[t].rx for t in case.code], chip.trace_of_waiting


def pair(job):
    seed, plant, fix = job
    case, syncs = make(seed), {}
    chance = random.Random(seed).uniform(0.1, 0.9)
    a = simulate(case, 0, syncs, True, plant, fix)
    b = simulate(case, chance, syncs, False, plant, fix)
    compared = 0
    if a[4] or b[4]:
        return seed, 0, 0, a[4] or b[4], False
    for t in case.code:
        for k, (x, y) in enumerate(zip(a[0][t], b[0][t])):
            if x != y:
                return seed, compared, 0, f"thread {t}, instruction {k}: {x[2:]} without stalls, {y[2:]} with stalls", False
            compared += 1
    whole = a[2] and b[2]
    if whole and (a[1], a[3]) != (b[1], b[3]):
        return seed, compared, 0, "same instructions, but the pads or the bytes differ", False
    return seed, compared, len(a[1]) if whole else 0, None, whole


def campaign(first, n, plant=None, fix=False):
    start, total, edges, whole, bad = time.time(), 0, 0, 0, []
    with ProcessPoolExecutor() as pool:
        for seed, k, e, what, w in pool.map(pair, ((s, plant, fix) for s in range(first, first + n)), chunksize=50):
            total, edges, whole = total + k, edges + e, whole + w
            if what:
                bad.append((seed, what))
    print(f"{f'planted: {plant}. ' if plant else ''}seeds {first} to {first + n - 1}: {n} pairs, {total} instructions compared, {whole} pairs ran to the end "
          f"without a flag, with {edges} pad changes compared. {len(bad)} differ. {time.time() - start:.0f} s")
    for seed, what in bad[:3]:
        print(f"  seed {seed}: {what[:300]}")
    return bad


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--n", type=int, default=1000)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--plant", action="store_true")
    p.add_argument("--fix-mark", action="store_true")
    a = p.parse_args()
    seed = random.SystemRandom().randrange(1 << 30) if a.seed is None else a.seed
    print(f"SEED={seed}   run again: python3 test/pairs.py --seed {seed} --n {a.n}{' --plant' if a.plant else ''}{' --fix-mark' if a.fix_mark else ''}")
    if a.plant:
        sys.exit(not all([campaign(seed, a.n, x, a.fix_mark) for x in ("drive", "settled", "jump")]))
    sys.exit(bool(campaign(seed, a.n, fix=a.fix_mark)))
