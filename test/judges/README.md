# Judges

Python classes for cocotb 2.1 that sit on the pads and decide who is right. They come from the protocols' own standards, share no code with `tools/`, and use real time in ns, never our clock.

| File | What is in it |
|---|---|
| `wires.py` | Wires (low wins, pull-up, rise and fall time), the `Bench` that collects faults, and `judged` for tests |
| `pads.py` | `ChipPads`: connects the chip to wires. Its checker is always on: open-drain pad driven high, X on a pad, pad not released in reset |
| `uart.py` | `UartTx`, `UartRx`: any rate, 7 or 8 bits, parity, 1 or 2 stop bits, clock error, jitter, planted errors |
| `spi.py` | `SpiController`, `SpiDevice`: four modes, any word length, output delay, CS that rises at any moment |
| `i2c.py` | `I2cController`, `Eeprom24C02`, and `I2cChecker`, which measures the limits of NXP UM10204 Rev. 7.0, Table 11 |
| `recorder.py` | `Recorder` writes VCD and sigrok files. `sigrok()` runs a decoder, and fails if sigrok is missing |

## Run

Needs Icarus, cocotb and sigrok-cli (`brew install sigrok-cli`, or `sudo apt-get install sigrok-cli`).

```
cd test/judges && make                                               # all
SEED=1234 COCOTB_TEST_FILTER=test_all_modes make                     # one test with one seed
```

Every test prints its seed and the command that repeats it.

## Use

```python
from judges import ChipPads, UartFormat, UartRx, judged, sleep

@judged                                   # a cocotb test that fails if any judge has an unexpected fault
async def test_uart(dut, bench):          # start the clock and the reset yourself
    pads = ChipPads(bench, dut, open_drain=(4, 5), rise_ns=150, fall_ns=50)
    rx = UartRx(bench, pads.wire[6], UartFormat(115200, parity="even"))
    ...
    bench.expect("parity")                # exactly these faults happened. They are then forgotten
```

P8 and P9 have separate pins: `pads.wire[8]` goes into the chip, `pads.out[8]` comes out.

## Not checked

- I2C: tSP (spikes), bus capacitance and noise margins cannot be seen on a digital pad. No 10-bit addresses, no High-speed mode.
- `tVD;DAT` and `tVD;ACK` do not count for a device that holds SCL low itself (note 3 of the table), so never for the controller. `tSU;DAT` still does.
- sigrok compares the decoded data, not the timing. Nobody gives a second opinion on the measured times.
