"""Architectural instruction and host regressions. Each case names its rule."""

import pytest

from tools.hindsight.host import Host
from tools.hindsight.ideal import AHEAD, CLOCK_MASK, DEPTH, M16, REACH, Chip


def machine(word, **regs):
    c = Chip()
    c.start(0, 0)
    t = c.th[0]
    c.now = 100
    c.mem[0] = word
    for name, value in regs.items():
        setattr(t, name, value)
    return c, t


@pytest.mark.parametrize("fn,result", list(enumerate([5, 17, 7, 384, 0, 9, 4, 13])),
                         ids=["mov", "add", "sub", "shl", "shr", "xor", "and", "or"])
def test_alu_immediate_operation(fn, result):
    c, t = machine((3 << 29) | (fn << 26) | (1 << 18) | 5, X=12)
    assert c.execute(t) and t.X == result


@pytest.mark.parametrize("register,width", list(enumerate([16,16,16,8,16,16,4])),
                         ids=["X","Y","OSR","CNT","CRC","PER","PERF"])
def test_alu_destination_truncates_to_register_width(register, width):
    c, t = machine((3 << 29) | register << 23 | 1 << 18 | 65535)
    assert c.execute(t) and c.reg(t, register) == (1 << width) - 1


@pytest.mark.parametrize("condition", range(25))
def test_jump_condition_and_inverse_choose_opposite_paths(condition):
    # Known state makes each documented condition below true.
    immediate = {5:7, 6:8, 13:11, 22:80}.get(condition, 0)
    for inverse in (0, 1):
        c, t = machine((2 << 29) | condition << 24 | inverse << 23 | immediate << 15 | 99)
        t.X = 7 if condition == 5 else 0
        t.Y = int(condition == 20)
        t.CNT = 2 if condition == 2 else 0
        t.ISR = 8
        t.lin = t.mis = t.to = t.lost = t.lastb = 1
        t.ev, t.runl, t.seed_edge = 15, 3, 1
        assert c.execute(t)
        assert t.pc == (1 if inverse else 99)
        if condition == 2:
            assert t.CNT == 1


@pytest.mark.parametrize("word", [7<<29, 1<<29|5<<22, 2<<29|25<<24, 3<<29|7<<23,
                                  3<<29|10<<19, 4<<29|5<<26, 4<<29|1<<26|10,
                                  5<<29|5<<26, 5<<29|2<<26|7<<23, 6<<29|3<<26])
def test_reserved_encoding_halts_and_sets_illegal(word):
    c, t = machine(word)
    assert c.execute(t) and t.illegal and not t.run


@pytest.mark.parametrize("advance,expect", [(0,0),(1,37),(2,18),(3,9*16)])
def test_step_advances_before_sampling_and_rounds_half_down(advance, expect):
    c,t = machine(advance<<12 | 9<<6 | 1<<18, PER=2, PERF=5)
    assert c.execute(t) and t.T == 256 + expect and t.ISR == 1


@pytest.mark.parametrize("lsb,after", [(0, 1), (1, 0x8000)])
def test_step_samples_into_named_end_and_updates_lin_crc_run(lsb, after):
    c,t = machine(1<<18 | 1<<15 | lsb, poly=0x8000)
    assert c.execute(t)
    assert (t.ISR,t.lin,t.CRC,t.runl,t.lastb,t.mis) == (after,1,0x8000,1,1,0)


@pytest.mark.parametrize("value,initial,expected", [(1,0,0),(2,0,1),(3,0,None),(4,0x8000,1),
                                                    (6,0,0),(6,0x8000,1),(7,0,1)])
def test_drive_codes_and_nrzi_initial_high(value,initial,expected):
    c,t = machine(value<<26, OSR=initial, CRC=0x8000)
    assert c.execute(t)
    assert t.q.pop() == (16,[(0,expected)])


def test_two_drives_share_one_osr_bit():
    c,t = machine(4<<26 | 4<<21 | 1<<19, OSR=0xc000)
    assert c.execute(t) and t.OSR == 0x8000
    assert t.q.pop() == (16, [(0,1),(1,1)])


def test_crc_drive_with_check_shifts_polynomial_remainder():
    c,t = machine(7<<26 | 1<<15, CRC=0xa000, poly=0x8000)
    assert c.execute(t) and t.CRC == 0x4000 and t.runl == 1


def test_horizon_retry_leaves_step_state_and_queue_unchanged():
    c,t = machine(4<<26 | 1<<18 | 1<<15 | 1<<5, OSR=123, CNT=3)
    c.now = 16
    assert not c.execute(t)
    assert (t.T,t.OSR,t.ISR,t.CRC,t.runl,t.CNT,t.pc,len(t.q)) == (256,123,0,0,0,3,0,0)


def test_full_queue_retries_without_advancing_or_shifting():
    c,t = machine(4<<26 | 1<<12, OSR=123,PER=8)
    t.q.extend([(100,[])]*4)
    assert not c.execute(t) and t.OSR == 123 and t.T == 256


def test_zero_loop_distance_and_initial_zero_mean_256_rounds():
    c,t = machine(1<<5)
    for i in range(256):
        assert c.execute(t) and t.CNT == (255-i)
    assert t.pc == 1


def test_output_queue_one_action_per_clock_and_overdue_sets_late():
    c,t=machine(0)
    t.q.extend([(100,[(0,1)]),(100,[(0,0)])])
    c.clock()
    assert not t.late
    c.clock()
    assert t.late and c.wave == [(100,0,1),(101,0,0)]


@pytest.mark.parametrize("mode,levels", [(0,[1023,1022]),(1,[1022,1023]),(2,[1023,1022]),
                                         (3,[1022,1023]),(4,[1023,1022])])
def test_wait_modes_take_first_matching_entry_and_sample(mode,levels):
    c,t = machine(1<<29 | 1<<25 | mode<<22 | 1<<21)
    c.lt,c.lv=[0,20],levels
    assert c.execute(t) and (t.T,t.ev,t.lin,t.to)==(320,1,levels[-1]&1,0)


def test_wait_already_true_preserves_fraction_gap_and_samples():
    c,t=machine(1<<29 | 1<<25 | 3<<22 | 1<<21, T=263,gap=3,to=1)
    assert c.execute(t) and (t.T,t.ev,t.gap,t.to,t.ISR)==(263,0,3,0,1)


@pytest.mark.parametrize("hit,pc",[(20,1),(21,9)])
def test_timeout_exact_deadline_event_wins_later_event_times_out(hit,pc):
    c,t=machine(1<<29|1<<25|4<<9|9, ev=3,gap=4)
    c.lt,c.lv=[0,hit],[1023,1022]
    assert c.execute(t) and t.pc == pc and t.T == 320 and t.to == int(hit>20)
    if hit>20:
        assert (t.ev,t.gap)==(3,4)


def test_escape_has_priority_and_suppresses_sample():
    c,t=machine(1<<29|1<<25|1<<21|1<<16|2<<9|9,ISR=3,to=1)
    c.lt,c.lv=[0,20],[1023,1020]
    assert c.execute(t) and (t.pc,t.ISR,t.to,t.ev,t.T)==(9,3,0,3,320)


def test_idle_records_count_as_slots_but_not_edges():
    c=Chip()
    c.run(AHEAD*2+1)
    assert c.lt == [0,AHEAD,2*AHEAD] and c.lv == [1023]*3
    assert c.last_edge(c.th[0],c.now) is None


def test_age_and_gap_saturate_and_unknown_defaults_to_maximum():
    c,t=machine(1<<29|1<<25)
    assert c.age(t)==t.gap==M16
    c.now=100010
    c.lt,c.lv=[0,10,100000],[1023,1022,1023]
    t.T=99999<<4
    assert c.age(t)==M16 and c.execute(t) and t.gap==M16


def test_wrapped_sample_waits_until_correct_epoch_and_trace_wraps():
    c=Chip()
    c.now=CLOCK_MASK-8
    c.start(0,0)
    c.mem[0]=1<<18
    c.mem[1]=6<<29|1<<26
    records=[]
    c.on_retire=records.append
    c.run(48)
    assert records[0]["tr_T"]==7<<4 and records[0]["tr_ISR"]==1
    assert set(records[0])=={"tr_"+n for n in "valid tid pc ir T X Y OSR ISR CRC CNT PER to lin mis ev".split()}


def test_back_to_unmarked_expired_or_overwritten_raises_lost_without_moving():
    for marker in (None,0,1):
        c,t=machine(4<<29|3<<26)
        t.mark=marker
        if marker==0:
            c.now=REACH+1
        elif marker==1:
            c.lt=list(range(DEPTH+1))
            c.lv=[1023]*len(c.lt)
        assert c.execute(t) and t.lost and t.T==256


def test_horizon_and_ahead_limits_are_inclusive():
    c,t=machine(0)
    t.T=(c.now+AHEAD+1)<<4
    assert not c.execute(t)
    c.now+=1
    assert c.execute(t)


@pytest.mark.parametrize("lsb,expected", [(0,0xab00),(1,0xab)])
def test_pull_waits_and_places_byte_in_selected_half(lsb,expected):
    c,t=machine(5<<29|lsb<<25)
    assert not c.execute(t)
    t.tx.append(0xab)
    assert c.execute(t) and t.OSR==expected


@pytest.mark.parametrize("options,expected",[(0,0x34),(1<<25,0x12),(1<<24,0x56),(3<<24,0x56)])
def test_push_selects_isr_half_or_x(options,expected):
    c,t=machine(5<<29|1<<26|options, ISR=0x1234,X=0x56)
    assert c.execute(t) and t.rx==[expected]


def test_host_full_empty_fifo_status_irq_clear_and_blocked_push():
    h=Host()
    h.write(1,0,[5<<29|1<<26]*5+[6<<29|1<<26])
    h.write(0,1,[1])
    h.write(3,0,[1,2,3,4,5])
    h.tick(24)
    assert h.read(0,2)[0]&4096 and h.read(0,4)==[16]
    assert h.chip.th[0].pc==4 and h.read(3,0)==[0]
    h.tick(8)
    assert h.chip.th[0].pc==5
    h.read(3,0,5)
    h.write(0,3,[4096])
    h.write(0,4,[16])
    assert not h.read(0,2)[0]&4096 and h.read(0,4)==[0]


def test_replay_uses_first_timestamp_wrapped_horizon_ignores_live_pads():
    h=Host()
    h.write(0,9,[8])
    h.write(2,0,[(CLOCK_MASK-2)<<10|1023,2<<10|1022])
    h.write(0,10,[3,2])
    h.write(1,0,[1<<29|1<<25|2<<22,2<<26,6<<29|1<<26])
    h.write(0,1,[1])
    assert h.read(4,7)==[(CLOCK_MASK-2)<<4]
    h.tick(20)
    assert h.read(4,7)==[32] and h.chip.out==[None]*10 and not h.chip.faults()


def test_host_start_resets_architecture_fifos_outputs_stop_releases():
    h=Host()
    h.write(1,0,[2<<26,6<<29|1<<26])
    h.write(0,1,[1])
    h.tick(20)
    assert h.chip.out[0]==1
    h.write(0,1,[16])
    assert h.chip.out[0] is None
    h.chip.th[0].X=12
    h.write(3,0,[7])
    h.write(0,1,[1])
    assert h.read(4,0)==[0] and not h.chip.th[0].tx


def test_constant_input_skipping_matches_single_clock_for_timeout_and_queue():
    words=[1<<29|1<<25|12<<9|1, 2<<26, 6<<29|1<<26]
    snapshots=[]
    for fast in [False,True]:
        c=Chip()
        c.mem[:len(words)]=words
        c.start(0,0)
        records=[]
        c.on_retire=records.append
        if fast:
            c.run(5000)
        else:
            for _ in range(5000):
                c.clock()
        snapshots.append((c.now,c.lt,c.lv,records,c.wave,c.maxlag,c.faults()))
    assert snapshots[0]==snapshots[1]


@pytest.mark.parametrize("index,expected",[(0,7),(1,9)])
def test_load_store_use_indexed_word_address_low_half_and_wrap(index,expected):
    c,t=machine(5<<29|3<<26|4<<23|index<<20|511, X=8,Y=10,CRC=0xabcd)
    c.mem[expected]=0xeeee0000
    assert c.execute(t) and c.mem[expected]==0xabcd
    c.mem[expected]=0xeeee1234
    c.mem[1]=5<<29|2<<26|4<<23|index<<20|511
    assert c.execute(t) and t.CRC==0x1234


def test_push_to_thread_waits_for_capacity_then_delivers_exactly_once():
    c,t=machine(5<<29|1<<26|5<<21|1<<24,X=8)
    c.th[1].tx.extend(range(4))
    assert not c.execute(t)
    c.th[1].tx.popleft()
    assert c.execute(t) and list(c.th[1].tx)==[1,2,3,8]


def test_long_blocked_fifo_then_sync_recovers_without_lost():
    c,t=machine(5<<29,T=263)
    c.now=REACH+20
    assert not c.execute(t) and t.T==263 and t.too_old
    t.tx.append(42)
    c.now+=4
    assert c.execute(t)
    c.mem[1]=4<<29|4<<26|100
    c.now+=4
    assert c.execute(t) and t.T==(c.now+100)<<4 and not t.lost


def test_stale_sample_flags_lost_reads_latest_and_next_jump_sees_it():
    c,t=machine(1<<18)
    c.now=REACH+100
    c.lt,c.lv=[0,c.now],[1023,1022]
    assert c.execute(t) and t.lost and not t.lin
    c.mem[1]=2<<29|24<<24|9
    assert c.execute(t) and t.pc==9


def test_trk_centres_from_latest_tracked_edge_with_fractional_threshold():
    c,t=machine(1<<14,T=31*16+5,PER=20,PERF=13)
    c.lt,c.lv=[0,11,30],[1023,1022,1020]
    assert c.execute(t) and t.T==11*16+(20*16+13)//2
    for fixed in [31*16+13,32*16]:
        t.pc,t.T=0,fixed
        assert c.execute(t) and t.T==fixed


def test_mark_and_foreign_back_use_saved_fraction_and_tracking_context():
    c,t=machine(4<<29|2<<26,T=26*16+3)
    c.lt,c.lv=[0,12,21],[1023,1022,1020]
    assert c.execute(t)
    c.start(1,1,trk=2)
    c.mem[1]=4<<29|3<<26|1<<25
    other=c.th[1]
    assert c.execute(other) and other.T==t.T and c.age(other)==14


def test_sync_keeps_later_fraction_and_adv_register_per_keeps_fraction():
    c,t=machine(4<<29|4<<26|5,T=120*16+5,PER=3,PERF=9)
    assert c.execute(t) and t.T==120*16+5
    c.mem[1]=4<<29|1<<26|5
    assert c.execute(t) and t.T==123*16+14


def test_adv_immediate_adds_sixteenths_and_other_register_adds_clocks():
    c,t=machine(4<<29|7,X=3)
    assert c.execute(t) and t.T==263
    c.mem[1]=4<<29|1<<26
    assert c.execute(t) and t.T==311


def test_nop_zero_and_pc_wrap():
    c,t=machine(0)
    t.pc=511
    assert c.execute(t) and t.pc==0 and t.T==256
    c.mem[0]=6<<29
    assert c.execute(t) and t.pc==1


def test_halt_and_illegal_allow_queued_actions_to_finish():
    for word in [6<<29|1<<26,7<<29]:
        c,t=machine(word)
        t.q.append((108,[(0,0)]))
        c.run(20)
        assert not t.run and c.wave==[(108,0,0)]


def test_host_id_config_memory_state_and_register_auto_increment():
    h=Host()
    assert h.read(0,0)==[0x48534431]
    h.write(0,16,[0x2a4321,0xffff8000,514])
    assert h.read(0,16,3)==[0x2a4321,0x8000,2]
    h.write(1,2,[6<<29|1<<26,123])
    assert h.read(1,2,2)==[6<<29|1<<26,123]
    h.write(0,1,[1])
    assert h.read(4,9)==[2] and h.read(4,11)==[65535]
    h.tick()
    assert h.read(0,1)==[0]


def test_freeze_watch_external_edge_and_fault_interrupt():
    h=Host()
    h.write(0,8,[1])
    h.chip.clock(0)
    h.write(0,9,[4])
    h.chip.freeze_input(True)
    seq=h.read(0,7)
    h.chip.clock(1023)
    assert h.read(0,7)==seq
    assert h.read(2,1)==[1022]
    h.write(0,9,[2])
    h.read(3,0)
    assert h.chip.frozen and h.read(0,4)==[16]
    h.write(0,5,[16])
    assert h.read(0,5)==[16]


def test_program_irq_and_freeze_control_without_halting():
    h=Host()
    h.write(1,0,[5<<29|4<<26|3,6<<29|2<<26,6<<29|1<<26])
    h.write(0,1,[1])
    h.tick(6)
    assert h.read(0,4)==[8] and h.read(0,1)==[1] and h.chip.frozen
    h.write(0,4,[8])
    assert h.read(0,4)==[0]


def test_unconnected_pin_reads_high_and_open_drain_releases_high():
    c,t=machine(2<<26, od=1)
    c.execute(t)
    c.clock(0)
    assert c.out[0] is None
    t.map=[15,10,1,0]
    assert c.wires(t,0)==3


def test_run_saturates_and_resets_on_changed_bit():
    c,t=machine(1<<18|1<<15)
    for _ in range(8):
        t.pc=0
        assert c.execute(t)
    assert t.runl==7
    c.lv[0]=1022
    t.pc=0
    assert c.execute(t) and t.runl==1 and not t.lastb


def test_log_sequence_and_modular_physical_slot_wrap():
    h=Host()
    for clock in range(2050):
        h.chip.clock(1022+(clock&1))
    h.write(0,9,[1])
    assert h.read(0,7)==[3]
    assert h.read(2,2)==[(2049<<10)|1023]


def test_sticky_faults_survive_restart_until_host_clear():
    h=Host()
    h.write(1,0,[7<<29])
    h.write(0,1,[1])
    h.tick(1)
    h.write(0,1,[1])
    assert h.read(0,2)[0]&256
    h.write(0,3,[256])
    assert not h.read(0,2)[0]&256


def test_equal_timestamp_outputs_apply_second_drive_last_atomically():
    c,t=machine(1<<26|2<<21)
    assert c.execute(t)
    c.clock()
    assert c.wave==[(100,0,1)]


def test_opposite_uses_release_as_high_and_absent_a_disables_b():
    c,t=machine(3<<26|5<<21|1<<19)
    assert c.execute(t) and t.q.pop()[1]==[(0,None),(1,0)]
    c.mem[1]=5<<21
    assert c.execute(t) and not t.q


def test_delayed_horizon_reads_and_output_timestamp_floor_fraction():
    c,t=machine(2<<26,T=102*16+15)
    assert c.execute(t)
    c.run(3)
    assert c.wave==[(102,0,1)]


def test_wait_with_no_timeout_survives_many_quiet_wraps():
    c=Chip()
    c.mem[0]=1<<29|1<<25
    c.start(0,0)
    c.run(3*(CLOCK_MASK+1))
    assert c.th[0].pc==0 and c.th[0].too_old and not c.faults()
    c.run(12,1022)
    assert c.th[0].T==0 and c.th[0].ev==1 and not c.faults()


@pytest.mark.parametrize("word", [7 << 29, 5 << 29 | 1 << 26 | 1 << 21,
                                  6 << 29 | 7 << 26])
def test_illegal_preempts_ahead_limit_and_produces_no_trace(word):
    c, t = machine(word, T=(AHEAD+200)<<4)
    trace = []
    c.on_retire = trace.append
    c.clock()
    assert t.illegal and not t.run and t.pc == 0 and not t.retired and not trace


def test_overwritten_wait_recovers_without_sampling_or_taking_escape():
    c, t = machine(1<<29 | 1<<25 | 1<<21 | 1<<16 | 1<<9 | 12,
                   ev=2, to=1, gap=4, ISR=33)
    c.lt, c.lv = list(range(1200)), [1022,1023]*600
    c.now = 1200
    assert c.execute(t) and t.lost and t.pc == 1
    assert (t.time,t.ev,t.to,t.gap,t.ISR) == (1199<<4,0,0,M16,33)


@pytest.mark.parametrize("read", [3<<29 | 7<<19, 3<<29 | 8<<19,
                                  2<<29 | 22<<24, 1<<14])
def test_renewed_sync_requires_new_tracked_edge_only_for_tracking_reads(read):
    c,t = machine(4<<29 | 4<<26 | 24, gap=33)
    c.now = REACH + 128
    c.lt, c.lv = [0,c.now-10], [1023,1022]
    assert c.execute(t) and not t.lost
    c.now += 40
    c.mem[1] = 1<<18
    assert c.execute(t) and not t.lost
    c.mem[2] = read
    assert c.execute(t) and t.lost
    if read >> 29 == 3:
        assert t.X == M16


def test_stale_place_survives_adv_until_sync_or_recovery():
    c,t = machine(4<<29 | 3200)
    c.now = REACH+100
    assert c.execute(t) and t.too_old and not t.lost
    c.lt,c.lv = [0,c.now-10], [1023,1022]
    c.mem[1] = 1<<18
    assert c.execute(t) and t.lost and not t.too_old and t.time==(c.now-10)<<4


def test_frozen_time_does_not_age_thread():
    c,t = machine(1<<18)
    c.frozen = True
    c.now = REACH+100
    assert c.execute(t) and not t.lost and not t.too_old


def test_full_push_preserves_old_fractional_time_even_after_wrap():
    c,t = machine(5<<29 | 1<<26, T=267)
    c.auto_drain = False
    t.rx = [0]*4
    c.now = CLOCK_MASK+200
    assert not c.execute(t) and t.T==267 and t.pc==0 and t.too_old
    t.rx.pop()
    assert c.execute(t) and t.T==267 and not t.lost
