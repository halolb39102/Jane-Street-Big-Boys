<!---
This file is used to generate the project datasheet. Images must be under 512 kb.
-->

## How it works

SRAM trial, never merged and never submitted. Two IHP memories, 512x32 and 1024x32, that a host writes and reads over SPI.

## How to test

Clock at 60 MHz. Host pins and byte format are in `src/tt_um_halolb39102_hindsight.v`.

In simulation: `cd test && pip install -r requirements.txt && make`.

## External hardware

None.
