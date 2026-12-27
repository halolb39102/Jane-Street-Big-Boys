"""Compare retired instructions and timestamped outputs under independent stalls."""
import random
from pathlib import Path

import pytest

from tools.hindsight.ideal import Chip
from tools.hindsight.isa import assemble

PROGRAMS = Path(__file__).resolve().parents[3] / "programs"


def observe(words, seed, *, edges=(), data=(), length=512, stop_on_halt=True, echo=False):
    rng = random.Random(seed)
    chip = Chip(stall=lambda clock, tid: seed >= 0 and rng.random() < 0.3)
    chip.load(words)
    chip.start(0, 0)
    chip.th[0].tx.extend(data)
    if echo:
        chip.start(1,32)
    traces = [[], []]
    anchors = [0,0]
    scheduled = {}

    def retire(record):
        tid = record["tr_tid"]
        word = record["tr_ir"]
        tick = record["tr_T"]
        if word >> 26 == (4 << 3 | 4):
            anchors[tid] = tick
        if word >> 29 == 1 and record["tr_ev"] and not record["tr_to"]:
            # An actual event re-anchors virtual time to the external timeline.
            anchors[tid] = 0
        if word >> 29 == 0:
            for shift, wire_offset in ((26,24),(21,19)):
                if word >> shift & 7:
                    pad = chip.th[tid].map[word >> wire_offset & 3]
                    scheduled[tick >> 4,pad] = anchors[tid] >> 4
        traces[tid].append(dict(record, tr_T=tick-anchors[tid]))

    chip.on_retire = retire
    level=1023
    changes=dict(edges)
    for clk in range(length):
        level=changes.get(clk,level)
        chip.clock(level)
        if stop_on_halt and not any(t.run or t.q for t in chip.th):
            break
    wave=[(c-scheduled.get((c,p),0),p,v) for c,p,v in chip.wave]
    return (traces,wave,[t.rx for t in chip.th]), chip.faults()


def generated(seed):
    rng=random.Random(seed)
    words=[3<<29|1<<18|rng.randrange(65536),
           3<<29|2<<23|1<<18|rng.randrange(65536),
           4<<29|300<<4]
    for _ in range(12):
        choice=rng.randrange(5)
        if choice==0:
            words.append((3<<29)|(rng.randrange(8)<<26)|(1<<18)|rng.randrange(65536))
        elif choice==1:
            words.append(4<<26|3<<12|8<<6|1<<15)
        elif choice==2:
            words.append(5<<29|1<<26|1<<24)
        elif choice==3:
            words.append(4<<29|rng.randrange(48))
        else:
            words.append(3<<29|1<<23|rng.randrange(7)<<19)
    words.extend([1<<18|1<<15, 6<<29|1<<26])
    return dict(enumerate(words))


def test_200_generated_programs_under_20_independent_stall_patterns():
    for index in range(200):
        words=generated(index)
        ref, baseline_faults=observe(words,-1)
        assert not baseline_faults
        for seed in range(20):
            got,faults=observe(words,seed)
            assert faults or got==ref,(index,seed)


@pytest.mark.parametrize("path",sorted(PROGRAMS.glob("*.hs")), ids=lambda p:p.stem)
def test_every_program_under_20_stall_patterns(path):
    words=assemble(path.read_text(), defs={"TWO": "1"} if path.stem == "uart_echo" else {})
    # Supply a finite host transaction, then allow enough quiet wire for all
    # finite work to complete. Receive programs get a timestamped pulse train.
    passive=path.stem in {"uart_rx","uart_echo","uart_autobaud","manchester_rx","spi_target","i2c_target"}
    changes=[(500+i*32,1022 if i%2==0 else 1023) for i in range(32)] if passive else []
    if path.stem == "i2c_target":
        changes = [(440, 1021)] + [(clk, value & ~2) for clk, value in changes]
    if path.stem == "spi_target":
        changes = [(440, 1015)] + [(clk, value & ~8) for clk, value in changes]
    # The external log here is fixed. Supply all ones to avoid inventing
    # arbitration against our own output in the controller's write phase.
    data = [1,0xff] if path.stem == "i2c_ctrl" else [1,0x55]
    config=dict(edges=changes, data=data,length=16000,
                stop_on_halt=False,echo=path.stem=="uart_echo")
    ref, baseline_faults=observe(words,-1,**config)
    assert ref[0][0] and not baseline_faults
    for seed in range(20):
        got,faults=observe(words,seed,**config)
        assert faults or got==ref,(path.stem,seed)
