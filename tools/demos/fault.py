"""One long active-low pulse among 1000. P1 strobes the deadline."""
import random
from host.hindsight import Hindsight
from tools.hindsight.host import Host
from tools.hindsight.isa import assemble

WATCH = assemble("""again: wait fall W0
wait rise W0 tmo=48 -> fail
jmp again
fail: freeze
irq 2
halt""")


def run(seed=0,path="fault.vcd"):
    rng = random.Random(seed)
    io = Host()
    d = Hindsight(io).connect()
    d.load(WATCH)
    d.thread(0).start()
    # Place the injected fault last so the ring has wrapped.
    for i in range(1000):
        width = rng.randrange(16,41) if i<999 else 72
        for j in range(80):
            io.chip.clock(1020 | int(j>=width) | (int(j<48)<<1))
    assert io.chip.frozen and io.chip.irq & 4
    hist = d.history()
    assert len(hist)==1024
    d.to_vcd(hist,path)
    print("What just happened? 1 timeout in 1000 pulses")
    for ns,p in hist[-10:]:
        print("%8d ns  %s  %s" % (ns,"released" if p&1 else "held low",
                                   "deadline" if not p&2 else "timing"))
    d.thread(0).stop()
    io.write(0,4,[31])
    d.replay(hist,WATCH)
    io.tick(12000)
    assert io.chip.irq & 4
    print("Replay reproduced IRQ 2. P0 was still low after 48 clocks.",path)


if __name__=="__main__":
    run()
