<!---
This file is used to generate the project datasheet. Images must be under 512 kb.
-->

## How it works

Right now this is a flow test: a fixed UART transmitter that repeats `Hindsight\r\n` on `uo[0]` at 115200 baud, 8N1, from a 50 MHz clock. It proves that our repository can go from Verilog to a finished layout.

The chip that will replace it runs protocol programs on a recording of the pins, so a program can go back and read the same bits again. The design is in `docs/architecture.md`.

## How to test

Give the project a 50 MHz clock and release reset. Connect a USB serial adapter (3.3 V) to `uo[0]`, open it at 115200 baud, 8 data bits, no parity, 1 stop bit, and read the repeating text.

In simulation: `cd test && pip install -r requirements.txt && make`.

## External hardware

A 3.3 V USB serial adapter.
