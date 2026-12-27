# K1 · Where the instruction set runs out of time

**Recommendation — keep the encodings.** Resolve the [open semantics](#decisions-before-merge-1) before freezing. The weakest point is a reply that depends on an external edge. Faster arithmetic does little for an already queued MISO bit when CS rises.

All rates and counts below are **ESTIMATE**, calculated from the [ISA](../docs/isa.md) at 60 MHz. One ready thread gets 15 million turns/s. A stalled WAIT costs one completed turn but can occupy arbitrarily many clocks. Use 18 clocks from event to first drive, plus four per intervening instruction. A rate here is a ceiling for the stated loop or a standard's limit, never a measurement of a complete implementation. Links in the table are **SOURCED** timing references.

| Protocol and role | Turns per bit unless stated | Best case and limiting factor |
|---|---:|---|
| [SPI target, modes 1 and 3](https://www.analog.com/en/resources/analog-dialogue/articles/introduction-to-spi-interface.html) | 4, plus 3 per byte | 1.58 MHz with 19 clocks/half, 1.5 MHz leaves 2 clocks setup. CS release is delayed |
| [I²C target transmitting](https://www.nxp.com/docs/en/user-guide/UM10204.pdf) | 4, +2 per low-phase data edge | 400 kHz Fast-mode feasible. Stretch before fetching a missing byte |
| [Classical CAN RX and ACK](https://tekeye.uk/downloads/can2spec.pdf) | 3 normal, 7 for data plus stuff | 500 kbit/s feasible. At 1 Mbit/s the delimiter leaves only 4 clocks beyond the estimated response |
| [Low-speed USB RX](https://wcours.gel.ulaval.ca/GIF1001/docs/USB_20.pdf#page=185) | 5–7 classification, 10–12 per stuffed pair | 1.5 Mbit/s for bounded captures. Decoding plus CRC can exceed 10 turns |
| [1-Wire master](https://www.analog.com/en/resources/technical-articles/1wire-communication-through-software.html) | 6 standard, 4 overdrive | 14.29 or 111.11 k read slots/s at 70 or 9 µs. Pull-up rise time matters |
| [SWD host](https://documentation-service.arm.com/static/622222b2e6f58973271ebc21#page=122) | 2 out, 3 including replay | 7.5 MHz burst, 5 MHz read work ceiling, before turnaround and ACK decisions |
| [JTAG controller](https://onlinedocs.microchip.com/oxy/GUID-85C6D874-3EAA-4549-9EBC-46E827CEF407-en-US-1/GUID-82C9AB9E-8649-4DEE-9383-139FA034C4B0.html) | 2 per state move | 7.5 MHz burst. Last scan bit needs TMS as well as TDI |
| [WS2812B original](https://cdn-shop.adafruit.com/datasheets/WS2812B.pdf#page=3) | 3 | 800 kbit/s. FIFO starvation can look like reset |
| [PS/2 device](https://docs.amd.com/api/khub/documents/xtWrLDMFTDeJg6aTYEnpaw/content#page=28) | 7 | 16.67 kHz at 30 µs per half. Host can inhibit clock |
| [LIN header](https://ww1.microchip.com/downloads/en/DeviceDoc/LIN-Protocol-Support-on-UART-Modules-40002076A.pdf) | 1 payload, 4 for break and delimiter | 20 kbit/s. Needs LIN transceiver and PID/checksum logic |
| [Manchester TX](https://en.wikipedia.org/wiki/Manchester_code) | 5 | 1 Mbit/s fits 15 turns, 3 Mbit/s raw loop limit without byte overhead |
| [NEC infrared RX](https://docs.mosiwi.com/en/latest/various_resources/nec/nec.html) | 3 | 889 bit/s for zeros, 444 for ones. Long spaces saturate GAP |
| [DMX512 TX](https://www.bdtic.com/DownLoad/ST/UM1004.pdf#page=9) | 1 payload | 250 kbit/s nominal, 255 upper tolerance. Needs RS-485 and two stop bits |
| [SENT RX](https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/ReferenceManuals/70005145b.pdf) | 8 per nibble, 2 per payload bit | At 3 µs/tick and 12 ticks minimum, 27.78 knibbles/s before overhead. Calibrate first |

## Inner loops

Each block is independent assembly. The caller supplies PER, CNT, OSR, mappings and peripherals, primes TX with enough SYNC lead and checks framing. A halt at a branch destination stands for the caller's handler. These are schedules, not shipping drivers.

### SPI

W0 SCK, W1 MOSI, W2 MISO, W3 CS. CPHA=1 changes on the leading edge and samples on the trailing one. Use the first loop for CPOL=0 and the second for CPOL=1. Reload costs PUSH, PULL and MOV. Even a ready FIFO cannot cancel an action already queued. CS at leading+5 can be missed by a WAIT starting at leading+18. Use a CS-controlled output buffer for strict bus sharing.

```asm
m1: wait rise W0 esc=W3 -> off
    step adv=18 a=W2:bit
    wait fall W0 in=W1 esc=W3 -> off
    jmp decnz m1
    halt
m3: wait fall W0 esc=W3 -> off
    step adv=18 a=W2:bit
    wait rise W0 in=W1 esc=W3 -> off
    jmp decnz m3
off: halt
```

### I²C

W0 SCL and W1 SDA are open drain. Enter during the high part of the preceding ACK. At 400 kHz, allow 78 clocks low, 6 setup and up to 18 rise. Data valid after 24 + 18 = 42 clocks leaves 12 of the 54 allowed before pad delay. A data edge during low costs a branch and another WAIT. On the ninth rising edge LIN=1 ends the read. If a byte is missing, hold SCL low on the preceding fall, set data, allow rise and setup, then release SCL before waiting for high.

```asm
send: wait fall W0 esc=W1 -> condition
      step adv=24 a=W1:bit
rise: wait rise W0 esc=W1 -> check
      jmp decnz send
      wait fall W0 esc=W1 -> condition
      step adv=24 a=W1:z
      wait rise W0 in=W1
      halt
check: jmp !pin0 rise
condition: halt
```

### Classical CAN

Use RXD on W0 and TXD on W1 through a transceiver, recessive high. Sample at bit center with PER=120 for 500 kbit/s. Qualify idle, seed RUN with a recessive sample, zero CRC, sample dominant SOF with chk. Use POLY=0x4599 shifted left once, 0x8B32. CNT counts logical bits through the CRC sequence. Y=0 tests the residue. Keep RUN across field boundaries.

```asm
bit: step adv=per in=W0 chk
     jmp run 5 stuff
     jmp decnz bit
     jmp delimiter
stuff: mov OSR, CRC
       step adv=per in=W0 chk
       mov CRC, OSR
       jmp !run 1 bad
       jmp decnz bit
delimiter: step adv=per in=W0
           jmp !lin bad
           jmp !crcy bad
           step adv=half a=W1:0
           step adv=per a=W1:1
bad: halt
```

A stuff bit must update RUN and must **not** enter the CRC. The opposite bit begins a run of one. Saving and restoring CRC costs two turns. The displayed paths cost 3 or 7 turns, +1 on the last unstuffed exit. The extra physical bit costs 4 extra turns, against 30 available. ISR includes stuff. To collect payload, insert `shl X, 1`, `jmp !lin counted`, `or X, 1` just before the RUN test labelled counted. Add 2 or 3 turns per data bit.

Last CRC sample to ACK onset spans 180 clocks or 300 with final stuffing. The last decision is the recessive delimiter sample, leaving 60 clocks. Two branches plus the drive budget need 18 + 8 = 26. At 1 Mbit/s only 30 remain. Oscillator resynchronization, bus delay, error frames and confinement still need a real controller test.

### USB low speed

Track both data lines. Start at the last SYNC bit center, PER=40, CNT=5 because SYNC ends with one decoded one. A transition roughly 20 clocks ago means zero. A stable state means one. Check SE0 before decoding. The handler must validate SE0 duration, return to J and the allowed end dribble, and reject SE1 separately.

```asm
cell: step adv=per in=W0
      jmp lin decode
      jmp !pin1 eop
decode: jmp agelt 40 zero
        jmp decnz one
        step adv=per in=W0
        jmp lin check
        jmp !pin1 eop
check:  jmp !agelt 40 bad
        step trk
        mov CNT, 6
        jmp cell
one:    jmp cell
zero:   step trk
        mov CNT, 6
        jmp cell
eop: halt
bad: halt
```

One takes 5–6 turns, zero 6–7. Sixth one takes 4–5 and its discarded zero 6–7, or 10–12 of 20 turns across two cells. On a valid differential pair the line flips for stuffing, so exactly **11** turns across the pair. A raw `chk` would checksum NRZI levels. On decoded bits use `mov X, CRC`, `shl CRC, 1`, a conditional branch comparing old X to Y=0x8000, and XOR 0x2800 (CRC5) or 0x8005 (CRC16) when the old top bit differs from the decoded bit. That adds 3–4 turns. Budget another pass for packing and PID checks while the packet remains in the log. This is a receive feasibility argument only.

### 1-Wire

Use open drain. A standard reset is low for 480 µs, then sample presence 70 µs after release and recover another 410 µs. The read loop samples 15 µs from the falling edge. Its final advance leaves T ready for the next slot without driving an extra pulse.

```asm
      step a=W0:0
      adv 28800
      step a=W0:z
      adv 4200
      step in=W0
      adv 24600
read: step a=W0:0
      adv 360
      step a=W0:z
      adv 540
      step in=W0 lsb chk
      adv 3300
      jmp decnz read
```

The explicit branch makes this version **7** turns. To get the table's 6, move the last `adv 3300` to the head, seed the first fall separately and fold the branch into the sample STEP with `loop=read`. Overdrive combines the release and sample with advances of 60 each, and uses 420 clocks recovery.

### SWD and JTAG

SWD host W0 SWCLK, W1 SWDIO. End the request with Park high. Allow the default one undriven clock before ACK. The target changes data on rising edges. Place a mark on the rise preceding the first receive falling edge and sample half a period later, then once per period. Decode the three ACK bits before deciding whether to read data or turn around. Repeat the undriven interval before taking back the line.

```asm
out: step adv=half a=W0:0 b=W1:bit lsb
     step adv=half a=W0:1 loop=out
     step adv=half a=W0:0 b=W1:z
     step adv=half a=W0:1
     mark
     mov CNT, 3
clk: step adv=half a=W0:0
     step adv=half a=W0:1 loop=clk
     back
     step adv=half in=W1 lsb
     mov CNT, 2
ack: step adv=per in=W1 lsb loop=ack
```

JTAG changes TMS on falling TCK and advances the TAP on the rise. Five high bits reset it. In Shift-DR keep TMS low and use drive B for TDI. Set TMS separately before the last rising edge, adding a turn and slowing that cycle. Read TDO by replay at those rises.

```asm
move: step adv=half a=W0:0 b=W1:bit
      step adv=half a=W0:1 loop=move
```

### WS2812B and Manchester

WS2812B starts a bit high, then either goes low or stays high through the middle action. With a 27-clock low tail the period is 75 clocks. High widths are 0.4 and 0.8 µs. Supply 100 kB/s and finish low for over 50 µs for this revision.

```asm
led: step adv=27 a=W0:1
     step adv=24 a=W0:bit
     step adv=24 a=W0:0 loop=led
```

Manchester W0 sends bit then complement with PER=60. Save the unshifted OSR, invert only its top bit for the second half. Both shifts leave the same remaining payload. Five turns take 20 clocks of 60. `b=W1:inv` alone would generate a second wire, not a second half.

```asm
man: mov X, OSR
     step adv=half a=W0:bit
     mov OSR, X
     xor OSR, 0x8000
     step adv=half a=W0:bit loop=man
```

### PS/2

Open-drain W0 clock and W1 data, PER=3600. Enter at a falling edge. Change data midway through high, giving 900 clocks before the next falling sample. Host inhibit sampled here needs a suitable pull-up. Also monitor for later inhibit in a full implementation, retry an interrupted frame, and add start, odd parity and stop.

```asm
key: step adv=half a=W0:z
     step adv=32 in=W0
     jmp !lin inhibit
     adv 868
     step a=W1:bit lsb chk
     adv 900
     step a=W0:0 loop=key
inhibit: halt
```

### LIN and DMX512

LIN uses PER=3000, a 13-bit break and one-bit delimiter. Preload 0x55 LSB first and CNT=8. On receive compare the low pulse GAP with 11 local bit times. At slower rates use timed level tests before GAP saturates.

```asm
     step a=W0:0
     adv 39000
     step a=W0:1
     adv 3000
     step a=W0:0
lin: step adv=per a=W0:bit lsb loop=lin
     step adv=per a=W0:1
```

DMX uses PER=240. Break and mark last 92 and 12 µs. Start with the start code and count up to 512 further slots in X. Reload OSR and CNT while high. Allow the second stop interval before the next start, and respect minimum break-to-break time for short packets.

```asm
     step a=W0:0
     adv 5520
     step a=W0:1
     adv 720
     step a=W0:0
dmx: step adv=per a=W0:bit lsb loop=dmx
     step adv=per a=W0:1
     step adv=per
     step adv=per
```

### NEC and SENT

NEC uses an active-low demodulator. After the first data burst rises, probe 1 ms into the space. A short space has reached the next burst, a long one is still high. The trailing burst closes the final bit. Split the 9 ms leader across multiple timeout windows. A single GAP cannot distinguish the longest intervals. Verify inverse bytes and repeat frames separately.

```asm
     mov PER, 60000
     wait rise W0
ir:  step adv=per in=W0 lsb
     wait rise W0
     jmp decnz ir
```

SENT tracks only W0. Enter on a falling edge. Sum both halves since GAP resets on either edge. Send the width little-endian. Calibrate from the 56-tick pulse, round width to ticks and subtract 12. Reject values outside 0–15 and check the appropriate CRC variant. At 3 µs the largest calibration pulse is 10,080 clocks.

```asm
nibble: wait rise W0
        mov X, GAP
        wait fall W0
        add X, GAP
        push x
        shr X, 8
        push x
        jmp decnz nibble
```

## Ranked pressure on the ISA

Counts below cover the specific uses in this review. These are rejected alternatives, with **ESTIMATE** incremental state for four threads. Combinational logic, routing and pipeline timing are extra.

| Uses | Pressure | Smallest candidate encoding | Added flip-flops | Why leave it out |
|---:|---|---|---:|---|
| 6 | Outer byte/slot loop in SPI, I²C, CAN, WS2812B, LIN, DMX | JMP 25 decrement X and branch | 0, reuse X and ALU | `sub X, 1` and `jmp !x0 outer` already do it. A second 8-bit CNT costs 32 and still cannot count 513 slots |
| 3 | Inspect an upcoming pulse in LIN, NEC, SENT | TIME 5 copy next interval to X | 0 if walker already holds next entry | MARK, WAIT, read GAP, BACK suffice for a bounded lookahead. Intermediate tracked edges split the interval |
| 2 | Stuffing in CAN and USB | CTL 3 save CRC before physical sample, CTL 4 restore | 64 for four 16-bit shadows | CAN uses OSR. USB must decode NRZI first, so a CRC shadow alone does little |
| 1 | Mid-bit SPI deselect | IO 5 configure pad enable from CS | 20 for enable and 4-bit selector per thread with fixed MISO | A registered gate still has latency. An external CS buffer can meet a strict release deadline |
| 0 | Second independent rewind | TIME 6/7 save/restore second cursor | At least 104 for four 26-bit times, plus validity and walker position | No unavoidable case in this set |
| 0 | Native CRC wider than 16 | Group 7 extension | 128 for 16 extra CRC and polynomial bits per thread | No reviewed frame requires that width |

A mark at 100 and a second desired cursor at 120 can use `back` then `adv 20`. If the intermediate rise was at 105, the fall at 120 gives GAP=15, not 20. Sum tracked gaps or use a stable mark in another thread with a FIFO handshake. A BACK restores neither registers nor outputs. Two independently evolving speculative parsers would benefit from two marks, but no reviewed protocol requires that organization.

A native CRC-16 cannot directly check Ethernet CRC-32 or CAN FD CRC-17/21. Splitting a 32-bit recurrence across two threads needs the old low half's top bit to enter the high half and the high feedback bit to reach the low half on **every** bit. Two independent CRC-16 residues are insufficient. A slow two-register shift/XOR loop or a table can still work. At 10 Mbit/s only 1.5 turns per bit are available per thread, so a FIFO exchange plus arithmetic cannot keep up indefinitely.

**Three hard exclusions on the bare interface.** [USB high-speed](https://www.usb.org/document-library/usb-20-specification) at 480 Mbit/s puts eight bit cells between observations. [100BASE-TX](https://ww1.microchip.com/downloads/en/DeviceDoc/00002268B.pdf#page=48) requires 125 MBd and a three-level physical signal. A [16-bit parallel LCD bus](https://www.ti.com/lit/an/slaa548a/slaa548a.pdf) needs 16 simultaneous data wires before strobes, versus ten pads. A different PHY or serializer changes the interface being claimed.

## Decisions before merge 1

**Dec 27 update.** This section records the pre-merge evidence. [Team decisions Q1 through Q15](../docs/decisions.md) now supersede the provisional proposals below. In particular, a blocked FIFO operation keeps T unchanged.

[The RTL author's 15 questions and proposals](https://github.com/halolb39102/Jane-Street-Big-Boys/blob/041485783f4e8963d2b3c6c92450831e8b4beece/docs/rtl-notes.md#4-questions-for-the-team) were open at review time. These **MEASURED** observations use the unmodified model at 62855fa with thread 0 and L=5.

| Question | Small reproducer and observed result | Decision needed |
|---|---|---|
| Q1, Q6 | Resume uart_tx PULL at NOW=3,000,000. T becomes 1,951,424. SYNC 24 at 3,000,004 sets T=3,000,028 and LOST=1 | Should only a log read fault, and should a clamped FIFO operation count as a synchronization? |
| Q2 | From T=16, `step adv=8 a=W0:1 in=W2` drives at 33 for a due time of 24, LATE=1 | Reject simultaneous drive and read in source? |
| Q7 | First instruction BACK leaves T=16, LOST=1 | Is an unwritten mark invalid? How should readers synchronize? |
| Q8 | T=20.5, GAP=3, TO=1, W0 high since 12. `wait high W0 in=W0` yields T=20.5, GAP=3, TO=0, LIN=1, EV=0 | Preserve the previous GAP on immediate success? |
| Q9, Q10 | `step a=W0:crc chk` leaves 0xA000 unchanged. NRZI from reset with OSR=0 queues high | Should CRC shift itself and should NRZI start from high? |
| Q12 | Word 0x59000000 raises Python KeyError 25 | Should every reserved function halt with ILLEGAL? |
| Q15 | Half of 520 + 13/16 advances 260.375 | Round down to sixteenths? |

Also settle edge numbering and fractional comparisons (Q3, Q11), how to continue after loss and initialize age (Q4, Q5), and the lifetime of queued actions, sticky flags and saved walker positions (Q13, Q14). The report changes no shared contract.
