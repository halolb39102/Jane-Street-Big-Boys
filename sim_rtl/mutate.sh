#!/bin/bash
# Plants one bug in a copy of the sources and runs a test bench on it. The bench must FAIL.
#   ./mutate.sh <bench> <file> '<text>' '<replacement>'       plain text, must occur exactly once
# Every run has its own folder, so several can run at the same time.
set -u
cd "$(dirname "$0")"
mkdir -p build; D=$(mktemp -d build/mut.XXXXXX); trap 'make -s S=$D B=$D/b clean; rm -rf "$D"' EXIT; cp ../src/*.v "$D"/
python3 - "$D/$2" "$3" "$4" <<'P' || exit 2
import sys
f, a, b = sys.argv[1:]
s = open(f).read()
if s.count(a) != 1: sys.exit(f"'{a}' occurs {s.count(a)} times in {f}")
open(f, "w").write(s.replace(a, b))
P
out=$(make -s S=$D B=$D/b "$1" 2>&1); rc=$?
if [ $rc -ne 0 ] && grep -q '^FAIL tb_' <<<"$out"; then
  echo "CAUGHT  $2: $3  ->  $4   ($(grep '^FAIL tb_' <<<"$out"))"
else echo "MISSED  $2: $3  ->  $4"; tail -3 <<<"$out"; exit 1; fi
