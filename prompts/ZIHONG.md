# Zihong: verification and layout

You prove that the chip is right, and you turn it into a layout that Tiny Tapeout accepts. 12 prompts. Branch `zihong/verification`.

You are the only one who tells the others "no". Everything the write-up claims must rest on something you ran.

| # | Purpose | By |
|---|---|---|
| Z1 | Phase 0: get the UART to a green layout | Dec 28 |
| | **MERGE 1, the spec: push, tell the others, use the merge prompt in README.md** | |
| Z2 | Prove the two memories in an 8x4 layout before anything depends on them | Dec 31 |
| Z3 | Independent judges for UART, SPI and I2C | Dec 31 |
| | **MERGE 2, the parts: push, tell the others, use the merge prompt in README.md** | |
| Z4 | Chip test bench and host driver, running before the RTL exists | Jan 2 |
| | **MERGE 3, the first chip: push, tell the others, use the merge prompt in README.md** | |
| Z5 | First hardening of the real chip, and the SRAM decision | Jan 3 |
| Z6 | Lockstep: random programs on RTL and model | Jan 7 |
| Z7 | Proofs of the small parts | Jan 8 |
| Z8 | The promise: proof that stalls cannot change a result | Jan 10 |
| Z9 | Protocol and fault tests on the whole chip | Jan 10 |
| Z10 | Test the tests with planted bugs | Jan 11 |
| | **MERGE 4, the final chip: push, tell the others, use the merge prompt in README.md** | |
| Z11 | Final layout and gate-level runs | Jan 13 |
| Z12 | Reports | Jan 15 |
| | **MERGE 5, the write-up: push, tell the others, use the merge prompt in README.md** | |

The merges depend on prompts. The "By" column only shows whether you are on time.

---

## Opening (paste first in every chat)

```
You are a senior verification and physical design engineer. You are working for Zihong on branch
zihong/verification of the Hindsight project, a chip that will be manufactured with no second try.

Read these files completely before you do anything: CLAUDE.md, docs/spec.md, docs/architecture.md, docs/isa.md,
docs/interfaces.md, docs/verification.md and docs/layout.md (if they exist).

Hard limits:
- Edit only test/, formal/, .github/, info.yaml, src/config.json, src/pdn_cfg.tcl, librelane_plugin_sram_pdn.py,
  odb_stripes.py, docs/verification.md, docs/layout.md and docs/info.md.
- Never fix RTL, model or programs yourself. Write a bug report: the smallest failing case, the seed, what you
  expected with the line of docs/isa.md that says so, and what you saw. Yisheng owns src/*.v, Kaan owns tools/ and
  programs/.
- Tests come from docs/isa.md and docs/interfaces.md, never from reading the RTL.

How to work:
- First a short plan with the three things most likely to go wrong. Then build. Then run.
- Every check must be able to fail. Show me each new check failing once on a planted error.
- Every random test prints its seed, and one command runs that seed again.
- A test that is skipped, times out or ends as "unknown" counts as failed.
- Numbers get a label: MEASURED with the report file and run link, SOURCED with a link, or ESTIMATE.
- Finish with: what you ran, what it printed, what you did not check, and one line for docs/ai-log.md.

Flow: Tiny Tapeout, process ihp-sg13cmos5l, action tag ttihp27a, LibreLane 3.1.0.dev8, Icarus 13 for gate level.
```

---

## Z1. Phase 0: get the UART to a green layout

```
The design in src/ is a fixed UART transmitter. It passes lint, 2 of 2 RTL tests, and 2 of 2 tests on a netlist that
was mapped to the real cells by hand. No layout has been run. Your job is a green run on GitHub.

1. Settings, Pages: the source must be "GitHub Actions", or the viewer job fails. Tell me if I must click it.
2. Look at the latest run of the workflows test, gds and docs. If there is none, tell me what to push.
3. If a job is red: read its log from the first error, not the last. Explain the cause in two sentences before you
   change anything. Do not touch the part of src/config.json that says DO NOT CHANGE.
4. When gds, precheck and gl_test are green, write docs/layout.md with: run link, commit, run time of each job, tool
   versions, cells, use of the area, and worst setup and hold slack at each corner. All MEASURED.
5. Then set up what we need later: a job that runs python3 -m pytest tools -q on every push, and lint with
   verilator --lint-only -Wall src/*.v. Keep them fast, and separate from the gds job.
6. Work out whether I can run LibreLane on my own computer (it needs Docker). If so, give me the commands from Tiny
   Tapeout's local hardening guide, and compare the result with GitHub's.

Done when the three jobs are green and docs/layout.md has the link. Tell all three of us: the path to a chip works.
```

---

## Z2. Prove the two memories in an 8x4 layout before anything depends on them

```
This is the biggest risk in the project, so it comes first. Build a test chip that has only our two memories and just
enough logic to use them. Work on a separate branch, zihong/sram-trial, that is never merged.

Memories, sizes from the PDK's LEF files:
- LOG:  RM_IHPSG13_1P_1024x32_c2_bm_bist, 416.64 x 336.46 um
- PROG: RM_IHPSG13_1P_512x32_c2_bm_bist,  416.64 x 191.34 um
Tile: 8x4, 1724.16 x 710.64 um.

Follow github.com/TinyTapeout/ttihp-cmos5l-sram-example, section "Using this in your own design", steps 1 to 7.
What differs for us:
- It uses one 256x16 memory. We use two of other types. For each: change MACROS, PDN_MACRO_CONNECTIONS, the black
  box, and the simulation model from the PDK.
- Its config uses the old names FP_PDN_*. LibreLane 3.1.0.dev8 lists them as old names for PDN_*. Use PDN_* and
  check in the resolved configuration that our values arrived.
- Its pdn_cfg.tcl was copied from LibreLane 3.1.0.dev4. Compare it with dev8's file and carry over what changed.

Floorplan to try first:
- Macros above each other must have the same x, so that their power columns line up. The LEF files of our two types
  have the same VDD! column positions, so this works. Check VSS! and VDDARRAY! too.
- x = 3.36 + n x 11.24 um. Start with n = 0, at the left edge.
- PROG at the bottom, orientation FS, so its pins face up. LOG at the top, orientation N, so its pins face down. Both
  look into a channel of about 170 um between them, and the logic fills the right side. Check on which edge the pins
  really are before you trust this.
- Leave a halo, and check that there is routing room at the pins: 32 bits in, 32 out, address and tie-offs each.

Test logic: a pattern written and read back over the host pins, both memories registered on inputs and outputs, at a
clock period of 16.67 ns.

After the run, check all of these, and never only that the job is green:
1. The log of the extendpowerstripes step lists stripes on BOTH macros.
2. LVS matches.
3. irdrop.rpt says that all shapes on VPWR and VGND are connected.
4. Precheck passes, with KLayout DRC. Magic errors inside the memories are expected. List any that are outside.
5. Gate-level simulation reads back what was written.
6. Setup and hold at every corner, and the memory's clock-to-output delay at the slow corner.
Never edit only the LEF to get through precheck.

Done when all six are answered with evidence. If one fails after a full day: stop, show me what you tried, and give
me the cost of the fallback in docs/spec.md. The decision is made in Z5.
```

---

## Z3. Independent judges for UART, SPI and I2C

```
Build test/judges/: Python classes for cocotb 2.1 that sit on the pads and know the protocol from its standard, not
from our programs. They decide who is right, so they must be simple, and they must not share code with Kaan's.

- UART device: any rate, 7 or 8 bits, parity, stop bits, clock error, jitter, and planted errors (bad parity, missing
  stop bit, short false start, break).
- SPI device and controller: four modes, output delay in ns, chip select that rises at any moment, any word length.
- I2C target (24C02), controller, and bus checker. The checker measures every timing limit of the specification
  (NXP UM10204) and says which was broken, at what time and by how much. Pads are wired-AND with a pull-up and a rise
  time. The target can refuse a byte, stretch the clock, and hold SDA low.
- Pad checker, always on in every test: an open-drain pad is never driven high, no pad has X after reset, and all pads
  are released in reset.
- A recorder that writes the pads as a VCD file and as a file that sigrok-cli reads. Where sigrok has a decoder, run
  it, and compare its result with ours. If sigrok is missing, the test says so and does not pass in silence.

All times are real times in ns, not our clock. A device outside has its own clock.

Test the judges against each other without our chip: UART to UART, SPI controller to device, I2C controller to
target. Then plant one error of each kind and show that it is reported.

Done when the judges pass against each other, and every planted error is found.
```

---

## Z4. Chip test bench and host driver, running before the RTL exists

```
The whole chip arrives at merge 3. Your test bench must be ready before that, so build it against the model.

1. test/hs_host.py: an SPI controller in cocotb that speaks the host link of docs/interfaces.md, with functions to
   read and write registers, load and check a program, start, stop, send and receive bytes, read status and history.
2. One interface with two backends: the RTL through its pins, and Kaan's model (tools/hindsight). The same test runs
   on both. A test that passes on the model and fails on the RTL points at the RTL, and the other way round.
3. test/test_chip.py, first set:
   - reset values of every register, all pads released, ID
   - write and read back every register and both memories
   - CS that rises after every possible bit
   - each program in programs/ with its judge from Z3
   - UART, SPI and I2C at the same time on different pads
   - reset in the middle of traffic, then load and run again
4. Update test/Makefile and info.yaml for the file list in docs/interfaces.md, with the SRAM models from the PDK.
   Keep a switch SRAM=0 for fast runs with flip-flop memories.
5. The gate-level run uses only pins. So nothing in test_chip.py may look inside the design. Tests that need the trace
   port go into a separate file that gate level leaves out.
6. Keep the first set under 5 minutes on GitHub. Long random runs go into a job that runs at night.

Until the RTL is there, run everything on the model, and build an empty top module with the right ports so that the
Makefile is tested too.

Done when the whole first set passes on the model, and runs against the empty top with clear failures, not crashes.
```

---

## Z5. First hardening of the real chip, and the SRAM decision

```
Harden the real RTL at 8x4 for the first time, as soon as Y9 exists, even if it is not finished. The aim is to learn.

1. Take main after merge 3. If Y9 is on Yisheng's branch before that, do not wait: harden it from a trial branch. Bring over the floorplan and settings from the SRAM trial. Set tiles to "8x4" and
   CLOCK_PERIOD to 16.67. Everything else in src/config.json stays as the template has it. For each key that you
   change, write the reason in docs/layout.md.
2. Constraints: write one SDC file, used for both PNR_SDC_FILE and SIGNOFF_SDC_FILE. It replaces the defaults, so it
   must hold everything: the clock, its uncertainty, input and output delays, loads. Tiny Tapeout estimates 10 ns for
   the way through pads and mux and back. The first synchronizer flip-flops need no input timing. rst_n is
   synchronized: give the path to the synchronizer a false path, and nothing else.
3. Report: run time (GitHub stops at 6 hours), area used, congestion, worst setup and hold slack at every corner with
   the ten worst paths by name, antenna, DRC, LVS, IR drop.
4. For each path that fails, say whether it is a matter of placement or of logic. Placement is yours: density
   (PL_TARGET_DENSITY_PCT), halo, pin side. Logic is Yisheng's: send him the path in words, for example "T of the
   thread in stage 2, through the horizon compare, to the enable of all registers".
5. Do not tune FP_CORE_UTIL. The tile is fixed.
6. The SRAM decision: keep them, or take the fallback in docs/spec.md. Give me the evidence on one page.

From now on, harden after every merge into main, and keep one table in docs/layout.md: date, commit, cells, area,
slack, run time, result. We must always have a green commit to go back to.

Done when the table has its first row, and all three of us know the decision.
```

---

## Z6. Lockstep: random programs on RTL and model

```
Run the same random programs on the RTL and on tools/hindsight, and compare every finished instruction. This finds
the bugs that no one thinks of.

How to compare: by thread, instruction by instruction, with the fields in docs/interfaces.md, "Trace port". Do not
compare clocks. The promise says that the clock of an instruction is free. Compare the pads too: every change, with
its exact clock, because outputs are timed. Where a sync read NOW, feed the value that the RTL saw into the model, so
that both go on from the same T. Explain this in docs/verification.md: it is the one place where they touch.

The generator:
- Programs that do something. Pure noise halts or hangs at once. Build them from pieces: loops with a limit, waits
  with a timeout, drives behind a sync, mark and back with work in between, CRC and RUN, FIFO traffic, memory access.
- Pads with random activity that suits the program: slow, fast, every clock, silent for a long time.
- 1 to 4 threads, random maps with threads that share pads, random open drain, TRK, POLY and PER.
- Turn single features up and down by seed, so that some runs are nearly all WAIT and others nearly all STEP.
- Push the edges: time wrap, log wrap, full queues, full FIFOs, T far ahead and far behind, marks that die.
- Random stall_req on the RTL in half of the runs.

Coverage, measured, not assumed: every instruction, every field value of STEP and WAIT, every condition both ways,
every flag raised and cleared, and these pairs: STEP that waits for queue and horizon at once, escape and event in
one entry, timeout exactly on an event, back while the walker reads, drive at T = NOW and NOW + 1, two threads that
push into one FIFO, log write in the same clock as a read.

When there is a mismatch: shrink it by itself to the shortest program and the shortest pad activity. Send Yisheng or
Kaan at most 20 lines. Decide who is wrong by quoting docs/isa.md. If it does not decide, it is a spec question.

Every mismatch becomes a named test that stays.

Volume: 1,000 programs by January 7, 20,000 by January 12, in a nightly job.

Done when coverage has no holes that you cannot explain, and the last 5,000 programs in a row found nothing.
```

---

## Z7. Proofs of the small parts

```
Use SymbiYosys. Put everything into formal/, with one script that runs all of it and fails on anything that is not a
clean pass. The ports of these modules are fixed in docs/interfaces.md.

hs_fifo: nothing lost, doubled or reordered, for any sequence of push, pop and flush. Follow one marked byte through
it. Prove it without a depth limit (induction).

hs_actq, the most important one:
- an action with time t changes the wires on exactly the clock that docs/isa.md says, whenever it was pushed in time
- late rises if and only if an action leaves after its time
- order is kept, and at most one leaves per clock
- after flush, all wires are released
Let the solver choose now freely, so that the wrap is covered.

hs_pads:
- a pad is never driven high while any thread drives it low
- a pad that only open-drain wires use is never driven high, for ANY contents of the queues. State exactly what you
  assume about the input, and prove that the core gives it.
- value and enable change together, and both come from flip-flops

hs_log: every change of a watched pad gets an entry, in order, with the right time, unless LOGDROP is up. H is never
later than the last entry that can be read. Use a small memory (16 entries) for this.

Reset, on the whole chip: from any state, one clock of reset gives released pads, no running thread and empty queues.
Start from a free state and not from zero, because flip-flops wake up in any state.

For every property: a cover statement that shows the interesting case can happen, and a planted bug that makes it
fail. A proof that cannot fail proves nothing. List each property as: name, meaning in one sentence, bounded (how
deep) or unbounded, time, planted bug that it catches.

Done when the script passes, and the table is in docs/verification.md.
```

---

## Z8. The promise: proof that stalls cannot change a result

```
docs/architecture.md, "The promise", is our strongest claim. Prove as much of it as the tools can carry, and say
exactly where the proof ends.

Statement: two copies of the core get the same program, the same log and the same bytes from the host, but different
stalls. If no flag rises in either one, then for each thread the sequence of finished instructions, with all their
results, is the same.

1. Build a miter: two copies of hs_core with their walkers. One reads stall_req as 0, the other gets a free input. The
   log is one shared memory with free contents, times rising, small (8 entries) and with short times (8 bits). Both
   queues are present.
2. The two run at different speeds, so compare by instruction count: write down the k-th finished instruction of each
   thread for a k that the solver chooses, and compare the two records.
3. sync reads NOW and is the only door for real time. Give both copies the same free value at the k-th sync. Say in
   the text that this is the assumption, and why it is fair.
4. Start with one thread and the groups ALU, JMP and TIME. Then STEP. Then WAIT. Then two threads. Report how deep
   each goes and how long it takes. If the full core is too big, prove these by themselves, without a depth limit, and
   show on paper that together they give the statement:
   a. an instruction that waits changes nothing
   b. settled from the walker means that the wires at T are final: no later entry can change them
   c. an instruction that finishes reads nothing but its own registers, the wires at T and its FIFO
5. Plant three bugs: a STEP that queues its drive before it waits for the sample, a walker that reports settled one
   clock early, a jump that reads the queue's fill level. Each must be found.
6. The other side, by simulation: the same test with 100,000 random pairs on the real sizes.

Write one page for docs/verification.md: the statement, what is proved without limit, what up to which depth, what is
only tested, and what is assumed. Do not write "proved" where it is "tested". The judges know the difference.

Done when that page is finished and all three planted bugs are found.
```

---

## Z9. Protocol and fault tests on the whole chip

```
Run the protocols on the RTL through the pins, with your judges, and then make the world outside unfriendly.

For each protocol, 1,000 random transfers and then these faults. For each fault, the right answer is written down
first: what the program must report, and that the next good transfer works.
- UART: clock error to 3%, jitter to 5% of a bit, bad stop bit, bad parity, false start, break, a byte in the middle
  of a reset
- SPI: chip select that rises at each bit, clock that stops for 1 ms, device that answers up to 40 ns late, all modes
- I2C: NACK at the address and at each byte, stretching in every clock phase, SDA stuck low, lost arbitration, repeated
  start, STOP in the middle of a byte

Then the tests that only we have:
- unknown baud rate, 200 random rates from 9600 to 10 Mbaud, first byte must be there
- a burst that is faster than the program, up to the point where LOST must rise, and one entry beyond it
- freeze on a fault, read the history, replay it, and get the same trace
- one thread jumps to another thread's mark
- four threads, four protocols, one hour of simulated time in pieces, with nothing that disturbs anything
Reaction time: measure the clocks from edge to answer for all turn positions, and send the worst to Kaan and Yisheng.
docs/isa.md says about 18.

Silent errors: a result is wrong, and no flag is up, and no program reported anything. For each one that you find, decide
with the team if it is a bug or a limit that we document.

Done when a table with fault, expected, seen and result has no open row, and the silent errors are explained.
```

---

## Z10. Test the tests with planted bugs

```
A green test suite only means something if it goes red for a bug. Measure that.

1. Write test/mutate.py. It changes one thing in a copy of the RTL, runs the suites, and records which one noticed.
   Kinds: < becomes <=, a constant plus or minus one, a missing reset, two swapped signals, an inverted condition, a
   dropped enable, a wrong bit range, a missing case.
2. First 25 bugs by hand, chosen to hurt. Among them: action one clock early, action one clock late, stamp off by one,
   H one too high, mark that lives too long, trk with PER instead of PER/2, escape that loses against the event, MSB
   and LSB mixed up for ISR, open drain ignored for drive B, decnz that counts only when it jumps, FIFO that drops on a
   push and pop in one clock, wrap handled as unsigned.
3. Then at least 300 made by the script, spread over the files by size.
4. Run the fast suite first, then lockstep, then proofs, and stop at the first one that notices.
5. For every bug that survives: decide whether it changes nothing (say why), or shows a hole (write the missing test).
   Never call it "changes nothing" without an argument.
6. Report: caught by which suite, survived, changes nothing. Give both the raw number and the number after your new
   tests. A raw number of 100% is not believable. Do not tune it.

Done when no survivor is unexplained, and the table is in docs/verification.md.
```

---

## Z11. Final layout and gate-level runs

```
Start after merge 4. Harden the final RTL and prove that the layout is the chip we tested.

1. Harden at 60 MHz. Hand logic problems to Yisheng by January 12 at the latest. If 60 MHz fails with only small
   negative slack, try in this order: density, macro halo, synthesis strategy, hold margins. If it still fails, bring
   me the trade: 50 MHz makes low-speed USB and 10 Mbit/s bits uneven. Show which programs change.
2. Setup and hold slack at every corner, with zero violations. Also slew, load and fanout. If the flow prints a
   warning, list it and explain it. "Flow complete" is not the same as clean.
3. DRC, LVS, antenna, IR drop with all power shapes connected, all prechecks.
4. Gate level, on the netlist from this very run, with Icarus 13: the whole of test/test_chip.py, with load and run
   for UART, SPI and I2C. Flip-flops start unknown. If X spreads, find the missing reset. Do not force values.
5. Compare: the waveform on the pads in gate level equals RTL, clock by clock, for each protocol.
6. Tag rtl-freeze. Write the run link, the commit and the hash of the GDS into docs/layout.md.
7. If the run comes near 6 hours: harden locally and use Tiny Tapeout's custom GDS action. Prepare this by January 11,
   not on the last day.
8. A picture of the layout with the blocks marked, for the README.

If there is no green run on January 13: take the last green commit from your table. A smaller chip that is finished
beats a better one that is not.

Done when every line above has a link or a report behind it.
```

---

## Z12. Reports

```
Write docs/verification.md and finish docs/layout.md and docs/info.md. The reader is an engineer who does not believe
us yet. Short sentences, plain words, no adjectives that praise.

docs/verification.md:
1. One table at the top: claim, how checked, result, link. Use these words exactly: PROVED (no limit), PROVED TO DEPTH
   n, TESTED (how many), NOT CHECKED.
2. Why the model and the RTL are independent, and where they are not. Both were written from one document, with help
   from the same AI. An error in the document reaches both. Say what we did about that: judges from the standards,
   sigrok, and programs written by someone who had only the documents.
3. The promise, from Z8.
4. Every bug found: what, where, which method, on which day. Say which method found the most.
5. Planted bugs, from Z10.
6. Known gaps. No silicon, no FPGA. The SRAM power scheme is not proven in silicon. Pad delays are estimates.
7. How AI was used in verification: from docs/ai-log.md, with at least five examples of what it got wrong and how that
   was noticed.

docs/info.md: the data sheet page. Pins, how it works in 150 words, how to test on the demo board step by step, parts
that are needed outside, such as pull-ups for I2C.

info.yaml: title, all authors, clock_hz, tiles, top module, source files, every pin with a name.

Then check the hard requirements R1 to R11 in docs/spec.md one by one, with a link each. An empty cell goes to its
owner the same day.

Last: clone the repo into an empty folder on another computer, follow the README, and write down every place where you
had to guess.

Done when R1 to R11 all have links, and the fresh clone works.
```
