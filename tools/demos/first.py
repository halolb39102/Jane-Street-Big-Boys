"""Compare the same captured waveform with and without BACK."""
import random
from tools.hindsight.bench import prog
from tools.hindsight.ideal import Chip


def transitions(data):
    bits = [v for x in data for v in [0]+[(x>>i)&1 for i in range(8)]+[1]*5]
    return [i for i,v in enumerate(bits) if v!=bits[i-1]]


def run(seed=None):
    rng = random.Random(seed)
    period = rng.randint(6,6250)
    message = b"Hello, hindsight"
    edges = transitions(message)
    results = []
    for rewind in (0,1):
        c = Chip()
        c.logctl = 8
        c.lt += [100+i*period for i in edges]
        c.lv += [1022+i%2 for i in range(len(edges))]
        c.replay_h = 100+len(message)*14*period
        c.load(prog("uart_autobaud",REWIND=rewind))
        c.start(0,0)
        c.run(3000)
        got = bytes(c.th[0].rx)
        assert not c.th[0].lost
        if rewind:
            assert got==message and not c.irqs
        # Count only the correctly framed suffix, excluding any partial byte.
        n = max(i for i in range(len(got)+1) if i==0 or got[-i:]==message[-i:])
        results.append(n)
    misses = 0
    for _ in range(1000):
        e = transitions([rng.randrange(32,127) for _ in message])
        misses += len(e)<25 or min(b-a for a,b in zip(e,e[1:25]))>1
    print("It heard you the first time")
    print("Measured %d clocks/bit (%.1f baud)" % (period,60000000/period))
    print("Forward only %d/%d  |  Rewind %d/%d  %s" %
          (results[0],len(message),results[1],len(message),message.decode()))
    print("Missing a one-bit pulse in the first 24 intervals - %d/1000 random texts" % misses)


if __name__ == "__main__":
    run()
