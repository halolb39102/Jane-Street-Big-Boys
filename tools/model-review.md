# Model coverage

This maps [ISA behavior](../docs/isa.md) and the [host interface](../docs/interfaces.md) to [direct tests](hindsight/tests/test_isa.py). Parameterized rows cover multiple fields. The [encoding check](hindsight/tests/test_assembler.py) reads the contract tables. [Promise tests](hindsight/tests/test_promise.py) compare thread traces, bytes and waveform timing across 20 stall patterns for the programs and 200 generated cases. These are finite checks, not a proof.

**MEASURED** on Python 3.11 on Dec 27, 2026. A million clocks on a self-jump retired 250,000 instructions at 1,242,116 clocks/s. This isolates the core from wire models and trace callbacks. To repeat, time Chip.run(1000000) after loading word 0x40000000 at address zero and starting thread zero. The model keeps an unbounded epoch internally to preserve the age of old cursors. T and trace timestamps wrap at 26 bits. A direct Chip auto-drains RX by default. Host uses four-byte FIFOs.

| Behavioral rule | Test |
|---|---|
| Eight immediate ALU operations use the encoded function and low shift count | [`test_alu_immediate_operation`](hindsight/tests/test_isa.py#L22) |
| Results truncate to destination width | [`test_alu_destination_truncates_to_register_width`](hindsight/tests/test_isa.py#L29) |
| JMP evaluates each condition and the invert bit | [`test_jump_condition_and_inverse_choose_opposite_paths`](hindsight/tests/test_isa.py#L35) |
| Reserved fields halt the thread with ILLEGAL | [`test_reserved_encoding_halts_and_sets_illegal`](hindsight/tests/test_isa.py#L55) |
| STEP advances before reading and halves truncate to a sixteenth | [`test_step_advances_before_sampling_and_rounds_half_down`](hindsight/tests/test_isa.py#L61) |
| Sampling shifts at the selected end and feeds LIN, CRC and RUN | [`test_step_samples_into_named_end_and_updates_lin_crc_run`](hindsight/tests/test_isa.py#L67) |
| Value codes select level, release, shift, NRZI or CRC and NRZI starts high | [`test_drive_codes_and_nrzi_initial_high`](hindsight/tests/test_isa.py#L75) |
| Two simultaneous drives share one OSR bit | [`test_two_drives_share_one_osr_bit`](hindsight/tests/test_isa.py#L81) |
| A checked CRC drive shifts out its own top bit | [`test_crc_drive_with_check_shifts_polynomial_remainder`](hindsight/tests/test_isa.py#L87) |
| An incomplete sample cannot change the queue or registers | [`test_horizon_retry_leaves_step_state_and_queue_unchanged`](hindsight/tests/test_isa.py#L92) |
| A full queue stalls a drive without consuming data or time | [`test_full_queue_retries_without_advancing_or_shifting`](hindsight/tests/test_isa.py#L99) |
| A zero loop displacement repeats the STEP and CNT wraps at zero | [`test_zero_loop_distance_and_initial_zero_mean_256_rounds`](hindsight/tests/test_isa.py#L105) |
| The queue releases one action per clock in order and overdue actions raise LATE | [`test_output_queue_one_action_per_clock_and_overdue_sets_late`](hindsight/tests/test_isa.py#L112) |
| WAIT finds the first qualifying entry after T in each mode | [`test_wait_modes_take_first_matching_entry_and_sample`](hindsight/tests/test_isa.py#L123) |
| An already true level leaves T and GAP intact, samples and clears TO and EV | [`test_wait_already_true_preserves_fraction_gap_and_samples`](hindsight/tests/test_isa.py#L129) |
| An event exactly at the timeout wins, otherwise timeout advances and jumps | [`test_timeout_exact_deadline_event_wins_later_event_times_out`](hindsight/tests/test_isa.py#L135) |
| Escape wins on simultaneous change and suppresses sampling | [`test_escape_has_priority_and_suppresses_sample`](hindsight/tests/test_isa.py#L143) |
| Idle log entries use capacity without creating changes | [`test_idle_records_count_as_slots_but_not_edges`](hindsight/tests/test_isa.py#L149) |
| Unknown age and pulse length read 65535 and long intervals saturate | [`test_age_and_gap_saturate_and_unknown_defaults_to_maximum`](hindsight/tests/test_isa.py#L156) |
| Input readiness and visible 26-bit time survive a clock wrap | [`test_wrapped_sample_waits_until_correct_epoch_and_trace_wraps`](hindsight/tests/test_isa.py#L165) |
| A missing, expired or overwritten mark raises LOST without moving T | [`test_back_to_unmarked_expired_or_overwritten_raises_lost_without_moving`](hindsight/tests/test_isa.py#L178) |
| The horizon accepts equality and the ahead limit blocks only beyond the bound | [`test_horizon_and_ahead_limits_are_inclusive`](hindsight/tests/test_isa.py#L190) |
| PULL blocks on empty and places the byte into the selected OSR half | [`test_pull_waits_and_places_byte_in_selected_half`](hindsight/tests/test_isa.py#L199) |
| PUSH selects the ISR half or X low byte | [`test_push_selects_isr_half_or_x`](hindsight/tests/test_isa.py#L207) |
| Host FIFO errors set HOSTERR and a full output FIFO blocks PUSH | [`test_host_full_empty_fifo_status_irq_clear_and_blocked_push`](hindsight/tests/test_isa.py#L212) |
| Replay starts at entry zero, respects the wrapped horizon and releases pins | [`test_replay_uses_first_timestamp_wrapped_horizon_ignores_live_pads`](hindsight/tests/test_isa.py#L228) |
| Start resets the thread, queues and FIFOs and stop releases outputs | [`test_host_start_resets_architecture_fifos_outputs_stop_releases`](hindsight/tests/test_isa.py#L240) |
| Skipping quiet clocks gives identical output and timeout results | [`test_constant_input_skipping_matches_single_clock_for_timeout_and_queue`](hindsight/tests/test_isa.py#L254) |
| Indexed LD and ST wrap in 512 words and use only the low half | [`test_load_store_use_indexed_word_address_low_half_and_wrap`](hindsight/tests/test_isa.py#L273) |
| Thread PUSH waits for space and delivers a byte exactly once | [`test_push_to_thread_waits_for_capacity_then_delivers_exactly_once`](hindsight/tests/test_isa.py#L282) |
| An idle transmitter can SYNC without reading lost history | [`test_long_blocked_fifo_then_sync_recovers_without_lost`](hindsight/tests/test_isa.py#L290) |
| A stale sample reads the newest entry and the next JMP observes LOST | [`test_stale_sample_flags_lost_reads_latest_and_next_jump_sees_it`](hindsight/tests/test_isa.py#L302) |
| Tracking compares the complete fractional period and centers on the tracked edge | [`test_trk_centres_from_latest_tracked_edge_with_fractional_threshold`](hindsight/tests/test_isa.py#L311) |
| BACK restores a saved fractional time and the marking thread's tracking context | [`test_mark_and_foreign_back_use_saved_fraction_and_tracking_context`](hindsight/tests/test_isa.py#L320) |
| SYNC keeps a later fractional T and ADV PER includes PERF | [`test_sync_keeps_later_fraction_and_adv_register_per_keeps_fraction`](hindsight/tests/test_isa.py#L330) |
| Immediate ADV uses sixteenths and other register advances use clocks | [`test_adv_immediate_adds_sixteenths_and_other_register_adds_clocks`](hindsight/tests/test_isa.py#L337) |
| Zero and NOP have no effect beyond the nine-bit PC advance | [`test_nop_zero_and_pc_wrap`](hindsight/tests/test_isa.py#L344) |
| Queued output survives HALT and illegal words | [`test_halt_and_illegal_allow_queued_actions_to_finish`](hindsight/tests/test_isa.py#L352) |
| The host can read ID, configuration, memory and thread state | [`test_host_id_config_memory_state_and_register_auto_increment`](hindsight/tests/test_isa.py#L360) |
| WATCH masks pads and configured faults or external edges freeze the log | [`test_freeze_watch_external_edge_and_fault_interrupt`](hindsight/tests/test_isa.py#L373) |
| IRQ and FREEZE allow execution to continue | [`test_program_irq_and_freeze_control_without_halting`](hindsight/tests/test_isa.py#L390) |
| Unconnected inputs read high and open-drain high releases the pad | [`test_unconnected_pin_reads_high_and_open_drain_releases_high`](hindsight/tests/test_isa.py#L400) |
| RUN saturates at seven and restarts at one on a different bit | [`test_run_saturates_and_resets_on_changed_bit`](hindsight/tests/test_isa.py#L409) |
| Physical log addressing and the sequence counter wrap independently | [`test_log_sequence_and_modular_physical_slot_wrap`](hindsight/tests/test_isa.py#L420) |
| STATUS survives a restart until the host clears it | [`test_sticky_faults_survive_restart_until_host_clear`](hindsight/tests/test_isa.py#L429) |
| The second drive wins a same-wire collision atomically | [`test_equal_timestamp_outputs_apply_second_drive_last_atomically`](hindsight/tests/test_isa.py#L440) |
| Inverse drive treats release as high and requires an active A | [`test_opposite_uses_release_as_high_and_absent_a_disables_b`](hindsight/tests/test_isa.py#L447) |
| Drive timestamps drop the fractional part of T | [`test_delayed_horizon_reads_and_output_timestamp_floor_fraction`](hindsight/tests/test_isa.py#L454) |
| A quiet WAIT survives repeated 22-bit wraps | [`test_wait_with_no_timeout_survives_many_quiet_wraps`](hindsight/tests/test_isa.py#L461) |
| An illegal word preempts the ahead limit and never appears in the retire trace | [`test_illegal_preempts_ahead_limit_and_produces_no_trace`](hindsight/tests/test_isa.py#L473) |
| Overtaken WAIT renews T, clears EV and TO, saturates GAP and neither samples nor jumps | [`test_overwritten_wait_recovers_without_sampling_or_taking_escape`](hindsight/tests/test_isa.py#L481) |
| A renewed SYNC needs a tracked change before tracking values can be trusted | [`test_renewed_sync_requires_new_tracked_edge_only_for_tracking_reads`](hindsight/tests/test_isa.py#L492) |
| Advancing T cannot repair a previously stale place | [`test_stale_place_survives_adv_until_sync_or_recovery`](hindsight/tests/test_isa.py#L506) |
| Freezing prevents time alone from aging the cursor | [`test_frozen_time_does_not_age_thread`](hindsight/tests/test_isa.py#L515) |
| A blocked PUSH preserves T including fractions after a long delay | [`test_full_push_preserves_old_fractional_time_even_after_wrap`](hindsight/tests/test_isa.py#L522) |

## Review log

Dec 27. The [team decisions](../docs/decisions.md) superseded the provisional FIFO clamp. A blocked transfer now preserves fractional time. A sticky age check survives later advances, and SYNC can renew a stale place without a spurious fault. Illegal instructions stop without producing a retire record. The driver clears the selected thread's sticky status before starting it. The promise sweep requires a fault-free reference for every shipped program. The paired echo uses its actual second entry point. Its UART wire checks are separate from the fixed-input promise sweep.

**AI log entry for Kaan**

| Dec 27 | Software and model | Codex, GPT-6.2 Sol and Astra | Reviewed the ISA, implemented tools, protocols, host and demos | The first I2C fixture counted a startup rise and the controller mistook a queued count for START. The original promise check accepted a flagged reference | Python 3.11 pytest, independent peers, waveform checks and a fresh-clone demo run |
