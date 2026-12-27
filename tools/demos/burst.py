"""A worst-case 0x55 UART burst has one edge every six clocks."""
import random
from tools.hindsight.bench import manchester_wave, prog
from tools.hindsight.ideal import Chip
from tools.hindsight.isa import assemble

SLOW = assemble("""mov PER, 6
hunt: wait fall W0
step adv=half
mov CNT, 8
bits: step adv=per in=W0 lsb trk
nop
nop
nop
jmp decnz bits
push lsb
jmp hunt""")


def burst(n, start):
    c = Chip()
    c.load(SLOW)
    c.start(0,0)
    t = c.th[0]
    lag = []
    for tick in range(start+n*180+100):
        k = tick-start
        c.clock(1022 if 0<=k<n*60 and k%12<6 else 1023)
        if t.lost:
            return None
        if k in (30*n,60*n,120*n,180*n):
            lag.append(max(0,min(tick,start+n*60-9)-(t.T>>4)))
    assert t.rx == [85]*n
    return lag


def run(seed=0):
    rng = random.Random(seed)
    start = rng.randrange(80,84)
    # 45 turns per frame, so the oldest reader consumes 1/3 of the input.
    estimate = 1024*3//20
    limit = estimate
    while burst(limit,start) is None:
        limit -= 1
    while burst(limit+1,start) is not None:
        limit += 1
    assert abs(limit-estimate)<=2
    print("Faster than it can think - 20 clocks of work per 6-clock data bit")
    print("1024 entries predict ~%d bytes. Last good %d, LOST at %d." %
          (estimate,limit,limit+1))
    for stage,lag in zip(("half","end","drain","done"),burst(limit,start)):
        print("%5s %4d %s" % (stage,lag,"#"*(lag//200)))
    data = [rng.randrange(256) for _ in range(64)]
    wire,end = manchester_wave(data,100,100,.3,seed)
    c = Chip()
    c.load(prog("manchester_rx"))
    c.start(0,0)
    for i in range(int(end+8000)):
        c.clock(1022|wire(i,0)[0])
    assert c.th[0].rx == data and not c.th[0].lost
    print("64 Manchester bytes recovered (10BASE-T line code only)")


if __name__=="__main__":
    run()
