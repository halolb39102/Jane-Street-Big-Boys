# Hindsight: architecture

**Every other protocol chip lives in the present. This one can go back.**

Status: design frozen for building on Dec 26, 2026. The reference model runs it. No RTL exists yet.
Numbers are marked MEASURED (a tool printed it), SOURCED (linked) or ESTIMATE.

## The idea

On a PIO-style engine, a program has to be looking at a pin at the moment it changes. If it is busy, or guessed the wrong bit rate, the bit is gone.

Hindsight never lets a program look at a pin. The chip writes every pin change into a log with the time it happened. Programs read the log. Each thread carries its own time `T`, and reading a wire means "what was this wire at time `T`?".

That one change gives five things:

1. **A program can go back.** `mark` remembers a moment and `back` returns `T` to it. Registers keep their values, so the program returns knowing what it learned. Example: listen to a UART of unknown speed, measure the shortest pulse, go back and decode from the first byte.
2. **A program can be slower than the wire.** It falls behind during a burst and catches up in the gap. It has to keep up on average, not on every bit.
3. **Stalls do not change results.** An instruction's result depends on `T`, not on when it ran. See "The promise".
4. **A fault can be replayed.** Freeze the log when something goes wrong, read it out, and run the same program over the same edges, in the model or on the chip.
5. **Several programs can read the same bits.** Threads have separate places in the log, and one thread can jump to another's mark.

Outputs mirror this. A program puts an action in a short queue with the time it must happen, and hardware does it on that clock. Inputs are a log of the past, outputs are a queue of the future, and the program runs in between.

## What the model already shows

All MEASURED on `tools/hindsight/ideal.py`. Run `python3 -m pytest tools -q` (37 tests).

| Test | Result |
|---|---|
| UART receive, unknown baud, bit time 6 to 6,250 clocks | All 16 bytes right, first byte included |
| 10 Mbit/s NRZ burst into a loop that needs 20 clocks per bit where the wire gives 6 | 250 bytes right. At 400 bytes the log overflows and the LOST flag goes up |
| 10 Mbit/s Manchester (10BASE-T line code), 64 and 120 byte frames, 100 ppm, 0.3 clock jitter | Every byte right, with a loop that needs 12 clocks per bit where the wire gives 6 |
| SPI controller, mode 0 | Full duplex to 7.5 MHz at a 60 MHz clock |
| SPI target, mode 0 | 1.5 MHz |
| I2C controller and target on the same two pads, 400 kHz, with clock stretching | Right, and read back by an independent decoder |
| 150 runs with random stalls | Same waveform and data every time, or a flag is up |

## The promise

> If no flag is raised, what a thread reads, computes and drives depends only on its program, the log, the bytes the host sent, and the results of its `sync` instructions. It does not depend on how long any instruction took.

Four rules make it true, and each is a proof target:

- A sample at `T` waits until the log is complete through `T`.
- An action happens on exactly its clock, or LATE is raised.
- Threads share no state except the log, FIFOs (blocking), and memory they choose to share.
- Losing log entries that a thread still needs raises LOST.

It also makes the hardware simpler. Memory ports can use plain priority instead of fixed time slots, because a delay cannot change a result.

**What it does not promise.** LATE means "the time the program asked for had passed". It cannot tell that a program asked for a reply that is too slow for the bus. `txempty`, shared memory, `back` to another thread's mark, and two writers on one FIFO can break the promise, so the assembler marks programs that use them.

## Blocks

```
 pins ─► sync + stamp ─► burst FIFO ─► LOG SRAM 1024x32 ─► 4 walkers (one per thread)
                                                               │ wires at T, next edge
 host SPI ─► registers, FIFOs ─► PROG SRAM 512x32 ─► one 4-stage core, 4 threads in turn
                                                               │ (time, action)
 pins ◄── pad merge (low wins) ◄── 4 action queues, 4 deep ◄───┘
```

- **Log.** 10 pins and a 22-bit clock count per entry. One entry per change, plus one every 2^19 idle clocks. 1,024 entries. A thread can reach back 2^20 clocks, 17.5 ms at 60 MHz.
- **Core.** Thread `i` gets every fourth clock, so 15 million instructions per second each. The four pipeline stages hold four different threads, so there are no hazards to handle.
- **Walker.** Keeps the entry that covers `T` and the one after it, and moves forward by itself.
- **Action queue.** Four timed actions per thread, each setting up to two wires.
- **Pads.** Each thread names four wires, `W0` to `W3`, and a map ties them to pads. If two threads drive a pad, low wins, then high, then released.

## Size

| Block | mm² | Label |
|---|---|---|
| Logic, 4 threads | 0.266 | MEASURED: 15,526 cells, Yosys 0.72, typical corner, on a throwaway sizing sketch, before layout |
| LOG SRAM 1024x32 (416.64 x 336.46 um) | 0.140 | SOURCED: size in the IHP LEF file |
| PROG SRAM 512x32 (416.64 x 191.34 um) | 0.080 | SOURCED: size in the IHP LEF file |
| Total | 0.486 | 40% of the 1.225 mm² outline |

The sketch had 2,722 flip-flops. With two threads it was 10,071 cells and 0.173 mm². That is the fallback if layout fails. ABC reported 4.6 ns for the longest path at the slow corner with no wires. Real wires and SRAM access will add a lot, and only a layout run can say how much of the 16.67 ns period is left.

## Choices we rejected

| Option | Why not |
|---|---|
| PIO-style engines | Most entries start here. Nothing in it is new |
| Small CPU with timed I/O | Flexible, but several entries already have it with formal proofs |
| LUT fabric | Costs the most area per protocol, and needs its own place-and-route tool |
| One program for both ends of a wire | Our first idea. [Duet](https://github.com/gregorydaley1209/duet-asic) has it, finished and laid out |
| Edges placed between clocks | [Vernier](https://github.com/danieltyukov/jane-street-protocol-emulator) does this very well |

## How we compare, honestly

We read 20 public entries on Dec 26, 2026. Several record pins and play them back. We found none whose programs run on the recording and can return to an earlier point. We have not seen every entry, so check again before the write-up claims it.

Hindsight is better than a PIO at anything where the program learns something late: unknown speed, unknown format, faults, bursts, several readers. It is worse at raw reaction and speed:

- A reply to an edge takes about 13 to 18 clocks (ESTIMATE until RTL exists), roughly 0.3 us. An SPI target tops out near 1.5 MHz.
- A PIO does one instruction per clock. We do one per four clocks per thread.
- Two SRAMs are needed, and the SRAM power scheme has not been proven in silicon.

**Prior work to credit.** Virtual time and rollback: Jefferson, "Virtual Time", 1985. Waiting until inputs are known to be complete: PTIDES (UC Berkeley). Timed ports: XMOS. Deadline instructions: Ip and Edwards, and the PRET processors. Looking back after a trigger: logic analyzers, and Jane Street's own magic-trace. What we claim as new is putting these together in a protocol engine: programs that execute over a hardware edge log and can rewind it.
