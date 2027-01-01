<!---
This file is used to generate the project datasheet. Images must be under 512 kb.
-->

> **State, December 27, 2026.** This page describes the programmable chip. Until merge 3, the build still contains a fixed UART transmitter that repeats `Hindsight\r\n` on `uo[0]` at 115200 baud from a 50 MHz clock. No silicon exists yet.

## How it works

Hindsight speaks serial protocols such as UART, SPI and I2C. Four small programs run at the same time. Each one can use any of ten pads.

A normal protocol chip reads a pin now. This chip writes every pin change with its time into a memory of 1,024 entries, and the programs read that memory. Each program has its own time `T`. It moves `T` forward, asks what the wires were at `T`, and can go back to an earlier time and read the same bits again. So it can receive a byte, find out the baud rate from it, and then decode that same byte.

Drives work the other way round: a program queues a change for a time in the future, and it leaves on exactly that clock. If a program is too slow, the chip raises a flag, LATE or LOST.

A host loads the programs over SPI. After a fault it can read the memory, or run the program again on the recording.

## How to test

The clock is 60 MHz. The host link is SPI mode 0, most significant bit first, at up to 7.5 MHz (ESTIMATE until measured on the chip).

1. Select the project, set the clock to 60 MHz, and turn off everything else that drives `ui` or `uio`.
2. Hold `ui[6]` (CS) high, `ui[4]` (SCK) low and `ui[3]` low. Pulse `rst_n` low.
3. Read register 0: send `00 00 00`, then read four bytes. They must be `48 53 44 31`, "HSD1".
4. Load a program. With the driver in `host/hindsight.py`:

   ```python
   chip = Hindsight(BoardSPI(tt)).connect()    # checks the ID too
   chip.load(words)                            # programs/uart_tx.hs, assembled
   tx = chip.thread(0).start(pins=(0,))        # wire 0 is pad P0
   tx.send(b"Hi!")
   ```
5. Connect a 3.3 V USB serial adapter to `uio[0]` and to ground. Open it at 115200 baud, 8 data bits, no parity, 1 stop bit. It shows `Hi!`.
6. `uo[6]` is high if anything went wrong. Register 2 says what.

The program is lost when another project is selected. Load it again after that.

Without a board: `python -m host.demo_uart` runs the same steps on the model.

## Pins

| Pin | Use |
|---|---|
| `uio[7:0]` | P7 to P0, two-way pads for the programs |
| `ui[0]`, `uo[0]` | P8 in, P8 out |
| `ui[1]`, `uo[1]` | P9 in, P9 out |
| `ui[3]` | a rising edge can freeze the recording |
| `ui[4]`, `ui[5]`, `ui[6]`, `uo[4]` | host SCK, MOSI, CS (active low), MISO |
| `uo[2]` | recording is frozen |
| `uo[3]` | a program is running |
| `uo[5]` | interrupt |
| `uo[6]` | a fault flag is set |

In reset all `uio` pads are inputs, and P8 and P9 are high.

## External hardware

- A host with SPI: the demo board's own controller is enough.
- UART: a 3.3 V USB serial adapter.
- I2C: a pull-up resistor to 3.3 V on SDA and one on SCL. 2.2 kOhm suits 400 kHz with short wires (ESTIMATE: 2.2 kOhm x 100 pF x 0.85 = 187 ns rise time, the limit is 300 ns).
- SPI: any 3.3 V device, such as a flash memory.
