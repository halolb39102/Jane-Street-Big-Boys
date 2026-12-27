# RTL notes

Working notes for the Verilog in `src/`. Written before any RTL exists (prompt Y1), from `docs/isa.md`, `docs/interfaces.md` and `docs/architecture.md`. The reference model `ideal.py` was not opened.

All cycle counts and flip-flop counts here are ESTIMATE, by arithmetic on a design that is not built. "isa:33" means line 33 of `docs/isa.md`.

**The team must answer 15 questions before merge 1.** They are in [section 4](#4-questions-for-the-team). Q1 to Q5 matter most: Q1 makes our own `uart_tx.hs` raise a false LOST, and Q3 is needed for the first block of Y2.

## Clock convention used on this page

- Cycle `c` is the clock period in which the NOW register holds `c`.
- Edge `c` is the rising edge that **ends** cycle `c`, where NOW goes from `c` to `c + 1`.

The documents do not define this. See Q3.

## 1. From pad to program, and back

**In.** A pad changes. Flip-flop `s1` catches it at edge `t`, and `t` is the time the entry will carry. `s2` follows at edge `t+1`. In cycle `t+2`, `s2` (after WATCH) is compared with `last_pins`. They differ, so `{NOW - 2, pins}` goes into the burst FIFO at edge `t+2`. In cycle `t+3` the FIFO head is written to the log SRAM and also shown to the walkers. A walker that stands at the end of the log catches it in `next_time` and `next_pins` at edge `t+3`. From cycle `t+4` the core can see it.

The waiting thread has been retrying its WAIT once every four clocks. On its next turn, stage S2 sees that `next` matches. S3 writes `T = t`, EV, GAP, TO and PC together, and the walker moves `next` into `cur`.

**Out.** The next instruction, a STEP, computes `T + advance` in S2. In S3 it pushes `{time, action}` into the thread's action queue and updates the `driven` bits. The queue compares its head with NOW. One edge before the action is due, it changes `val` and `oe`. `hs_pads` merges the four threads, and its output registers `pad_out` and `pad_oe` change at edge `T`. Those drive the pads directly.

So an input passes `s1`, `s2`, FIFO, `next`, `T`. An output passes a queue slot, `val`/`oe`, `pad_out`/`pad_oe`.

## 2. The pipeline

| Stage | Cycle | Reads | Computes | Written at the closing edge |
|---|---|---|---|---|
| S0 | `c`, with `c[1:0] = i` | PC of thread `i` | program memory address | SRAM starts the read |
| S1 | `c+1` | SRAM output, registers of thread `i` | operand selection | IR and operands, into the S2 registers |
| S2 | `c+2` | S2 registers, walker `i`, queue full, FIFO full/empty, H | new T, ALU, conditions, one signal `go` | results and `go`, into the S3 registers |
| S3 | `c+3` | S3 registers | write enables = `go` | all state of thread `i`, queue push, FIFO push/pop. Or nothing |

**Is an instruction finished before the next one reads?** Thread `i` writes at edge `c+3`, so new values are visible from cycle `c+4`. Its next instruction reads PC in S0, cycle `c+4`, and the other registers in S1, cycle `c+5`. Both see the new values. PC has no cycle to spare, the other registers have one.

| Cycle | c | c+1 | c+2 | c+3 | c+4 | c+5 |
|---|---|---|---|---|---|---|
| thread i | S0 | S1 | S2 | S3, writes | S0, reads new PC | S1, reads new registers |
| thread i+1 | | S0 | S1 | S2 | S3 | S0 |

This argument covers a thread's own registers only. Three things cross between threads, and "one thread per stage" does not protect them: another thread's mark (Q7), a FIFO shared by two writers (Y7), and `st` into another thread's code.

**Two checks in S2 use state that can change before S3.**
- Queue full: only this thread pushes to its queue, so "not full" stays true.
- An input FIFO has other writers (host, `push tN`). The full check and the push must agree on one owner. This is for Y7.

## 3. Reading the instruction set line by line

### The nine cases from the prompt

| Case | Line that settles it | Result |
|---|---|---|
| STEP that waits | isa:58 "When waiting, step 1 is undone." isa:33 "An instruction that cannot finish changes nothing" | Settled. T, OSR, ISR, CRC, RUN, CNT, LIN, MIS, `driven` and PC all stay. See trap A |
| STEP that drives and samples, horizon not there | isa:58 puts both checks before step 3, isa:59 "Put the drives in the queue" | Settled: nothing is queued until both checks pass, so nothing is queued twice. But the result is always LATE: **Q2** |
| Event and escape in the same entry | isa:86 "a change on an escape wire comes first, or in the same entry" | Settled. Escape wins, nothing is sampled |
| Event exactly at T + timeout | isa:85 "(an event exactly there counts)" | Settled. The event wins. A timeout may be declared only once H >= T + timeout |
| WAIT high or low, already true | isa:83 "finish at once if already true at `T` (T does not move, EV = 0)" | Partly. GAP, TO and the sample are not mentioned: **Q8** |
| trk, last edge older than PER | isa:62 "if AGE < PER" | Settled. T does not change. AGE = PER does not re-centre either. How sixteenths count: **Q11** |
| BACK, entry overwritten | isa:121 "If the entry is gone or older than 2^20 clocks: LOST, T stays" | Settled for T. What the thread reads afterwards is not: **Q4** |
| Compare near the wrap | isa:27 "All time comparisons are signed and wrap" | Settled. Example below |
| PER/2 with odd sixteenths | none | **Q15**. We propose rounding down |

**Wrap example**, with H = NOW - 4 and a thread that samples at T = NOW + 4:

| NOW | H | T | H - T, signed | Signed: ready? | Unsigned `H >= T` |
|---|---|---|---|---|---|
| 0x3FFFFE | 0x3FFFFA | 0x000002 | -8 | no, right | yes, **wrong** |
| 0x000005 | 0x000001 | 0x000002 | -1 | no, right | no |
| 0x000006 | 0x000002 | 0x000002 | 0 | yes, right | yes |

In Verilog: subtract in 22 bits, then test bit 21 of the difference. Never write `<` on two times.

### Other lines where two engineers could differ

| Line | What is open | Question |
|---|---|---|
| isa:23 | what a wire's last change is before any change was seen | Q5 |
| isa:28, 29 | which NOW belongs to edge `t`; what an action does with sixteenths of T | Q3 |
| isa:32 | LOST on threads that do not read the log; the instruction after a long `pull` | Q1 |
| isa:32 against isa:33 | a waiting `pull` changes T, though "cannot finish changes nothing" | Q6 |
| isa:35 | width and saturation of AGE | Q5 |
| isa:54 | drive value 5 when drive A is nothing or release; value 6 on a wire never driven | Q10 |
| isa:59 | A and B name the same wire | Q10 |
| isa:60 | MIS on a wire this thread never drove | Q10 |
| isa:61 | chk when the drive is a CRC bit | Q9 |
| isa:84 to 86 | EV, GAP, TO on each way out of a WAIT | Q8 |
| isa:110, 121, 142 and all tables | unused codes | Q12 |
| isa:121 | another thread's mark | Q7 |
| isa:142 | what `halt` does to actions still in the queue | Q13 |

### Settled by the text, but easy to build wrong

These need no decision. They are the traps I would expect in review.

- **A. The walker needs the new T while the program still has the old one.** A STEP with an advance waits at the old T, but the walker can only become ready if it walks to the new one. The core must hand it the requested time. This is safe, because the thread will retry the same instruction with the same operands.
- **B. A long WAIT breaks the "2^19 ahead" check.** T stays put during a WAIT. After 2^21 + 2^19/2 clocks, T - NOW has wrapped to +1,835,008 and the thread looks far ahead of NOW, so it would stall. The bad window is 1,572,864 clocks, or 26 ms, in every 70 ms. A UART receiver on a quiet line hits it. The check must be skipped once a WAIT has begun. That costs one flip-flop per thread.
- **C. trk can move T backwards past other entries.** PER = 100, W0 changes at 1000, W1 at 1070, and a STEP lands on T = 1080. AGE is 80, so T becomes 1050. The walker stands on the W1 entry at 1070 and would never cover 1050 again: the thread hangs. The walker must remember the position of the last TRK entry and return to it (11 bits per thread, and a memory read).
- **D. `mark` does not read a wire, so it must not wait for the horizon.** `spi_ctrl.hs` marks a time about 40 clocks ahead. If `mark` waited, the drives after it would all be LATE. So a mark saves the walker's present position, which is at or before the marked time, and `back` walks forward from there.
- **E. Counting idle entries does not age a mark.** Prompt Y4 suggests it. Let a pad change every 500,000 clocks: that is under 2^19, so no idle entry is ever written. After 4,500,000 clocks a mark looks 305,696 clocks old and passes as alive. Instead, compare NOW - MARK with 2^20 for one mark per clock, in turn, and keep a sticky "dead" bit. Each mark is checked every 4 clocks, and the signed difference stays correct for 2^20 clocks after the limit, so it cannot be missed.
- **F. The time of the last TRK change is ambiguous after 2^22 clocks (70 ms).** An edge 2^22 + 50 clocks later would give GAP = 50, where isa:17 wants 65,535. The walker needs a sticky "older than 16 bits" bit, set as it passes entries. Entries are never more than about 2^19 clocks apart, so it sees every case.
- **G. RUN needs the value of its bits.** `run n` asks if "the bits were 1" (isa:96). LIN is not the same bit when the thread transmits without sampling. One more flip-flop per thread.
- **H. A thread sees its own drive one clock later at best.** The pad changes at edge T, so `s1` can catch it at T + 1. A sample at the same T reads the old wire and sets MIS.
- **I. CNT = 0 before a loop or `decnz` gives 255 and jumps.** That is 256 rounds. `!decnz` still counts down.
- **J. `loop` with distance 0 jumps to itself.** `uart_rx.hs` relies on it.

## 4. Questions for the team

Each has a proposal. None is decided. Kaan's model and this RTL must get the same answers.

### Must be answered first

**Q1. When exactly is LOST raised?** isa:32 raises it on any instruction more than 2^20 clocks behind NOW. This hits threads that never look at the log.
- *Example 1.* `uart_tx.hs` waits in `pull` until NOW = 3,000,000. T is moved up to 1,951,424. Its next instruction runs at NOW = 3,000,004 and is 1,048,580 behind, 4 more than allowed: LOST. That instruction is the `sync` meant to repair T.
- *Example 2.* The same thread waits in `pull` while SPI runs at 7.5 MHz on other pads. SCK makes 15 million entries per second, so the 1,024 entries are overwritten in 68 us and the thread's place is gone. One UART byte takes 87 us. "Two protocols at once" would raise LOST nearly every time.
- *Proposal.* LOST is raised only by an instruction that needs the log: a sample, `trk`, `pin0-3`, `agelt`, reading AGE, WAIT, and `back`. It is raised if T is more than 2^20 behind (not for WAIT) or the entry is gone. `sync` gives the thread a fresh place at the end of the log. This fits the promise: "Losing log entries that a thread **still needs** raises LOST."

**Q2. Is a STEP that both drives and samples allowed?** The sample needs H >= T, so the drive is queued at least 4 clocks after its time. By isa:29 it is always LATE.
- *Example.* `step adv=8 a=W0:1 in=W2` with T = 1000 after the advance. The earliest check that passes is at NOW = 1004. The wire was due to change at 1000. The same holds for a drive with `trk`.
- The assembler accepts it today. None of our 8 programs uses it.
- *Proposal.* Keep the ISA as written and make the assembler refuse it. Two STEPs do the job: `step adv=8 a=W0:1`, then `step in=W2`. The other way is to queue the drive first and remember that it is done. That saves one instruction, but breaks "an instruction that cannot finish changes nothing", which the whole core rests on.

**Q3. Which NOW is "clock edge T", and what happens to the sixteenths?** Zihong's tests connect directly to `hs_actq` and its `now` input, so one clock of disagreement fails all of them.
- *Example.* An action with t = 100. If edge 100 is the one where NOW goes from 100 to 101, `val` must change one edge earlier, when `now` reads 99, so `hs_actq` compares `t` with `now + 1`. If edge 100 is the one where NOW becomes 100, it compares with `now + 2`.
- *Proposal.* Edge `k` is the edge that ends the cycle in which NOW = k. Then `hs_actq` compares with `now + 1`, and the log stamps `NOW - 2`.
- *Sixteenths.* T = 1000 15/16. Does the pad change at 1000 or 1001? *Proposal:* sixteenths are dropped, so 1000. Reading a wire at T also uses the whole part.

**Q4. What does a thread read after LOST?** isa:33 would make a sample wait for ever, because its entry never returns. But isa:104 has a `lost` condition, so programs are meant to go on and test it.
- *Example.* `step in=W0`, then `jmp lost fix`. If the STEP hangs, the jump is never reached.
- *Proposal.* The instruction raises LOST and finishes. The walker moves to the newest entry and reads that. The value may be wrong, and the flag says so.

**Q5. What are AGE and GAP when no TRK change is known, and how wide is AGE?**
- *Example 1.* A thread starts and runs `mov X, AGE` before any edge. "Time from the last change" has no answer.
- *Example 2.* The last edge was 65,540 clocks ago. Cut to 16 bits, AGE is 4, and `agelt 10` is true. GAP saturates by isa:17. AGE is not said to.
- *Proposal.* AGE saturates at 65,535 like GAP. After a start, both read 65,535 and `trk` does nothing until a TRK change is seen. If the thread lost its place (Q1) and has seen no TRK change since, reading AGE or GAP or using `trk` raises LOST.

### Needed before the core (Y5, Y6)

**Q6. A `pull` or `push` that moves T breaks the promise without a flag.** T becomes NOW - 2^20, which depends on when the turn came.
- *Example.* The byte arrives at NOW = 3,000,000 or, after one stall, is taken at 3,000,004. T is 1,951,424 or 1,951,428. A sample straight after that reads a different moment, and no flag is up.
- *Proposal.* Say in isa.md that a `pull` or `push` that waited past 2^20 clocks acts like a `sync`. State that isa:33 has this one exception, and that the sixteenths become 0.

**Q7. `back n`, to another thread's mark.** Three gaps:
- *A race.* Thread 1 runs `back 0` near the moment thread 0 runs `mark`. A stall of one turn decides whether it gets the old or the new mark. This breaks the promise, and it is missing from the list at architecture.md:51. *Proposal:* the assembler marks `back n` like `txempty`. Programs send a byte with `push tN` first.
- *Never marked.* MARK starts at 0, so `back` would jump to time 0. *Proposal:* LOST, T stays.
- *Different TRK wires.* Thread 0 tracks P0, thread 1 tracks P3. After thread 1 runs `back 0`, whose last edge does AGE use? *Proposal:* the marking thread's, until thread 1 passes a change of its own TRK wires. The mark stores that time.

**Q8. Which flags does each way out of a WAIT set?** Blank cells are not in the text.

| Way out | T | EV | GAP | TO | sample |
|---|---|---|---|---|---|
| Event | event | set | set | 0 | yes |
| High/low already true | stays | 0 | | | |
| Timeout | T + timeout | | | 1 | |
| Escape | event | set | set | | no |

- *Example.* A WAIT times out, so TO = 1. The next WAIT leaves by its escape. Does `jmp to` still jump?
- *Proposal.* What the text does not list does not change, with two exceptions: "already true" sets TO = 0 and does sample if asked, and an escape sets TO = 0. A timeout does not sample.

**Q9. Does `chk` advance the CRC while the CRC itself is sent?** isa:61 feeds "the driven OSR bit". A drive of value 7 is not an OSR bit.
- *Example.* CRC = 0xA000. `step adv=per a=W0:crc chk loop=...` should send 1, 0, 1. If nothing is fed, it sends 1, 1, 1, and every bit needs an extra `shl CRC, 1`.
- *Proposal.* With value 7 and no sample, the driven CRC bit is fed. Then f = 0 and the CRC shifts left by one, so the next bit is ready and one STEP can send it all.

**Q10. Corner cases of the drives.**
- *Value 5, "opposite of drive A".* If A is release or nothing, what is its opposite? *Proposal:* a released wire counts as 1, so the opposite is low. If A is nothing, B does nothing. Value 5 on drive A does nothing. The opposite is taken before open drain is applied.
- *Same wire twice.* `step a=W0:0 b=W0:1`. *Proposal:* B wins. The assembler refuses it.
- *MIS on a wire never driven.* A new thread samples W0 = 0. Is MIS 0 or 1? Prompt Y6 says 0, isa.md is silent. *Proposal:* 0. It costs 4 flip-flops per thread. After a release, the wire counts as driven to 1, so a target that pulls it low sets MIS.
- *NRZI on a wire never driven.* *Proposal:* it starts from 1.

**Q11. Does "AGE < PER" count sixteenths?**
- *Example.* PER = 520 13/16 and T is 520 5/16 after the edge. With sixteenths, T is re-centred. With whole clocks, 520 < 520 is false and it is not.
- *Proposal.* Count sixteenths on both sides.

**Q12. What do unused codes do?** Only group 7 is defined as illegal. Open: WAIT modes 5 to 7, conditions 25 to 31, ALU destination 7 and sources 10 to 15, TIME, IO and CTL functions above the listed ones.
- *Example.* The word 0x59000000 has condition 25. Does it jump? Random programs in the lockstep test will hit this.
- *Proposal.* All of them halt the thread and raise ILLEGAL, like group 7. The assembler never makes them.

**Q13. What happens to queued actions on `halt`, and to STATUS on a start?**
- *Example 1.* `i2c_ctrl.hs` ends with a release of both wires, `irq 2`, `halt`. If `halt` empties the queue, the bus may never be released. *Proposal:* after `halt` or ILLEGAL the queue still runs out and the wires keep their last value. Only a stop from the host releases them at once.
- *Example 2.* LOST is set, and the host restarts the thread. Does `jmp lost` jump at once? *Proposal:* yes. "Starting a thread clears its flags" means the thread's own flags. STATUS changes only through CLEAR.

### Quick to confirm

**Q14. May LOST come early for a mark?** A mark may have saved an earlier entry than the one that covers it (trap D). That entry can be overwritten first, so `back` reports LOST although the needed entry still exists. *Example:* the walker is 3 entries behind when `mark` runs, so LOST can come 3 entries early. *Proposal:* allowed. The promise only covers runs with no flag. The lockstep test must stop comparing a thread at LOST.

**Q15. Small ones.**
- PER/2 rounds down to a sixteenth: 520 13/16 gives 260 6/16. Used for `adv=half` and for trk.
- `push lsb x`: x wins.
- `sync n`: n has 16 bits, as in the assembler. If T is later, its sixteenths stay. If NOW + n is later, they become 0.

## 5. Flip-flops

| Block | Flip-flops | How |
|---|---|---|
| Core, thread registers | 728 | 4 x 182: PC 9, T 26, X Y OSR ISR 64, CNT 8, PER 20, CRC 16, GAP 16, flags 10, RUN value 1, driven 4, ever driven 4, running 1, WAIT begun 1, T too old 1, GAP unknown 1 |
| Marks | 288 | 4 x 72: T 26, alive 1, position 11, last TRK time 22, old 1, last TRK position 11 |
| Core, pipeline registers | 300 | about 150 after S1 and 150 after S2. The least certain line |
| Walkers | 460 | 4 x 115: current entry 43, next entry 33, last TRK time 22, position 11, status 6 |
| Action queues | 564 | 4 x 141: 4 x 32, pointers 5, val and oe 8 |
| Byte FIFOs | 296 | 8 x 37 |
| Log, without burst FIFO | 111 | s1, s2 and last pins 30, NOW 22, idle count 19, position 11, frozen H 22, control 7 |
| Log, burst FIFO | 263 | 8 x 32, pointers 7 |
| Host, thread settings | 196 | 4 x 49: MAP 16, OD 4, TRK 4, POLY 16, START 9 |
| Host, other registers | 71 | WATCH, LOGCTL, REPLAY, STATUS, IRQ |
| Host, SPI | 96 | synchronizers, counters, 32 bits in, 32 bits out |
| Pads and reset | 22 | |
| **Total** | **3,395** | **24.7% above the sketch's 2,722** |

**Why more than 20% above.** The sketch is not in the repo, so a block-by-block comparison is not possible. What can be said:
- 136 come from this review: last TRK position in walker and mark (trap C), sticky age bits (traps B and F), RUN value, "ever driven", and status bits for Q1 and Q5.
- The other 537 cannot be assigned. The likely places are the pipeline registers, the burst FIFO, and the saved state in the marks.

**A cheap way back under 20%.** With writes always winning, at most one entry arrives and one leaves per clock, so the burst FIFO never holds more than one. Eight places are not needed. Two would do, which saves 192 flip-flops and gives 3,203, or 17.7% above. Y3 should prove this before cutting it.

## 6. Latency budget

From a pad caught at edge `t` to the earliest pad change it can cause, with `wait rise W0` followed by `step adv=N a=W1:1`:

| Edge or cycle | What happens | Clocks |
|---|---|---|
| edge t | `s1` catches the pad | 0 |
| edge t+1 | `s2` | 1 |
| edge t+2 | compared, into the FIFO | 1 |
| edge t+3 | FIFO head to SRAM and to the walker's `next` | 1 |
| cycle t+4 to t+7 | the WAIT's S2 sees it. Depends on the thread's turn | 1 to 4 |
| edge t+5 to t+8 | S3 writes T | (in the next line) |
| edge t+9 to t+12 | S3 of the STEP pushes the action | 5 |
| one edge later | `val` and `oe` change | 1 |
| **edge t+11 to t+14** | **pad output changes** | 1 |

| S2 of the WAIT falls on cycle | t+4 | t+5 | t+6 | t+7 |
|---|---|---|---|---|
| Smallest N without LATE | 11 | 12 | 13 | 14 |

**The worst case is N = 14, against the 18 the programs assume.** Four clocks are spare. This also gives the horizon: in cycle `c` everything up to `c - 4` is visible, so **H = NOW - 4**. The model uses 5, which is allowed, because L changes only when things finish.

**When it is worse:**
- *Another pad changed just before.* `next` is then taken, and the new entry must come from the SRAM. That adds about 2 clocks, plus 1 for each other walker reading and 1 for each clock in which the log is being written. The four spare clocks cover the usual case, but not a wide busy bus.
- *An extra register* between walker and core, if timing needs one: 1 clock, so N = 15.

**Ways to save clocks:**

| Change | Saves | Cost |
|---|---|---|
| Send the comparison result straight to the walkers and the SRAM, without the FIFO | 1 | The comparison is added to the SRAM's setup time. Also removes the FIFO's 263 flip-flops |
| An action that is due goes past an empty queue | 1 | one more time comparison per thread, and a longer path out of S3 |
| Push at the end of S2 | 1 | makes the longest path longer (new T, horizon, `go`, queue). Not advised |
| Drop `s2` | 1 | unsafe: metastability. No |

I would build none of these now. The first is worth another look in Y10, since it also saves area.

## 7. Built so far

Run everything with `make -C sim_rtl -j4`. `sim_rtl/mutate.sh` plants one bug in a copy of the sources and expects the bench to fail.

### Y2: FIFO, action queue, pads, memories

What other blocks must know. The document does not say these things, so tell me if one is unwelcome:
- `late` of `hs_actq` is a register. It is high in the clock period in which `val` and `oe` first show the late action.
- **The core must not push the time of a thread that is too old.** The queue compares signed 22-bit times. T = NOW - 3,000,000 looks like NOW + 1,194,304, so the action would wait 20 ms and raise nothing. isa.md wants LATE and at once. For such a thread the core pushes `now` as the time. That is always late, because the earliest time that is still possible is the push edge + 2.
- A released pad keeps its old value and the value is 0 after reset, so an open-drain pad never has value 1 (unless another thread drove it high before). Tests should look at `uio_out` only where `uio_oe` is 1.
- `hs_pads` ports are not in interfaces.md: `val[15:0]`, `oe[15:0]` with thread 0 in the low four bits, `map[63:0]`, `pad_out[9:0]`, `pad_oe[9:0]`.
- Since Y9 all blocks are under the top, and `verilator --lint-only -Wall src/*.v` is clean without `-Wno-MULTITOP`.

### Y3: the log

- **H = NOW - 4, so L = 4. MEASURED** in `sim_rtl/tb_log.v`: over 2.29 million clocks no change at or before H was missing from the memory, and a change at H + 1 was missing 209,738 times. L = 3 would be wrong.
- **LOGDROP cannot come from the burst FIFO.** It gets at most one entry per clock and gives one away in every clock in which it is not empty, because writes win over reads. MEASURED: it never held more than 1. It has 8 places as planned. `FIFO_LOG2 = 1` would save 192 flip-flops (ESTIMATE, 6 x 32), a candidate for Y10.
- The first entry is written in the fourth clock after reset, with NOW = 0 as its time. The host needs far longer than that to start a thread.
- `hs_log` drives the memory's port but does not contain the memory. The host's access to log memory and replay mode are not built yet. They come with Y8 and Y11.
- After a freeze has begun, H goes on for one clock to the last edge that was compared, and stays there.

**Q17, for the team: what happens when a freeze ends?** interfaces.md does not say that it can end, or how. Example: freeze at NOW = 1000, end at NOW = 9000. W0 was high for clocks 3000 to 5000. Nothing in the log shows it, and a thread that samples at T = 4000 reads a wrong 0 with no flag of its own. What I built: the log writes an entry with the pins as they are at the end, goes on, and raises LOGDROP, because changes may be missing. It never happens unless the host clears the freeze. If the freeze should last until reset, one line changes. To settle before Y8. LOGDROP is also a fault, so with "freeze on any fault" switched on the log freezes again at once: the host must switch that off first.

### Y4: the walker

What the core (Y5, Y6) must do:
- **S2 asks, S3 commands.** In S2 the core gives `q`, the time it wants to read, and `ask`, for every instruction whose T moves. The walker then goes there by itself, also while the instruction waits. **A WAIT must not set `ask`**: its search goes past T, and `q` = T + timeout is only a question (`covers`).
- `settled` = the wires at `q` are final. `n_ok` = `next` is the next entry after T, or after the last `take`. A WAIT needs no horizon compare for its event: an entry that can be seen is always at or before H. A timeout needs `covers`, or a `next` later than T + timeout.
- `renew` (start, LOST, a `sync` that repairs) takes the entry and number that S2 read from `hs_log`. S3 must not read them again: a newer entry may have arrived in between, and then T and the place would not match.
- `back` reads the time of the mark in S3, on the same clock as the walker reads the rest. In S2 it may still see the old mark if the other thread is just setting a new one.
- AGE and GAP are 65,535 if `!trk_known` or `trk_old`, or if the difference is above 16 bits. `trk_gap` means that reading them raises LOST.
- "Too old" and the limit of 2^19 ahead are the core's work. The walker's comparisons are only right inside those limits.

**What it costs, MEASURED** in `sim_rtl/tb_walk50.v`: after one question the walker crosses 50 edges with 49 reads in 148 clocks and uses no turn of the core. An entry caught on edge t is visible to the core in clock period t + 4, with no read.

**A STEP that crosses an edge needs two turns, not one** (ESTIMATE, from the design: the core has not been built). The first turn tells the walker where to go, and the entry after the edge comes 3 clocks later. A STEP that crosses nothing needs one. This only costs time, but it is time that the model does not count. Example: the Manchester loop needs 12 clocks per bit in the model, and about 14 here if every second bit has an edge between two samples. The log then fills sooner. A third entry per walker would bring it back to one turn, for about 130 flip-flops in all. Decide after Y6 has measured it.

**Trap C is real.** In the bench, 1,442 of 19,852 re-centres (parts 0 to 3 and 5) moved T back over an entry. The walker then reads the TRK entry again.

**Q18, for the team: does a mark grow old while the log is frozen?** isa.md exempts a thread's T from the age limit while the log is frozen or in replay, but says nothing about marks. Example: mark at 900, freeze at 1000, `back` at NOW = 2,000,000. The entry is still there. I propose the same exemption for marks. In replay it must be so, because NOW has nothing to do with the recorded times. The input `no_age` of the walker does it, and nothing drives it yet.

**Q19, for the team: which TRK wires count after `back n` to a mark in the future?** The mark carries the last TRK change at the place where the walker stood. If the marked T was ahead of that place, the jumping thread walks the rest with its own TRK wires. So AGE can depend on how far the other walker had come. `back n` already counts as breaking the promise, so I propose to leave it and say so in isa.md.

**LOST after `back` to a mark that was set far ahead.** The mark keeps the place from the moment it was set (trap D). If 1,024 entries arrive before its T, the place is gone, although the entry that covers T is still there. isa.md allows LOST to come early "a few entries". Here it can be up to about 1,000. Marks about 40 clocks ahead, as in `spi_ctrl.hs`, lose at most about 40.

### Y5: the core without STEP, WAIT and IO

STEP, WAIT and IO words wait for ever until Y6 and Y7 build them. Their illegal forms already halt the thread. `hs_core` contains the four walkers. Its ports are not in interfaces.md.

**One signal.** S2 forms `go` from every reason to wait. S3 has `fire` = `go`, minus three things that can still happen in between: a start or a stop, a mark that died after S2 looked at it, and `stall_req`. `fire` gates every write. Only three bits per thread are written without it, because they are about time and not about the instruction: `behind`, `too_old`, `past`.

**T against NOW needs memory, not only a subtraction.** Two cases read wrong when only 22-bit differences are used:
- A thread that slept in a `pull` for 3,000,000 clocks looks 1,194,304 clocks ahead, and the limit of 2^19 would stop it. `behind` remembers which it is.
- With the log frozen, the horizon stands still. After 2^21 clocks (35 ms) a T that is past it looks as if it were before it, and the walker calls it settled. That was a wrong read with no flag. `past` remembers it. Y6 must use the core's `settled`, not the walker's, and must treat `covers` for a timeout the same way.

**A start** acts on all its threads in one clock, so they get the same T and the same place. It uses the S3 bus to the walkers, so the instruction that is in S3 then is tried again.

**Bugs found while building this:**

| Bug | Found by | Why the earlier tests missed it |
|---|---|---|
| `hs_walker`: `recentre` right after a `jump` compared the new T with the entry from before the jump, and went to a wrong place | random programs, `back` followed by `adv` | the Y4 bench only gave `recentre` after a settled answer |
| Wrong read past a long frozen horizon, see above | the directed test "frozen for 3000000" | the Y4 bench never froze the log |

Prompt Y5 lists the trace test with random `stall_req`. The bench also starts one thread again and again while the others must keep their exact traces. Two planted bugs were missed before that test existed.

**Questions for the team:**
- **Q20. GAP after a start.** isa.md says "all start at 0", and also that GAP reads 65,535 "until a TRK change is seen". Example: start, `adv 100` across an edge on W0, then `mov X, GAP`, with no WAIT so far. 0 or 65,535? Built: 65,535, because no WAIT has measured a pulse.
- **Q21. Start and stop of the same thread in one write of RUN.** Example: write 0x11. Built: the start wins, so it is a restart.
- **Q18 is still open.** Built as isa.md stands: a mark older than 2^20 clocks is LOST also while the log is frozen.
- **Q22. LOST can come early in one more case.** A thread sleeps more than 2^20 clocks, uses no `sync`, moves T back near NOW with `adv`, and sets a mark. The mark is young, but `back` raises LOST. Exact would cost more state, and a wrong guess the other way would be silent.

### Y6: STEP and WAIT

**Reaction time, MEASURED** in `sim_rtl/tb_core.sv` part 11, at the pads, with `wait rise W0` and `step adv=N a=W1:1`:

| Turn of the thread | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| Smallest N that is never LATE | 12 | 11 | 14 | 13 |

**The smallest safe N is 14 (MEASURED)**, as budgeted in section 6. The programs assume 18. It is also 14 in 400 runs with other pads changing every 6 clocks on average.

**How a WAIT gets past entries that do not matter.** Option A, one entry per turn, costs nothing, but handles only one entry per 4 clocks. Option B lets the walker skip entries that change no listed wire. B is built: 6 flip-flops per thread. After the first turn at T the walker "hunts" alone, up to the end of the timeout. Without a timeout it compares no times, because a WAIT may last longer than 22 bits can tell.

**How busy the rest of the bus may be, MEASURED** over 23,000 clocks. "n of 8" means that other pads change in n of 8 clocks:

| Threads that wait | no LOST up to | LOST from |
|---|---|---|
| 1 | 3 of 8 | 4 of 8 |
| 3 | 2 of 8 | 3 of 8 |

LOST was always raised when the walker could not keep up, and no wrong event was seen. Our SPI controller at 7.5 MHz makes about 1.5 of 8 on average (ESTIMATE: 24 entries per byte in about 130 clocks). Every walker reads every entry for itself, so the read port is the limit. For this the walker now asks for the entry after next in the clock in which it moves: 50 edges take 99 clocks, not 148. That path (time comparison, arbiter, SRAM address) is new and long. Look at it in Y10.

**Turns per STEP, MEASURED**, when a thread works through old entries: 1.0 without edges, 1.5 with an edge in every second STEP, 2.0 with an edge in every STEP. A third entry per walker would make it 1.0, for about 130 flip-flops. Not built: the 3 Mbaud UART and SPI at 7.5 MHz work without it.

**What the text does not say, as built:**
- An action of a thread that is too old, or that raises LOST, or that comes with `trk`, is queued with the time `now`. All of these are late anyway, and the real time could look like the future.
- A bit that leaves OSR is replaced by 0.

**Known deviation, Q23. A very old event does not count as too old.** Example: a thread sleeps in a `pull` for 5,000,000 clocks and does not `sync`. Its WAIT then finds an edge that is 4,900,000 clocks old and still in the log. isa.md ends "too old" at the event and checks again on the next turn. By then the 22-bit age reads 705,696, so the thread counts as young. A STEP that samples there should raise LOST. The RTL returns the wire at T instead, which is still in the log. A drive in that state can be on time by accident instead of LATE, if the age is just around 2^22 clocks. It needs more than 70 ms without a `sync`. An exact answer needs about 60 more flip-flops (ESTIMATE, 7 more bits for T and for the walker's place in each thread). Is the rule in isa.md worth it, or should isa.md exempt this case? The bench counts these turns and prints them.

**Q24, for the team: does an escape end "too old" like an event does?** isa.md names only the event. The escape also sets T to the time of its entry, so I treat it the same.

**Checked with a stand-in:** `push`, `pull` and `irq` are Y7. For the real programs the bench replaces these words with a nop and does their work. A `pull` never has to wait there.

### Y7: IO, FIFOs and program memory

**Who wins when several write one input FIFO.** The host first, because its SPI link cannot wait. Then the thread whose turn comes first. A thread that finds no room, or meets a host byte in the same clock, tries again in its next turn. T does not move.

**The last place is kept for the host.** The host reads STATUS, sees room, and writes many clocks later. If a thread took the place in between, the host's byte would be lost. So a thread waits when 3 of the 4 places are taken, and only the host can fill the fourth. Cost: a 3-bit counter per FIFO.

**Q25, for the team: is that allowed?** isa.md says that push "waits if full". Example: thread 0 runs `push x t1` four times and halts, and thread 1 never pulls. By the text all four finish. In the chip the fourth waits for ever. The model must do the same, or the lockstep test will differ. Without the rule the host can lose a byte that it was told there is room for.

**Q26, for the team: the fixed order is not fair.** MEASURED without stalls: threads 0 and 1 push into thread 2 without a pause, and 1,307 bytes come from thread 0 and 2 from thread 1. No byte is lost, but thread 1 starves. With random stalls both get through. Programs should not let two threads push into one FIFO at full speed. A fair order would need a bit per FIFO.

**Q27, for the team: a push to a thread that is not built** (`push t3` with two threads) waits for ever. The text says nothing about it.

**Program memory has one port. The order is ld or st, then the host, then the fetch.**
- `ld` and `st` use the thread's own next fetch turn. MEASURED: they cost that thread exactly one turn, and the other threads finish every instruction in the same clock as before.
- `ld` comes back through the pipeline as `mov REG, number`, so it needs no second way into the registers. The trace shows the original word.
- The address is (addr + index) modulo 512.
- The host takes a turn that nobody uses. If there is none for 4 clocks, it takes one from a running thread, which fetches again 4 clocks later. That cannot change a result, only make a program without spare time LATE. MEASURED: at most 6 clocks of waiting, also next to `ld` and `st`. With one thread stopped, no running thread lost a turn. With four running, 87 accesses cost 87 turns.

**For Y8.** Hold `h_req` until `h_gnt`. Read data is on `pm_dout` one clock later. `set_irq` is a pulse of one clock: the register that keeps the bits must let it win over a clear by the host, and that is not built or tested yet. The host's room bit in STATUS is `!in_full`. A start empties both FIFOs of the thread, a stop leaves them.

**Tests.** 5,638 random runs with 1,060,297 instructions, 16,936 bytes, 17,303 irq and 14,820 `st` agree with the reference, also while the host reads and rewrites unused program memory. 17 of 17 planted bugs are caught. The first version of the bench missed several of them: the host always wrote at the same phase of the turns, irq was not compared, and nothing counted the words that threads write.

### Y8: the host link

**The fastest SCK is clk / 7.2 = 8.33 MHz at 60 MHz (MEASURED**, `sim_rtl/tb_host.sv` part 10, 300 random transfers per rate, 10 ns of pads for both ways together, SCK high for half the time). The first errors come at clk / 7.15. The arithmetic gives the same: MISO changes at most 3 clocks after SCK fell, so half a period must be at least 3 x 16.67 + 10 = 60 ns.

**The clk / 8 in interfaces.md is right, with little to spare.** Half a period is 66.7 ns, so 6.7 ns are left for the setup time of the controller and for slower pads (ESTIMATE). MEASURED at clk / 8 and seven other settings up to clk / 61: more than 1,000 transfers each without an error, read 5 ns before SCK rises. If the real pads take more than 10 ns, only reads suffer, and a slower SCK repairs it.

**How it works.** SCK, MOSI and CS pass two flip-flops each. Two 32-bit registers change roles: one shifts, the other holds the word that is being written or was fetched ahead. MISO changes only after SCK falls, because `host/hindsight.py` reads it while SCK is high.

**What the text does not say, as built:**
- **A FIFO byte counts when its eighth bit has been read.** CS high before that leaves it in the FIFO. HOSTERR for an empty FIFO comes at the same moment. So a transfer that is cut off loses nothing.
- Addresses do not wrap. Program memory from 512 and log memory from 1024 read 0 and ignore writes. The same holds for space 3 above address 3, with no HOSTERR.
- "Any fault", for IRQ bit 4 and for the freeze, means a new event, not a STATUS bit that is still set. Otherwise bit 4 could not be cleared before STATUS.
- T and MARK in space 4 have 26 bits: 22 of clocks and 4 of sixteenths, like the trace port.
- Each word of space 4 is taken in one clock. Two words of a running thread can come from different instructions. Stop the thread first.
- A freeze pin that is already high after reset is not a rising edge.

**Q28, for the team: what does the log read while it is not frozen?** interfaces.md says "readable while frozen" and no more. Example: the host reads space 2 at address 0 while the log runs. Built: it reads 0, and no flag is raised.

**Q17, still open, now with a register.** LOGCTL bit 0 is the state itself. The host, the pin, a fault or a program set it, and only the host clears it, by writing LOGCTL with bit 0 = 0. That raises LOGDROP. With bit 1 on, LOGDROP is a fault and freezes the log again at once. Example: a fault froze the log, and LOGCTL reads 3. Writing 2 ends the freeze for one or two clocks only. Write 0, and then 2.

**For Y9.** `hs_log` gets `freeze = frozen | replay`. The log memory's port goes through `hs_log`, that of program memory through `hs_core`. `pin_irq`, `pin_fault`, `pin_running`, `frozen` and `miso` are flip-flops and can go straight to pads. **For Y11.** The registers of replay mode and the way to write the log are there. Replay itself is not.

**Tests.** Every register, CS high after every bit from 0 to 112, 512 and 1,024 words in one burst, faults in the clock of a clear, all with the real core next to it. 18 of 18 planted bugs are caught. Three were missed at first: they need a memory that answers later than the 7 clocks the core takes at most (MEASURED), so the bench now also delays the answer by up to 40.

### Y9: the top level

**The time rules hold at the pins (MEASURED**, `sim_rtl/tb_top.v` part 0). No register or gate lies between the pins and the first flip-flop of `hs_log`, nor between `hs_pads` and the pins, so no stamp had to be corrected.
- In: a pad change that is caught on edge t is in the log with time t. All 15 entries of the test were compared with the pins.
- Out: an action at T changes the pad on edge T.
- So a pad that the chip drives on edge T is seen by its own log at T + 1.

**What runs through the pins only**, with IHP's memory model: `uart_tx` and `uart_rx` at 115,200 baud, `spi_ctrl` at 7.5 and 1 MHz, `i2c_ctrl` with `i2c_target` on two threads, both also with `FULL=1` (write, repeated start, read, NACK), a UART from P8 to P9, and eight resets in the middle of traffic. No output was X from the first reset on.

**UART and SPI together, compared with each one alone:** all 68 UART edges are the same. So are SCK, MOSI and the falling edge of CS. **CS rises up to 24 clocks later in 2 of 12 frames.** That edge follows a `sync` in `spi_ctrl.hs`, so it depends on how soon the thread has read MISO back from the log. architecture.md excludes the results of `sync` from the promise.

**For Kaan, two programs that are too tight:**
- `i2c_target.hs` with `FULL=0` drives ACK 24 clocks after SCL fell. After a data byte, four more instructions come first. MEASURED: the action was queued 21 to 23 clocks after the fall, and 22 is the last moment that is in time. So LATE comes up now and then, one clock late. The bytes are right. With `adv=32` there was no LATE in six transfers.
- `i2c_ctrl.hs` with `FULL=0` does not `sync` after a pull. MEASURED: with a host that polls STATUS before every byte, the address came too late after the count, the drives were LATE, and the program reported lost arbitration (irq 2). `send()` in `host/hindsight.py` polls like that. Sending the first four bytes in one transfer works. `FULL=1` does not have this problem.

**For Zihong:**
- `info.yaml` and `PROJECT_SOURCES` in `test/Makefile` need all files of `src/`. For simulation leave out `hs_sram_bb.v` and take IHP's models, or define `SIM_NO_SRAM`.
- `test/test.py` still tests the UART of phase 0, which is gone. `clock_hz` still says 50 MHz, and the tile count is still 1x1.
- With `HS_TRACE` the trace port ends in wires of the top with the same names. `stall_req` is a wire there, tied to 0: force it.
- hs_host fetches one word ahead. A read that ends at the last written word of a memory leaves the first bit of the next word on MISO, which is X in simulation if it was never written.

**A latch in Y8's `hs_host` is fixed.** It was the counter of a loop inside an `if`, and nothing used it. The size check of Y8 looked for only one of three latch types and missed it. `make -C sim_rtl struct` now checks the whole chip for latches of any type, loops and nets without a driver.

**For Y11:** in replay mode the log stops, but the pads are not released yet, and the replay registers go nowhere.

### Size so far

MEASURED with Yosys 0.72+141, typical library for area, each block alone, before layout. No latches, `check -assert` clean.

| Block | Cells | Flip-flops | mm², one | In the chip | mm² |
|---|---|---|---|---|---|
| `hs_walker` with its mark | 1,627 | 214 | 0.0243 | 4 | 0.097 |
| `hs_actq` | 526 | 143 | 0.0126 | 4 | 0.050 |
| `hs_log`, with the host's way in | 1,912 | 412 | 0.0338 | 1 | 0.034 |
| `hs_host` | 1,722 | 381 | 0.0333 | 1 | 0.033 |
| `hs_pads` | 612 | 20 | 0.0065 | 1 | 0.007 |
| `hs_core` after Y8, with its 4 walkers, 4 queues and 8 byte FIFOs | 18,848 | 2,842 | 0.3040 | 1 | 0.304 |
| Sum: core, log, host, pads | | 3,655 | | | 0.378 |
| **The whole chip**, synthesized flat, without the two memories | 23,520 | 3,650 | | | **0.377** |

`hs_core` with two threads: 11,308 cells, 1,590 flip-flops, 0.179 mm², and `hs_host` 0.025 mm². Thread state for the host costs 0.007 mm² in the core. With four threads it was 0.171 mm² after Y5, without STEP, WAIT and the queues, and 0.265 mm² after Y6.
The rows of the walker and the queue were measured in Y4 and are inside the core's number.

The sketch had 0.266 mm² for all logic. **All blocks together are 42% above that.** Only replay (Y11) is missing. The limit is 0.45, and Y10 asks for an explanation above 0.35. Timing was not measured.

## Not checked

- Sections 1 to 6 were written before any RTL. The latency table was confirmed in Y6. The flip-flop counts of the host need Y10.
- No timing of any block. No gate-level simulation. `NT = 2` runs the programs and illegal words of the core bench, but not the long sleeps.
- Whether the model already behaves in one of these ways. Kaan has to answer that for each question, without reading `src/`.
