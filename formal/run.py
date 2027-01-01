#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Runs every proof, every cover and every planted bug. Anything that is not a clean result fails.

python3 formal/run.py                 all, with the RTL in src/
python3 formal/run.py --src DIR fifo  one block, with RTL from another folder
python3 formal/run.py --table         also prints the table for docs/verification.md

A planted bug must break the property that it is listed for. If the RTL changed so that a bug can no longer be
planted, that is a failure too.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"

# Induction needs a look at the memory inside hs_fifo. These lines are added to the copy that is proved, and only read.
FIFO_TAPS = """  wire [W-1:0] head = mem[rp[LOG2-1:0]];
  wire [(W<<LOG2)-1:0] all;
  genvar g;
  generate for (g = 0; g < (1<<LOG2); g = g + 1) begin : taps assign all[W*g +: W] = mem[g]; end endgenerate
endmodule"""

# name: (files, how, cover depth, {property: (meaning, [(file, old, new, what the bug is)])})
BLOCKS = {
    "fifo": (["hs_fifo.v"], "pdr", 14, {
        "order": ("A byte leaves whole and once, after all bytes that came before it and before all that came after",
                  [("hs_fifo.v", "if (do_pop)  rp", "if (do_pop && !do_push)  rp", "a pop is dropped when a push comes in the same clock")]),
        "level": ("empty and full are right, so push at full and pop at empty do nothing",
                  [("hs_fifo.v", "wire do_push = push && !full;", "wire do_push = push;", "a push into a full FIFO is taken")]),
    }),
    "actq": (["hs_actq.v", "hs_fifo.v"], "induction", 14, {
        "exact": ("An action changes its wires on exactly its clock, the oldest first, or at once if its time has passed",
                  [("hs_actq.v", "oe[ha[6:5]]  <= ha[8];", "oe[ha[6:5]]  <= ha[3];", "drive B takes the enable of drive A"),
                   ("hs_actq.v", "d == 22'd0", "d == 22'd1", "an action leaves one clock early")]),
        "still": ("Nothing else changes the wires, so nothing leaves early and at most one action leaves per clock",
                  [("hs_actq.v", "wire        leave = !empty && (replay || d[21] || d == 22'd0);",
                    "wire        leave = !empty && (replay || d[21] || d[21:1] == 21'd0);", "an action can leave one clock early")]),
        "late_iff": ("LATE rises if and only if an action leaves after its time",
                     [("hs_actq.v", "late <= leave && d[21];", "late <= d[21];", "LATE without an action")]),
        "released": ("After a flush, a reset (from any state) or in replay mode, all wires are released and LATE is low",
                     [("hs_actq.v", "end else if (flush || replay) begin", "end else if (replay) begin", "flush empties the queue, but the wires stay")]),
        "level": ("full is high exactly when four actions wait",
                  [("hs_actq.v", ".push(push), .din({t, act})", ".push(push && !leave), .din({t, act})", "a push is lost when an action leaves in the same clock")]),
    }),
    "od": (["hs_actq.v", "hs_fifo.v"], "pdr", 14, {
        "od_queue": ("If no push asks an open-drain wire to go high, the queue never drives one high",
                     [("hs_actq.v", "oe[ha[6:5]]  <= ha[8];", "oe[ha[6:5]]  <= 1'b1;", "open drain is ignored for drive B")]),
    }),
    "pads": (["hs_pads.v"], "induction", 4, {
        "low_wins": ("A pad that any thread drives low is low, whatever the others do",
                     [("hs_pads.v", "pad_out[9:8] <= ~low[9:8];", "pad_out[9:8] <= high[9:8] | ~low[9:8];", "high wins on P8 and P9")]),
        "high": ("Otherwise it is high if any thread drives it high",
                 [("hs_pads.v", "map[4*i +: 4] == p[3:0]", "map[4*i +: 3] == p[2:0]", "the top bit of the map is ignored")]),
        "release_": ("Otherwise it is released, and P8 and P9 are high",
                     [("hs_pads.v", "pad_oe       <= low | high;", "pad_oe       <= low | high | pad_oe;", "a pad is never released")]),
        "hold": ("A released pad P0 to P7 keeps its value, so that a late enable cannot cause a short high pulse",
                 [("hs_pads.v", "(high[7:0] | pad_out[7:0])", "(high[7:0] | ~pad_oe[7:0] | pad_out[7:0])", "a released pad gets the value 1")]),
        "od_pad": ("A pad that only open-drain wires use is never driven high",
                   [("hs_pads.v", "pad_oe       <= low | high;", "pad_oe       <= low | high | (pad_oe & pad_out);", "a pad stays driven high after its last wire lets go"),
                    ("hs_pads.v", "pad_out[7:0] <= ~low[7:0] & (high[7:0] | pad_out[7:0]);", "pad_out[7:0] <= ~low[7:0] | here[7:0];", "a wire with a low number drives high")]),
        "reset_": ("One clock of reset, from any state, releases every pad",
                   [("hs_pads.v", "pad_oe  <= 10'd0;", "pad_oe  <= 10'd1;", "P0 is driven in reset")]),
    }),
    "log": (["hs_log.v", "hs_fifo.v"], "induction", 24, {
        "stamp": ("Every entry has the number of the clock edge that caught it, and the pads of that edge",
                  [("hs_log.v", ".push(push), .din({now - 22'd2, pins})", ".push(push), .din({now - 22'd1, pins})", "time stamp one too high")]),
        "complete": ("Every change of a watched pad gets an entry, unless the log is or was just frozen",
                     [("hs_log.v", "(pins != last)", "(pins[8:0] != last[8:0])", "a change of P9 alone is missed")]),
        "horizon_live": ("While the log runs, the horizon is NOW - 4: the last clock edge whose entry can be read",
                         [("hs_log.v", "horizon <= now - 22'd3;", "horizon <= now - 22'd2;", "the horizon is one too high")]),
        "horizon_frozen": ("In a freeze, the horizon stands still",
                           [("hs_log.v", "if (!frozen_d) horizon", "horizon", "the horizon runs on in a freeze")]),
        "alive": ("An entry comes at least every 2^19 clocks, unless the log is frozen",
                  [("hs_log.v", "|| (&idle);", ";", "a quiet log gets no entries (shown with a counter of 4 bits)")]),
        "place": ("Entry number n is written to place n, and a write always gets the memory",
                  [("hs_log.v", "mem_addr = seq[9:0];", "mem_addr = {seq[9:1], 1'b0};", "two entries share a place")]),
        "newest_": ("newest is the last entry written",
                    [("hs_log.v", "newest <= wr_data;", "newest <= {now, wr_data[9:0]};", "newest has the time of the write")]),
        "sparse": ("No entry without a change, except the first, after a freeze, and after 2^19 quiet clocks",
                   [("hs_log.v", "force_entry <= 1'b0;", "force_entry <= 1'b1;", "an entry in every clock")]),
        "drop": ("LOGDROP comes exactly when a freeze ends",
                 [("hs_log.v", "(frozen_d && !freeze)", "1'b0", "the loss in a freeze is not reported")]),
        "counts": ("NOW goes up by one in every clock",
                   [("hs_log.v", "now      <= now + 22'd1;", "now      <= now + {21'd0, !freeze};", "NOW stands still in a freeze")]),
        "grant": ("At most one reader gets the memory, only when it asked, and always when no write needs it",
                  [("hs_log.v", "found    = wr_valid;", "found    = 1'b0;", "a read is granted during a write")]),
        "grant_addr": ("The reader that wins gets its own address",
                       [("hs_log.v", "rd_gnt[i] = 1'b1;\n        mem_addr  = rd_addr[10*i +: 10];\n      end\n    for", "rd_gnt[i] = 1'b1;\n        mem_addr  = rd_addr[9:0];\n      end\n    for", "a reader gets the address of reader 0")]),
        "valid": ("rd_valid comes one clock after the grant, for the same reader",
                  [("hs_log.v", "rd_valid <= rd_gnt;", "rd_valid <= rd_req;", "rd_valid follows the request")]),
        "turn": ("A reader that keeps asking waits for at most three others",
                 [("hs_log.v", "if (|rd_gnt) mask <=", "if (1'b0) mask <=", "reader 0 always wins")]),
        "reset_": ("One clock of reset, from any state: NOW = 0, no entries, nothing pending",
                   [("hs_log.v", "seq         <= 11'd0;", "", "the entry number survives a reset")]),
        "frozen": ("From the third clock of a freeze on, nothing is written",
                   [("hs_log.v", "warm[1] && !freeze", "warm[1]", "the freeze is ignored")]),
    }),
}

# A bug that needs 2^19 clocks to show is looked for in a copy with a short counter. The same copy without the bug passes.
SHORT = {("log", "alive"): [("hs_log.v", "[18:0] idle;", "[3:0] idle;"), ("hs_log.v", "{18'd", "{3'd"),
                            ("prove.sv", "LONGEST = 20'h80000", "LONGEST = 20'd16")]}



def shorten(block, prop, sources, strict=True):
    """The same sources with the short counter, or None if the RTL has changed. mutate.py may have changed one of the places."""
    sources = dict(sources)
    for f, a, b in SHORT[block, prop]:
        if strict and sources[f].count(a) != 1:
            return None
        sources[f] = sources[f].replace(a, b)
    return sources


SBY = """[options]
mode {mode}
timeout 300
depth {depth}
{extra}
[engines]
{engine}
[script]
read -formal {defines} prove.sv {files}
prep -flatten -top prove
[files]
{paths}
"""


def sby(name, files, sources, mode, depth, engine, defines="", extra=""):
    """Runs sby in its own folder. Returns (status, log, seconds)."""
    folder = WORK / name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    paths = []
    for f, text in sources.items():
        (folder / f).write_text(text)
        paths.append(str(folder / f))
    (folder / "job.sby").write_text(SBY.format(mode=mode, depth=depth, engine=engine, defines=defines, extra=extra,
                                               files=" ".join(files), paths="\n".join(paths)))
    start = time.time()
    r = subprocess.run(["sby", "-f", "job.sby"], cwd=folder, capture_output=True, text=True)
    log = r.stdout + r.stderr
    status = re.search(r"DONE \((\w+)", log)
    status = status.group(1) if status else "ERROR"
    if status == "ERROR" and "Status returned by engine: FAIL" in log:
        status = "FAIL"               # a real counterexample. Only the waveform writer is missing (pip install click)
    return status, log, time.time() - start


def job_prove(block, src, look=False):
    files, how, _, props = BLOCKS[block]
    sources = dict(src[block])
    if how == "induction":
        if "hs_fifo.v" in sources:
            sources["hs_fifo.v"] = sources["hs_fifo.v"].replace("endmodule", FIFO_TAPS)
        status, log, t = sby(f"{block}_prove", files, sources, "prove", 3, "smtbmc yices", "-DLEMMAS")
    else:
        status, log, t = sby(f"{block}_prove", files, sources, "prove", 20, "abc pdr")
    if look and status == "UNKNOWN":  # did a real property break, or only a helper of the induction?
        again, _, more = sby(f"{block}_look", files, src[block], "bmc", 25, "smtbmc yices")
        if again != "FAIL" and block == "log" and (short := shorten("log", "alive", src[block], strict=False)):
            again, _, more = sby(f"{block}_look", files, short, "bmc", 40, "smtbmc yices")
        status, t = "FAIL" if again == "FAIL" else "UNKNOWN", t + more
    missing = [p for p in props if not re.search(rf"^\s*(always @\* )?.*\b{p}: assert", sources["prove.sv"], re.M)]
    ok = status == "PASS" and not missing
    return ok, f"{block}: proof {status}, no limit ({how}), {t:.0f} s" + (f". Not in the file: {missing}" if missing else ""), t


def job_cover(block, src):
    files, _, depth, _ = BLOCKS[block]
    status, log, t = sby(f"{block}_cover", files, src[block], "cover", depth, "smtbmc yices")
    wanted = set(re.findall(r"\b(c_\w+): cover", src[block]["prove.sv"]))
    reached = {c for c in wanted if re.search(rf"[Rr]eached cover statement.*\b{c}\b", log)}
    return status == "PASS" and reached == wanted, f"{block}: cover {status}, {len(reached)} of {len(wanted)} reached, {t:.0f} s", t


def job_bug(block, prop, n, src):
    files, _, depth, props = BLOCKS[block]
    file, old, new, what = props[prop][1][n]
    if src[block][file].count(old) != 1:
        return False, f"{block}.{prop}: cannot plant \"{what}\", the RTL has changed", 0
    # Only the property that the bug is listed for stays, so that no other one can take the credit.
    text = re.sub(r"\b(\w+): assert \(", lambda m: m.group(0) if m.group(1) == prop else f"off_{m.group(1)}: assert (1'b1 || ", src[block]["prove.sv"])
    sources = {**src[block], "prove.sv": text}
    if (block, prop) in SHORT:
        sources = shorten(block, prop, sources)
        if not sources:
            return False, f"{block}.{prop}: cannot shorten the counter, the RTL has changed", 0
        status, _, _ = sby(f"{block}_short_{prop}_{n}", files, sources, "bmc", 40, "smtbmc yices")
        if status != "PASS":
            return False, f"{block}.{prop}: the short copy fails without the bug", 0
        depth = 40
    sources[file] = sources[file].replace(old, new)
    status, log, t = sby(f"{block}_bug_{prop}_{n}", files, sources, "bmc", max(depth, 20), "smtbmc yices")
    hit = status == "FAIL" and re.search(rf"Assert failed in prove.*\b{prop}\b", log)
    return bool(hit), f"{block}.{prop}: \"{what}\" {'found' if hit else 'NOT FOUND, ' + status}, {t:.0f} s", t


def main():
    p = argparse.ArgumentParser()
    p.add_argument("blocks", nargs="*", choices=[*BLOCKS, []], default=[])
    p.add_argument("--src", type=Path, default=HERE.parent / "src")
    p.add_argument("--table", action="store_true")
    p.add_argument("--proofs-only", action="store_true", help="for mutate.py")
    p.add_argument("--bmc-if-unknown", action="store_true", help="for mutate.py")
    args = p.parse_args()
    blocks = args.blocks or list(BLOCKS)
    if not shutil.which("sby"):
        sys.exit("sby is not installed. Mac: brew install sby yosys yices2. Nothing was proved.")
    src = {}
    for b in blocks:
        gone = [f for f in BLOCKS[b][0] if not (args.src / f).exists()]
        if gone:
            sys.exit(f"{', '.join(gone)} not in {args.src}. Nothing was proved.")
        src[b] = {"prove.sv": (HERE / f"prove_{b}.sv").read_text(), **{f: (args.src / f).read_text() for f in BLOCKS[b][0]}}
    jobs = {}
    with ThreadPoolExecutor(max(2, (os.cpu_count() or 4) // 2)) as pool:
        for b in blocks:
            jobs[b, "prove"] = pool.submit(job_prove, b, src, args.bmc_if_unknown)
            if args.proofs_only:
                continue
            jobs[b, "cover"] = pool.submit(job_cover, b, src)
            for prop, (_, bugs) in BLOCKS[b][3].items():
                for n in range(len(bugs)):
                    jobs[b, prop, n] = pool.submit(job_bug, b, prop, n, src)
        results = {k: j.result() for k, j in jobs.items()}
    for ok, text, _ in results.values():
        print("ok  " if ok else "FAIL", text)
    bad = sum(not r[0] for r in results.values())
    if args.table:
        print("\n| Property | Meaning | Proof | Time | Planted bug that breaks it |\n|---|---|---|---|---|")
        for b in blocks:
            for prop, (meaning, bugs) in BLOCKS[b][3].items():
                ok, _, t = results[b, "prove"]
                found = "; ".join(x[3] for n, x in enumerate(bugs) if results[b, prop, n][0])
                print(f"| `{b}.{prop.rstrip('_')}` | {meaning} | {'PROVED (no limit)' if ok else 'NOT PROVED'} | {t:.0f} s for the block | {found or 'NONE FOUND'} |")
    print(f"{len(results) - bad} of {len(results)} clean")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
