# AI log

The competition asks how we used AI. Write one line per task, on the day it happens. Include what the AI got wrong: that is the useful part.

Columns: date, task, tool, what it did, what it got wrong, how we checked.

## Shared

| Date | Task | Tool | What it did | What it got wrong | How we checked |
|---|---|---|---|---|---|
| Dec 26 | Design | Claude Opus 5.6 | Read 20 public entries, proposed the rewindable log, wrote the model, assembler and example programs | First idea, one program for both ends of a wire, already existed in Duet. In the first instruction set, one shift register for both directions broke full-duplex SPI. Two threads on one pad overwrote each other. It first assumed the LATE flag would catch a reply that is too slow for the bus. It does not | Searched the other repos before choosing. 37 tests with independent device models. The last mistake was caught by a test and is written down as a limit |
| Dec 26 | Size check | Claude Opus 5.6, Yosys 0.72 | Mapped a throwaway sketch to the IHP cells: 15,526 cells, 0.266 mm² | The sketch is not the real RTL and has no wires, so the final number will differ | Tool output |
| Dec 26 | Phase 0 UART | Claude Opus 5.6 | Wrote the fixed UART and its test | Gate-level simulation failed with Icarus 12. Version 13, which Tiny Tapeout uses, was needed | Lint clean, 2 of 2 on RTL, 2 of 2 on mapped cells, Tiny Tapeout's project check. On GitHub: gds, precheck and gl_test passed on commit 9cfc855 |

## Yisheng

| Date | Task | Tool | What it did | What it got wrong | How we checked |
|---|---|---|---|---|---|
| Dec 26 | Y1, holes in the spec | Claude Opus 5.6 | Wrote docs/rtl-notes.md: pipeline, 15 spec questions, flip-flop count, latency budget (worst case 14 clocks, ESTIMATE) | The first ISA, also AI-written, raises a false LOST after a long pull, and its STEP that drives and samples is always LATE. The Y4 prompt's way of ageing marks can call a dead mark alive | Arithmetic in a script, and all 8 programs assembled. No RTL or simulation yet |

## Kaan

| Date | Task | Tool | What it did | What it got wrong | How we checked |
|---|---|---|---|---|---|

## Zihong

| Date | Task | Tool | What it did | What it got wrong | How we checked |
|---|---|---|---|---|---|
| Dec 27 | Z1, path to a layout | Claude Opus 5.6 | Added fast model and lint jobs, wrote docs/layout.md for the green run of 38b1640 | Our prompts, also AI-written, name LibreLane 3.1.0.dev8, but the action installs 3.1.0. | Ran the commands of both jobs here: 37 tests pass, lint clean, and both fail on a planted error. The new workflow passed on GitHub (run 52148746930). Cells, area and slack come from the run's own metrics file |
| Dec 27 | Z2, trial of the two memories | Claude Opus 5.6 | Wrote the test chip, its tests and the floorplan. After run 1 failed, wrote an IR drop step that corrects the memories' outline for that analysis only | It followed the example's power recipe without noticing that the example last passed on an older LibreLane, so run 1 failed at IR drop. Its first tests also missed a PROG write that landed in LOG too | RTL tests catch 5 planted wiring errors. The new step catches metal in the gap, a wrong layer, a missing pin and split supplies. Run 2 (52152180617) passed; we read the LVS, IR drop and precheck reports instead of trusting the green jobs, and ran the final netlist here with planted faults |
| Dec 27 | Z3, judges for UART, SPI and I2C | Claude Opus 5.6 | Wrote test/judges with 49 tests of the judges against each other and with planted errors. Lint now allows blocks that are not connected yet, until the top uses hs_core | The I2C checker reported a false fall time when a line turned back halfway. Its first tests never started a transfer right after a STOP, so tBUF was not tested, and the two SCK idle checks hid each other | sigrok decodes the same data. We switched off each of the 42 checks in turn, and the tests noticed every time. The receiver reads the message of the real Phase 0 RTL |
