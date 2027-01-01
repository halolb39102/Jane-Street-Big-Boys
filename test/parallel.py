#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Runs the tests of one module side by side, each in its own simulator. Every test must report PASS.

    python3 test/parallel.py test_chip                 the first set, on the RTL
    BACKEND=model SEED=5 python3 test/parallel.py test_faults [name ...]

A test that does not report at all counts as failed. So does one that needs more than LIMIT seconds (default 3000).
"""
import os
import re
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def one(module, test):
    backend = os.environ.get("BACKEND", "rtl")
    build = f"sim_build/{backend}_{test}"
    # make turns $$ into $, the end of the name
    env = {**os.environ, "COCOTB_TEST_MODULES": module, "COCOTB_TEST_FILTER": f"{test}$$", "SEED": os.environ.get("SEED", "1")}
    start = time.time()
    (HERE / build).mkdir(parents=True, exist_ok=True)
    limit = float(os.environ.get("LIMIT", 3000))
    with open(HERE / build / "log.txt", "w") as out:
        r = subprocess.Popen(["make", f"BACKEND={backend}", f"SIM_BUILD={build}", f"COCOTB_RESULTS_FILE={build}/results.xml"], cwd=HERE, env=env,
                             stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            r.wait(limit)
        except subprocess.TimeoutExpired:
            os.killpg(r.pid, signal.SIGKILL)
            r.wait()
    log = (HERE / build / "log.txt").read_text()
    if time.time() - start > limit:
        log += f"\nTimeout: stopped after {limit:.0f} s\n"
    ok = r.returncode == 0 and re.search(rf"\.{test}\s+PASS", log) and "TESTS=1 PASS=1" in log
    why = [] if ok else [" ".join(w) for w in re.findall(r"^\s*(\w*(?:Error|Timeout|Exception)\b(?::.*)?)$(?:\n\s*(.*))?", log, re.M)[:3]] or log.strip().split("\n")[-3:]
    return test, bool(ok), time.time() - start, why


def main():
    module, names = sys.argv[1], sys.argv[2:]
    tests = re.findall(r"^async def (test_\w+)\(chip", (HERE / f"{module}.py").read_text(), re.M)
    unknown = set(names) - set(tests)
    if unknown or not tests:
        sys.exit(f"no such test in {module}.py: {', '.join(unknown) or 'none at all'}")
    tests = names or tests
    failed = 0
    with ThreadPoolExecutor(int(os.environ.get("JOBS", max(1, (os.cpu_count() or 2) - 2)))) as pool:
        for test, ok, seconds, why in pool.map(lambda t: one(module, t), tests):
            failed += not ok
            print(f"{'PASS' if ok else 'FAIL'} {test} {seconds:.0f} s" + "".join(f"\n     {w.strip()[:400]}" for w in why), flush=True)
    print(f"{len(tests) - failed} of {len(tests)} passed. Logs: test/sim_build/*/log.txt")
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
