# Interfaces between the three parts

Three people build on this file in parallel, so names, widths and folders here are fixed. To change one: open a pull request titled `SPEC:` that edits only `docs/`, and get a yes from all three.

## Who owns what

| Person | Branch | Only edits |
|---|---|---|
| Yisheng | `yisheng/rtl` | `src/*.v`, `sim_rtl/`, `docs/rtl-notes.md` |
| Kaan | `kaan/software` | `tools/`, `programs/`, `host/`, `README.md`, `docs/tutorial.md`, `docs/protocols.md` |
| Zihong | `zihong/verification` | `test/`, `formal/`, `.github/`, `info.yaml`, `src/config.json`, `src/pdn_cfg.tcl`, `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `docs/verification.md`, `docs/layout.md`, `docs/info.md` |

Shared and frozen: `docs/spec.md`, `docs/architecture.md`, `docs/isa.md`, `docs/interfaces.md`, `CLAUDE.md`.
Everyone adds lines to `docs/ai-log.md`, only at the end of their own section, so it merges cleanly.

## Pins

Pads P0 to P9 are what programs see. `ui_in[7:4]` and `uo_out[7:4]` belong to the host.

| Pin | Use | | Pin | Use |
|---|---|---|---|---|
| `uio[7:0]` | P7 to P0, two-way | | | |
| `ui_in[0]` | P8 input | | `uo_out[0]` | P8 output, high when released |
| `ui_in[1]` | P9 input | | `uo_out[1]` | P9 output, high when released |
| `ui_in[2]` | unused | | `uo_out[2]` | log is frozen |
| `ui_in[3]` | external freeze, rising edge | | `uo_out[3]` | any thread running |
| `ui_in[4]` | host SCK | | `uo_out[4]` | host MISO |
| `ui_in[5]` | host MOSI | | `uo_out[5]` | IRQ, high while any enabled bit is set |
| `ui_in[6]` | host CS, active low | | `uo_out[6]` | any fault flag set |
| `ui_in[7]` | unused | | `uo_out[7]` | 0 |

Two protocols fit at once with pads to spare: SPI on P0 to P3, I2C on P4 and P5, UART on P6 and P7.
In reset all `uio_oe` are 0, P8 and P9 outputs are 1, and no thread runs.

## Host link

SPI mode 0, most significant bit first. SCK at most `clk / 8`, so 7.5 MHz at 60 MHz (ESTIMATE until tested). CS high ends a transfer at any point.

Byte 1: `{write, space[2:0], addr[11:8]}`. Byte 2: `addr[7:0]`. For a read, byte 3 is ignored and data starts at byte 4. For a write, data starts at byte 3. Data comes in 32-bit words and the address goes up by one per word, except in space 3.

| Space | What | Words |
|---|---|---|
| 0 | registers | below |
| 1 | program memory | 512 |
| 2 | log memory, readable while frozen, writable in replay mode | 1024 |
| 3 | FIFOs: addr[1:0] = thread. Data is a stream of bytes. A write waits for nobody: check STATUS first. Writing a full FIFO or reading an empty one sets HOSTERR | |
| 4 | thread state, read only: addr = {thread[1:0], n[3:0]}, n: 0 X, 1 Y, 2 OSR, 3 ISR, 4 CNT, 5 CRC, 6 {PER, PERF}, 7 T, 8 MARK, 9 PC, 10 flags {RUN[2:0], EV[3:0], MIS, LIN, TO}, 11 GAP | |

| Addr | Register | Bits |
|---|---|---|
| 0x00 | ID, read only | 0x48534431 ("HSD1") |
| 0x01 | RUN | write: 3:0 start, 7:4 stop. read: 3:0 running |
| 0x02 | STATUS, read only | 3:0 LATE, 7:4 LOST, 11:8 ILLEGAL, 12 HOSTERR, 13 LOGDROP, 16 frozen, 23:20 output FIFO has data, 27:24 input FIFO has room |
| 0x03 | CLEAR | write 1 to clear STATUS bits 13:0 |
| 0x04 | IRQ | 3:0 from programs, 4 any fault. Write 1 to clear |
| 0x05 | IRQ_EN | 4:0 |
| 0x06 | NOW, read only | 21:0 |
| 0x07 | LOG_SEQ, read only | 10:0 number of entries written, wraps |
| 0x08 | WATCH | 9:0 pads that are logged, reset 0x3FF. A pad not watched reads 1 |
| 0x09 | LOGCTL | 0 freeze now, 1 freeze on any fault, 2 freeze on `ui_in[3]` rising, 3 replay mode |
| 0x0A | REPLAY_H | 21:0 horizon used in replay mode |
| 0x0B | REPLAY_N | 10:0 number of valid entries in replay mode |
| 0x10 + 4t | MAP | 15:0 MAP, 19:16 OD, 23:20 TRK (reset 1) |
| 0x11 + 4t | POLY | 15:0 |
| 0x12 + 4t | START | 8:0 |

Starting a thread clears its registers, its flags in space 4, its MARK, queue and FIFOs, and releases its wires. Stopping empties its queue and releases its wires. Neither changes STATUS: a LOST bit from an earlier run stays, and `jmp lost` sees it. Drivers clear STATUS before a start.

**Log word:** `{time[21:0], pins[9:0]}`.

**Replay mode:** the pads are released and ignored. The host fills log memory from address 0. A started thread begins at entry 0 with `T` = that entry's time. The horizon is REPLAY_H. Actions leave the queue at once and never raise LATE.

## RTL files and ports

| File | Module |
|---|---|
| `src/tt_um_halolb39102_hindsight.v` | top, template port list |
| `src/hs_log.v` | synchronizer, time stamp, burst FIFO, log writer |
| `src/hs_walker.v` | one thread's place in the log |
| `src/hs_core.v` | 4-stage, 4-thread core |
| `src/hs_actq.v` | one thread's action queue |
| `src/hs_pads.v` | merges the four threads onto the pads |
| `src/hs_fifo.v` | byte FIFO |
| `src/hs_host.v` | host SPI and registers |
| `src/hs_prog_mem.v`, `src/hs_log_mem.v` | memories |
| `src/hs_sram_bb.v` | black boxes for the two IHP macros |

`info.yaml` lists exactly these. Verilog-2005, one module per file, `` `default_nettype none ``. All modules use `clk` and `rst_n` (already synchronized by the top).

These ports are fixed because tests and proofs attach to them:

```verilog
module hs_fifo #(parameter W = 8, LOG2 = 2) (input clk, rst_n, flush,
    input push, input [W-1:0] din, output full, input pop, output [W-1:0] dout, output empty);
// dout is valid whenever !empty. push when full and pop when empty are ignored.

module hs_actq (input clk, rst_n, flush, replay, input [21:0] now,
    input push, input [21:0] t, input [9:0] act, output full,
    output late,                      // high for one clock when an action leaves after its time
    // To change the pad on edge T, val and oe change on edge T - 1: hs_actq compares the head with now + 1, and hs_pads
    // adds the last register. now is the NOW count itself, in every module (docs/isa.md, "Clock edge k").
    output reg [3:0] val, oe);        // this thread's four wires
// act = {b_en, b_oe, b_val, b_wire[1:0], a_en, a_oe, a_val, a_wire[1:0]}
// Open drain is applied before the queue: driving 1 on an open-drain wire arrives as oe = 0.

module hs_prog_mem #(parameter SRAM = 1) (input clk, en, we, input [8:0] addr, input [31:0] din, output [31:0] dout);
module hs_log_mem  #(parameter SRAM = 1) (input clk, en, we, input [9:0] addr, input [31:0] din, output [31:0] dout);
// Read data is valid one clock after en. SRAM = 0 builds the same memory from flip-flops, for simulation and FPGA.
```

## Trace port, for lockstep

With `HS_TRACE` defined, `hs_core` has these outputs. One finished instruction per clock at most:

`tr_valid`, `tr_tid[1:0]`, `tr_pc[8:0]`, `tr_ir[31:0]`, `tr_T[25:0]`, `tr_X`, `tr_Y`, `tr_OSR`, `tr_ISR`, `tr_CRC` [15:0], `tr_CNT[7:0]`, `tr_PER[19:0]`, `tr_to`, `tr_lin`, `tr_mis`, `tr_ev[3:0]`

`halt` counts as a finished instruction. An illegal word does not. All values are after the instruction. The model gives the same fields through `Chip.on_retire`. Compare the sequence of instructions per thread, **not** the clock on which they finish: the promise says that clock is free. Stop comparing a thread once its LOST or LATE bit is up in either one, because these may come at slightly different moments.

With `HS_TRACE` defined, `hs_core` also has the input `stall_req`. While it is 1, no instruction may finish. Tests and proofs drive it to show that results do not change.

## Merges

We merge when prompts are finished, not on dates. Each merge waits for one named prompt from each person, because the next prompts need what those produced.

| Merge | When these are done | What must work on `main` afterwards | What it unlocks |
|---|---|---|---|
| 1, the spec | Y1, K1, Z1 | Open spec questions are answered in `docs/`. Phase 0 is green | Y2, K2 and everything after |
| 2, the parts | Y4, K3, Z3 | Yisheng's small blocks pass their own tests. The model is complete. The judges work | Z4 (needs the model), Z7 (needs the blocks) |
| 3, the first chip | Y9, K6, Z4 | UART, SPI and I2C run on the RTL in Zihong's test bench. Then tag `isa-freeze` | Z5, Z6, Z8, Z9, K9 |
| 4, the final chip | Y11 job 1, K9, Z10 | All tests pass on the RTL and no known bug is open | Z11, which hardens it and tags `rtl-freeze` |
| 5, the write-up | K11, Z12 | R1 to R11 in `docs/spec.md` all have links | Submission |

- **Order:** Yisheng, then Kaan, then Zihong. Each is a pull request that another person reads.
- **Done** means that the prompt's own "Done when" line is met and the output was shown.
- **Waiting?** Go on with your next prompt if nothing it needs is missing. The last column says what is blocked.
- **One person is stuck** and the other two have been waiting for a day: merge the two finished parts, and help the third.
- After merge 3, a bug fix goes to `main` as soon as it passes. It does not wait for the next merge.
- The dates in the prompt files show whether we are on time. They do not trigger a merge. Only the deadline is fixed: submit on Jan 17.
