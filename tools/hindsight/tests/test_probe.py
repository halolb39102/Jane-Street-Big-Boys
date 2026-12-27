"""Design probe: the results quoted in docs/architecture.md. Run: python3 -m pytest tools -q"""
import random, pytest
from tools.hindsight.bench import *
from tools.hindsight.isa import assemble, AsmError

MSG = [0x55, 0x00, 0xff, 0xa7]
def clean(t): return not (t.late or t.lost)
def test_uart_tx_same_wave_under_stalls():
    waves = []
    for p, seed in ((0, 0), (.3, 1), (.5, 2)):
        b = Bench(seed, p); b.chip.load(prog('uart_tx')); b.chip.start(0, 0); t = b.chip.th[0]
        t.tx.extend(MSG); b.run(26000); w = b.chip.wave
        assert uart_decode(b.rec, 0, 520.83) == MSG and clean(t)
        waves.append([(c - w[1][0], q, v) for c, q, v in w[1:]])
    assert waves[0] == waves[1] == waves[2]
@pytest.mark.parametrize('err', (-.03, 0, .03))
@pytest.mark.parametrize('p', (0, .5))
def test_uart_rx_clock_error(err, p):
    b = Bench(3, p); d, t = uart_wave(MSG, 520.83*(1 + err), 900); b.dev = [d]
    b.chip.load(prog('uart_rx')); b.chip.start(0, 0); b.run(int(t + 900)); assert b.chip.th[0].rx == MSG
@pytest.mark.parametrize('bit', (6, 13, 87, 521, 6250))
def test_unknown_baud_keeps_first_byte(bit):
    m = list(b'Hello, hindsight'); b = Bench(3, .3); d, t = uart_wave(m, bit, 900, gap=bit*4); b.dev = [d]
    b.chip.load(prog('uart_autobaud')); b.chip.start(0, 0); b.run(int(t + 2000))
    assert b.chip.th[0].rx == m and clean(b.chip.th[0])
@pytest.mark.parametrize('H,p', ((4, 0), (5, 0), (8, .4), (30, .4)))        # 7.5, 6, 3.75 and 1 MHz
def test_spi_controller(H, p):
    b = Bench(1, p); d = SpiDevice([0xA5, 0x3C, 0x81]); b.dev = [d]; b.chip.load(prog('spi_ctrl', H=H)); b.chip.start(0, 0)
    t = b.chip.th[0]; t.tx.extend([0x9F, 0x12, 0xE7]); b.run(3000 + 400*H)
    assert d.rx == [0x9F, 0x12, 0xE7] and t.rx == [0xA5, 0x3C, 0x81] and clean(t)
@pytest.mark.parametrize('half', (30, 20))                                 # 1 and 1.5 MHz
def test_spi_target(half):
    b = Bench(); d = SpiHost([0x9F, 0x12, 0xE7], half, 400); b.dev = [d]; b.chip.load(prog('spi_target')); b.chip.start(0, 0)
    t = b.chip.th[0]; t.tx.extend([0xA5, 0x3C, 0x81, 0]); b.run(400 + 120*half)
    assert d.rx == [0xA5, 0x3C, 0x81] and t.rx == [0x9F, 0x12, 0xE7] and clean(t)
def test_reply_sooner_than_the_chip_can_is_flagged():
    """LATE means: the time the program asked for had passed. (It cannot know that 18 clocks is too slow for your bus.)"""
    b = Bench(); d = SpiHost([0x9F, 0x12, 0xE7], 30, 400); b.dev = [d]; b.chip.load(prog('spi_target', REACT=6)); b.chip.start(0, 0)
    t = b.chip.th[0]; t.tx.extend([0xA5, 0x3C, 0x81, 0]); b.run(4000); assert t.late
def i2c(data, stretch=None):
    b = Bench(5); b.dev = [stretch] if stretch else []; th = b.chip.th
    b.chip.load(prog('i2c_ctrl')); b.chip.load(prog('i2c_target', org=200)); b.chip.start(0, 0, od=3); b.chip.start(1, 200, od=3)
    src = [len(data)] + data
    for _ in range(300):
        while src and len(th[0].tx) < 4: th[0].tx.append(src.pop(0))
        b.run(200)
    return b, th
def test_i2c_both_ends_on_one_chip():
    b, th = i2c([0xA0, 0x12, 0xEF]); assert i2c_decode(b.rec) == [[(0xA0, 0), (0x12, 0), (0xEF, 0)]]
    assert th[1].rx == [0x12, 0xEF] and clean(th[0]) and clean(th[1])
def test_i2c_nack(): assert [x & 1 for x in i2c([0xA4, 0x12])[1][0].rx] == [1]
def test_i2c_clock_stretching():
    st = dict(h=0, p=1)
    def dev(c, v):
        if st['p'] and not v & 1: st['h'] = c + 400
        st['p'] = v & 1; return {0: 0} if c < st['h'] else {}
    assert i2c([0xA0, 0x12, 0xEF], dev)[1][1].rx == [0x12, 0xEF]
SLOW = """      mov PER, 6
hunt:   wait fall W0
        step adv=half
        mov CNT, 8
bits:   step adv=per in=W0 lsb trk
        mov X, X
        mov X, X
        mov X, X
        jmp decnz bits
        push lsb
        jmp hunt"""
@pytest.mark.parametrize('n,lost', ((250, 0), (400, 1)))
def test_burst_faster_than_the_program(n, lost):
    """10 Mbit/s on the wire, 20 clocks of work per bit where 6 are available."""
    r = random.Random(9); m = [r.randrange(256) for _ in range(n)]; b = Bench(); d, t = uart_wave(m, 6, 900); b.dev = [d]
    b.chip.load(assemble(SLOW)); b.chip.start(0, 0); b.run(int(t + n*250)); th = b.chip.th[0]
    assert th.lost == lost and (lost or th.rx == m)
@pytest.mark.parametrize('n', (64, 120))
@pytest.mark.parametrize('ppm,jit', ((0, 0), (100, .3), (-100, .3)))
def test_ethernet_line_code(n, ppm, jit):
    """10 Mbit/s Manchester, 6 clocks per bit, decoded by a loop that needs 12."""
    r = random.Random(n); m = [r.randrange(256) for _ in range(n)]; b = Bench(); d, t = manchester_wave(m, 500.37, ppm, jit, n); b.dev = [d]
    b.chip.load(prog('manchester_rx')); b.chip.start(0, 0); b.run(int(t + n*70 + 3000)); th = b.chip.th[0]
    assert th.rx == m and clean(th)
def test_random_stalls_never_change_a_result_silently():
    def one(seed, p):
        b = Bench(seed, p); d = SpiDevice([1, 2, 3]); b.dev = [d]; b.chip.load(prog('spi_ctrl', H=8)); b.chip.start(0, 0)
        t = b.chip.th[0]; t.tx.extend([0x9F, 0x12, 0xE7]); b.run(3500); return ([(q, v) for _, q, v in b.chip.wave], t.rx, d.rx), clean(t)
    ref, _ = one(0, 0); r = random.Random(7); flagged = 0
    for seed in range(150):
        got, ok = one(seed, r.uniform(0, .8)); flagged += not ok; assert got == ref or not ok
    assert flagged                                                           # the sweep must also reach the failing region
@pytest.mark.parametrize('src', ('step a=W4:1', 'step adv=64', 'jmp nowhere', 'mov AGE, 1', 'wait rise', 'foo'))
def test_assembler_rejects(src):
    with pytest.raises(AsmError): assemble(src)
