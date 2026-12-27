# Yisheng: the chip

You build the Verilog in `src/`. 11 prompts. Branch `yisheng/rtl`.

| # | Purpose | By |
|---|---|---|
| Y1 | Understand the design and find holes in the spec | Dec 28 |
| | **MERGE 1, the spec: push, tell the others, use the merge prompt in README.md** | |
| Y2 | Small parts: FIFO, action queue, pads, memories | Dec 29 |
| Y3 | The log: turn pin changes into history | Dec 30 |
| Y4 | The walker: answer "what was the wire at time T?" | Dec 31 |
| | **MERGE 2, the parts: push, tell the others, use the merge prompt in README.md** | |
| Y5 | The core, part 1: pipeline, ALU, jumps, time | Jan 1 |
| Y6 | The core, part 2: STEP and WAIT | Jan 2 |
| Y7 | FIFOs, memory access and interrupts | Jan 2 |
| Y8 | Host link and registers | Jan 3 |
| Y9 | Top level, and the first real program on the chip | Jan 3 |
| | **MERGE 3, the first chip: push, tell the others, use the merge prompt in README.md** | |
| Y10 | Size and speed | Jan 5 |
| Y11 | Freeze and replay, then hold the line until the RTL freeze | Jan 6, then to Jan 13 |
| | **MERGE 4, the final chip, after job 1 of Y11: push, tell the others, use the merge prompt in README.md** | |

The merges depend on prompts. The "By" column only shows whether you are on time.

---

## Opening (paste first in every chat)

```
You are a senior digital designer writing Verilog-2005 for a chip that will be manufactured. There is no second
try after tape-out. You are working for Yisheng on branch yisheng/rtl of the Hindsight project.

Read these files completely before you write anything: CLAUDE.md, docs/spec.md, docs/architecture.md, docs/isa.md,
docs/interfaces.md, docs/rtl-notes.md (if it exists).

Hard limits:
- Edit only src/*.v, sim_rtl/ and docs/rtl-notes.md.
- Do not open tools/hindsight/ideal.py. It is the reference model. Your RTL must come from docs/isa.md, so that
  comparing the two means something. You may use tools/hindsight/isa.py to assemble programs.
- docs/isa.md and docs/interfaces.md are contracts. If something is unclear or looks wrong, stop and show me the
  question with a small numeric example. Do not choose quietly.

How to work:
- First give me a short plan: the registers you will add, what happens on each clock, and the three things most
  likely to go wrong. Then write the code. Then test it.
- Write complete files. Explain the reason for anything that is not obvious, in a short comment.
- Test benches in sim_rtl/ check themselves and end with PASS or FAIL. Run them, and show me the output.
- Plant one bug on purpose at the end, show that the test bench catches it, and take it out again.
- Finish with: what you ran, what it printed, what you did not check, and one line for docs/ai-log.md.

Process: IHP sg13cmos5l, 130 nm. Clock 60 MHz, so 16.67 ns. Target 12 ns before layout, because wires come on top.
```

---

## Y1. Understand the design and find holes in the spec

```
Write no RTL in this session. The output is docs/rtl-notes.md.

1. Explain back to me, in your own words and in under 300 words, how a pin change travels from the pad to a program
   that is waiting for it, and how an action travels from a program to a pad. Name every register on the way.
2. Draw the four pipeline stages as a table: for each stage, what is read, what is computed, what is written.
   Thread i starts an instruction when NOW[1:0] = i. Because each stage holds a different thread, a thread's
   instruction must be completely finished before its next one reads its registers. Show that this holds.
3. Go through docs/isa.md line by line and list every case where two competent engineers could build different
   hardware. Look hard at these:
   - STEP that waits: which changes must be undone or not made yet?
   - STEP that drives and samples: the queue has room but the horizon has not arrived. Nothing may be queued twice.
   - WAIT whose event is in the same log entry as an escape wire.
   - WAIT with a timeout when the event is exactly at T + timeout.
   - WAIT high or low that is already true.
   - trk when the last edge is older than one PER.
   - BACK to a mark whose log entry has been overwritten.
   - signed comparison of 22-bit times near wrap-around. Work one example with NOW = 0x3FFFFE.
   - PER with sixteenths: PER/2 of an odd number of sixteenths rounds down.
4. For each, quote the line that settles it. If no line does, write it as a question for the team.
5. Count flip-flops per block in a table. Our sizing sketch had 2,722 in total. Explain a difference above 20%.
6. Write the latency budget: clocks from a pad change to the earliest action it can cause. The programs assume 18 or
   fewer. Show where each clock goes. If you see a way to save clocks, describe it and its cost.

Done when: docs/rtl-notes.md holds all six parts, and I have the list of open questions.
```

---

## Y2. Small parts: FIFO, action queue, pads, memories

```
Build src/hs_fifo.v, src/hs_actq.v, src/hs_pads.v, src/hs_prog_mem.v, src/hs_log_mem.v and src/hs_sram_bb.v with
the exact ports in docs/interfaces.md.

hs_fifo: 4 bytes, built from flip-flops. A push and a pop in the same clock both work, also when full (the pop makes
room only for the next clock, so a push into a full FIFO is ignored even then). flush empties it.

hs_actq: 4 entries of {time, action}. This block is where "an action happens on exactly its clock" becomes true.
- Compare only the head with now. When they are equal, the wire registers change on that clock edge, so that the pad
  output changes on edge T as docs/isa.md defines. Work out whether you must compare with now or now + 1, given that
  hs_pads adds a register after this one. Write the timeline into a comment with real numbers. An error of one clock
  here is the most likely bug in the whole chip.
- At most one action leaves per clock, in order. An action that leaves after its time raises late for one clock and
  still happens. That covers three cases: pushed after its time, pushed too close to its time, and a second action
  with the same time as the one before it. Show that one comparison handles all three.
- replay = 1: entries leave at once, late stays 0, wires stay released.
- flush: empty, all wires released.

hs_pads: combinational merge of 4 threads x 4 wires onto 10 pads, then one output register for value and one for
enable. Low wins, then high, then released. MAP values 10 to 15 go nowhere. For P8 and P9 released means 1.
Open-drain safety: value and enable for a pad must change on the same edge.

Memories: SRAM = 1 instantiates RM_IHPSG13_1P_512x32_c2_bm_bist or RM_IHPSG13_1P_1024x32_c2_bm_bist. Take the pin
names from the PDK's Verilog model, and copy the way github.com/TinyTapeout/ttihp-cmos5l-sram-example ties off the
BIST and bit-mask pins. SRAM = 0 is a flip-flop array with the same timing. A read during a write must not be relied
on by anyone: put that in a comment.

Prove it, in sim_rtl/:
- FIFO: 100,000 random operations against a Verilog queue.
- Action queue: random times 1 to 200 clocks ahead, 10,000 actions. Check the exact clock of every change. Include
  times across the 22-bit wrap. Include pushes that are 0 and 1 clocks too late, and check late.
- Pads: all 3^4 combinations of four threads on one pad.
- Both memory versions give the same reads for the same random traffic. Use IHP's model for SRAM = 1.
- verilator --lint-only -Wall is clean.

Done when all of these print PASS and the timeline comment is in hs_actq.v.
```

---

## Y3. The log: turn pin changes into history

```
Build src/hs_log.v. Every program reads the world through this block, so it must never lie and never lose an entry
without saying so.

What it does:
1. Two flip-flops synchronize each of the 10 pads. The entry's time is the clock edge at which the FIRST flip-flop
   caught the change, so subtract the synchronizer delay when you stamp. Write the arithmetic in a comment.
2. Pads masked off by WATCH read 1.
3. When the synchronized value differs from the last logged value, write {time[21:0], pins[9:0]}.
4. If nothing changed for 2^19 clocks, write an entry with the same pins, so that times stay unambiguous.
5. After reset, the first entry is written with the pins as they are, before any thread can start.
6. Entries go through an 8-deep flip-flop FIFO into the 1024x32 log memory. The memory has one port. Writes win over
   reads. If the FIFO would overflow, set LOGDROP. Show by argument that this cannot happen while writes win.
7. Keep an 11-bit count of entries written, and give the horizon H: the latest time through which the log is
   complete AND readable. H may never be too high. Define it from the pipeline, not by trial.
8. Freeze: no more entries. NOW keeps running. H stays where it is, so waiting threads stop instead of guessing.
9. Read port shared by four walkers, round robin, one read per clock when no write is waiting. Return the data with
   the walker's number.
10. Bypass: when an entry is written, also show it to the walkers in the same clock with its sequence number, so a
    walker that is already at the end does not wait for the memory. This is what keeps the reaction time low.

Get these right:
- A pad that changes on every clock gives one entry per clock, for as long as it lasts. The walkers get no reads
  then. That is allowed. Losing entries is not.
- All ten pads changing in the same clock is one entry.
- A pulse shorter than one clock may be missed. A pulse of one full clock may not.

Prove it, in sim_rtl/: drive random pads with random gaps, including runs of 200 clocks where a pad changes every
clock. Keep the true history in the test bench. Read the log back and compare every entry, time and order. Check
that at every clock, every change up to H is already readable. Cross the time wrap and the 1024-entry wrap.
Run at least one million clocks.

Done when it prints PASS, lint is clean, and docs/rtl-notes.md states the exact value of L in H = NOW - L.
```

---

## Y4. The walker: answer "what was the wire at time T?"

```
Build src/hs_walker.v. There is one per thread. It holds the thread's place in the log, and it is the heart of the
idea: moving it backwards is what "going back in time" means in hardware.

State: the current entry (pins, sequence number), the next entry with a valid bit, and the time of the last change on
a TRK wire (22 bits, needed for AGE, GAP and trk).

What it offers the core for a requested time T:
- settled: the current entry really covers T. That means entry.time <= T, and either next.time > T, or the walker is
  at the end of the log and H >= T.
- the four wires at T, after MAP. Codes 10 to 15 read 1.
- the time of the last TRK change at or before T.
- the next entry (time and wires) if there is one with time <= H, for WAIT.
- a way for the core to say "take the next entry" during a WAIT, one entry per turn or faster.

How it moves:
- It walks forward by itself whenever next.time <= T, without using instruction turns. After ADV over 50 edges it
  should need about 50 memory reads and no core cycles.
- It fetches the entry after next as early as it can.
- It accepts the bypass from hs_log when it is at the end.
- On BACK it jumps to a saved {sequence number, T, last TRK time}, drops what it holds, and reads the entry again.
  Until that is done, settled is 0.
- Saved marks: one per thread, and any thread may jump to any thread's mark.

When history is gone:
- The log is a ring of 1024. If the writer is about to overwrite the entry the walker stands on, the thread has lost
  its place. Detect it exactly, with a comparison when the writer moves, and keep it sticky. Do not compare
  distances: 11-bit counts wrap.
- The same for each mark. A mark also dies when it is 2^20 clocks old. Counting idle entries is NOT
  enough (docs/rtl-notes.md, trap E): compare the ages in turn and keep a sticky bit.

Get these right:
- Never report settled on a guess. A wrong 1 here corrupts data silently. A wrong 0 only costs time, and the promise
  in docs/architecture.md makes lost time harmless.
- T can move forward, stay, or jump back. It can also be ahead of NOW.
- All comparisons are signed on 22 bits.

Prove it, in sim_rtl/, together with hs_log and the memory: random pad activity, and a stand-in for the core that
asks for random T values: small steps, big steps, times in the future, and jumps back to marks. Compare every settled
answer with the true history. Count how often each case happens and print it. Force overwriting and check that the
flag rises before any wrong answer. At least one million clocks.

Done when it prints PASS with every case seen, and lint is clean.
```

---

## Y5. The core, part 1: pipeline, ALU, jumps, time

```
Build src/hs_core.v with everything except STEP, WAIT and IO, which come next. Leave clean places for them.

Pipeline, one thread per stage:
  S0 send the PC to program memory     S1 the word arrives, read the thread's registers
  S2 compute and check                 S3 write everything, or nothing
Thread i enters S0 when NOW[1:0] = i, so its next instruction starts after this one has written.

The rule that makes the design simple: an instruction either finishes completely in S3 or changes nothing at all.
Collect all reasons to wait into ONE signal, and use it to gate every write, including PC, queue pushes and FIFO
pops. Do not spread waiting logic over the instructions.

Implement:
- ALU group, all eight operations and all sources in docs/isa.md. AGE needs settled from the walker. Cut results to
  the register's size. Reading PER gives the whole clocks only.
- JMP group, all 25 conditions. pin0 to pin3 and agelt need settled. decnz changes CNT whether it jumps or not.
- TIME group: adv, adv REG, mark, back, sync. T is 22 bits of clocks plus 4 bits of sixteenths.
- CTL group: nop, halt, freeze. Group 7 halts the thread and raises ILLEGAL.
- Start and stop from the host, as in docs/interfaces.md. Starting while the thread runs restarts it.
- The two limits: a thread more than 2^19 ahead of NOW waits. For threads that fall behind, build
  docs/isa.md, "Falling behind", exactly: two sticky conditions, and LOST only from instructions that need the log.
- The trace port and stall_req, inside `ifdef HS_TRACE. They must not change the design when it is off.

Keep the four threads' registers as arrays indexed by thread number, so that a parameter NT = 2 builds the smaller
fallback. Test both.

Prove it, in sim_rtl/: write programs in our assembly, assemble them with tools/hindsight/isa.py from a small Python
script, and check the trace against values you worked out from docs/isa.md by hand. Cover every ALU operation with 0,
1, 0xFFFF and a random value. Cover every condition both ways, inverted and not. Run all four threads at once with
different programs, and show that each thread's trace is the same as when it runs alone. Repeat with random stall_req.

Done when it prints PASS, lint is clean, and the trace is the same with and without stalls.
```

---

## Y6. The core, part 2: STEP and WAIT

```
Add STEP and WAIT to src/hs_core.v. These two do nearly all the protocol work.

STEP. Follow the order in docs/isa.md exactly: move time, check, drive, sample, checksum, re-centre, loop.
- Compute the new T first and use it for everything after. If the instruction must wait, the old T stays.
- Both drives share one bit from OSR. Code 5 is the opposite of what drive A puts out. Code 6 (NRZI) keeps the wire
  for a 1 and flips it for a 0, starting from what this thread last drove there.
- "What this thread last drove" is one bit per wire, updated when the action is queued, not when it reaches the pad.
  Released counts as 1. MIS compares the sample with it, and is 0 if this thread never drove that wire.
- Apply open drain before the queue: driving 1 on an open-drain wire becomes "released".
- CRC and RUN take the sampled bit if there is one, else the driven OSR bit, and only with chk.
- Re-centre: if AGE < PER, then T = last edge + PER/2, using the full 20 bits of PER for the half.
- Loop: CNT goes down by one. Jump back if it is not 0 after that.

WAIT.
- The walker gives the next entry. Look at one entry per turn, or let the walker skip entries that cannot matter. A
  thread has only one turn every 4 clocks, so skipping matters: on a busy bus other wires fill the log. Give me both
  options with their cost before you build one.
- While waiting, the thread's T does not change as far as the program can tell. Keep the search position apart from
  T, so that a timeout is measured from where the WAIT began.
- Before giving up on a timeout, be sure that no event exists through T + timeout: the horizon must have passed it.
- An escape wins over the event if both are in the same entry.
- Modes 3 and 4 can be true at once. Then T stays, sixteenths included, and EV = 0.
- GAP is measured from the TRK change before this event, not from this event itself.

Reaction time: count the clocks from a pad change to an action caused by "wait rise W0" followed by
"step adv=N a=W1:1". Find the smallest N that never raises LATE, whatever the thread's turn. The target is 18 or
less. Measure it for all four positions of the turn. If it is more, find where the clocks go before you change
anything.

Prove it, in sim_rtl/: hand-worked cases for every field, then programs/uart_rx.hs, programs/spi_ctrl.hs and
programs/uart_autobaud.hs from the repo, driven by simple devices in the test bench. The bytes must be right, and all
of it must stay right with random stall_req.

Done when it prints PASS, the smallest N is written in docs/rtl-notes.md with the label MEASURED, and lint is clean.
```

---

## Y7. FIFOs, memory access and interrupts

```
Add the IO group to src/hs_core.v and connect the FIFOs: per thread one input FIFO and one output FIFO.

- pull waits for a byte. Without lsb the byte goes to OSR[15:8] and the rest is 0. With lsb it goes to OSR[7:0].
- push sends ISR[7:0], ISR[15:8] with lsb, or X[7:0] with x. The target is the host, or another thread's input FIFO.
  It waits while the target is full. The host and a thread, or two threads, can aim at the same FIFO in one clock.
  Pick a fixed order, make the loser wait, and never drop a byte. The host link cannot wait, so think about which
  side must win, and write the reason down.
- While pull or push waits, T does not move. The thread becomes "too old" after 2^20 clocks, and a later sync repairs
  it (docs/isa.md, "Falling behind").
- ld and st use the program memory's only port. The thread uses its own next fetch turn, so it loses one turn and
  the other threads lose none. st writes all 32 bits, upper half 0. A program can change its own code this way. That
  is allowed.
- The host also needs the program memory, for loading while threads run. Give it a turn that hurts nobody: a turn of
  a stopped thread, or one stolen from any thread. The promise in docs/architecture.md says that a stolen turn cannot
  change a result. Use that, and say so in a comment.
- irq n sets a bit that the host clears. Setting wins over clearing in the same clock.

Prove it, in sim_rtl/:
- A chain of three threads passes 1,000 bytes with push tN, while the host fills one end and drains the other at
  random moments. Nothing is lost, doubled or reordered.
- The host rewrites unused program memory while four threads run. Their traces stay the same.
- ld and st with X and Y as index, at addresses 0 and 511.
- A pull that waits for 3 million clocks, across the time wrap, followed by sync and a drive. No LATE, no LOST.

Done when it prints PASS and lint is clean.
```

---

## Y8. Host link and registers

```
Build src/hs_host.v: the SPI port and register map in docs/interfaces.md.

- SPI mode 0. SCK, MOSI and CS are not related to our clock. Pass each through two flip-flops and find edges in our
  clock domain. SCK is never used as a clock. That limits SCK. Work out the fastest rate from the synchronizer delay
  and the MISO turnaround, with 10 ns for the pads both ways, and compare it with the clk / 8 in the document.
- CS high resets the bit counter from any state, including the middle of a word. A half-received word is dropped.
- Reads: byte 3 gives the time to fetch from memory. The word must be captured before its first bit leaves, so that a
  register that changes during the transfer cannot be read half old and half new.
- Burst reads of the log fetch the next word during the current one.
- Space 3: each byte is one FIFO operation. Writing a full FIFO or reading an empty one sets HOSTERR and has no other
  effect.
- STATUS bits are sticky until cleared. A new fault in the same clock as a clear stays set.
- RUN: one write can start and stop several threads. Threads started by the same write begin on the same NOW, so
  their times agree. This matters for programs that split one protocol over two threads.
- MISO is 0 while CS is high. The pin is not shared.
- A register that does not exist reads 0. Writing it does nothing.

Prove it, in sim_rtl/, with an SPI controller in the test bench:
- Every register: reset value, write, read back, and bits that do not exist.
- 512 words into program memory in one burst, read back in one burst.
- CS going high after every possible bit of a transfer, followed by a good transfer.
- SCK at the fastest rate you claim, at odd ratios to our clock, with random phase. 1,000 transfers each.
- STATUS set and clear in the same clock.

Done when it prints PASS, and docs/rtl-notes.md states the fastest SCK with the label MEASURED.
```

---

## Y9. Top level, and the first real program on the chip

```
Replace the Phase 0 design in src/tt_um_halolb39102_hindsight.v with the real chip. Keep the module name and the
template's port list. The old UART test design stays in the git history.

- Reset: goes on at once, comes off through two flip-flops. Every block uses the synchronized one.
- Pins exactly as in the table in docs/interfaces.md. Every output is driven. ena is not used.
- P0 to P7 use uio. P8 and P9 use ui_in[1:0] and uo_out[1:0].
- Parameters pass down: NT = 4 threads, SRAM = 1. With `SIM_NO_SRAM defined, SRAM = 0.
- Add up the real delay from the pad through hs_log, and from hs_actq through hs_pads to the pad. Check both against
  the time rules in docs/isa.md: input time = the edge at which the first flip-flop caught it, output time = the edge
  at which the output flip-flop changes. If they do not match, correct the stamp, not the document.

Prove it, in sim_rtl/tb_top.v, through the pins only:
1. After reset: all uio_oe are 0, P8 and P9 outputs are 1, ID reads 0x48534431.
2. Load programs/uart_tx.hs over the host SPI, read it back, start it, send bytes, and decode the pad.
3. The same for uart_rx, spi_ctrl with a simple device, and i2c_ctrl with i2c_target on two threads of the same chip.
4. UART and SPI at the same time on different pads. Each waveform is the same as when it runs alone.
5. Pull reset in the middle of all this. All pads release at once. Load again, and everything works again.
6. Drive X on all inputs before reset. No X reaches an output after reset.

Then run verilator --lint-only -Wall and a Yosys check for latches, loops and undriven nets. Show both outputs.

Done when all six print PASS. Tell Kaan and Zihong that the first integration can start, and list what is missing.
```

---

## Y10. Size and speed

```
Find out whether the chip fits and is fast enough, and fix it if not. Measure before you change anything.

1. Synthesize for the real cells. Get the PDK: a sparse clone of github.com/IHP-GmbH/IHP-Open-PDK with
   ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib. Use the slow corner file (slow_1p08V_125C) for speed and the
   typical one for area. Keep the SRAMs as black boxes.
2. Report per block: cells, area, flip-flops. Compare with docs/architecture.md: 15,526 cells and 0.266 mm² for
   logic in the sketch. The limit for logic is 0.45 mm². Above 0.35 mm², tell me what grew and why.
3. List the ten longest paths, with where they start and end. Remember the SRAM: its clock-to-output delay is in the
   PDK's sram lib files, and a path that begins there has much less than 16.67 ns left. Register SRAM outputs before
   any logic, if the pipeline allows it.
4. Paths I expect to be slow: T + advance, then compared with H, then deciding whether everything writes. Also the
   pads merge (16 comparisons per pad), and WAIT with four wires, escape and timeout together.
5. Fix in this order, one at a time, measuring after each:
   a. Move work to an earlier stage. Four stages exist and a thread cannot use them faster anyway.
   b. Compute something in advance, for example T + PER and T + PER/2 kept ready.
   c. Copy registers with many loads.
   d. Only then add a stage. Say what that does to the reaction time, and measure N again as in Y6.
6. Area, if needed: the log FIFO from 8 to 4, one shared set of host-readable copies, X and Y only readable when
   stopped. Two threads instead of four is the last resort, and is my decision.

Rerun every test bench in sim_rtl/ after the last change.

Done when: longest path under 12 ns at the slow corner before layout, area in the limit, all test benches PASS, and a
before and after table is in docs/rtl-notes.md. Everything labelled MEASURED.
```

---

## Y11. Freeze and replay, then hold the line until the RTL freeze

```
Two jobs. The first adds the last feature. The second is how we work from now to the tag rtl-freeze.

Job 1: freeze and replay, as in docs/interfaces.md.
- Freeze by register, on any fault, or on a rising edge of ui_in[3]. An entry that is already in the burst FIFO still
  reaches the memory. After that nothing changes, and the host can read all 1024 words and LOG_SEQ.
- Replay: the host writes log words, REPLAY_N and REPLAY_H. Pads are released, new pin changes are ignored, started
  threads begin at entry 0, and actions leave the queue at once.
- Prove the point of it: run uart_rx on live pins with a framing error in the data, freeze on the irq the program
  raises, read the log out, reset the chip, load the same log, and run the same program in replay. The bytes and the
  trace must be the same as in the live run. This is a headline demo, so make the test bench output easy to read.
- If this costs more than 3% of the logic area or touches a critical path, stop and tell me. It is on the cut list.

Job 2: bug fixing. For each bug that Zihong or Kaan reports:
1. Reproduce it first, with the smallest test bench you can write. Keep that test bench in sim_rtl/.
2. Find the cause and explain it in three sentences. Quote the line of docs/isa.md that the RTL broke. If the RTL
   follows the document and the model does not, say so: then the model is wrong, not you.
3. Make the smallest change that fixes the cause. Run all test benches, lint and the size check.
4. Add the bug to docs/rtl-notes.md: what it was, who found it, by which method, and why your own tests missed it. The
   write-up needs this list.
After the tag rtl-freeze, change nothing unless a failing test shows a real bug, and then all three of us agree.

Done when replay reproduces the live run, and docs/rtl-notes.md has the bug list.
```
