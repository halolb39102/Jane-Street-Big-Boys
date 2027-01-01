#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Prints the rows that the last run of test_faults.py wrote, as a table for docs/verification.md."""
import json
import sys
from pathlib import Path

rows = [r for f in sorted((Path(__file__).parent / "sim_build" / "faults").glob("*.json")) for r in json.loads(f.read_text())]
if not rows:
    sys.exit("no rows. Run: python3 test/parallel.py test_faults")
print("| Fault | Expected | Seen | Result |\n|---|---|---|---|")
for r in rows:
    seen = "as expected" if r["ok"] and r["expected"] != "measured" else r["seen"].replace("|", "/")
    print(f"| {r['fault']} | {r['expected']} | {seen[:200]} | {'measured' if r['expected'] == 'measured' else 'ok' if r['ok'] else 'OPEN'} |")
sys.exit(not all(r["ok"] for r in rows))
