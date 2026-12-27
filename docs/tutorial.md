# Add a protocol in 30 minutes

Build a decoder for a single active-low pulse. A low lasting 20 clocks means zero. A low lasting 60 clocks means one. Idle is high. At 60 MHz a clock lasts about 16.67 ns. We will return both the measured width and a sample taken 40 clocks into the pulse. The sample is high for zero and low for one.

## Minutes 0–10 · Follow one edge

From the repository root create an empty `pulse.hs`. Put this in it.

```asm
wait fall W0
step adv=40 in=W0
push
halt
```

T is the thread's position in the recording. WAIT moves it to the first falling edge after T. STEP advances that position by 40 clocks and shifts the pin into ISR. PUSH sends the low byte to the host. If W0 fell at 100 and rose at 120, the sample at 140 is high. The answer is 1.

A turn is one opportunity to finish an instruction every four clocks. These four instructions need four successful turns. A sample waits for the log to reach the requested time. A delayed turn still asks for the same sample. There are no drives in this decoder.

## Minutes 10–20 · Measure before deciding

Replace the file with this version. Set TRK to W0, the default, so GAP measures the low interval.

```asm
wait fall W0
mark
wait rise W0
mov X, GAP
push x
back
step adv=40 in=W0
push
halt
```

MARK saves T at the falling edge. The rising edge reveals the width, which we store in X. BACK restores the earlier T while X keeps the width. Now we can ask a question about the middle of a pulse that has already ended. The cost is nine completed turns. The first output byte carries only the low eight bits of the width.

## Minutes 20–30 · Test and change it

Save this as `test_pulse.py` beside `pulse.hs`. Run `python -m pytest test_pulse.py -q` with Python 3.11 and pytest. Expect one passing test.

```python
from pathlib import Path
from tools.hindsight.bench import Bench
from tools.hindsight.isa import assemble


def test_pulses():
    program = assemble(Path("pulse.hs").read_text())
    for width, expected in [(20, 1), (60, 0)]:
        b = Bench(17, .3)
        b.chip.load(program)
        b.chip.start(0, 0, trk=1)
        b.dev = [lambda t, _: {0: int(not 100 <= t < 100 + width)}]
        b.run(300)
        thread = b.chip.th[0]
        assert thread.rx == [width, expected]
        assert not (thread.late or thread.lost or thread.illegal)
```

Try a width of 45 with expected 0. Then change the sample offset to 50. That pulse will now read high, so change its expected result to 1. The 20 and 60 cases still agree. To handle a disconnected wire, replace each unbounded WAIT with a timeout and send the timeout to a separate IRQ handler. See the [WAIT rules](isa.md#1-wait-move-time-to-an-event).
