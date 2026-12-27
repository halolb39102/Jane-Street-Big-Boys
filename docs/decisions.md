# Spec decisions

The answers to the questions in [rtl-notes.md](rtl-notes.md), section 4. The binding text is in [isa.md](isa.md) and [interfaces.md](interfaces.md). This page says what was decided and why. Decided Dec 27, 2026.

**Checked how:** the changes were put into a scratch copy of Kaan's model (b9432f6). 231 of his 233 tests pass. One failure is an I2C test that failed before. The other tests the old rule for Q6 and must change. The cases marked * were also run one by one. None of this has run on RTL, because there is none yet.

| | Decision | Follows the proposal? |
|---|---|---|
| Q1 * | LOST only from an instruction that needs log entries that are gone. An idle UART transmitter never raises it. `sync` gives a fresh place | Yes, and made stricter: see below |
| Q2 | The hardware does what the text says, which is always LATE. The assembler refuses a drive with a sample or trk in one STEP | Yes |
| Q3 | Edge `k` ends the clock in which NOW reads `k`. `hs_actq` compares with `now + 1`, the log stamps `NOW - 2`. Sixteenths are dropped | Yes |
| Q4 * | An instruction that raises LOST finishes. The thread moves to the newest entry, `T` included, and reads that | Yes. New: `T` moves too, so one gap raises LOST once and not on every instruction after it |
| Q5 * | AGE stops at 65,535 like GAP. After a start both read 65,535. After a `sync` that renewed the place, reading them before a new TRK change raises LOST | Yes |
| Q6 * | A waiting `pull` or `push` does NOT move `T` | **No, simpler.** See below |
| Q7 * | `back n` is reported as breaking the promise. A mark that was never set gives LOST. A mark carries its own last TRK change | Yes |
| Q8 | The full table is in isa.md, WAIT. "Already true" samples and clears TO. An escape clears TO | Yes |
| Q9 * | `a=W0:crc chk` feeds the CRC its own bit, so the CRC shifts out one bit per STEP | Yes |
| Q10 * | Released counts as 1 everywhere. B wins on the same wire. MIS is 0 on a wire never driven. NRZI starts from 1 | Yes |
| Q11 | trk counts sixteenths on both sides. `agelt` and AGE use whole clocks | Yes |
| Q12 * | Every undefined code raises ILLEGAL and halts. The list is in isa.md | Yes |
| Q13 * | After `halt` the queue still runs out. STATUS bits survive a start. Only the host clears them | Yes. New: drivers must clear STATUS before a start |
| Q14 | LOST may come early, never late. Lockstep stops comparing a thread at LOST or LATE | Yes |
| Q15 | PER/2 rounds down. x wins over lsb. `sync` as proposed | Yes |

## Where the answer differs

**Q1: a long silence, not only a full log.** The proposal renews the place when entries were overwritten. That misses one case. A thread waits 60 ms in `pull` on a quiet bus. Nothing is overwritten, but its place is now 3.6 million clocks old. The 22-bit comparison is only right up to 2.1 million, so after the `sync` the walker would take old entries for new ones and read the wrong wires with no flag. So `sync` also renews the place when `T` is more than 2^20 behind. That condition must be sticky and checked on every turn, for the same reason.

**Q6: no exception is needed.** With that sticky condition, `T` can stay where it is while a `pull` waits. A program that reads a wire afterwards without a `sync` gets LOST. A program that syncs is fine. So the rule "an instruction that cannot finish changes nothing" holds with no exception, and the promise holds too.

## Still open

**Q16.** What `sync` does in replay mode. It came up while answering these. Needed before Y11.

## What each person changes now

- **Yisheng:** nothing is built yet. Y2 can start. Read "Falling behind" before Y4, Y5 and Y7.
- **Kaan:** bring the model, assembler and tests in line with isa.md. The model already does most of it. What is missing: `T` must stay while `pull` and `push` wait, the sticky "too old", `sync` that renews the place, LOST for GAP and AGE after that, EV and TO after a WAIT that raises LOST, and no trace record for an illegal word. The assembler must refuse what Q2 and Q10 name, and report `back n`.
- **Zihong:** build tests from the new text. For Q3, `hs_actq` changes `val` one edge before `T`.
