# Verification report

State: December 27, 2026. **The whole chip in Verilog has not been tested yet.** `hs_core.v` and `hs_host.v` were finished the same evening on `yisheng/rtl` and are not in this branch. What is written here as tested ran on Kaan's model, and what is written as proved holds for five of Yisheng's blocks at commit `62e9b14`. `hs_log.v` changed after that, so its proofs have to run again.

Words used: **PROVED (no limit)**, **PROVED TO DEPTH n**, **TESTED (how many)**, **NOT CHECKED**. All numbers are MEASURED on Zihong's Mac unless marked. There is no GitHub run yet.

## 1. Claims

| Claim | How checked | Result | Where |
|---|---|---|---|
| Actions leave on exactly their clock, in order, and LATE is right | induction on `hs_actq` | PROVED (no limit) | `formal/prove_actq.sv` |
| The byte FIFO loses, doubles and reorders nothing | one marked byte | PROVED (no limit) | `formal/prove_fifo.sv` |
| The log has every pin change, with the right time | induction on `hs_log` | PROVED (no limit), for the version of `62e9b14` | `formal/prove_log.sv` |
| Low wins on a pad, and a released pad does not glitch | induction on `hs_pads` | PROVED (no limit) | `formal/prove_pads.sv` |
| R11: an open-drain pad is never driven high | queue and pads, if the core never pushes such an action | PROVED (no limit) for that part. The core's part: NOT CHECKED | `formal/prove_od.sv`, `prove_pads.sv` |
| R10: known state from `rst_n` | queue, pads and log, from any state | PROVED (no limit) for these. Whole chip: NOT CHECKED | same files |
| The RTL does what `docs/isa.md` says | lockstep with the model | NOT CHECKED. The programs, the comparison and the coverage are ready | `test/lockstep.py` |
| Stalls cannot change a result | pairs of runs on the model | **Not true for `mark`, see bug K-c.** With that rule corrected: TESTED (100,000 pairs) | section 4 |
| UART, SPI and I2C work, also with faults | our own judges on the pins | TESTED on the model (1,000 transfers per protocol and direction, 92 fault rows). On the RTL: NOT CHECKED | section 5 |
| I2C target | judges and bus checker | **Two bugs open: K-a, K-b** | section 6 |
| Gate level, timing of the real chip | | NOT CHECKED | |

## 2. Open bugs

These tests stay red until the bugs are fixed. All three are in Kaan's files. Nothing was changed there.

**K-a. `programs/i2c_target.hs`, short version (FULL=0): a false LATE.**
- *Smallest case:* the acknowledge after a data byte, `ack: step adv=24 a=W1:0`. SCL falls at clock 2792, the action is for 2816 and leaves at 2817. It happens at one of four turn positions.
- *Expected:* no flag. `docs/isa.md:31`: an action that leaves after its time raises LATE. So the program leaves itself too little time.
- *Seen:* STATUS 0x0F000004, IRQ 11000. `SEED=1 BACKEND=model python3 test/parallel.py test_chip test_i2c_target_short`
- *Note:* 28 clocks work in our bench, but then his `test_on_chip_loopback[100]` fails. The number is his decision.

**K-b. `programs/i2c_target.hs`, FULL=1: SDA changes too late for Fast-mode.**
- *Expected:* at most 900 ns after SCL falls, tVD;DAT and tVD;ACK in NXP UM10204, Table 11.
- *Seen:* 1,259 ns with a rise time of 250 ns. `step adv=56 a=W1:z` lets go of SDA without holding SCL. `SEED=1 BACKEND=model python3 test/parallel.py test_chip test_i2c_target`

**K-c. `tools/hindsight/ideal.py`: a stall changes the result of `mark` and `back`, and no flag rises.**
- *Smallest case:* W0 falls at clock 100.

  ```
  adv 94        ; T = 110
  mark
  back
  mov X, AGE
  halt
  ```
- *Expected:* X = 10, always. `docs/isa.md:36`: AGE is the time from the last TRK change at or before T. A stall must not matter.
- *Seen:* X = 65,535 if `mark` runs at clock 4, X = 10 if it runs at clock 120.
- *Cause:* `mark` does not wait for the horizon, so at that moment the change at clock 100 is not in the log. The model saves "no TRK change", and `back` never looks between the mark's place and T again. `trk` after a `back` is wrong in the same way.
- *Check the RTL too:* `docs/rtl-notes.md`, trap D, says that the hardware walks forward from the saved place. That would give 10.
- *Repeat:* `python3 test/pairs.py --seed 1 --n 4000` finds 61 pairs that differ. With `--fix-mark` it finds none.

## 3. Random programs in lockstep

`test/lockstep.py` makes a program for one to four threads from pieces that do something: drives, waits, rewinds, loops, bytes between threads, marks that die, illegal words. Each seed turns single pieces up or down. The outside world moves the pads at random, from quiet to one change per clock.

One side is the chip under test. The other is the model, and it runs an instruction exactly when the chip has finished one. So clocks are not compared, but all fields of the trace port are. Pads are compared on every clock. The model takes only three things from the chip: the T of a start, the NOW that a `sync` read, and the answer of `txempty`. LATE must rise on both sides. LOST may come up to 8 entries early, as `docs/isa.md` allows, and never late.

| | |
|---|---|
| Model with random stalls against the model | TESTED (45,000 programs, 4,909,466 instructions), 0 mismatches |
| Coverage | 208 of 208 points, counted from what ran and not from what was planned. The list is in `Coverage.all()` |
| Limits that need 2^20 clocks | TESTED (10 cases), `--long` |
| RTL against the model | NOT CHECKED |

A mismatch is shrunk to the shortest program that still fails. `--seed N --n 1 --show` prints one program.

## 4. The promise

*Two copies of the core get the same program, the same log and the same bytes from the host, but different stalls. If no flag rises in either one, then each thread finishes the same instructions with the same results.*

**Proved:** nothing yet. The proof needs `hs_core`.

**Tested, on the model:** 100,000 pairs, 12,915,203 instructions compared, 0 differ, with K-c corrected in our copy. One copy never stalls. In the other, a thread loses each turn with a chance of 10 to 90 %. 15,371 pairs ran to the end without a flag, and there all 74,137 pad changes are equal too, with their clocks. In the other pairs we compare up to the first flag. At every turn that does not finish we also check that nothing changed.

**Assumed:**
- `sync` is the door for real time. Both copies get the same NOW at the same `sync`. This is fair because the promise is about what a program does with the time it read, not about which time that is.
- `txempty`, shared memory, `back` to another thread's mark, and two writers on one FIFO are not used. `docs/architecture.md` says that they can break the promise.

**Planted bugs,** 2,000 pairs each: a drive that is queued before the sample is there, 93 pairs. Entries reported as final one clock early, 112 pairs. A jump that reads the queue, 31 pairs. The first cannot be seen by comparing two copies, because such a STEP always ends with LATE. It breaks the rule that a waiting instruction changes nothing.

## 5. Protocols and faults

`test/test_faults.py`. The judges in `test/judges` come from the standards and share no code with the programs. All rows ran on the model with seeds 1 and 2. `python3 test/fault_table.py` prints every row.

| Fault | Expected | Result |
|---|---|---|
| UART: clock 3 % off, edges move by 5 % of a bit | 20 bytes right | as expected |
| UART: bad stop bit, bad parity, break | no byte, IRQ 1 once, next byte right | as expected |
| UART: false start | no byte, no IRQ, next byte right | as expected |
| UART: chip reset in the middle of a byte | nothing from that byte, next byte right | as expected |
| SPI target: CS rises after 0 to 16 bits, all modes | only whole bytes, next transfer right | as expected |
| SPI target: SCK stops for 1 ms, all modes | all bytes right | as expected |
| SPI controller at 7.5 MHz: device answers up to 40 ns late, all modes | all bytes right | as expected |
| I2C controller: NACK at the address and at each of 4 bytes | reports 1, sends STOP, next transfer right | as expected |
| I2C controller: clock stretched at each of 28 falling edges | transfer right | as expected |
| I2C controller: SDA stuck low for 1, 5, 9 clocks, or for ever | frees the bus, or status 4 and IRQ 2 | as expected |
| I2C controller: loses arbitration at bits 1, 3, 8 | status 3, IRQ 2, wires released | as expected |
| I2C target: STOP or START after 0 to 7 bits of 3 bytes | memory unchanged, next transfer right | as expected |
| 200 random baud rates, 9,600 to 10 M | first byte right | as expected |
| Burst while the program waits: 1, 100, 1,015 edges | every edge counted, no LOST | as expected |
| Burst of 1,024, 1,025, 1,500 edges | LOST | as expected |
| Freeze on a fault, replay on the chip | same bytes, same registers | as expected |
| Thread 3 uses the mark of thread 0 after 5,000 clocks | the 16 bits after that mark | as expected |
| Four threads with SPI, I2C, UART out and in | nothing disturbs anything | as expected, for 0.2 s |

- **One hour of four threads was not run.** The model needs about 1.5 s for 1 ms of chip time, so an hour would take about two months (ESTIMATE: 3,600,000 x 1.5 s = 62 days). That needs an FPGA.
- **Reaction time on the model:** a drive after a WAIT is never LATE from 13 clocks after the edge on. The best turn position manages 10. `docs/isa.md` says about 18, and the RTL has to be measured itself.

**Silent errors.** One found. At 7.5 MHz the SPI controller reads wrong bytes when the device answers 70 ns after the clock edge or later, and nothing reports it. 60 ns still works. Half a clock is 67 ns, so the bit really is not there. SPI has no way to notice this. We propose to document it, with the program's `LAG` or a slower clock as the answer. The team has not decided.

## 6. Proofs of the blocks

`python3 formal/run.py --table`. Yosys and sby 0.72, 42 jobs, about 5 s. Each property has a planted bug that breaks this property, and each block has covers that show that its interesting states can be reached.

| Property | Meaning | Proof | Planted bug that breaks it |
|---|---|---|---|
| `fifo.order` | A byte leaves whole and once, after all bytes that came before it and before all that came after | PROVED (no limit) | a pop is dropped when a push comes in the same clock |
| `fifo.level` | empty and full are right, so push at full and pop at empty do nothing | PROVED (no limit) | a push into a full FIFO is taken |
| `actq.exact` | An action changes its wires on exactly its clock, the oldest first, or at once if its time has passed | PROVED (no limit) | drive B takes the enable of drive A; an action leaves one clock early |
| `actq.still` | Nothing else changes the wires, so nothing leaves early and at most one action leaves per clock | PROVED (no limit) | an action can leave one clock early |
| `actq.late_iff` | LATE rises if and only if an action leaves after its time | PROVED (no limit) | LATE without an action |
| `actq.released` | After a flush, a reset (from any state) or in replay mode, all wires are released and LATE is low | PROVED (no limit) | flush empties the queue, but the wires stay |
| `actq.level` | full is high exactly when four actions wait | PROVED (no limit) | a push is lost when an action leaves in the same clock |
| `od.od_queue` | If no push asks an open-drain wire to go high, the queue never drives one high | PROVED (no limit) | open drain is ignored for drive B |
| `pads.low_wins` | A pad that any thread drives low is low, whatever the others do | PROVED (no limit) | high wins on P8 and P9 |
| `pads.high` | Otherwise it is high if any thread drives it high | PROVED (no limit) | the top bit of the map is ignored |
| `pads.release` | Otherwise it is released, and P8 and P9 are high | PROVED (no limit) | a pad is never released |
| `pads.hold` | A released pad P0 to P7 keeps its value, so that a late enable cannot cause a short high pulse | PROVED (no limit) | a released pad gets the value 1 |
| `pads.od_pad` | A pad that only open-drain wires use is never driven high | PROVED (no limit) | a pad stays driven high after its last wire lets go; a wire with a low number drives high |
| `pads.reset` | One clock of reset, from any state, releases every pad | PROVED (no limit) | P0 is driven in reset |
| `log.stamp` | Every entry has the number of the clock edge that caught it, and the pads of that edge | PROVED (no limit) | time stamp one too high |
| `log.complete` | Every change of a watched pad gets an entry, unless the log is or was just frozen | PROVED (no limit) | a change of P9 alone is missed |
| `log.horizon_live` | While the log runs, the horizon is NOW - 4: the last clock edge whose entry can be read | PROVED (no limit) | the horizon is one too high |
| `log.horizon_frozen` | In a freeze, the horizon stands still | PROVED (no limit) | the horizon runs on in a freeze |
| `log.alive` | An entry comes at least every 2^19 clocks, unless the log is frozen | PROVED (no limit) | a quiet log gets no entries (shown with a counter of 4 bits) |
| `log.place` | Entry number n is written to place n, and a write always gets the memory | PROVED (no limit) | two entries share a place |
| `log.newest` | newest is the last entry written | PROVED (no limit) | newest has the time of the write |
| `log.sparse` | No entry without a change, except the first, after a freeze, and after 2^19 quiet clocks | PROVED (no limit) | an entry in every clock |
| `log.drop` | LOGDROP comes exactly when a freeze ends | PROVED (no limit) | the loss in a freeze is not reported |
| `log.counts` | NOW goes up by one in every clock | PROVED (no limit) | NOW stands still in a freeze |
| `log.grant` | At most one reader gets the memory, only when it asked, and always when no write needs it | PROVED (no limit) | a read is granted during a write |
| `log.grant_addr` | The reader that wins gets its own address | PROVED (no limit) | a reader gets the address of reader 0 |
| `log.valid` | rd_valid comes one clock after the grant, for the same reader | PROVED (no limit) | rd_valid follows the request |
| `log.turn` | A reader that keeps asking waits for at most three others | PROVED (no limit) | reader 0 always wins |
| `log.reset` | One clock of reset, from any state: NOW = 0, no entries, nothing pending | PROVED (no limit) | the entry number survives a reset |
| `log.frozen` | From the third clock of a freeze on, nothing is written | PROVED (no limit) | the freeze is ignored |

- `log.alive` is proved for the real counter. Its planted bug is shown with a counter of 4 bits, because the real one needs 2^19 clocks.
- The reset proofs start from any state. They cover these blocks, not the chip.
- WATCH does not change during the `hs_log` proof.

## 7. Planted bugs

| Suite under test | Planted | Raw | After new tests |
|---|---|---|---|
| Lockstep, on a copy of the model | 31 by hand | 24 of 30 | 31 of 31 |
| `test_faults.py`, in programs and model | 1 per test, 21 | 19 of 21 | 21 of 21 |
| Proofs, on `hs_fifo`, `hs_actq`, `hs_pads`, `hs_log` | all 216 changes that the script can make there | 161 caught, 8 only by a helper of the proof, 43 survived, 4 do not compile | 194 caught, 17 change nothing, 0 survive, 5 do not compile |
| Judges | each of the 42 checks switched off | 42 of 42 | |

What the survivors taught us:
- Lockstep compared everything except LATE and LOST themselves. No program had a mark that died, and no thread was stopped while it drove a pad.
- One planted model bug sat in a line that never runs. It was replaced by one that does.
- In the `faults` row, the two survivors changed nothing that a UART would notice, so we planted others. Before that run, planted bugs had already shown a real hole: our I2C memory accepted a program that acknowledges the last byte of a read.
- The proofs said nothing about LOGDROP, about entries without a reason, about readers that starve, or about the values after reset.
- The reasons for the 17 are in `EQUIVALENT` in `test/mutate.py`. The script makes 216 changes, not 300, because there are only four files. `hs_core` will add more.

## 8. Independence

- The model and the RTL were written from the same documents, by different people, with help from the same AI. **An error in a document reaches both,** and lockstep cannot see it.
- Against that: the judges come from the UART, SPI and I2C standards and not from our documents, sigrok decodes the same waves, and the programs are run against both.
- The follower in lockstep and the "chip" in most of these tests are the same model today. Zero mismatches there shows that our tests raise no false alarm. It says nothing about the RTL.

## 9. Bugs found so far

| Bug | Method | Day |
|---|---|---|
| K-a, false LATE | chip tests with judges | Dec 27 |
| K-b, SDA too late | I2C bus checker | Dec 27 |
| K-c, `mark` depends on stalls | stall pairs | Dec 27 |

No bug was found in the RTL blocks. Chip tests with judges found the most, two of three.

## 10. Questions about the documents

Nobody has decided these. The tests avoid them, or accept both answers.

1. **LATE and LOST per thread are not on the trace port.** `docs/interfaces.md` says to stop comparing a thread at LATE or LOST, but only STATUS shows them. *Proposal:* add `tr_late[3:0]` and `tr_lost[3:0]`.
2. **CS rises inside a word that is being written.** Is the partial word dropped? The tests expect that nothing is written.
3. **CS rises inside a byte that is being read from a FIFO.** Is the byte gone? Both are accepted.
4. **The chip prepares the next word before the host asks for it.** This must not raise HOSTERR or take a byte. The tests expect that.
5. **REPLAY_N above 1,024.** The register has 11 bits. The model stops at 1,024. The tests write legal values only.
6. **Reset values** of MAP's pads and of most other registers are not written down.
7. **How fast pads are released after `rst_n` falls.** The tests allow 4 clocks.
8. **PC after `halt`,** and `sync` in replay (Q16), are open.
9. **LOGDROP** is only a name in the STATUS table. The proof uses what `hs_log.v` says: it comes when a freeze ends.
10. **The ports of `hs_log`, `hs_pads` and `hs_walker`** are not in `docs/interfaces.md`, but the proofs attach to them.

## 11. Not checked

- The RTL of `hs_core`, `hs_host`, `hs_walker` and the top. Whole-chip reset. Gate level. Timing and layout of the real chip.
- The nightly workflow has not run on GitHub.
- No silicon, no FPGA. The power scheme of the memories is not proven in silicon. Pad delays are estimates.
- I2C: spikes, bus capacitance, noise, 10-bit addresses and High-speed mode.

## 12. What the AI got wrong here

From `docs/ai-log.md` and from this work.

1. The first layout trial copied a power recipe that last worked with an older LibreLane. Run 1 failed at IR drop.
2. The I2C checker reported a false fall time when a wire turned back halfway. sigrok and planted errors showed it.
3. The first chip tests on the model failed for mistakes in our own bench, such as judges left over from the test before.
4. The first lockstep comparison did not compare LATE and LOST. Planted bugs showed it.
5. The follower in lockstep ran a WAIT only once instead of walking along the log, and reported a LOST that was not there.
6. The reaction-time test tried only every second turn position, so it could have missed the worst one.
7. The test runner lost the end of a test's name, and ran two tests as one.

## 13. Hard requirements

| | State | Link |
|---|---|---|
| R1 submitted | open, Yisheng | [spec](spec.md) |
| R2 public repo with RTL and tests | repo is public. RTL and most tests are not merged | [repo](https://github.com/halolb39102/Jane-Street-Big-Boys) |
| R3 GDS and precheck | passed for the fixed UART and the memory trial only | [layout report](layout.md) |
| R4 `ihp-sg13cmos5l`, at most 8x4 | process right. Tiles go to 8x4 at merge 3 | [layout report](layout.md) |
| R5 architecture and instruction set | written | [architecture](architecture.md), [ISA](isa.md) |
| R6 assembler and programs | exist. I2C target has two open bugs | [programs](../programs) |
| R7 verification write-up | this file, a first version | section 1 |
| R8 gate-level load-and-run | **not done** | none |
| R9 reload at any time | tested on the model: reset in traffic, load, run | `test_reset_in_traffic` in `test/test_chip.py` |
| R10 known state from reset | proved for blocks, not for the chip | section 6 |
| R11 open drain never high | proved for queue and pads, not for the core | section 6 |

The fresh clone on another computer was not tried.

## How to run

```
cd test && make                                            # the chip in info.yaml
BACKEND=model python3 test/parallel.py test_chip           # first set, about 40 s
BACKEND=model python3 test/parallel.py test_faults         # long runs, about 5 min
python3 test/lockstep.py --n 20000                         # about 1 min
python3 test/pairs.py --n 100000                           # about 6 min
python3 formal/run.py --table                              # needs sby, yosys, yices
python3 test/mutate.py model                               # also: faults, rtl --n 300
```

Every random run prints its seed and the command that repeats it.
