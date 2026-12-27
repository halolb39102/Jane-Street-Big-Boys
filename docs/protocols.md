# Protocol evidence

Word counts are **MEASURED** with the [assembler](../tools/hindsight/isa.py) on default definitions unless indicated. Rates below describe model test settings. Turns are **ESTIMATE** from the inner loops, excluding FIFO waits, byte setup and stalls. Each turn costs four clocks.

| Program | Role and speed | Words | Threads | Turns/bit | Judge and limits |
|---|---|---:|---:|---:|---|
| [uart_tx](../programs/uart_tx.hs) | TX 9600–3 Mbaud | 11 | 1 | 1 | [Frame generator](../tools/hindsight/tests/test_uart.py), no wire readback |
| [uart_rx](../programs/uart_rx.hs) | RX same four rates | 17 | 1 | 1 | [Independent clock](../tools/hindsight/tests/test_uart.py), IRQ 1 for parity or framing |
| [uart_echo](../programs/uart_echo.hs) | RX then TX at 1 Mbaud | 20 or 24 | 1 or 2 | 1 each way | [Echo test](../tools/hindsight/tests/test_uart.py), single thread needs a frame gap |
| [uart_autobaud](../programs/uart_autobaud.hs) | RX 9600–10 Mbaud | 23 | 1 | 1 after acquisition | [UART peer](../tools/hindsight/tests/test_probe.py), requires a one-bit interval |
| [manchester_rx](../programs/manchester_rx.hs) | RX 10 Mbit/s | 20 | 1 | 3 | [Jittered waveform](../tools/hindsight/tests/test_probe.py), bounded bursts only |
| [spi_ctrl](../programs/spi_ctrl.hs) | Controller 1, 3.75, 7.5 MHz | 25 default, 27 with length in mode 0 | 1 | 2 out + 1 replay | [Peripheral](../tools/hindsight/tests/test_spi.py), gaps between bytes |
| [spi_target](../programs/spi_target.hs) | Target 1.5 MHz | 16 or 14 | 1 | 5 | [Clocked master](../tools/hindsight/tests/test_spi.py), keep one spare byte ready |
| [spi_flash_id](../programs/spi_flash_id.hs) | Controller 3.75 MHz test | 25 | 1 | 2 + 1 | [W25Q128JV](https://www.winbond.com/hq/product/code-storage-flash/qspi-nor/w25q-jv/?__locale=en&partNo=W25Q128JVBAQ) [ID peer](../tools/hindsight/tests/test_spi.py), 9F only |
| [i2c_ctrl](../programs/i2c_ctrl.hs) | Controller 100/400 kHz profiles | 39 default, 193 full | 1 | 10 full write | [Independent EEPROM](../tools/hindsight/tests/test_i2c_protocol.py), use FULL=1 for command lists |
| [i2c_target](../programs/i2c_target.hs) | Target 100/400 kHz profiles | 19 default, 67 full | 1 | 3 RX, 8 TX | [Independent master](../tools/hindsight/tests/test_i2c_protocol.py), paired test reserves 128 bytes |

## Reproduce the numbers

Run `python -m pytest tools/hindsight/tests/test_uart.py tools/hindsight/tests/test_spi.py -q -s`. The UART test receives 2,000 random bytes per format and rate. With no transitions in an all-zero data field the receiver samples stop at 9.5 local bit periods. A good sample needs 9 remote periods ≤ 9.5 local periods < 10 remote periods. That predicts roughly −5% to +5.56% remote period error before clock rounding and jitter.

| Baud | PER | PERF | Baud error ppm | First failing period error, negative / positive |
|---:|---:|---:|---:|---|
|9600|6250|0|0|−5.0% / +5.6%|
|115200|520|13|+40|−5.1% / +5.6%|
|921600|65|2|−319.9|−5.0% / +5.5%|
|3000000|20|0|0|−4.6% / +5.6%|

**MEASURED** on a four-byte train, 0.1 percentage point sweep. TX start times drifted by at most 0.75 clocks from the encoded period with ready data. There were no extra whole idle bits. Set P and F from this table. Use DATA=7 or 8, PARITY=0/1/2 for none/even/odd, STOPS=1 or 2 and POLY=0x8000. Echo with TWO=1 starts thread 1 at address 32.

For SPI set CPOL and CPHA separately. LENGTH=1 takes a nonzero count followed by data under a single CS. **MEASURED** excess sample spacing across bytes in modes 0/2 was 100, 88 and 76 clocks at 7.5, 3.75 and 1 MHz. Modes 1/3 gave 96, 80 and 76. The delay test sweeps 0–40 ns in 5 ns increments plus 10 ns for pads. The simulated observation path takes one more clock. LAG=2 moves replay sampling later. At 7.5 MHz the 40 ns endpoint just fits the four-clock half-period with LAG=0, leaving no margin. At 45 ns all four modes fail without the shift and pass with LAG=2. A 30% stall run raised LATE at 7.5 MHz.

The target sweep used integer half-periods starting at 18 clocks. All modes first passed at 20 and then passed 10,000 bytes each. The [listing](../tools/spi_target.lst) and [checker](../tools/spi_target.check.txt) show why. The critical drive has 18 clocks and requires an estimated 18. FIFO stalls or slow pads can consume the two remaining clocks before the peer samples. CS release is scheduled and cannot cancel a queued bit. A spare byte prevents blocking on PULL at deselection. The stalled target run uses a slower clock and REACT=44.

## I2C timing

Set FULL=1 on both programs, OD=3, W0=SCL and W1=SDA. The controller takes SLOW=1 for 100 kHz and SLOW=0 for 400 kHz. Write commands as bytes. START is 1, WRITE is 2 followed by count and data, READ is 3 followed by count, and STOP is 4. Wait for each write reply (0 ACK or 1 NACK) before supplying another data byte. On NACK the controller issues STOP. IRQ 2 reports failure with status 2 for a 25 ms SCL timeout, 3 for lost arbitration, or 4 after nine unsuccessful recovery clocks. If SDA stays low, no controller can generate a STOP until it is released.

**MEASURED** minimum headroom in 60 MHz clocks over the two independent peer tests at 0, 150 and 300 ns digital rise delay, paired with 0%, 15% and 30% stalls. Times refer to digital thresholds. The independent master's test ends after STOP, so bus-free time comes from the controller's next transfer. See [timing checker](../tools/hindsight/tests/i2c_reference.py), [wire tests](../tools/hindsight/tests/test_i2c_protocol.py) and [NXP UM10204](https://www.nxp.com/docs/en/user-guide/UM10204.pdf). Run `python -m pytest tools/hindsight/tests/test_i2c_protocol.py -q -s` to see individual results.

| kHz | period | tLOW | tHIGH | tSU;STA | tHD;STA | tSU;DAT | tHD;DAT | tSU;STO | tBUF |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|100|1|18|41|13|20|189|18|55|4150|
|400|1|4|33|11|10|19|18|11|4144|

The full target uses ADDRESS=0x50 by default. The first write byte sets the pointer. Data occupy the low bytes of 256 program words starting at MEM_BASE=256. For the paired test the controller occupies words 0 through 192 and the target starts at 224. That test uses a smaller memory at 384 with MEM_MASK=127 to avoid overlap.

## What the demos compare

Run `python -m tools.demos.first`, `python -m tools.demos.burst` and `python -m tools.demos.fault`. The [seed tests](../tools/hindsight/tests/test_demos.py) exercise all three. The first compares a forward-only cursor with rewind on the same recording. The second compares available log space to the backlog of a five-turn decoder on an alternating UART stream. The last injects a single long pulse at the end of 1,000 transactions, captures a separate deadline marker and runs the same detector again on the frozen input. These are controlled comparisons. A PIO with a processor and sample RAM can also decode after capture. Hindsight's protocol thread can read past edges and schedule future actions without a separate processor or a continuous sample buffer.

## The draw

**Published before freeze.** The [original rule and list](https://github.com/halolb39102/Jane-Street-Big-Boys/commit/b9432f6616e04af124cc783de55375c1c36455e0) were visible on the remote software branch on Dec 27, ahead of the round. No result has been read. The independent author should work from the frozen documents alone.

Take the first 16 decoder directories in ASCII filename order in the [sigrok list](https://github.com/sigrokproject/libsigrokdecode/tree/master/decoders) as retrieved on Dec 26. No entries skipped. None has a Hindsight device program here. A generic SPI or UART transport alone does not implement a device protocol. Select a compliant physical mode with at most ten pins and at least four clocks per bit. Keep a difficult or failed draw.

| Index | Decoder | Index | Decoder |
|---:|---|---:|---|
|0|ac97|8|arm_etmv3|
|1|ad5626|9|arm_itm|
|2|ad79x0|10|arm_tpiu|
|3|ade77xx|11|atsha204a|
|4|adf435x|12|aud|
|5|adns5020|13|avr_isp|
|6|adxl345|14|avr_pdi|
|7|am230x|15|caliper|

Use [drand quicknet round 35549812](https://api.drand.sh/v2/beacons/quicknet/rounds/35549812) at **2027-01-09 00:00:00 UTC**. [Genesis and period](https://api.drand.sh/v2/beacons/quicknet/info) give 1692803367 + 3 × (35549812 − 1) = 1799452800 Unix seconds. If the tag comes later, keep the round and wait for the tag. Interpret the beacon randomness as an unsigned big-endian hex integer R. Set i = R mod 16 and k = floor(R / 16) mod 15. Set j = k if k < i, otherwise j = k + 1. Use i then j without replacement.

### Diary

Dec 26, before isa-freeze. Recorded list, timing and selection rule. No post-freeze implementation, elapsed hours, first run, fixes or decoder output yet. Record the tag, R, i, k and j before coding. Keep failures, time, word counts, turns and raw sigrok output for both entries. The frozen model, ISA and RTL must remain unchanged. List any assembler corrections.
