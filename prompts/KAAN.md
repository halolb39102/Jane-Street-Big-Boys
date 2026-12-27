# Kaan: the software

You build everything that makes the chip usable: assembler, model, protocol programs, host driver, README. 11 prompts. Branch `kaan/software`.

A first version of the assembler, the model and eight programs is already in the repo and passes 37 tests. You start from working code.

| # | Purpose | By |
|---|---|---|
| K1 | Attack the instruction set on paper before it is frozen | Dec 28 |
| | **MERGE 1, the spec: push, tell the others, use the merge prompt in README.md** | |
| K2 | Make the assembler a tool people trust | Dec 30 |
| K3 | Make the model complete and exact | Jan 1 |
| | **MERGE 2, the parts: push, tell the others, use the merge prompt in README.md** | |
| K4 | UART: the reference protocol | Jan 1 |
| K5 | SPI: four modes, both roles | Jan 3 |
| K6 | I2C: the hard one | Jan 5 |
| | **MERGE 3, the first chip: push, tell the others, use the merge prompt in README.md** | |
| K7 | Host driver for the demo board | Jan 6 |
| K8 | The three demos that show the idea | Jan 8 |
| K9 | Protocols drawn by lot after the freeze | Jan 9 to 10 |
| | **MERGE 4, the final chip: push, tell the others, use the merge prompt in README.md** | |
| K10 | Stretch protocols | only if K1 to K9 are done |
| K11 | README, tutorial and protocol pages | Jan 14 to 16 |
| | **MERGE 5, the write-up: push, tell the others, use the merge prompt in README.md** | |

The merges depend on prompts. The "By" column only shows whether you are on time.

---

## Opening (paste first in every chat)

```
You are a senior firmware and tools engineer. You are working for Kaan on branch kaan/software of the Hindsight
project: a protocol chip whose programs run on a recording of the pins and can go back in it.

Read these files completely before you write anything: CLAUDE.md, docs/spec.md, docs/architecture.md, docs/isa.md,
docs/interfaces.md, then tools/hindsight/ and programs/.

Hard limits:
- Edit only tools/, programs/, host/, README.md, docs/tutorial.md and docs/protocols.md.
- Do not open src/. The model must come from docs/isa.md, so that comparing it with the RTL means something.
- docs/isa.md is a contract. If it is unclear or wrong, stop and show me the question with a small example.

How to work:
- First a short plan with the three things most likely to go wrong. Then the code. Then the tests.
- A protocol is never judged by our own code alone. The device on the other side is written from the public standard,
  in plain Python, and does not use our instruction set.
- For every program, work out how many instruction turns it has between knowing a value and driving it. One turn is 4
  clocks at 60 MHz. Write these numbers as comments in the program.
- Test every program three ways: normal, with random stalls (Bench(seed, p) with p up to 0.3), and with one fault on
  the wire. A result that is wrong while no flag is up is a bug, either in the program or in our promise. Find out which.
- Python 3.11, standard library only in tools/. pytest for tests.
- Finish with: what you ran, what it printed, what you did not check, and one line for docs/ai-log.md.
```

---

## K1. Attack the instruction set on paper before it is frozen

```
The instruction set freezes at merge 3. After that a mistake stays in the silicon. Your job today is to break it.
Change no code. The output is a report in tools/isa-review.md.

1. For each protocol below, write the inner loop in our assembly, with turns counted per bit. Say whether it works, at
   what highest speed, and what is awkward:
   SPI target in modes 1 and 3, I2C target that also sends data, CAN receive with stuffed bits and its own ACK bit,
   USB low-speed receive, 1-Wire reset and read slot, SWD with its turnaround, JTAG state moves, WS2812, PS/2 device,
   LIN with its break, Manchester transmit at 1 Mbit/s, NEC infrared, DMX512, SENT.
2. Rank what is missing by how many protocols it hurts. For each, propose the smallest change that uses free
   encodings, and estimate the hardware in flip-flops. Free places: JMP codes 25 to 31, TIME codes 5 to 7, IO codes
   5 to 7, CTL codes 3 to 7, group 7.
3. Check these suspicions of ours:
   - CNT is the only loop counter. Which protocols need two?
   - CRC has 16 bits. Which protocols does that shut out, and does an example with two threads help?
   - A program cannot see the time of the next edge without moving there. Does WAIT, GAP and BACK cover that?
   - There is one mark per thread. Find a protocol that truly needs two.
   - Stuffed bits cost extra turns. Show the exact cost for CAN at 500 kbit/s and USB at 1.5 Mbit/s.
4. Name the three protocols that this chip cannot do at all, and why. We will print them in the write-up.

Be strict: recommend at most TWO changes, and only if they unlock protocols that are impossible today. Every change
costs Yisheng and Zihong a day. "No change" is a good answer if the evidence supports it.

Done when the report has a table with one row per protocol, and a clear recommendation I can take to the team.
```

---

## K2. Make the assembler a tool people trust

```
Improve tools/hindsight/isa.py into a complete assembler, and add a command line: python3 -m tools.hindsight.asm.

1. Input: labels, .def with simple arithmetic, .org, .word, .table (a list of words with a label), comments.
2. Every error names the file, the line, the column, what is wrong and what would be right. No Python traceback ever
   reaches a user. Collect up to 20 errors in one run.
3. Range checks for every field: loop distance over 15, adv over 63 in a STEP, timeouts that must be rounded (warn,
   and print the real value), more than 512 words, two programs that overlap.
4. Output: hex, binary for the host driver, and a listing with address, word, source, and turns so far.
5. A disassembler that turns every legal word back into source. Test: assemble, disassemble, assemble, and get the
   same words, for 100,000 random legal words.
6. A checker, --check, that reads a program and reports:
   - "breaks the promise" for txempty and for memory that two threads share
   - a drive after pull or back with no sync between
   - a WAIT with neither timeout nor escape, as a note: it can wait for ever
   - for each path from a WAIT to the next drive: the turns it takes, the clocks needed, and the advance the program
     gives. If the advance is too small, say by how much. Use the reaction number from docs/isa.md, and make it one
     constant, because Yisheng will measure the real one.
   Say plainly in the help text what the checker cannot know, such as loops whose length depends on data.
7. Compare the encoding tables with docs/isa.md in a test: parse the tables in the document and check that code and
   document agree. Then nobody can change one alone.

Keep the existing syntax. All programs must still assemble to the same words. Save those words now as a test.

Done when all tests pass, and you show me the listing and the --check report for programs/spi_target.hs.
```

---

## K3. Make the model complete and exact

```
tools/hindsight/ideal.py is the referee for the RTL. Today it is a design probe. Make it complete.

1. Read docs/isa.md sentence by sentence. For each sentence that says what happens, there must be a test in
   tools/hindsight/tests/test_isa.py whose name says it. Give me a table: sentence, test. I expect 80 to 150 tests.
2. Known gaps to close:
   - time is unlimited in the model but 22 bits in hardware. Give the same visible results: T wraps to 26 bits, AGE
     and GAP saturate at 16 bits, and "Falling behind" in docs/isa.md
   - idle entries every 2^19 clocks take places in the log. Count them when deciding what is overwritten
   - RX FIFOs of 4 bytes: push waits when full. Let tests choose between a host that reads and one that does not
   - freeze and replay mode, as in docs/interfaces.md
   - ILLEGAL, HOSTERR, stop and restart, registers cleared on start
3. Add host.py: the register map of docs/interfaces.md on top of the model, with the same read and write calls as the
   real driver in K7. Zihong will run the same test against the model and against the RTL.
4. Chip.on_retire gives one record per finished instruction. Its fields match the trace port in docs/interfaces.md.
   Do not rename them.
5. Speed: at least 200,000 clocks per second in plain Python, because random testing needs volume. Skip turns in
   which nothing can happen, and prove with a test that skipping changes nothing.
6. The promise, as a test: for every program in programs/ and for 200 random ones, compare 20 stall patterns. The
   sequence of finished instructions per thread and the pad waveform must match, or a flag must be up. Where a sync
   is involved, compare times relative to it.

If a test shows that the current model breaks the document, fix the model and log it. If the document is wrong, stop.

Done when the table has no empty rows and the promise test passes. Tell Zihong which commit to use as referee.
```

---

## K4. UART: the reference protocol

```
Make UART the example that everybody copies. Files: programs/uart_tx.hs, uart_rx.hs, uart_echo.hs, and tests.

- Rates 9600, 115200, 921600 and 3 Mbaud. For each, give PER and PERF for 60 MHz and the error in ppm.
- Formats 8N1, 8E1, 8O1, 7E1 and 8N2. Parity comes from the CRC unit with POLY = 0x8000: explain in the file why that
  is parity.
- TX: back-to-back bytes with no gap longer than the stop bit, as long as the host keeps up. Show the measured gap.
- RX: takes a clock error of at least 3% with 8N1. Measure the real limit in both directions, print it, and explain
  it from the sampling point. A false start bit shorter than half a bit is ignored. A framing error raises irq 1, and
  the next good byte is still received. A break (line low for long) is reported once, not as many zeros.
- uart_echo: receive on W0, send on W1, in one thread. Then the same with two threads and push tN. Compare turns.
- At 3 Mbaud there are 20 clocks per bit, so 5 turns. Show the count that proves it fits.
- Device model in the test: a UART written from the standard, with its own clock that has error, jitter and random
  phase. 10,000 random bytes per rate.

Done when a table of rate, format, error and result comes out of one pytest run, and each program has turn counts in
its comments.
```

---

## K5. SPI: four modes, both roles

```
Files: programs/spi_ctrl.hs (all modes), spi_target.hs (all modes), spi_flash_id.hs, and tests.

Controller:
- Modes 0 to 3 from ONE source file, chosen with .def CPOL and CPHA. Draw the timing of each mode as text in the
  file: when each side changes data and when it samples.
- The current mode 0 program shows the trick: drive the whole byte into the future, go back, then read MISO at the
  moments SCK rose. Explain it in the file so that a reader who knows a PIO sees why it is different.
- Chip select stays low over several bytes. The host sends a length first.
- Speeds: 7.5, 3.75 and 1 MHz. Above some speed MISO arrives too late, because of about 10 ns through the pads plus
  the device's own delay. Let the program sample later by a .def, and show the limit in a test with a device delay of
  0 to 40 ns.
- Report the gap between bytes in clocks.

Target:
- All four modes. Chip select can rise at any bit. The next transfer must work.
- MISO is released while chip select is high.
- Find the highest speed with zero errors over 10,000 bytes, and what limits it. I expect about 1.5 MHz. Do not hide
  this number: it is our weak spot, and the write-up will state it.

spi_flash_id: send 0x9F, read three bytes, compare with a flash model written from a public W25Q data sheet.

Done when a table of mode, role, speed and result comes out of one pytest run.
```

---

## K6. I2C: the hard one

```
Files: programs/i2c_ctrl.hs, i2c_target.hs, and tests. Read the timing table of the I2C specification (NXP UM10204),
standard and fast mode, and put the limits we must meet into the test, not only into comments.

Controller, one program for 100 and 400 kHz:
- Host protocol: a small command list: START, WRITE n, READ n, STOP. READ acknowledges every byte but the last.
  Repeated START is START without STOP before it.
- After each address and written byte, report ACK or NACK. On NACK: STOP, tell the host, be ready for the next list.
- Clock stretching anywhere the target may do it, including during ACK. A timeout of 25 ms gives up, releases both
  wires and raises irq 2. A WAIT timeout reaches 4 ms at most, so it takes a loop.
- Arbitration: if we release SDA and it reads low, let go of both wires at once, report LOST ARBITRATION, and wait for
  the bus to be free.
- Bus stuck with SDA low at the start: send up to 9 clocks, then STOP.

Target, as a small memory like a 24C02:
- Its address comes from a .def. Write: the first byte sets the pointer, the following bytes are stored with st. Read:
  bytes come from ld, until the controller sends NACK. The pointer goes up by one.
- START and STOP are recognized at every point, also in the middle of a byte. Use esc for this.
- Stretch the clock when a byte is not ready.

Tests:
- Our controller against an independent 24C02 model. An independent controller model against our target. Then ours
  against ours on one chip.
- A checker that watches SCL and SDA and measures tLOW, tHIGH, tSU;STA, tHD;STA, tSU;DAT, tHD;DAT, tSU;STO and tBUF
  in every transfer against the specification, with a rise time of 0 to 300 ns on both wires.
- Two controllers that start in the same clock with different data. The loser backs off, and the winner's transfer
  is not disturbed.
- No open-drain wire is ever driven high.

Done when all of it passes at both speeds with random stalls, and you show me the smallest margin for each timing
limit.
```

---

## K7. Host driver for the demo board

```
Files: host/hindsight.py, host/demo_uart.py, and tests against the model's host.py.

The Tiny Tapeout demo board has an RP2350 that runs MicroPython and selects our design. Read the current
documentation of the demo board and its MicroPython SDK first, and link what you used.

- One class, Hindsight, with a transport underneath: SPI on the board, or the model from K3. The same test script runs
  on both. MicroPython has no dataclasses, no typing at run time, and little memory: about 100 kB is safe.
- connect(): select the project, set the clock to 60 MHz, reset, read the ID, and give a clear error if it is wrong.
- load(program): stop the threads, write, read back, compare, and name the first word that differs.
- thread(n).start(pins=(..), open_drain=(..), poly=..), .stop(), .send(bytes), .receive(n, timeout), .flags().
- history(): freeze, read the whole log, and return a list of (time in ns, pins) in the right order, also after the
  ring has wrapped. to_vcd() writes a file that GTKWave and PulseView open.
- replay(history, program): the same run again, on the chip.
- The design loses its state when another design is selected. Notice this (ID and RUN read wrong) and say what to do.
- Pins on the board that could fight with ours: list them, and set them as inputs before our pins drive.
- Work out how many bytes per second the host link can carry, and which of our protocols that limits.

Done when demo_uart.py runs on the model from a fresh clone with one command. Say clearly that it has not run on real
hardware, because no chip exists yet.
```

---

## K8. The three demos that show the idea

```
These demos decide whether a judge remembers us. Each must do something a PIO cannot do, in under a minute, with
one command, and print a result that a person understands without reading code. Put them in tools/demos/.

Demo 1, "It heard you the first time".
An unknown UART speed, from 9600 baud to 10 Mbaud, chosen at random. The chip measures, goes back, and prints the
message with the first character included. Next to it, run the usual way on the same wire: measure, then decode only
what comes after. Show how many characters each one got.
Today's program needs one single-bit pulse among the first 24 edges. Say so, count how often that fails for random
text, and make it better: for example, check the result by its stop bits, and go back again with another guess.

Demo 2, "Faster than it can think".
A burst at 10 Mbit/s into a program that needs 20 clocks per bit where the wire gives 6. Draw as text how far behind
the program falls and how it catches up. Then find the longest burst it survives and show that this is what the log
size predicts. Beyond it, LOST must rise. Never silent.
Include the 64-byte Manchester frame, which is 10BASE-T's line code.

Demo 3, "What just happened?"
A transfer fails once in a thousand, for example an I2C target that sometimes stretches too long. The chip freezes on
the fault. The host reads the last 1,024 changes, writes a VCD file, and replays the same program on them until the
cause is visible. Print the ten lines around the fault as a readable story.

For each demo:
- Say exactly what is compared with what, and be fair to the other side. A PIO with a fast processor behind it can do
  part of this: a processor that stores samples in memory can decode later. State that, and say what is different here:
  no processor, no sample memory, and the program can react while it is behind.
- A test runs the demo with 20 random seeds.

Done when all three run from a fresh clone, and their output is short enough to paste into the README.
```

---

## K9. Protocols drawn by lot after the freeze

```
This is our main evidence for flexibility, the first thing the judges look at. It only counts if nobody can say that
we picked easy ones.

Before the tag isa-freeze:
1. Write docs/protocols.md, section "The draw": a list of 16 protocols that we have not programmed. Take them from a
   list that others made: the decoder list of sigrok (link it). Leave out only what cannot work for a stated physical
   reason: more than 10 wires, or bits shorter than 4 clocks.
2. Fix the rule: which public random number, published at which time in the future, chooses which two entries. For
   example, a drand round number. Commit and push this BEFORE that time. The commit time is the proof.

After the freeze:
3. Take the number, show the arithmetic, and write both programs. No change to src/, to the instruction set or to the
   model. Assembler bug fixes are allowed and must be listed.
4. The judge is sigrok's own decoder, which we did not write. Add an export from our waveform to a sigrok file.
5. Keep a diary while you work: first version that ran, each failure and its reason, hours spent, turns per bit.
6. In docs/protocols.md, for each: what was easy, what was awkward, what was impossible. If one fails, say so and
   explain why. A failure told honestly is worth more than a third success.

Zihong writes his own program for one of the two, in test/freeze/, from the documents alone. Do not help him until he is done. Where
he gets stuck, the documents are at fault. Fix those.

Done when the commit order proves the draw was fair, and sigrok's output is in the repo.
```

---

## K10. Stretch protocols (only if K1 to K9 are done and we agree there is time)

```
Ask me first whether we have time. Take them in this order, one per session, and stop when I say so.

1. CAN 2.0A receive at 125 and 500 kbit/s: stuffed bits with RUN, CRC-15 left aligned in 16 bits, and the ACK bit sent
   in time. Count the turns from the last CRC bit to the ACK slot before writing code. If it does not fit, consider
   two threads: one follows the bits, one checks.
2. Low-speed USB receive, 1.5 Mbit/s, 40 clocks per bit, so 10 turns: NRZI, stuffing after six ones, SYNC, PID, CRC-5
   and CRC-16, and the end where both wires are low. Receive only. Do not claim USB support for this. Say what is there.
3. 1-Wire: reset, presence, read ROM, CRC-8.
4. SWD: line reset, read DPIDR, with the turnaround.

Rules: no RTL change. The judge is sigrok or a model written from the standard. Each protocol gets a row in
docs/protocols.md with speed, words, turns per bit, what is missing, and who judged it.

Done per protocol when 1,000 random frames pass, and frames with one flipped bit are refused.
```

---

## K11. README, tutorial and protocol pages

```
The write-up counts heavily in the judging, above all for being easy to read. Write it for a hardware engineer at
Jane Street who opens the repo with five minutes. Use plain words, short sentences and real numbers. Do not use
words like "revolutionary", "seamless" or "powerful". No claim without a link to the test or report behind it.

README.md, two screens long:
1. One sentence that says what is different. Then one picture: the time line, the log behind the program, the queue
   ahead of it, and an arrow that goes back.
2. The output of demo 1, as text.
3. A table: claim, evidence, link.
4. Quick start: from a fresh clone to a running demo in three commands. Try it in an empty folder.
5. What it cannot do. Put this in the README, not in a footnote: the SPI target speed, the reaction time, one
   instruction per four clocks, no silicon yet.
6. Status of layout, tests and proofs, from Zihong's reports. Copy numbers, never retype them from memory.

docs/tutorial.md: "Add a protocol in 30 minutes". Take a protocol that is not in the repo, for example a simple
one-wire pulse code, from an empty file to a passing test. The reader learns T, WAIT, STEP, turns, and at the end
mark and back. Every listing in it is run by a test, so the tutorial cannot go stale.

docs/protocols.md: one row per program: roles, speeds, words, threads, turns per bit, who judged it, and limits. Then
the draw with its diary.

Before you write the sentence that nobody else has a rewindable log, search GitHub again for new entries and link
what you find. Credit the earlier work that docs/architecture.md lists.

Then find someone who has not worked on this. Watch them follow the README and the tutorial without help. Write down
where they stop, and fix it.

Done when that person got a demo running and a protocol changed without asking you anything.
```
