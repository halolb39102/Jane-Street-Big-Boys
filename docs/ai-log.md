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
| Dec 27 | Y2, small blocks | Claude Opus 5.6 | FIFO, action queue, pads, memories, four self-checking benches | The fixed port list hid a gap: a drive by a thread more than 2^21 clocks behind would look like a time in the future. The core must handle it (rtl-notes, section 7). Its first bench did not compile | 30,000 actions against an independent formula across the 22-bit wrap, both memories against IHP's model, ten planted bugs, all caught |
| Dec 27 | Y3, the log | Claude Opus 5.6 | hs_log: time stamp, burst FIFO, freeze, shared read port. L = 4 | The RTL passed its first correct bench. The bench had four mistakes: it skipped a clock, reused a loop variable, and its readers were too slow for its own traffic, twice | 2.29 million clocks against the true history, all entries read back in order, time and memory wraps, seven planted bugs caught |
| Dec 27 | Y4, the walker | Claude Opus 5.6 | hs_walker: walks the log by itself, goes back to marks, detects lost history. Two new spec questions, Q18 and Q19 | Every failure of the first runs was in the bench or its reference, not in the RTL. More important: the first bench missed a planted bug, a late memory read kept after a jump. It passed 45 million clocks without ever making two jumps in a row on a busy log | A new traffic pattern catches it. 50 million clocks against the true history, eleven planted bugs caught, one more was harmless |
| Dec 27 | Y5, the core without STEP, WAIT, IO | Claude Opus 5.6 | hs_core: pipeline, ALU, 25 conditions, time group, falling behind, start and stop, trace port. A generator with hand-worked answers | Its walker from Y4 went to a wrong place on `back` followed by `adv`. Its design read wrong wires, with no flag, 35 ms after a freeze. Its first bench missed two of 14 planted bugs, because the restart test only ever hit one pipeline phase | Traces of 72 program sets, alone, together, stalled and next to a thread that restarts. Sleeps up to 4.3 million clocks. All 14 planted bugs caught in the end. Yosys proves that the trace port changes nothing |
| Dec 27 | Y6, STEP and WAIT | Claude Opus 5.6 | Drives, samples, checksum, re-centre, loops, WAIT with a walker that skips entries by itself. Smallest safe reply 14 clocks, MEASURED, target 18 | Next to a very busy bus its first walker fell behind for good, so memory reads are now 2 clocks per entry, not 3. A deviation from isa.md is left open as Q23 and not hidden. The bench missed two of 13 planted bugs at first: a full queue, and RUN beyond 7 | 113 hand-worked values, random programs with fields the assembler refuses, WAITs of 5 million clocks, and uart_rx, uart_autobaud and spi_ctrl with device models and random stalls. IO words were emulated |
| Dec 27 | Y7, IO, FIFOs and program memory | Claude Opus 5.6 | pull, push, ld, st and irq, eight byte FIFOs, and a way for the host into program memory that prefers free turns | Threads may fill only 3 of 4 places, so that the host never loses a byte it was told there is room for. That differs from "waits if full" and is open as Q25. The bench missed several planted bugs at first: the host always wrote at the same phase, and irq was not compared | A chain of three threads with 1,000 bytes, three writers on one FIFO, host accesses next to random programs, a pull of 3 million clocks, uart_tx decoded at the pad, 17 of 17 planted bugs |
| Dec 27 | Y8, host link and registers | Claude Opus 5.6 | hs_host: SPI target, register map, bursts, and the host's way to both memories, the FIFOs and the thread state. Fastest SCK clk / 7.2, MEASURED, as calculated | The bench missed three of 18 planted bugs at first: they need a memory that answers later than the core ever does. It also read a label that does not exist as address 0. Open: Q28, and Q17 now has a register | An SPI controller with its own time base and 10 ns of pads, more than 1,000 transfers at each of eight clock settings, CS high after every bit, the real core next to it, 18 of 18 planted bugs |
| Dec 27 | Y9, top level | Claude Opus 5.6 | The chip replaces the phase 0 design. UART, SPI and I2C from `programs/` run through the pins only, also two at once, and after a reset in the middle | Yosys found a latch in Y8's hs_host that the check in Y8 had called clean, because it looked for one of three latch types. The check is now part of the Makefile. Two of the 11 bugs planted at first changed nothing and were replaced | Icarus with IHP's memory model, X on all inputs before reset, log times compared with the pins, UART and SPI edges alone against together, 11 of 11 planted bugs. Found i2c_target.hs one clock LATE |

## Kaan

| Date | Task | Tool | What it did | What it got wrong | How we checked |
|---|---|---|---|---|---|

## Zihong

| Date | Task | Tool | What it did | What it got wrong | How we checked |
|---|---|---|---|---|---|
| Dec 27 | Z1, path to a layout | Claude Opus 5.6 | Added fast model and lint jobs, wrote docs/layout.md for the green run of 38b1640 | Our prompts, also AI-written, name LibreLane 3.1.0.dev8, but the action installs 3.1.0. Cells, area and slack are still missing: the logs need a GitHub login | Ran the commands of both jobs here: 37 tests pass, lint clean, and both fail on a planted error. The new workflow has not run on GitHub yet |
