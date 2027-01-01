#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests the tests: plants one bug at a time in a copy, runs the suites, and says which one noticed.

    python3 test/mutate.py model             the bugs in MODEL_BUGS, planted in a copy of Kaan's model that plays the chip
    python3 test/mutate.py faults            one error for each test in test_faults.py, in a program or in the model
    python3 test/mutate.py rtl --n 300       bugs made by rule in the RTL files that have proofs (--src: another folder)

The files of the repository are never changed. Suites run from fast to slow, and stop at the first that notices.
A survivor either changes nothing (then EQUIVALENT below says why), or it shows a hole in the tests.
"""
import argparse
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import types
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test"))
import lockstep  # noqa: E402

IDEAL = ROOT / "tools/hindsight/ideal.py"

# what, text in ideal.py, its replacement
MODEL_BUGS = [
    ("an action leaves one clock early", "if t.q and t.q[0][0] <= c:", "if t.q and t.q[0][0] <= c + 1:"),
    ("an action leaves one clock late", "if t.q and t.q[0][0] <= c:", "if t.q and t.q[0][0] < c:"),
    ("LATE is never raised", "                    t.late = 1\n                    if s.debug", "                    t.late = 0\n                    if s.debug"),
    ("time stamp one too high", "            s.lt.append(c)\n", "            s.lt.append(c + 1)\n"),
    ("the horizon is far too high: a STEP samples before the edge can be in the log", "else s.now - s.lat; Tc", "else s.now + 3; Tc"),
    ("a mark never dies", "if m is None or not s.usable(s.idx(m >> 4))", "if m is None"),
    ("trk centres with PER instead of PER/2", "t.time = (te << 4) + (s.per(t) >> 1)", "t.time = (te << 4) + s.per(t)"),
    ("trk also at exactly PER after the edge", "0 <= t.time - (te << 4) < s.per(t)", "0 <= t.time - (te << 4) <= s.per(t)"),
    ("the escape loses against an event in the same entry", "if ch & esc: hit = s.lt[k]; escd = True\n                elif ok: hit = s.lt[k]",
     "if ok: hit = s.lt[k]\n                elif ch & esc: hit = s.lt[k]; escd = True"),
    ("MSB and LSB first are mixed up for ISR", "t.ISR = (t.ISR >> 1 | b << 15) if lsb else", "t.ISR = (t.ISR >> 1 | b << 15) if not lsb else"),
    ("open drain is ignored for drive B", "for w, val in acts:\n                    t.wout[w] = None if val is None or (val and t.od >> w & 1) else val",
     "for i, (w, val) in enumerate(acts):\n                    t.wout[w] = None if val is None or (val and i == 0 and t.od >> w & 1) else val"),
    ("decnz counts only when it jumps", "if c == 2: t.CNT = (t.CNT - 1) & 255", "if c == 2 and t.CNT != 1: t.CNT = (t.CNT - 1) & 255"),
    ("a byte is lost when the FIFO is nearly full", "t.tx.popleft(); t.OSR", "t.tx.popleft(); len(t.tx) == 3 and t.tx.pop(); t.OSR"),
    ("X < Y compares signed", "20: t.X < t.Y", "20: (t.X ^ 32768) < (t.Y ^ 32768)"),
    ("a timeout wins against an event at exactly its clock", "hit > Tc + tm: hit = None", "hit >= Tc + tm: hit = None"),
    ("GAP does not saturate", "t.gap = M16 if edge is None else min(M16, hit - edge)", "t.gap = M16 if edge is None else (hit - edge) & 1023"),
    ("the sixteenths survive a WAIT", "t.time = hit << 4", "t.time = hit << 4 | t.time & 15"),
    ("PER/2 rounds up", "s.per(t) >> 1, ((w", "(s.per(t) + 1) >> 1, ((w"),
    ("PER/2 rounds up in the other place", "s.per(t) >> 1, imm << 4]", "(s.per(t) + 1) >> 1, imm << 4]"),
    ("the CRC takes the bit after the shift", "f = (t.CRC >> 15) ^ b", "f = (t.CRC >> 14 & 1) ^ b"),
    ("RUN stops at 6", "t.runl = min(7,", "t.runl = min(6,"),
    ("NRZI: a 0 keeps the wire", "if bit else 1 - (1 if t.drv", "if not bit else 1 - (1 if t.drv"),
    ("drive B opposite of A counts release as low", "x = 1 - (1 if prev is None else prev)", "x = 1 - (0 if prev is None else prev)"),
    ("MIS is set on a wire that was never driven", "t.mis = int(b != t.drv[ws]) if t.drv[ws] is not None else 0\n                s.shift_in(t, b, lsb)\n                if crc: s.runbit(t, b); s.crcbit(t, b)\n            if trk",
     "t.mis = int(b != t.drv[ws])\n                s.shift_in(t, b, lsb)\n                if crc: s.runbit(t, b); s.crcbit(t, b)\n            if trk"),
    ("sync can move T back", "t.time = target if t.too_old else max(t.time, target)", "t.time = target"),
    ("back forgets the last TRK change of the mark", "t.seed_edge = owner.mark_edge", "t.seed_edge = None"),
    ("a STEP that waits for the horizon has moved T already", "            elif H < when:\n                return False",
     "            elif H < when:\n                if op == 0: t.time += advance\n                return False"),
    ("LOST comes for a mark that is still good", "s.now - (m >> 4) > REACH: t.lost = 1", "s.now - (m >> 4) > 800: t.lost = 1"),
    ("high wins on a pad", "value = min(drivers) if drivers", "value = max(drivers) if drivers"),
    ("a stop leaves the wires driven", "        t.wout = [None] * 4\n        for pad in set(t.map):\n            s.resolve(pad)\n", "        pass\n"),
    ("LOST is not raised by an overtaken STEP", "                t.lost = 1\n                t.too_old = t.tracking_lost = False", "                t.too_old = t.tracking_lost = False"),
]


def planted(old, new):
    text = IDEAL.read_text()
    assert text.count(old) == 1, f"cannot plant, the text is there {text.count(old)} times: {old!r}"
    return text.replace(old, new)


def lockstep_notices(text, n):
    module = types.ModuleType("planted")
    exec(compile(text, "planted ideal.py", "exec"), module.__dict__)
    for seed in range(1, n + 1):
        try:
            m = lockstep.run(lockstep.Generator(seed).case(), lambda c: lockstep.ModelDut(c, module), cover=False).mismatch
        except Exception as e:  # noqa: BLE001  a crash of the planted chip is a noticed bug
            return f"lockstep, seed {seed}: crash {type(e).__name__}"
        if m:
            return f"lockstep, seed {seed}: {m.what}"
    return None


def chip_tests_notice(text):
    """The first test set, in a copy of the repository whose model has the bug. Tests that fail anyway do not count."""
    with tempfile.TemporaryDirectory() as folder:
        for d in ("test", "programs", "tools", "src"):
            shutil.copytree(ROOT / d, f"{folder}/{d}", ignore=shutil.ignore_patterns("sim_build", "__pycache__", "results.xml"))
        shutil.copy(ROOT / "info.yaml", folder)
        Path(folder, "tools/hindsight/ideal.py").write_text(text)
        r = subprocess.run(["make", "BACKEND=model"], cwd=f"{folder}/test", capture_output=True, text=True, env={**os.environ, "SEED": "1"})
        failed = set(re.findall(r"\*\* test_chip\.(\w+)\s+FAIL", r.stdout + r.stderr))
        assert "TESTS=" in r.stdout + r.stderr, "the chip tests did not run"
        return failed


def model_job(bug):
    what, old, new = bug
    text = planted(old, new)
    return what, lockstep_notices(text, 4000), text


def model(args):
    with ProcessPoolExecutor() as pool:
        rows = list(pool.map(model_job, MODEL_BUGS))
    left = [r for r in rows if not r[1] or args.both]
    with ThreadPoolExecutor(3) as pool:
        clean = pool.submit(chip_tests_notice, IDEAL.read_text())
        chip = dict(zip((r[0] for r in left), pool.map(lambda r: chip_tests_notice(r[2]), left)))
    survivors = []
    for what, seen, _ in rows:
        extra = sorted(chip.get(what, set()) - clean.result())
        if not seen and not extra:
            survivors.append(what)
        print(f"{'caught ' if seen or extra else 'SURVIVED'} {what}: {(seen or 'lockstep did not notice')[:150]}"
              + (f" | first test set: {', '.join(extra[:3]) or 'did not notice'}" if what in chip else ""))
    print(f"{len(rows) - len(survivors)} of {len(rows)} caught. Survivors: {'; '.join(survivors) or 'none'}")
    return bool(survivors)


# test in test_faults.py -> what, file, text, replacement. Each test has to go red for its own planted error.
FAULT_BUGS = {
    "test_uart_1000_out": ("the parity bit is a data bit", "programs/uart_tx.hs", "a=W0:crc", "a=W0:0"),
    "test_uart_1000_in": ("samples at the edge of a bit", "programs/uart_rx.hs", "step adv=half\njmp pin0 hunt", "jmp pin0 hunt"),
    "test_uart_faults": ("parity is not checked", "programs/uart_rx.hs", "jmp !crcy bad", "nop"),
    "test_spi_1000": ("samples five clocks late", "programs/spi_ctrl.hs", ".def LAG 0", ".def LAG 5"),
    "test_spi_target_1000": ("sends the lowest bit first", "programs/spi_target.hs", "step adv=30 a=W2:bit", "step adv=30 a=W2:bit lsb"),
    "test_spi_faults": ("does not notice CS while it waits for a sample", "programs/spi_target.hs", "wait rise W0 in=W1 esc=W3 -> idle", "wait rise W0 in=W1"),
    "test_i2c_500_a": ("acknowledges the last byte that it reads", "programs/i2c_ctrl.hs", "        jmp x0 read_nack\n", ""),
    "test_i2c_500_b": ("reads a bit too early", "programs/i2c_ctrl.hs", "read_high:\n        step adv=14 in=W1", "read_high:\n        step in=W2"),
    "test_i2c_target_500_a": ("forgets to go to the next address", "programs/i2c_target.hs", "        st Y, X, MEM_BASE\n        add X, 1", "        st Y, X, MEM_BASE"),
    "test_i2c_target_500_b": ("addresses wrap after 128 bytes", "programs/i2c_target.hs", ".def MEM_MASK 255", ".def MEM_MASK 127"),
    "test_i2c_faults": ("does not notice that another controller wins", "programs/i2c_ctrl.hs", "        jmp mis arbitration\n", ""),
    "test_i2c_target_faults": ("does not notice a START or STOP inside a byte", "programs/i2c_target.hs", "rxbit:  wait rise W0 in=W1\n        wait fall W0 esc=W1 -> condition", "rxbit:  wait rise W0 in=W1\n        wait fall W0"),
    "test_bauds_a": ("forgets the first byte", "programs/uart_autobaud.hs", ".def REWIND 1", ".def REWIND 0"),
    "test_bauds_b": ("looks at 4 edges only", "programs/uart_autobaud.hs", "CNT, 24", "CNT, 1"),
    "test_bauds_c": ("remembers the longest gap, not the shortest", "programs/uart_autobaud.hs", "jmp  xlty keep", "jmp  !xlty keep"),
    "test_burst_until_lost": ("an entry that is gone is still used", "tools/hindsight/ideal.py", "k >= max(0, len(s.lt) - DEPTH)", "k >= 0"),
    "test_freeze_and_replay": ("replay starts one entry late", "tools/hindsight/ideal.py", "t.time = ((s.lt[0] if s.replay", "t.time = ((s.lt[3] if s.replay"),
    "test_another_threads_mark": ("back ignores the thread number", "tools/hindsight/ideal.py", "owner = s.th[w >> 23 & 3] if w >> 25 & 1 else t", "owner = t"),
    "test_reaction_time": ("the horizon is ten clocks further back", "tools/hindsight/ideal.py", "def __init__(s, lat=5,", "def __init__(s, lat=15,"),
    "test_four_threads_a": ("a pad gets the wires of only two threads", "tools/hindsight/ideal.py", "for u in s.th for p, v", "for u in s.th[1:] for p, v"),
    "test_four_threads_b": ("a byte for the host lands with the neighbour thread", "tools/hindsight/ideal.py", "t.rx.append(d)", "s.th[t.i ^ 1].rx.append(d)"),
}


def faults_job(item):
    test, (what, file, old, new) = item
    with tempfile.TemporaryDirectory() as folder:
        for d in ("test", "programs", "tools", "src"):
            shutil.copytree(ROOT / d, f"{folder}/{d}", ignore=shutil.ignore_patterns("sim_build", "__pycache__", "results.xml"))
        shutil.copy(ROOT / "info.yaml", folder)
        path = Path(folder, file)
        text = path.read_text()
        if old not in text:
            return test, what, None
        path.write_text(text.replace(old, new))
        r = subprocess.run([sys.executable, "parallel.py", "test_faults", test], cwd=f"{folder}/test", capture_output=True, text=True,
                           env={**os.environ, "BACKEND": "model", "SCALE": "0.05", "LIMIT": "120"})
        lines = r.stdout.split("\n")
        seen = " ".join(x.strip() for x in lines[1:-2])
        if "AsmError" in seen:
            return test, what, None          # the planted program is no program
        return test, what, lines[0].startswith("FAIL") and seen


def faults(args):
    tests = set(re.findall(r"^async def (test_\w+)\(chip", (ROOT / "test/test_faults.py").read_text(), re.M))
    bad = tests ^ set(FAULT_BUGS)
    unknown = set(args.only or ()) - set(FAULT_BUGS)
    if unknown:
        raise SystemExit(f"no such test: {', '.join(sorted(unknown))}")
    chosen = {k: v for k, v in FAULT_BUGS.items() if not args.only or k in args.only}
    with ThreadPoolExecutor(args.jobs) as pool:
        for test, what, seen in pool.map(faults_job, chosen.items()):
            bad |= {test} if not seen else set()
            print(f"{'caught  ' if seen else 'CANNOT PLANT' if seen is None else 'SURVIVED'} {test}: {what}: {str(seen)[:170]}", flush=True)
    print(f"{len(chosen) - len(bad)} of {len(chosen)} tests go red. Not: {', '.join(sorted(bad)) or 'none'}")
    return bool(bad)


# --- RTL ----------------------------------------------------------------------------------------------------------------

BLOCK_OF = {"hs_fifo.v": ["fifo", "actq", "log"], "hs_actq.v": ["actq", "od"], "hs_pads.v": ["pads"], "hs_log.v": ["log"]}

RULES = [  # kind, pattern, replacements
    ("comparison", r"(?<=\s)==(?=\s)", ["!="]), ("comparison", r"(?<=\s)!=(?=\s)", ["=="]),
    ("condition", r"if \((?!!rst_n)([^()]+(?:\([^()]*\)[^()]*)*)\)", [r"if (!(\1))"]),
    ("condition", r"&& ?!", ["&& "]), ("condition", r"&& (?!!)(\w)", [r"&& !\1"]),
    ("logic", r"&&", ["||"]), ("logic", r"\|\|", ["&&"]), ("logic", r"(?<=[\w\])]) & (?=[~\w(])", [" | "]), ("logic", r"(?<=[\w\])]) \| (?=[~\w(])", [" & "]),
    ("arithmetic", r"(?<=[\w\])]) \+ (?=[\w{~])", [" - "]), ("arithmetic", r"(?<=[\w\])]) - (?=[\w{(])", [" + "]),
    ("constant", r"\b(\d+)'d(\d+)\b", ["+1", "-1"]), ("constant", r"\b(\d+)'b([01]+)\b", ["flip"]), ("constant", r"\b(\d+)'h([0-9A-Fa-f_]+)\b", ["flip"]),
    ("bit range", r"\[(\d+):(\d+)\](?!\s*\w+\s*[,;\[=])", ["shorter"]), ("index", r"\[(\d+)\]", ["+1", "-1"]),
    ("missing reset", r"^\s+\w+\s+<= (?:\d+'[bdh]\w+|\{[^;]*\});$", ["drop in reset"]),
    ("missing update", r"^\s+(?:if \([^;]*\) )?\w+(?:\[[^\]]*\])?\s*<= [^;]+;", ["drop"]),
    ("missing not", r"~(?=[\w(&|])", [""]), ("missing not", r"!(?=\w)", [""]),
]

# (file, line before, line after) with spaces squeezed -> why nobody outside can see it, or why only a helper notices.
# "*" stands for any change of that line. Each entry was checked by hand.
NOT_DRIVEN = "a released wire has no value: hs_pads uses val only together with oe"
LOOP = "the loop below sets every bit again"
FIRST = "the first entry after a reset is written whatever the pins are (force_entry), and warm hides s1 and s2 until they hold real pins"
EQUIVALENT = {
    ("hs_actq.v", "val <= 4'hF;", "*"): NOT_DRIVEN,
    ("hs_pads.v", "low = 10'd0;", "*"): LOOP, ("hs_pads.v", "high = 10'd0;", "*"): LOOP, ("hs_pads.v", "here = 16'd0;", "*"): LOOP,
    ("hs_log.v", "s1 <= 10'h3FF;", "*"): FIRST, ("hs_log.v", "s2 <= 10'h3FF;", "*"): FIRST, ("hs_log.v", "last <= 10'h3FF;", "*"): FIRST,
    ("hs_log.v", "idle <= 19'd0;", "*in reset"): FIRST,
    ("hs_log.v", "mem_addr = seq[9:0];", "mem_addr = seq[8:0];"): "caught by the induction. An example needs 512 entries, too long for the search",
    ("hs_log.v", "newest <= 32'h0000_03FF;", "*"): "the first entry replaces it in the fourth clock after a reset, before any thread can start",
    ("hs_log.v", "mask <= {NT{1'b0}};", "mask <= {NT{1'b1}};"): "no reader above and all readers above both mean: start at reader 0",
}


def mutants(name, text):
    """(kind, line number, new text) for every place where a rule fits. Ports, comments and declarations stay."""
    lines = text.split("\n")
    first = next(i for i, l in enumerate(lines) if l.startswith(");")) + 1
    out, in_comment, reset = [], False, False
    for i in range(first, len(lines)):
        code = lines[i].split("//")[0]
        reset = "if (!rst_n)" in code or (reset and "end else" not in code)
        if re.match(r"\s*(reg|input|output|integer|localparam|genvar)\b", code) or re.match(r"\s*for \(", code):
            continue
        for kind, pattern, news in RULES:
            for m in re.finditer(pattern, code):
                for new in news:
                    if new in ("+1", "-1"):
                        width = int(m[1]) if kind == "constant" else None
                        value = int(m[m.lastindex]) + int(new)
                        if value < 0 or width and value >> width:
                            continue
                        put = f"{width}'d{value}" if width else f"[{value}]"
                    elif new == "flip":
                        base = 2 if "'b" in m[0] else 16
                        digits = m[2].replace("_", "")
                        put = f"{m[1]}'{'b' if base == 2 else 'h'}" + (format(int(digits, base) ^ 1, f"0{len(digits)}{'b' if base == 2 else 'X'}"))
                    elif new == "shorter":
                        if int(m[1]) <= int(m[2]):
                            continue
                        put = f"[{int(m[1]) - 1}:{m[2]}]"
                    elif new == "drop in reset":
                        if not reset:
                            continue
                        put = " " * 6 + ";"
                    elif new == "drop":
                        if reset:
                            continue
                        put = " " * 6 + ";"
                    else:
                        put = m.expand(new)
                    changed = code[: m.start()] + put + code[m.end():]
                    if changed != code:
                        out.append((kind + (" in reset" if reset else ""), i + 1, "\n".join(lines[:i] + [changed] + lines[i + 1:]), changed.strip(), code.strip()))
    return out


def rtl_job(job):
    """caught by a proof, 'helper' if only an induction helper broke, None if everything still holds, 'invalid' if it does not compile."""
    src, name, text = job
    with tempfile.TemporaryDirectory() as folder:
        shutil.copytree(ROOT / "formal", f"{folder}/formal", ignore=shutil.ignore_patterns("work", "__pycache__"))
        shutil.copytree(src, f"{folder}/src")
        Path(folder, "src", name).write_text(text)
        lint = subprocess.run(["yosys", "-q", "-p", f"read_verilog {' '.join(str(p) for p in Path(folder, 'src').glob('hs_[flap]*[oqsg].v'))}; hierarchy; proc"],
                              capture_output=True, text=True)
        if lint.returncode:
            return "invalid", lint.stderr.strip()[:100]
        helper = None
        for block in BLOCK_OF[name]:
            r = subprocess.run([sys.executable, f"{folder}/formal/run.py", "--proofs-only", "--bmc-if-unknown", block], capture_output=True, text=True)
            line = r.stdout.strip().split("\n")[0]
            if r.returncode == 0:
                continue
            if "FAIL" in line.split("proof")[-1]:
                return "caught", line[5:]
            if "ERROR" in line:
                return "invalid", line[5:]
            helper = line[5:]
        return ("helper", helper) if helper else ("survived", "")


def rtl(args):
    src = Path(args.src)
    pool_of = {n: mutants(n, (src / n).read_text()) for n in BLOCK_OF if (src / n).exists()}
    if not pool_of:
        sys.exit(f"no RTL with proofs in {src}. Nothing was tested.")
    rng = random.Random(args.seed)
    total = sum(len(p) for p in pool_of.values())
    jobs = [(n, m) for n, p in pool_of.items() for m in rng.sample(p, min(len(p), max(1, round(args.n * len(p) / total))))]
    print(f"SEED={args.seed}: {len(jobs)} of {total} possible changes in {', '.join(pool_of)}")
    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(rtl_job, [(src, n, m[2]) for n, m in jobs]))
    table, open_ = {}, []
    for (n, (kind, line, _, new, old)), (status, detail) in zip(jobs, results):
        squeezed = [" ".join(x.split()) for x in (old, new)]
        why = EQUIVALENT.get((n, *squeezed)) or EQUIVALENT.get((n, squeezed[0], "*")) or ("in reset" in kind and EQUIVALENT.get((n, squeezed[0], "*in reset")))
        if why and status in ("survived", "helper"):
            status = "changes nothing" if status == "survived" else "caught"
        table.setdefault(n, Counter())[status] += 1
        if status in ("survived", "helper"):
            open_.append(n)
            print(f"{status.upper()} {n}:{line} {kind}\n    was: {old}\n    now: {new}\n    {detail}")
    columns = ("caught", "helper", "changes nothing", "survived", "invalid")
    print("\n| File | " + " | ".join(columns) + " |\n|---|" + "---:|" * len(columns))
    for n, c in table.items():
        print(f"| {n} | " + " | ".join(str(c[k]) for k in columns) + " |")
    return bool(open_)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("target", choices=("model", "faults", "rtl"))
    p.add_argument("--both", action="store_true", help="model: also run the first test set where lockstep noticed")
    p.add_argument("--only", nargs="*", help="faults: only these tests")
    p.add_argument("--src", default=ROOT / "src")
    p.add_argument("--n", type=int, default=300)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    a = p.parse_args()
    sys.exit({"model": model, "faults": faults, "rtl": rtl}[a.target](a))
