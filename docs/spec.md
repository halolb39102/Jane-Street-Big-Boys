# Project spec

What we are building, for whom, and what counts as done. The design is in [architecture.md](architecture.md), the instruction set in [isa.md](isa.md), and the borders between our parts in [interfaces.md](interfaces.md).

## Product

**Hindsight** is a reprogrammable protocol chip for people who debug and reverse-engineer hardware. It records every pin change with its time, and protocol programs run on that recording. A program can go back and read the same bits again after it has learned something.

Entry for the [Jane Street Protocol Emulator ASIC Competition](https://blog.janestreet.com/protocol-emulator-asic-competition/).

| | |
|---|---|
| Team | Yisheng Yao (chip), Kaan Malaxa (software), Zihong (verification and layout) |
| Repository | github.com/halolb39102/Jane-Street-Big-Boys |
| Top module | `tt_um_halolb39102_hindsight` |
| Language | Verilog-2005 |
| FPGA board | none |
| Clock | 60 MHz. Phase 0 uses the template's 50 MHz |

## How entries are judged

No fixed weights. When two choices conflict, use this order:
1. Flexibility: can the chip run protocols nobody planned for?
2. The write-up: easy to read, and clear about what is new.
3. Protocols shown, unusual features, design quality, verification.

About four designs are made, chosen for novelty.

## Hard requirements

| # | Requirement | Owner |
|---|---|---|
| R1 | Submitted by Jan 18, 2027, 11:59 pm Anywhere on Earth (Jan 19, 6:59 am Eastern). We aim for Jan 17 | Yisheng |
| R2 | Public open-source repo with RTL and tests | all |
| R3 | GDS and precheck pass in the Tiny Tapeout flow | Zihong |
| R4 | Process `ihp-sg13cmos5l`, never `ihp-sg13g2`. At most 8x4 tiles | Zihong |
| R5 | Architecture and instruction-set documents | Yisheng |
| R6 | Assembler, and example programs for every protocol we claim | Kaan |
| R7 | Verification write-up, including how AI was used | Zihong, Kaan |
| R8 | Gate-level simulation of load-and-run for UART, SPI and I2C | Zihong |
| R9 | Program reloads at any time: the chip loses its state when deselected | Yisheng |
| R10 | Known state from `rst_n`. All pins are inputs in reset | Yisheng |
| R11 | Open-drain wires are never driven high | Yisheng, proved by Zihong |

## Protocols

| Level | Protocols |
|---|---|
| Must | UART TX and RX (115200 and others), SPI controller modes 0 to 3, I2C controller at 100 and 400 kHz with ACK, NACK, clock stretching and repeated start |
| Must, shows the idea | Unknown baud rate with the first byte kept, burst faster than the program, freeze and replay of a fault |
| Should | SPI target, I2C target, 10 Mbit/s Manchester receive, two protocols at once |
| Drawn by lot after the freeze | Two protocols, written with no RTL change |
| If time is left | CAN receive, low-speed USB receive, 1-Wire, SWD, JTAG |

## Rules of the flow

- Start from the template's `main`. LibreLane 3.1.0.dev8 or newer. Use `PDN_*` names.
- Routing stops at Metal4. TopMetal1 belongs to the shuttle.
- SRAM: follow `TinyTapeout/ttihp-cmos5l-sram-example`, including `ExtendPowerStripes`. Never edit only the LEF. After each run check that LVS matches and that the IR-drop report shows all power shapes connected.
- Magic DRC errors inside the SRAM are expected. Precheck uses KLayout.
- 60 MHz means a 16.67 ns period.
- If a run passes the 6-hour limit, harden locally and use Tiny Tapeout's custom GDS action.

## If time runs short

Cut in this order: extra protocols, replay mode, then two of the four threads. Never cut verification or the write-up.

| Date | If | Then |
|---|---|---|
| Jan 3 | the SRAM trial fails LVS, IR drop or precheck | use 256x32 macros or a 64-entry flip-flop log, and say so |
| Jan 3 | the layout misses 60 MHz badly | add a pipeline register first, then drop to 50 MHz and redo the timing tables |
| Jan 6 | I2C does not pass | no fourth protocol until it does |
| Jan 13 | no green 8x4 run | submit the last green commit |

## Phase 0

The design in `src/` today is a fixed UART transmitter, only to prove the path to a layout. Checked: lint clean, 2 of 2 tests on RTL, and on GitHub the jobs `gds`, `precheck` and `gl_test` passed on commit 9cfc855 ([run](https://github.com/halolb39102/Jane-Street-Big-Boys/actions/runs/52054404989)).
