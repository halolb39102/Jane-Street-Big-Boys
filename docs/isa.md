# Hindsight instruction set, version 1

This file is the contract. The assembler (`tools/hindsight/isa.py`), the model (`tools/hindsight/ideal.py`) and the RTL must all match it. If they disagree, stop and open a spec question. Do not quietly fix one side.

## State of a thread

| Name | Bits | Meaning |
|---|---|---|
| PC | 9 | word address in program memory |
| T | 26 | the thread's time: 22 bits of clocks, 4 bits of sixteenths. Wraps |
| X, Y | 16 | general registers |
| OSR | 16 | bits leave here |
| ISR | 16 | bits arrive here (read only for `mov`) |
| CNT | 8 | loop counter |
| PER | 16 + 4 | one bit time in clocks, plus PERF sixteenths |
| CRC | 16 | checksum, always worked from the top bit |
| GAP | 16 | length of the pulse that the last WAIT ended (saturates) |
| flags | | TO timeout, LIN last bit in, MIS last sample differs from what this thread drove, EV wires that changed, RUN equal bits in a row (max 7) |
| MARK | | a saved T, with the thread's place in the log and its last TRK change |

All start at 0, except that no MARK is set and no TRK change is known. On start, PC takes its start address, `T = NOW + 16`, and the thread's place is the newest log entry.

Set by the host per thread: **MAP** (pad number of each wire, 4 bits each, 10 to 15 = not connected and reads 1), **OD** (open-drain wires: driving 1 releases), **TRK** (wires whose changes count for AGE, GAP and `trk`), **POLY** (CRC polynomial, left aligned), **START** (PC).

## Time rules

- `NOW` is a free-running 22-bit clock count. All time comparisons are signed and wrap: subtract in 22 bits and test the top bit.
- **Clock edge `k`** is the rising edge that ends the clock period in which NOW reads `k`.
- **Inputs.** A log entry `(t, pins)` means: clock edge `t` is the first one at which the input flip-flop caught these pins. The wires at `T` are those of the last entry with `t <= T`.
- **Whole clocks.** Reading a wire at `T` and driving at `T` use the whole clocks of `T`. The sixteenths are dropped, not rounded.
- **Outputs.** An action at `T` changes the output flip-flop on clock edge `T`. A thread's queue releases at most one action per clock, in order. An action that leaves after its time raises LATE and still happens. So two STEPs that drive at the same `T` raise LATE: use drives A and B of one STEP instead.
- **Horizon.** The log is complete through `H = NOW - L`, where `L` is a small constant of the RTL (5 in the model). Anything that reads wires at `T` waits until `H >= T`.
- A thread more than 2^19 clocks ahead of NOW waits.
- An instruction that cannot finish changes nothing and is tried again in the thread's next turn. There are no exceptions.

**AGE** is the time from the last change on a TRK wire at or before `T`, up to `T`, in whole clocks. AGE and GAP stop at 65,535. After a start they read 65,535 until a TRK change is seen, and `trk` does nothing.

### Falling behind

A thread's **place** is the log entry it stands on. Two things can go wrong. Each stays true until the place is renewed.

- **Too old:** at one of the thread's turns, `T` was more than 2^20 clocks behind NOW. This is checked on every turn, also while an instruction waits. It does not apply while the log is frozen or in replay mode. In replay mode the limit of 2^19 ahead does not apply either.
- **Overtaken:** the entry at the thread's place has been overwritten.

Neither is an error by itself. A thread that only drives, computes or waits for a byte does not need the log.

**LOST is raised only by an instruction that needs what is gone:**

| Instruction | Raises LOST when |
|---|---|
| STEP that samples or uses trk, `pin0` to `pin3`, `agelt`, reading AGE | too old or overtaken |
| WAIT | overtaken. Too old alone is fine: it is catching up |
| `back` | the mark was never set, is more than 2^20 clocks old, or its entry is gone |
| trk, `agelt`, reading AGE or GAP | a `sync` renewed the place, and no TRK change has been seen since |

An instruction that raises LOST always finishes, so that `jmp lost` can be reached:
- STEP, `pin`, `agelt`, AGE: the place becomes the newest log entry and `T` becomes its time. The instruction reads the wires there. AGE reads 65,535 and trk does nothing. For a STEP this replaces step 1.
- WAIT: the same new place and `T`. EV = 0, TO = 0, GAP = 65,535, nothing is sampled, no jump.
- `back`: `T` and the place stay.
- The last row of the table: AGE or GAP reads 65,535, trk does nothing, the rest of the instruction is normal.

**What renews the place:** `sync`, if the thread is too old or overtaken (new place = newest entry, no LOST). A successful `back`. Raising LOST as above. A WAIT event ends "too old", because `T` becomes the event's time.

LOST may come early, because the hardware may stand a few entries behind the one that covers `T`. It never comes late. A drive by a thread that is too old raises LATE and happens at once.

## Encoding

Bits 31:29 choose the group. A word of all zeros does nothing.

### 0 STEP: move time, drive, sample

| Bits | Field |
|---|---|
| 28:26, 25:24 | drive A: value code, wire |
| 23:21, 20:19 | drive B: value code, wire |
| 18, 17:16 | sample enable, wire |
| 15 | chk: feed the bit to CRC and RUN |
| 14 | trk: re-centre T on the last edge |
| 13:12, 11:6 | advance: 0 none, 1 PER, 2 PER/2, 3 the 6-bit number in clocks |
| 5, 4:1 | loop: CNT = CNT - 1, and if it is not 0 jump back by this many words |
| 0 | lsb: least significant bit first |

Value codes: 0 nothing, 1 low, 2 high, 3 release, 4 next bit of OSR, 5 opposite of drive A, 6 NRZI (next bit of OSR: 1 keeps the wire, 0 flips it), 7 top bit of CRC.

- What a thread "last drove" on a wire is kept per wire, from the moment the action is queued. Released counts as 1.
- Value 5 is for drive B. It is the opposite of the level that drive A asks for, before open drain is applied. A released A counts as 1, so B goes low. If A does nothing, B does nothing. On drive A, value 5 does nothing.
- NRZI on a wire that this thread never drove starts from 1.
- If A and B name the same wire, B wins. The assembler refuses it.
- A drive together with a sample or trk in one STEP is always LATE, because the sample waits until `T` has passed. The assembler refuses it. Use two STEPs.

Order inside one STEP:
1. `T = T + advance`.
2. If it drives and the queue is full, wait. If it samples or uses trk and `H < T`, wait. When waiting, step 1 is undone.
3. Put the drives in the queue as one action at time `T`. A and B share one OSR bit.
4. Sample the wire at `T` into ISR. Set LIN. MIS = the sample differs from what this thread last drove on that wire, or 0 if it never drove it.
5. With chk, give one bit to CRC and RUN: the sampled bit. With no sample, the driven OSR bit (before NRZI). With neither, the CRC bit driven by value 7. With none of these, nothing. So `a=W0:crc chk` sends the CRC and shifts it, one bit per STEP.
6. With trk, if a TRK change is known and `T` minus its time is less than PER, set `T` to that change + PER/2. Both sides count sixteenths. PER/2 is rounded down to a sixteenth.
7. Loop.

MSB first: OSR leaves from bit 15, ISR fills at bit 0. LSB first: OSR leaves from bit 0, ISR fills at bit 15.

CRC step: `f = CRC[15] ^ bit; CRC = (CRC << 1) ^ (f ? POLY : 0)`. A CRC narrower than 16 bits sits in the top bits. POLY = 0x8000 gives parity in bit 15.

`asm: step adv=per|half|N a=W0:bit b=W1:0 in=W2 chk trk lsb loop=label` (every field optional)

### 1 WAIT: move time to an event

| Bits | Field |
|---|---|
| 28:25 | wires |
| 24:22 | 0 any change, 1 rise, 2 fall, 3 all high, 4 all low |
| 21, 20:19 | sample enable, wire |
| 18, 17 | chk, lsb |
| 16 | 0: bits 15:9 are a timeout. 1: bits 12:9 are escape wires |
| 15:13, 12:9 | timeout = bits 12:9 times 4^(bits 15:13). 0 = never |
| 8:0 | where to jump on timeout or escape |

- Modes 0 to 2 take the first change after `T` on any listed wire. Modes 3 and 4 finish at once if already true at `T` (T does not move, EV = 0), else at the first entry that makes them true.
- On the event: `T` = its time, sixteenths 0. EV = all of this thread's wires that changed there. GAP = time since the TRK change before it. TO = 0. Then sample, as in STEP.
- **Timeout:** no event through `T + timeout` (an event exactly there counts). `T = T + timeout`, TO = 1, jump.
- **Escape:** a change on an escape wire comes first, or in the same entry. `T` = its time, EV and GAP are set, nothing is sampled, jump.

| Way out | T | EV | GAP | TO | Samples | Next |
|---|---|---|---|---|---|---|
| Event | event | set | set | 0 | yes | next word |
| Modes 3, 4 already true | stays, with its sixteenths | 0 | stays | 0 | yes, at T | next word |
| Timeout | T + timeout, keeps its sixteenths | stays | stays | 1 | no | jump |
| Escape | event | set | set | 0 | no | jump |
| LOST | newest entry | 0 | 65,535 | 0 | no | next word |

"Samples" means: if the instruction asks for it. LIN, MIS, ISR, CRC and RUN change only with a sample. With no wire listed, modes 0 to 2 never end by an event and modes 3 and 4 are always true. The assembler refuses that.

`asm: wait any|rise|fall|high|low W0 [W1..] [in=W1] [chk] [lsb] [tmo=N -> label | esc=W3 -> label]`

### 2 JMP

Bits 28:24 condition, 23 invert, 22:15 number, 8:0 target.

| Code | Name | True when | Code | Name | True when |
|---|---|---|---|---|---|
| 0 | always | | 13 | run n | RUN = n[2:0], and if n[3] the bits were 1 |
| 1 | cnt0 | CNT = 0 | 14 | crcy | CRC = Y |
| 2 | decnz | CNT = CNT - 1, then not 0 | 15 | to | TO |
| 3, 4 | x0, y0 | X = 0, Y = 0 | 16-19 | ev0-ev3 | EV bit |
| 5 | xeq n | X = n | 20 | xlty | X < Y, unsigned |
| 6 | isreq n | low byte of ISR = n | 21 | xeqy | X = Y |
| 7-10 | pin0-pin3 | wire is 1 at T | 22 | agelt n | AGE < n |
| 11 | lin | LIN | 23 | txempty | no byte from the host (breaks the promise) |
| 12 | mis | MIS | 24 | lost | this thread's LOST bit in STATUS. Only the host clears it |

`asm: jmp [!]cond [n] label`

### 3 ALU

Bits 28:26: 0 mov, 1 add, 2 sub, 3 shl, 4 shr, 5 xor, 6 and, 7 or. Bits 25:23 destination: 0 X, 1 Y, 2 OSR, 3 CNT, 4 CRC, 5 PER, 6 PERF. Bit 18: 1 = the number in 15:0, 0 = register 22:19: the same codes, plus 7 AGE, 8 GAP, 9 ISR. Shifts use the low 4 bits. Results are cut to the register's size.

### 4 TIME

Bits 28:26.

| Code | Name | Does |
|---|---|---|
| 0 | `adv n` | T += bits 19:0, in sixteenths. `adv 100.5` works |
| 1 | `adv REG` | T += register in bits 3:0 (the same codes as an ALU source), in clocks. PER adds its sixteenths too |
| 2 | `mark` | MARK = T, with the place and the last TRK change. It does not wait for the horizon, so a mark may lie in the future. A mark set while overtaken cannot be used |
| 3 | `back [n]` | T = this thread's MARK, or thread n's (bit 25, bits 24:23), with its place and its last TRK change. If that is gone: LOST, see "Falling behind" |
| 4 | `sync n` | T = the later of T and NOW + n. n has 16 bits. If T is later, it keeps its sixteenths, else they are 0. A thread that is too old always gets NOW + n |

`sync` is the only way real time enters a program. Use it before driving or reading a wire after a `pull`, before driving after `back`, and at the start.

`back n` to another thread's mark reads that thread's state at a moment that depends on its speed, so it can break the promise. The assembler reports it like `txempty`. Send a byte with `push tN` after the `mark`, and `pull` it before the `back`.

### 5 IO

Bits 28:26.

| Code | Name | Does |
|---|---|---|
| 0 | `pull [lsb]` | Wait for a byte. It goes to OSR 15:8 (low byte 0), or with lsb to 7:0 (high byte 0) |
| 1 | `push [lsb] [x] [tN]` | Send ISR 7:0, or with lsb ISR 15:8, or with x X 7:0. To the host, or with tN into thread N's input FIFO. Waits if full. If both lsb and x are given, x wins |
| 2 | `ld REG, X\|Y, addr` | REG = low 16 bits of memory[addr + index] |
| 3 | `st REG, X\|Y, addr` | memory[addr + index] = REG, upper half 0 |
| 4 | `irq n` | raise interrupt n (0 to 3) |

Fields: lsb 25, x 24, push target 23:21 (4 + thread), ld/st register 25:23, index 20 (0 X, 1 Y), address 8:0.

### 6 CTL

0 `nop`, 1 `halt`, 2 `freeze` (stop writing the log).

After `halt`, actions that are already queued still happen on their clocks, and the wires keep their last state. Only a stop or a start from the host empties the queue and releases the wires.

### Illegal words

Group 7, WAIT modes 5 to 7, JMP conditions 25 to 31, ALU destination 7, register codes 10 to 15 where a register is read, ld/st register 7, push targets 1 to 3, TIME, IO and CTL codes that are not listed. Such a word raises ILLEGAL and halts the thread at once, without waiting for anything. It changes nothing else, PC stays on it, and it does not count as a finished instruction. Queued actions still happen, as after `halt`. Unused bits in legal words are ignored.

## Writing programs that hold

- Each thread runs one instruction every 4 clocks. Count them between the moment a value is known and the moment it is driven.
- A sample at `T` holds the thread until `T` is about 5 clocks in the past. If a loop must drive soon after sampling, it will be late. For fast full duplex, drive the whole byte, `back`, then sample. See `programs/spi_ctrl.hs`.
- After a WAIT event, the earliest safe drive is about 18 clocks later. Zihong's tests set the final number.

## Still open

**Q16, needed before Y11.** `sync` uses NOW. In replay mode NOW has nothing to do with the recorded times, so a program with a `sync` does not repeat its live run. Programs without a `sync` are not affected. Decide this before replay is built.
