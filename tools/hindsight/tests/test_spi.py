"""External SPI peers. No assembler or instruction knowledge in either peer."""
import random
import pytest
from tools.hindsight.bench import Bench, prog
from tools.hindsight.ideal import Chip


class Peripheral:
    def __init__(self, mode, reply, delay=0, flash=False):
        self.idle, self.phase = divmod(mode,2)
        self.reply, self.delay, self.flash = reply, delay, flash
        self.prev = self.idle
        self.cs = 1
        self.rx, self.times = [], []
        self.level = self.pending = None
        self.n = self.byte = 0

    def __call__(self, clock, pins):
        sck, cs = pins & 1, pins >> 3 & 1
        changed = sck != self.prev
        leading = sck != self.idle
        if cs:
            self.level = self.pending = None
        elif (self.cs and not self.phase) or (changed and leading == self.phase):
            if self.n < 8*len(self.reply):
                value = self.reply[self.n//8] >> (7-self.n%8) & 1
                if self.flash and self.n >= 8 and self.rx[0] != 0x9f:
                    value = 1
                self.pending = clock + self.delay, value
        elif changed:
            self.byte = (self.byte*2 + (pins>>1 & 1)) & 255
            self.n += 1
            self.times.append(clock)
            if not self.n % 8:
                self.rx.append(self.byte)
        self.prev, self.cs = sck, cs
        if self.pending and clock >= self.pending[0]:
            self.level = self.pending[1]
            self.pending = None
        return {2:self.level}


def controller(mode, half, delay=0, lag=0, stall=0, flash=False, fault=False):
    b = Bench(7,stall)
    data = [159,0,0,0] if flash else [0x96,0xa5,0x18]
    peer = Peripheral(mode, [255,239,64,24] if flash else [85,170,85], delay, flash)
    b.dev = [peer]
    if fault:
        b.dev.append(lambda *_: {2:0})
    b.chip.load(prog("spi_flash_id" if flash else "spi_ctrl", CPOL=mode//2,
                     CPHA=mode%2,H=half,LENGTH=1,LAG=lag))
    b.chip.start(0,0)
    t = b.chip.th[0]
    if not flash:
        t.tx.extend([len(data)]+data)
    b.run(1500 + 100*half)
    assert peer.rx == data and peer.cs
    assert sum(p==3 and v==0 for _,p,v in b.chip.wave)==1
    assert not (t.lost or t.illegal)
    if stall and t.late: return "LATE", None
    assert not (t.lost or t.late)
    return t.rx == peer.reply, peer.times[8]-peer.times[7]-2*half


@pytest.mark.parametrize("mode", range(4))
def test_spi_modes(mode):
    for half in (4,8,30):
        ok,gap = controller(mode,half)
        print(mode,"controller",30/half,"MHz",ok,"gap",gap)
        assert ok
        result = controller(mode,half,stall=.3)[0]
        print("stall", result)
        assert result == ("LATE" if half == 4 else True)
    # Model pad+part delay rounded up to clocks. One clock each for
    # Bench propagation and the peer's observation of the output.
    for ns in range(0,41,5):
        delay = (60*(10+ns)+999)//1000
        assert controller(mode,4,delay-1)[0] == (delay+1 <= 4)
        assert controller(mode,4,delay-1,lag=2)[0]
    # Next delay bin (45 ns device + 10 ns pads) misses the unshifted sample.
    assert not controller(mode,4,3)[0]
    assert controller(mode,4,3,lag=2)[0]
    assert not controller(mode,8,fault=True)[0]


def test_flash():
    for p in (0,.3):
        assert controller(0,8,stall=p,flash=True)[0] is True
    assert not controller(0,8,flash=True,fault=True)[0]


def target(mode, half, count, stalls=0, abort=None):
    idle, phase = divmod(mode,2)
    rng = random.Random(12)
    c = Chip(stall=(lambda *_: rng.random()<stalls) if stalls else None)
    c.load(prog("spi_target",CPOL=idle,CPHA=phase,REACT=44 if stalls else 18))
    c.start(0,0)
    t = c.th[0]
    base = 1022 | idle
    def advance(n, pins):
        for _ in range(n):
            c.clock(pins)
    if abort is not None:
        t.tx.append(0)
        advance(120,base)
        advance(10 if abort == -1 else 100,base & ~8)
        for _ in range(abort):
            advance(half,(base & ~8)^1)
            advance(half,base & ~8)
        advance(120,base)
        assert c.out[2] is None
    sent, reply, seen = [], [], []
    for i in range(count+1):
        reply.append(rng.randrange(256))
    t.tx.extend(reply[:4])
    advance(120,base)
    advance(100,base & ~8)
    for j in range(count):
        value = rng.randrange(256)
        sent.append(value)
        out = 0
        for bit in range(7,-1,-1):
            pins = base & ~10 | ((value>>bit & 1)<<1)
            if phase:
                advance(half,pins^1)
                out = 2*out + int(c.out[2]!=0)
                advance(half,pins)
            else:
                advance(half,pins)
                out = 2*out + int(c.out[2]!=0)
                advance(half,pins^1)
        if j+4<len(reply):
            t.tx.append(reply[j+4])
        seen.append(out)
    advance(half,base & ~8)
    advance(140,base)
    return (seen==reply[:-1] and sent==t.rx and c.out[2] is None
            and not (t.late or t.lost))


@pytest.mark.parametrize("mode",range(4))
def test_target(mode):
    for i in range(-1,8):
        assert target(mode,40,2,abort=i)
    assert target(mode,60,4,.3)
    limit = next(h for h in range(18,35) if target(mode,h,32))
    assert target(mode,limit,10000)
    print(mode,"target",30/limit,"MHz PASS 10000 bytes, half",limit)
