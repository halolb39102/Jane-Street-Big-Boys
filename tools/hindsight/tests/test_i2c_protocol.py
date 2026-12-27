"""K6 wire-level tests at Standard-mode and Fast-mode timings."""

import pytest

from ..bench import prog
from .i2c_reference import Eeprom24C02, I2CBench, I2CMaster, check_timing


START, WRITE, READ, STOP = range(1, 5)


def load(bench, role, rate, thread=0, origin=0, **defines):
    bench.chip.load(prog(f'i2c_{role}', org=origin, FULL=1, SLOW=int(rate == 100), **defines))
    bench.chip.start(thread, origin, od=3)
    return bench.chip.th[thread]


def feed(bench, thread, values):
    pending = iter(values)
    sentinel = object()
    value = next(pending, sentinel)
    received = []

    def service():
        nonlocal value
        if value is not sentinel and len(thread.tx) < 4:
            thread.tx.append(value)
            value = next(pending, sentinel)
        if thread.rx:
            if hasattr(thread.rx, 'popleft'):
                received.append(thread.rx.popleft())
            else:
                received.append(thread.rx.pop(0))

    bench.readers.append(service)
    return received


def assert_clean(bench):
    assert not any(t.lost or t.late or t.illegal for t in bench.chip.th)


@pytest.mark.parametrize('rate', (100, 400))
@pytest.mark.parametrize(('rise', 'stalls'), ((0, 0), (9, 0.15), (18, 0.3)))
def test_controller_against_eeprom(rate, rise, stalls):
    bench = I2CBench(rise=rise, p=stalls, seed=13)
    peer = Eeprom24C02(stretch_at=(4, 9, 24), stretch=800)
    bench.dev.append(peer)
    thread = load(bench, 'ctrl', rate)
    result = feed(bench, thread, [START, WRITE, 4, 0xA0, 0xFE, 0x52, 0xE1,
                                  START, WRITE, 2, 0xA0, 0xFE, START,
                                  WRITE, 1, 0xA1, READ, 2, STOP,
                                  START, WRITE, 1, 0xA0, STOP])
    bench.run(100_000 if rate == 100 else 35_000)
    assert result == [0] * 7 + [0x52, 0xE1, 0]
    assert peer.events.count('start') == 4
    assert peer.events.count('stop') == 2
    assert_clean(bench)
    margins = check_timing(bench.rec, rate)
    assert set(margins) == {'period', 'low', 'high', 'start', 'restart', 'setup', 'hold', 'stop', 'free'}
    print(f'controller {rate} kHz rise={rise} clocks stalls={stalls}: {margins}')


@pytest.mark.parametrize('rate', (100, 400))
@pytest.mark.parametrize(('rise', 'stalls'), ((0, 0), (9, 0.15), (18, 0.3)))
def test_target_against_master(rate, rise, stalls):
    bench = I2CBench(rise=rise, p=stalls, seed=29)
    load(bench, 'target', rate)
    peer = I2CMaster(rate, [('start', None), ('write', 0xA0), ('write', 0xFE),
                            ('write', 0x52), ('write', 0xE1), ('start', None),
                            ('write', 0xA0), ('write', 0xFE), ('start', None),
                            ('write', 0xA1), ('read', 0), ('read', 1), ('stop', None)])
    bench.dev.append(peer)
    bench.run(100_000 if rate == 100 else 35_000)
    assert peer.done
    assert peer.received == [0] * 7 + [0x52, 0xE1]
    assert_clean(bench)
    margins = check_timing(bench.rec, rate)
    print(f'target {rate} kHz rise={rise} clocks stalls={stalls}: {margins}')


@pytest.mark.parametrize('rate', (100, 400))
def test_on_chip_loopback(rate):
    bench = I2CBench(rise=18, p=0.3, seed=73)
    ctrl = load(bench, 'ctrl', rate)
    load(bench, 'target', rate, thread=1, origin=224, MEM_BASE=384, MEM_MASK=127)
    results = feed(bench, ctrl, [START, WRITE, 3, 0xA0, 0x17, 0xB9, START,
                                WRITE, 2, 0xA0, 0x17, START, WRITE, 1, 0xA1,
                                READ, 1, STOP])
    bench.run(100_000 if rate == 100 else 35_000)
    assert results == [0] * 6 + [0xB9]
    assert_clean(bench)
    check_timing(bench.rec, rate)


def test_controller_nack_stop_and_new_list():
    bench = I2CBench(rise=18, p=0.3, seed=91)
    peer = Eeprom24C02()
    bench.dev.append(peer)
    thread = load(bench, 'ctrl', 400)
    results = feed(bench, thread, [START, WRITE, 1, 0xA4, STOP, START, WRITE, 1, 0xA0, STOP])
    bench.run(20_000)
    assert results == [1, 0]
    assert peer.events == ['start', 0xA4, 'stop', 'start', 0xA0, 'stop']
    assert_clean(bench)


@pytest.mark.parametrize('rate', (100, 400))
def test_target_restarts_after_midbyte_stop_and_start(rate):
    bench = I2CBench(rise=18, p=0.3, seed=31)
    load(bench, 'target', rate)
    peer = I2CMaster(rate, [('start', None), ('write', 0xA0), ('write', 0x26),
                            ('bit', 0), ('start', None), ('write', 0xA0),
                            ('write', 0x26), ('bit', 0), ('stop', None),
                            ('start', None), ('write', 0xA1), ('read', 1), ('stop', None)])
    bench.dev.append(peer)
    bench.run(50_000 if rate == 100 else 20_000)
    assert peer.done
    assert peer.received == [0] * 6
    assert_clean(bench)


@pytest.mark.parametrize('rate', (100, 400))
def test_two_controllers_start_together_and_loser_does_not_disturb_bus(rate):
    def transfer(contenders):
        bench = I2CBench(rise=9, p=0.15, seed=17)
        peer = Eeprom24C02()
        # The same initial observed edge aligns both controllers' START phases.
        bench.dev.extend([lambda clock, _: {0: 0} if clock < 200 else {}, peer])
        winner = load(bench, 'ctrl', rate)
        received = feed(bench, winner, [START, WRITE, 2, 0xA0, 0x33, STOP])
        losing = []
        if contenders:
            bench.chip.start(1, 0, od=3)
            losing = feed(bench, bench.chip.th[1], [START, WRITE, 1, 0xA4, STOP])
        bench.run(23_000 if rate == 100 else 10_000)
        assert received == [0, 0]
        assert peer.events == ['start', 0xA0, 0x33, 'stop']
        assert_clean(bench)
        if contenders:
            assert losing == [3]
            assert [irq for _, irq in bench.chip.irqs] == [2]
            assert bench.chip.th[1].wout[:2] == [None, None]
        return bench.rec

    assert transfer(2) == transfer(1)


@pytest.mark.parametrize('release_after', (5, None))
def test_controller_clocks_bus_clear_and_reports_unrecoverable_bus(release_after):
    bench = I2CBench(rise=18, p=0.15, seed=47)
    thread = load(bench, 'ctrl', 400)
    result = feed(bench, thread, [START, WRITE, 1, 0xA0, STOP])
    peer = Eeprom24C02()
    rises = 0
    previous = 1

    def stuck_line(_, pins):
        nonlocal previous, rises
        scl = pins & 1
        if scl and not previous:
            rises += 1
        previous = scl
        return {1: 0} if release_after is None or rises < release_after else {}

    bench.dev.extend((stuck_line, peer))
    bench.run(20_000)
    assert_clean(bench)
    if release_after is None:
        assert rises == 9
        assert result == [4]
        assert bench.chip.th[0].wout[:2] == [None, None]
    else:
        assert result == [0]
        assert peer.events[-3:] == ['start', 0xA0, 'stop']


def test_clock_stretch_has_exact_25_ms_deadline_and_releases_bus():
    bench = I2CBench(rise=0, p=0.15, seed=37)
    thread = load(bench, 'ctrl', 400)
    received = feed(bench, thread, [START, WRITE, 1, 0xA0, STOP])
    records = []
    bench.chip.on_retire = lambda record: records.append(record) if record['tr_tid'] == 0 else None
    peer = Eeprom24C02(stretch_at=(1,), stretch=1_600_000)
    bench.dev.append(peer)
    bench.run(1_510_000)
    assert received == [2]
    waits = [r for r in records if r['tr_ir'] >> 29 == 1 and r['tr_to']]
    stretch = waits[-9:]
    assert (stretch[-1]['tr_T'] >> 4) - (stretch[0]['tr_T'] >> 4) + 245_760 == 1_500_000
    assert [irq for _, irq in bench.chip.irqs] == [2]
    assert bench.chip.th[0].wout[:2] == [None, None]
    assert_clean(bench)
