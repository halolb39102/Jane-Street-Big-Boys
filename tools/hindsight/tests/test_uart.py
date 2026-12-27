"""8N1 and optional parity/stop fields. The sender owns its clock."""
import random
import pytest
from tools.hindsight.bench import Bench, prog, uart_decode
from tools.hindsight.ideal import Chip

RATES = {9600:(6250,0), 115200:(520,13), 921600:(65,2), 3000000:(20,0)}
FORMATS = {"8N1":(8,0,1), "8E1":(8,1,1), "8O1":(8,2,1),
           "7E1":(7,1,1), "8N2":(8,0,2)}


def frame(x, bits, parity, stops):
    data = [x >> i & 1 for i in range(bits)]
    if parity:
        data.append((sum(data) + parity - 1) % 2)
    return [0] + data + [1] * stops


def capture(program, symbols, period, seed=0):
    # Replay just the actual changes. A capture ends before the 1024th change.
    rng = random.Random(seed)
    c = Chip()
    c.logctl = 8
    c.load(program)
    phase = rng.random() + 100
    for i, value in enumerate(symbols):
        if value != c.lv[-1] & 1:
            c.lt.append(round(phase + period*i + rng.uniform(-.15,.15)))
            c.lv.append(1022 + value)
    assert len(c.lt) <= 1024
    c.replay_h = int(phase + period * len(symbols) + 100)
    c.start(0, 0, poly=0x8000)
    c.run(12 * len(symbols) + 120)
    assert not c.th[0].lost
    return c.th[0].rx, c.irqs


@pytest.mark.parametrize("rate", RATES)
def test_formats(rate):
    p, f = RATES[rate]
    bit = 60000000 / rate
    rng = random.Random(rate)
    for fmt, fields in FORMATS.items():
        bits, parity, stops = fields
        cfg = dict(P=p, F=f, DATA=bits, PARITY=parity, STOPS=stops)
        rx = prog("uart_rx", **cfg)
        for k in range(25):
            data = [rng.randrange(1 << bits) for _ in range(80)]
            symbols = [b for x in data for b in frame(x, *fields)]
            assert capture(rx, symbols, bit, k) == (data, [])
        c = Chip()
        c.load(prog("uart_tx", **cfg))
        c.start(0, 0, poly=0x8000)
        c.th[0].tx.extend(data[:4])
        c.run(int(bit * 50 + 200))
        edges = iter(c.wave)
        _, _, level = next(edges)
        start, _, level = next(edges)
        nxt = next(edges, None)
        for i, expected in enumerate(symbols[:len(symbols)//20]):
            while nxt and nxt[0] <= start + (i+.5)*bit:
                level = nxt[2]
                nxt = next(edges, None)
            assert level == expected
        starts = [t for t, _, v in c.wave if v == 0]
        length = len(frame(0, *fields))
        gap = max(abs(min(starts, key=lambda t: abs(t - start - j*length*bit))
                      - start - j*length*(p+f/16)) for j in range(1,4))
        assert gap < 1 and not c.th[0].late
        print(rate, fmt, round((bit/(p+f/16)-1)*1e6, 2), "ppm PASS",
              "start drift", gap, "clocks")
    for sign in (-1,1):
        # All zeros force the receiver to free-run up to the stop bit.
        for pct in range(1, 101):
            got, irq = capture(prog("uart_rx", P=p,F=f),
                               frame(0,8,0,1)*4, bit*(1+sign*pct/1000))
            if got != [0]*4 or irq:
                break
        print(rate, "first failure on 00 train", sign*pct/10, "% period")
        assert pct > 30


@pytest.mark.parametrize("stall", [0, .3])
def test_faults_and_echo(stall):
    for two in (0, 1):
        b = Bench(8, stall)
        b.chip.load(prog("uart_echo", P=60,F=0,TWO=two))
        b.chip.start(0,0)
        if two:
            b.chip.start(1,32)
        data = [0x11,0xa2,0xff]
        symbols = [1]*4 + [0]*15 + [1]*3 + [
            bit for x in data for bit in frame(x,8,0,1)+[1]*12]
        b.dev = [lambda t, _: {0:symbols[t//60]}]
        b.run(len(symbols)*60)
        assert uart_decode(b.rec, 1, 60) == data
        assert [irq for _, irq in b.chip.irqs] == [1]
    for name in ["uart_rx","uart_tx"]:
        b = Bench(8, stall)
        b.chip.load(prog(name, P=60, F=0))
        b.chip.start(0,0)
        if name == "uart_rx":
            b.dev = [lambda t,_: {0:int(not (100<=t<120 or 300<=t<1500))
                                  if t<1800 else frame(67,8,0,1)[(t-1800)//60]}]
            b.run(2400)
            assert b.chip.th[0].rx == [67]
            assert [irq for _,irq in b.chip.irqs] == [1]
        else:
            b.chip.th[0].tx.append(255)
            b.dev = [lambda t,_: {0:0} if 180<=t<260 else {}]
            b.run(1000)
            assert uart_decode(b.rec,0,60) != [255]  # no TX readback


@pytest.mark.parametrize("parity",[1,2])
def test_bad_parity_drops_frame_and_resumes(parity):
    corrupt = frame(0x53,8,parity,1)
    corrupt[-2] ^= 1
    data,irqs = capture(prog("uart_rx",P=20,F=0,PARITY=parity),
                        corrupt + frame(0x92,8,parity,1),20)
    assert data == [0x92] and [n for _,n in irqs] == [1]
