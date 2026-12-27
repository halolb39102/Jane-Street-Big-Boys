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
| MARK | | a saved T |

All start at 0. On start, PC takes its start address and `T = NOW + 16`.

Set by the host per thread: **MAP** (pad number of each wire, 4 bits each, 10 to 15 = not connected and reads 1), **OD** (open-drain wires: driving 1 releases), **TRK** (wires whose changes count for AGE, GAP and `trk`), **POLY** (CRC polynomial, left aligned), **START** (PC).

## Time rules

- `NOW` is a free-running 22-bit clock count. All time comparisons are signed and wrap.
- **Inputs.** A log entry `(t, pins)` means: clock edge `t` is the first one at which the input flip-flop caught these pins. The wires at `T` are those of the last entry with `t <= T`.
- **Outputs.** An action at `T` changes the output flip-flop on clock edge `T`. A thread's queue releases at most one action per clock, in order. An action that leaves after its time raises LATE and still happens. So two STEPs that drive at the same `T` raise LATE: use drives A and B of one STEP instead.
- **Horizon.** The log is complete through `H = NOW - L`, where `L` is a small constant of the RTL (5 in the model). Anything that reads wires at `T` waits until `H >= T`.
- A thread more than 2^19 clocks ahead of NOW waits.
- A thread more than 2^20 behind NOW raises LOST when it runs an instruction, except WAIT (it is catching up) and PULL or PUSH, where T is moved up to `NOW - 2^20`.
- An instruction that cannot finish changes nothing and is tried again in the thread's next turn.

**AGE** is the time from the last change on a TRK wire at or before `T`, up to `T`.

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

Order inside one STEP:
1. `T = T + advance`.
2. If it drives and the queue is full, wait. If it samples or uses trk and `H < T`, wait. When waiting, step 1 is undone.
3. Put the drives in the queue as one action at time `T`. A and B share one OSR bit.
4. Sample the wire at `T` into ISR. Set LIN and MIS.
5. With chk, give the sampled bit (or, with no sample, the driven OSR bit) to CRC and RUN.
6. With trk, if AGE < PER, set `T` to the last edge + PER/2.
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
| 12 | mis | MIS | 24 | lost | LOST flag |

`asm: jmp [!]cond [n] label`

### 3 ALU

Bits 28:26: 0 mov, 1 add, 2 sub, 3 shl, 4 shr, 5 xor, 6 and, 7 or. Bits 25:23 destination: 0 X, 1 Y, 2 OSR, 3 CNT, 4 CRC, 5 PER, 6 PERF. Bit 18: 1 = the number in 15:0, 0 = register 22:19: the same codes, plus 7 AGE, 8 GAP, 9 ISR. Shifts use the low 4 bits. Results are cut to the register's size.

### 4 TIME

Bits 28:26.

| Code | Name | Does |
|---|---|---|
| 0 | `adv n` | T += bits 19:0, in sixteenths. `adv 100.5` works |
| 1 | `adv REG` | T += register in bits 3:0, in clocks. PER adds its sixteenths too |
| 2 | `mark` | MARK = T |
| 3 | `back [n]` | T = this thread's MARK, or thread n's (bit 25, bits 24:23). If the entry is gone or older than 2^20 clocks: LOST, T stays |
| 4 | `sync n` | T = the later of T and NOW + n |

`sync` is the only way real time enters a program. Use it before driving after a `pull`, after `back`, or at the start.

### 5 IO

Bits 28:26.

| Code | Name | Does |
|---|---|---|
| 0 | `pull [lsb]` | Wait for a byte. It goes to OSR 15:8 (low byte 0), or with lsb to 7:0 (high byte 0) |
| 1 | `push [lsb] [x] [tN]` | Send ISR 7:0, or with lsb ISR 15:8, or with x X 7:0. To the host, or with tN into thread N's input FIFO. Waits if full |
| 2 | `ld REG, X\|Y, addr` | REG = low 16 bits of memory[addr + index] |
| 3 | `st REG, X\|Y, addr` | memory[addr + index] = REG, upper half 0 |
| 4 | `irq n` | raise interrupt n (0 to 3) |

Fields: lsb 25, x 24, push target 23:21 (4 + thread), ld/st register 25:23, index 20 (0 X, 1 Y), address 8:0.

### 6 CTL

0 `nop`, 1 `halt`, 2 `freeze` (stop writing the log). Group 7 is illegal: the thread halts and ILLEGAL is raised.

## Writing programs that hold

- Each thread runs one instruction every 4 clocks. Count them between the moment a value is known and the moment it is driven.
- A sample at `T` holds the thread until `T` is about 5 clocks in the past. If a loop must drive soon after sampling, it will be late. For fast full duplex, drive the whole byte, `back`, then sample. See `programs/spi_ctrl.hs`.
- After a WAIT event, the earliest safe drive is about 18 clocks later. Zihong's tests set the final number.
