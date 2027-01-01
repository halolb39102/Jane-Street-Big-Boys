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
| Dec 27 | Z4, chip tests over the host link | Claude Opus 5.6 | Wrote the driver, a stand-in chip around the model, and 26 tests that run on the model, on RTL or on an empty chip | Its bench raised errors of its own at first, such as judges left over from the test before. The parallel runner lost the end of a test name and ran two tests as one | 24 of 26 pass on the model with seeds 1, 2 and 3. The two red ones are bugs K-a and K-b in i2c_target.hs. All 26 fail on the empty chip. Not run on RTL |
| Dec 27 | Z6, random programs in lockstep | Claude Opus 5.6 | Wrote the generator, a follower that needs no clock-accurate model, coverage and shrinking | It did not compare LATE and LOST at all, never killed a mark, and never stopped a thread that was driving | 31 planted model bugs: 24 of 30 found at first, 31 of 31 after new tests. 45,000 programs without a mismatch, model against model. Not run on RTL |
| Dec 27 | Z7, proofs of the blocks | Claude Opus 5.6 | Wrote proofs for hs_fifo, hs_actq, hs_pads and hs_log of 62e9b14, without a depth limit | Its first horizon property was wrong around a freeze. The first set missed LOGDROP, starving readers and reset values | 42 of 42 jobs clean, each property broken by a planted bug. The core half and whole-chip reset are missing |
| Dec 27 | Z8, the promise | Claude Opus 5.6 | Compared pairs of runs with different stalls, on the model | Two of its three planted bugs were not found at first, because it only compared finished instructions | Found K-c: mark depends on stalls. With that corrected, 100,000 pairs are equal and all three planted bugs are found. Nothing is proved yet |
| Dec 27 | Z9, faults | Claude Opus 5.6 | Wrote 21 tests with 1,000 transfers per protocol and direction, and a fault table | The reaction-time test tried only every second turn position. Our I2C memory accepted a wrong ACK on the last byte of a read | 21 of 21 pass on the model with seeds 1 and 2, and each goes red for a planted error. Not run on RTL |
| Dec 27 | Z10, planted bugs | Claude Opus 5.6 | Wrote test/mutate.py: 31 bugs in the model by hand, 216 changes in four RTL blocks by rule, 21 in programs and bench | One planted bug sat in a line that never runs. A crash of a helper tool was first counted as "does not compile" | Every survivor led to a new test or has a written reason. The 300 RTL changes need hs_core |
| Dec 27 | Z12, first version of the reports | Claude Opus 5.6 | Wrote docs/verification.md and docs/info.md, and drafted constraints for Z5 in docs/layout.md | Its first draft named an AI mistake and a count that the record did not support | Checked the text against logs and the session record. The constraints were not run in any tool |
