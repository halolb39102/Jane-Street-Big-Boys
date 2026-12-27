# Hindsight

A protocol program can rewind the chip's [recording of pin changes](docs/architecture.md) and decode a message using information it learned after the first byte arrived.

```text
                 program time T        now
                       v                v
past  [ 1,024 timestamped changes       ] [ four queued drives ]  future
           ^           |                    per thread
           +-- BACK ---+
          MARK
```

## Try it

With Git and Python 3.11, run these commands in an empty directory. The software is currently on the team's software branch.

```sh
git clone --branch kaan/software https://github.com/halolb39102/Jane-Street-Big-Boys.git
cd Jane-Street-Big-Boys
python -m tools.demos.first
```

[Example with seed 0](tools/demos/first.py) in the Python model. The default run draws another integer bit period.

```text
It heard you the first time
Measured 3161 clocks/bit (18981.3 baud)
Forward only 12/16  |  Rewind 16/16  Hello, hindsight
Missing a one-bit pulse in the first 24 intervals - 0/1000 random texts
```

Both decoders see the same edges. One carries on after measuring the shortest pulse. The other returns to the first start bit. We count correct trailing characters. The estimate needs a one-bit pulse and enough transitions. Stop checks catch some wrong guesses.

| Measured in the model | Evidence |
|---|---|
| 10,000 received bytes per rate across five UART formats | [Independent frames and clock offsets](tools/hindsight/tests/test_uart.py) |
| At 10 Mbit/s the slow decoder recovered 153 consecutive 0x55 bytes and flagged loss at 154 | [Run `python -m tools.demos.burst`](tools/demos/burst.py) |
| A timeout replayed from the last 1,024 entries | [Run `python -m tools.demos.fault` to write fault.vcd](tools/demos/fault.py) |
| Four SPI modes, both roles | [Peer tests](tools/hindsight/tests/test_spi.py) and [timing limits](docs/protocols.md) |

A PIO backed by a processor and sample memory can decode a stored capture too. Here the protocol thread reads the on-chip edge log directly. It can schedule a future response while catching up, provided it meets the deadline. [Design and prior work](docs/architecture.md) include Jefferson's virtual time, PTIDES, XMOS timed ports, PRET, logic analyzers and magic-trace. Other approaches include [Duet](https://github.com/gregorydaley1209/duet-asic), [Vernier](https://github.com/danieltyukov/jane-street-protocol-emulator) and a [table-driven emulator](https://github.com/mrnathanhumphrey-droid/protocol-emulator-asic).

[I2C timing margins](docs/protocols.md#i2c-timing) cover the 100 and 400 kHz profiles with an independent controller and EEPROM model.

## Limits and status

- **No silicon yet.** The [Phase 0 report](docs/spec.md#phase-0) covers the earlier fixed UART only. No final layout, proof or gate-level result for this programmable design is available here.
- Each thread gets [one turn every four clocks](docs/isa.md#writing-programs-that-hold). Budget about 18 clocks from an edge to the first drive at 60 MHz. That is an estimate until RTL measurement.
- The [SPI target tests](tools/hindsight/tests/test_spi.py) reached 1.5 MHz without stalls. A missed peer deadline need not set LATE. MISO release takes time.
- The [model tests](tools/model-review.md) follow the [team decisions](docs/decisions.md). Replay of programs containing SYNC remains open. The [published draw rule](docs/protocols.md#the-draw) awaits the freeze and the Jan 9 round.

[Add a protocol in 30 minutes](docs/tutorial.md) | [Board driver](host/README.md) | [Instruction set](docs/isa.md) | [Team and competition](docs/spec.md)

Run `python -m pytest tools -q` with pytest installed. Assemble a program with `python -m tools.hindsight.asm programs/spi_target.hs --check --list target.lst --bin target.bin`.
