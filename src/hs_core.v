/*
 * The core: 4 stages, one thread in each. Thread i is in S0 when now[1:0] = i.
 *
 *   S0  the PC goes to program memory
 *   S1  the word arrives. Two operands are picked from the thread's registers
 *   S2  compute, ask the walker, and decide with ONE signal (go) whether the instruction can finish
 *   S3  write everything (fire), or nothing. An instruction that does not fire is fetched again in the next turn
 *
 * S3 of one instruction ends just before S0 of the thread's next one, so there are no hazards.
 *
 * fire is go from S2, plus the few things that can still happen in S3: a start or stop from the host, or a mark that died
 * after S2 looked at it. Dropping an instruction there is always allowed: the promise in docs/architecture.md says that a
 * lost turn cannot change a result.
 *
 * Only three bits per thread are written without fire: behind, too_old and past. They are about time, not about the instruction,
 * and docs/isa.md wants them checked on every turn, also while an instruction waits.
 *
 * Start: all threads of one start pulse begin in the same clock, with the same T and the same place in the log. The start
 * uses the S3 bus to the walkers, so whatever is in S3 in that clock is dropped and tried again.
 *
 * STEP asks the walker for T + advance in S2, so the walker goes there while the thread still has the old T. What it
 * drives goes into the thread's hs_actq in S3, together with everything else.
 *
 * WAIT looks at the entry after the one the walker stands on. The first turn that finds the walker at T starts a hunt: from
 * then on the walker skips entries by itself. This moves only the search position. The thread's T stays until the end.
 *
 * ld and st: S3 hands the access to the m_* registers. They are valid one clock later, which is this thread's next S0, and
 * take the memory port instead of a fetch. So the thread loses one turn and no other thread loses anything. st finishes in
 * its first turn. ld does not: its data comes back in S1, where a mov takes the place of the instruction word. If that mov
 * is dropped, the ld is simply fetched again.
 *
 * FIFOs: each thread has one in (from the host or from push tN) and one out (to the host). Only one thread is in S3, so two
 * threads never push in the same clock. The host can, and it wins: its link cannot wait, a thread can. For the same reason
 * threads leave the last place of an input FIFO free. The host sees room in STATUS, and writes many clocks later. If threads
 * could take the last place in between, that byte would be lost.
 * NT = 2 builds two threads. The turns of threads 2 and 3 then stay empty, so a thread is as fast as with NT = 4.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module hs_core #(
    parameter NT = 4                    // threads: 4 or 2
) (
    input  wire             clk,
    input  wire             rst_n,

    // hs_log
    input  wire [21:0]      now,
    input  wire [21:0]      horizon,
    input  wire             frozen,     // the log takes no more entries
    input  wire [10:0]      seq,
    input  wire [31:0]      newest,
    input  wire             wr_valid,
    input  wire [31:0]      wr_data,
    output wire [NT-1:0]    rd_req,
    output wire [10*NT-1:0] rd_addr,
    input  wire [NT-1:0]    rd_gnt,
    input  wire [31:0]      rd_data,    // straight from hs_log_mem

    // hs_prog_mem. When pm_en is 0 the port is free
    output wire             pm_en,
    output wire             pm_we,
    output wire [8:0]       pm_addr,
    output wire [31:0]      pm_din,
    input  wire [31:0]      pm_dout,

    // The host's way to the same memory. Hold h_req until h_gnt. What was read is on pm_dout in the next clock
    input  wire             h_req,
    input  wire             h_we,
    input  wire [8:0]       h_addr,
    input  wire [31:0]      h_din,
    output wire             h_gnt,

    // host
    input  wire [NT-1:0]    start,      // one clock. Wins over stop
    input  wire [NT-1:0]    stop,       // one clock
    input  wire [9*NT-1:0]  start_pc,
    input  wire [16*NT-1:0] map,
    input  wire [4*NT-1:0]  trk,
    input  wire [4*NT-1:0]  od,         // open drain: driving 1 releases
    input  wire [16*NT-1:0] poly,
    input  wire [NT-1:0]    lost_st,    // LOST bits of STATUS, for jmp lost
    input  wire [NT-1:0]    in_push,    // a byte for this thread. Ignored when in_full
    input  wire [7:0]       in_din,
    output wire [NT-1:0]    in_full,
    input  wire [NT-1:0]    out_pop,    // ignored when out_empty
    output wire [8*NT-1:0]  out_dout,   // valid when not out_empty
    output wire [NT-1:0]    out_empty,
    output wire [3:0]       set_irq,    // one clock each. Whoever keeps the bits lets this win over a clear
    output reg  [NT-1:0]    running,
    output reg  [NT-1:0]    set_lost,   // one clock each, straight from S3
    output reg  [NT-1:0]    set_illegal,
    output wire             set_freeze,
    output wire [NT-1:0]    set_late,
    input  wire [5:0]       st_sel,     // space 4 of docs/interfaces.md: {thread, n}
    output reg  [31:0]      st_val,

    // hs_pads
    output wire [4*NT-1:0]  val,
    output wire [4*NT-1:0]  oe
`ifdef HS_TRACE
    ,
    input  wire             stall_req,  // no instruction may finish while this is 1
    output reg              tr_valid,
    output reg  [1:0]       tr_tid,
    output reg  [8:0]       tr_pc,      // address of the finished instruction
    output reg  [31:0]      tr_ir,
    output wire [25:0]      tr_T,       // from here on: values after the instruction
    output wire [15:0]      tr_X, tr_Y, tr_OSR, tr_ISR, tr_CRC,
    output wire [7:0]       tr_CNT,
    output wire [19:0]      tr_PER,
    output wire             tr_to, tr_lin, tr_mis,
    output wire [3:0]       tr_ev
`endif
);
  localparam TW = (NT == 4) ? 2 : 1;    // bits of a thread number
  integer k;

  localparam [2:0] G_STEP = 3'd0, G_WAIT = 3'd1, G_IO = 3'd5;
  localparam [2:0] G_JMP = 3'd2, G_ALU = 3'd3, G_TIME = 3'd4, G_CTL = 3'd6;
  localparam [3:0] R_X = 4'd0, R_Y = 4'd1, R_OSR = 4'd2, R_CNT = 4'd3, R_CRC = 4'd4, R_PER = 4'd5, R_PERF = 4'd6,
                   R_AGE = 4'd7, R_GAP = 4'd8, R_ISR = 4'd9;

  // ================================================================== registers of the threads
  reg [8:0]  pc     [0:NT-1];
  reg [25:0] t      [0:NT-1];           // 22 bits of clocks, 4 of sixteenths
  reg [15:0] x      [0:NT-1];
  reg [15:0] y      [0:NT-1];
  reg [15:0] osr    [0:NT-1];
  reg [15:0] isr    [0:NT-1];
  reg [15:0] crc    [0:NT-1];
  reg [7:0]  cnt    [0:NT-1];
  reg [15:0] per    [0:NT-1];
  reg [3:0]  perf   [0:NT-1];
  reg [15:0] gap    [0:NT-1];
  reg        f_to   [0:NT-1];
  reg        f_lin  [0:NT-1];
  reg        f_mis  [0:NT-1];
  reg [3:0]  f_ev   [0:NT-1];
  reg [2:0]  f_run  [0:NT-1];
  reg        f_runv [0:NT-1];           // the value of the bits that RUN counts
  reg [3:0]  drv    [0:NT-1];           // what the thread last drove on each wire. Released counts as 1
  reg [3:0]  ever   [0:NT-1];           // it drove that wire at all

  // T is really more than 2^20 clocks behind now. After 2^21 the 22-bit difference looks like a time in the future, so
  // this must be remembered. It is what tells a thread that slept for long from one that is too far ahead.
  reg [NT-1:0] behind;
  // "Too old" of docs/isa.md: the same, but not while the log is frozen, and it stays until the place is renewed.
  reg [NT-1:0] too_old;
  // While the log is frozen the horizon stands still, and T can get further ahead of it than 22 bits can tell. The walker
  // would then call T settled. So remember who is past the horizon. Only back and LOST can bring a thread before it again.
  reg [NT-1:0] past;
  reg          frz;                     // frozen, one clock later: from here on the horizon stands still
  reg          h_far;                   // it is more than 2^20 clocks old, so every mark that is still valid lies after it

  // ================================================================== S0: fetch
  wire          s0_here = (NT == 4) || !now[1];
  wire [TW-1:0] s0_tid  = now[TW-1:0];
  wire          s0_run  = s0_here && running[s0_tid];
  reg           m_v, m_we;              // ld or st of the thread that is in S0 now
  reg [8:0]     m_addr;
  reg [15:0]    m_data;
  reg [2:0]     m_reg;

  // The host takes a turn that nobody uses. If there is none for 4 clocks, all threads run, and it takes one from a thread.
  // That thread fetches again in its next turn. A lost turn cannot change a result, that is the promise in
  // docs/architecture.md. It can make a program with no time to spare LATE, so free turns come first.
  reg [1:0]     h_wait;
  assign h_gnt = h_req && !m_v && (!s0_run || (&h_wait));
  wire          s0_v = s0_run && !m_v && !h_gnt;
  assign pm_en   = m_v || h_gnt || s0_v;
  assign pm_we   = m_v ? m_we : (h_gnt && h_we);
  assign pm_addr = m_v ? m_addr : h_gnt ? h_addr : pc[s0_tid];
  assign pm_din  = m_v ? {16'd0, m_data} : h_din;
  always @(posedge clk or negedge rst_n)
    if (!rst_n)               h_wait <= 2'd0;
    else if (!h_req || h_gnt) h_wait <= 2'd0;
    else if (!(&h_wait))      h_wait <= h_wait + 2'd1;

  wire [NT-1:0] in_empty, out_full;     // the byte FIFOs

  // An instruction of a thread that is being started or stopped goes no further.
  wire [NT-1:0] kill = start | stop;

  // ================================================================== S1: operands
  reg          s1_v;
  reg [TW-1:0] s1_tid;
  reg [8:0]    s1_pc;
  reg          s1_ld;                   // the word is not an instruction, but what ld has read
  reg [2:0]    s1_reg;
  wire [31:0]  ir = s1_ld ? {G_ALU, 3'd0, s1_reg, 4'd0, 1'b1, 2'd0, pm_dout[15:0]} : pm_dout;     // mov REG, number
  wire [2:0]   s1_g    = ir[31:29];
  wire [4:0]   s1_cond = ir[28:24];

  reg [3:0]  a_code, b_code;
  reg        b_imm;
  reg [15:0] b_num;
  reg [15:0] a_val, b_val;
  reg        flag;

  // This thread's registers. PER gives the whole clocks only. AGE comes from the walker in S2.
  wire [15:0] r_x = x[s1_tid], r_y = y[s1_tid], r_osr = osr[s1_tid], r_isr = isr[s1_tid], r_crc = crc[s1_tid];
  wire [15:0] r_per = per[s1_tid], r_gap = gap[s1_tid];
  wire [15:0] r_cnt = {8'd0, cnt[s1_tid]}, r_perf = {12'd0, perf[s1_tid]};
  wire        r_lin = f_lin[s1_tid], r_mis = f_mis[s1_tid], r_to = f_to[s1_tid], r_runv = f_runv[s1_tid];
  wire [2:0]  r_run = f_run[s1_tid];
  wire [3:0]  r_ev  = f_ev[s1_tid];
  wire [3:0]  r_drv = drv[s1_tid], r_ever = ever[s1_tid];
  wire [255:0] r_all = {96'd0, r_isr, r_gap, 16'd0, r_perf, r_per, r_crc, r_cnt, r_osr, r_y, r_x};   // by register code

  // Every condition that compares numbers becomes one comparison of a with b. decnz is "CNT is not 1".
  always @* begin
    a_code = {1'b0, ir[25:23]};
    b_code = (s1_g == G_ALU) ? ir[22:19] : ir[3:0];
    b_imm  = (s1_g == G_ALU) && ir[18];
    b_num  = ir[15:0];
    if (s1_g == G_STEP) begin
      a_code = R_CNT;
      b_code = R_PER;
    end
    if (s1_g == G_IO) begin                                       // push: the byte. ld, st: index and register
      a_code = ir[20] ? R_Y : R_X;
      b_code = (ir[28:26] != 3'd1) ? {1'b0, ir[25:23]} : ir[24] ? R_X : R_ISR;
    end
    if (s1_g == G_JMP) begin
      a_code = R_X;
      b_code = R_Y;
      b_imm  = 1'b1;
      b_num  = {8'd0, ir[22:15]};
      case (s1_cond)
        5'd1:         begin a_code = R_CNT; b_num = 16'd0; end    // cnt0
        5'd2:         begin a_code = R_CNT; b_num = 16'd1; end    // decnz
        5'd3:         b_num = 16'd0;                              // x0
        5'd4:         begin a_code = R_Y; b_num = 16'd0; end      // y0
        5'd6:         a_code = R_ISR;                             // isreq
        5'd14:        begin a_code = R_CRC; b_imm = 1'b0; end     // crcy
        5'd20, 5'd21: b_imm = 1'b0;                               // xlty, xeqy
        default:      ;                                           // xeq, agelt: n
      endcase
    end
    a_val = r_all[16*a_code +: 16];
    if (s1_g == G_JMP && s1_cond == 5'd6) a_val[15:8] = 8'd0;     // isreq looks at the low byte
    b_val = b_imm ? b_num : r_all[16*b_code +: 16];
    case (s1_cond)
      5'd0:    flag = 1'b1;
      5'd11:   flag = r_lin;
      5'd12:   flag = r_mis;
      5'd13:   flag = (r_run == ir[17:15]) && (!ir[18] || r_runv);
      5'd15:   flag = r_to;
      5'd16, 5'd17, 5'd18, 5'd19: flag = r_ev[s1_cond[1:0]];
      5'd23:   flag = in_empty[s1_tid];
      5'd24:   flag = lost_st[s1_tid];
      default: flag = 1'b0;
    endcase
  end

  // ================================================================== S2: compute and check
  reg          s2_v;
  reg [TW-1:0] s2_tid;
  reg [8:0]    s2_pc;
  reg [31:0]   s2_ir;
  reg [15:0]   s2_a, s2_b;
  reg [3:0]    s2_bf;                   // sixteenths that belong to b: PER for STEP and adv PER
  reg [25:0]   s2_t;
  reg          s2_flag;
  reg          s2_obit, s2_cbit;        // the next bit of OSR, the top bit of CRC
  reg [3:0]    s2_drv, s2_ever;

  wire [2:0] g  = s2_ir[31:29];
  wire [2:0] fn = s2_ir[28:26];
  wire [4:0] cond = s2_ir[28:24];

  // ---- illegal words, the list in docs/isa.md. They wait for nothing
  reg illegal;
  always @* begin
    illegal = 1'b0;
    case (g)
      3'd0:    ;
      3'd1:    illegal = s2_ir[24:22] > 3'd4;
      G_JMP:   illegal = cond > 5'd24;
      G_ALU:   illegal = (s2_ir[25:23] == 3'd7) || (!s2_ir[18] && s2_ir[22:19] > R_ISR);
      G_TIME:  illegal = (fn > 3'd4) || (fn == 3'd1 && s2_ir[3:0] > R_ISR);
      3'd5:    illegal = (fn > 3'd4) || (fn == 3'd1 && !s2_ir[23] && |s2_ir[22:21])
                      || ((fn == 3'd2 || fn == 3'd3) && s2_ir[25:23] == 3'd7);
      G_CTL:   illegal = fn > 3'd2;
      default: illegal = 1'b1;
    endcase
  end

  wire is_jmp  = (g == G_JMP);
  wire is_alu  = (g == G_ALU);
  wire is_adv  = (g == G_TIME) && (fn == 3'd0);
  wire is_advr = (g == G_TIME) && (fn == 3'd1);
  wire is_mark = (g == G_TIME) && (fn == 3'd2);
  wire is_back = (g == G_TIME) && (fn == 3'd3);
  wire is_sync = (g == G_TIME) && (fn == 3'd4);
  wire is_pin  = is_jmp && (cond >= 5'd7) && (cond <= 5'd10);
  wire is_agelt = is_jmp && (cond == 5'd22);
  wire is_decnz = is_jmp && (cond == 5'd2);
  wire is_step = (g == G_STEP);
  wire is_wait = (g == G_WAIT);
  wire is_pull = (g == G_IO) && (fn == 3'd0);
  wire is_push = (g == G_IO) && (fn == 3'd1);
  wire is_ld   = (g == G_IO) && (fn == 3'd2);
  wire is_st   = (g == G_IO) && (fn == 3'd3);
  wire is_irq  = (g == G_IO) && (fn == 3'd4);
  wire st_samp = is_step && s2_ir[18];
  wire st_trk  = is_step && s2_ir[14];

  wire [3:0] src     = is_alu ? s2_ir[22:19] : s2_ir[3:0];
  wire       has_src = (is_alu && !s2_ir[18]) || is_advr;
  wire       rd_age  = is_agelt || (has_src && src == R_AGE);
  wire       rd_gap  = has_src && src == R_GAP;

  // ---- the walker of this thread
  wire [NT-1:0]    w_settled, w_over, w_known, w_gap, w_old, w_covers, w_n_ok, w_last;
  wire [4*NT-1:0]  w_wires, w_n_wires;
  wire [22*NT-1:0] w_n_time;
  wire [22*NT-1:0] w_trk_time;
  wire [75*NT-1:0] w_mark;
  wire             trk_none = w_gap[s2_tid];      // a sync renewed the place, and no TRK change since
  wire [3:0]       wires    = w_wires[4*s2_tid +: 4];
  wire [21:0]      trk_time = w_trk_time[22*s2_tid +: 22];
  wire [3:0]       n_wires  = w_n_wires[4*s2_tid +: 4];
  wire [21:0]      n_time   = w_n_time[22*s2_tid +: 22];

  // ---- the time to ask the walker for: STEP its new T, WAIT the end of its timeout, all others the present T
  wire [19:0] per20 = {s2_b, s2_bf};
  wire [17:0] tmo   = {14'd0, s2_ir[12:9]} << {s2_ir[15:13], 1'b0};
  wire        has_tmo = !s2_ir[16] && |s2_ir[12:9];
  reg [25:0]  q_add;
  always @* begin
    q_add = 26'd0;
    if (is_step)
      case (s2_ir[13:12])
        2'd0:    q_add = 26'd0;
        2'd1:    q_add = {6'd0, per20};
        2'd2:    q_add = {7'd0, per20[19:1]};               // rounded down to a sixteenth
        default: q_add = {16'd0, s2_ir[11:6], 4'd0};
      endcase
    else if (is_wait && has_tmo) q_add = {4'd0, tmo, 4'd0};
  end
  wire [25:0] t_q = s2_t + q_add;

  // ---- where is T, seen from now?
  // age is right while T is between 2^21 clocks behind and 2^21 ahead. A turn comes every 4 clocks and one instruction
  // moves T by less than 2^17, so a thread cannot cross the window (2^20, 2^21) unseen.
  wire [21:0] age_t    = now - s2_t[25:4];
  wire        in_win   = !age_t[21] && age_t[20] && |age_t[19:0];         // 2^20 < age < 2^21
  wire        near     = !age_t[21] && !in_win;                           // 0 <= age <= 2^20
  wire        behind_e = in_win || (behind[s2_tid] && !near);
  wire        old_e    = too_old[s2_tid] || (behind_e && !frozen);
  wire        ahead    = age_t[21] && !(&age_t[20:19]) && !behind_e;      // more than 2^19 ahead of now

  wire [21:0] past_h   = s2_t[25:4] - horizon;
  wire        past_e   = frz && (past[s2_tid] || (!old_e && !past_h[21] && |past_h[20:0]));
  wire        settled  = w_settled[s2_tid] && !past_e;
  wire [21:0] h_age    = now - horizon;

  // ---- LOST and what to wait for
  wire place_gone = old_e || w_over[s2_tid];
  wire need_log   = is_pin || rd_age || st_samp || st_trk;
  // Place and T become the newest entry. A WAIT that is only too old is catching up, and needs nothing that is gone.
  wire renew_lost = (need_log && place_gone) || (is_wait && w_over[s2_tid]);
  wire renew_sync = is_sync && place_gone;
  // The last row of the table: AGE or GAP without a TRK change since a sync. The place stays.
  // For GAP the walker must have come to T first: a TRK change may lie on the way.
  wire need_walk  = need_log || (rd_gap && trk_none);
  wire lost_gap   = (rd_age || rd_gap || st_trk) && trk_none;

  // back: a mark of this thread or another one. Threads that are not built have none
  wire [1:0]  src_mark2 = s2_ir[25] ? s2_ir[24:23] : {{(2-TW){1'b0}}, s2_tid};
  wire        no_thread = (NT != 4) && src_mark2[1];
  wire [TW-1:0] src_mark = src_mark2[TW-1:0];
  wire        mark_dead = no_thread || w_mark[75*src_mark + 74];
  wire        lost_back = is_back && mark_dead;

  // ---- STEP: what it drives
  wire [2:0] a_code2 = s2_ir[28:26], b_code2 = s2_ir[23:21];
  wire [1:0] a_wire  = s2_ir[25:24], b_wire  = s2_ir[20:19];
  // {enable, released, level}. The level is the one before open drain. Released is level 1.
  function [2:0] drive(input [2:0] code, input obit, input cbit, input now_there, input a_en, input a_level);
    case (code)
      3'd0:    drive = 3'b000;
      3'd1:    drive = 3'b100;
      3'd2:    drive = 3'b101;
      3'd3:    drive = 3'b111;
      3'd4:    drive = {2'b10, obit};
      3'd5:    drive = {a_en, 1'b0, !a_level};              // opposite of A. Nothing if A does nothing
      3'd6:    drive = {2'b10, obit ~^ now_there};          // NRZI: 1 keeps, 0 flips
      default: drive = {2'b10, cbit};
    endcase
  endfunction
  wire [2:0] da = drive(a_code2, s2_obit, s2_cbit, s2_drv[a_wire], 1'b0, 1'b1);     // code 5 on A does nothing
  wire [2:0] db = drive(b_code2, s2_obit, s2_cbit, s2_drv[b_wire], da[2], da[0]);
  wire       a_en = is_step && da[2], b_en = is_step && db[2];
  wire       st_drive = a_en || b_en;
  wire [3:0] my_od = od[4*s2_tid +: 4];
  wire       a_oe = !da[1] && !(da[0] && my_od[a_wire]);
  wire       b_oe = !db[1] && !(db[0] && my_od[b_wire]);
  wire [9:0] act  = {b_en, b_oe, db[0], b_wire, a_en, a_oe, da[0], a_wire};
  wire       uses_osr = is_step && (a_code2 == 3'd4 || a_code2 == 3'd6 || b_code2 == 3'd4 || b_code2 == 3'd6);
  wire       uses_crc = is_step && (a_code2 == 3'd7 || b_code2 == 3'd7);
  reg [3:0]  drv_n, ever_n;             // counted from the moment the action is queued. B wins on the same wire
  always @* begin
    drv_n  = s2_drv;
    ever_n = s2_ever;
    if (a_en) begin drv_n[a_wire] = da[0]; ever_n[a_wire] = 1'b1; end
    if (b_en) begin drv_n[b_wire] = db[0]; ever_n[b_wire] = 1'b1; end
  end
  wire [NT-1:0] q_full;                 // only this thread pushes, so "not full" is still true in S3

  // ---- WAIT. next is the next entry that can matter
  wire [3:0] wt_mask = s2_ir[28:25];
  wire [2:0] wt_mode = s2_ir[24:22];
  wire [3:0] wt_esc  = s2_ir[16] ? s2_ir[12:9] : 4'd0;
  wire [3:0] ch      = wires ^ n_wires;
  reg        n_hit, c_true;             // next is the event. The wires at cur are already as modes 3 and 4 want them
  always @* begin
    c_true = 1'b0;
    case (wt_mode)
      3'd0:    n_hit = |(ch & wt_mask);
      3'd1:    n_hit = |(ch & n_wires & wt_mask);
      3'd2:    n_hit = |(ch & ~n_wires & wt_mask);
      3'd3:    begin n_hit = &(n_wires | ~wt_mask);  c_true = &(wires | ~wt_mask); end
      default: begin n_hit = &(~n_wires | ~wt_mask); c_true = &(~wires | ~wt_mask); end
    endcase
  end
  // Past a frozen horizon no entry can come any more, and no comparison with H can be trusted.
  wire n_see  = w_n_ok[s2_tid] && !past_e;
  wire at_t   = n_see || (w_last[s2_tid] && !past_e && (past_h[21] || past_h == 22'd0));   // cur covers T. Or a hunt is on
  wire wt_now = is_wait && c_true && at_t;                  // in a hunt c_true is 0: the hunt would have ended there
  wire wt_tmo = is_wait && !wt_now && has_tmo && w_covers[s2_tid] && !past_e;
  wire wt_out = is_wait && !wt_now && !wt_tmo && n_see && |(ch & wt_esc);
  wire wt_ev  = is_wait && !wt_now && !wt_tmo && n_see && !(|(ch & wt_esc)) && n_hit;
  wire wt_end = wt_now || wt_tmo || wt_out || wt_ev || renew_lost;
  // Not yet: hunt. An entry that changes a listed wire in the wrong way is stepped over by hand.
  wire wt_hunt = s2_v && is_wait && !illegal && !wt_end && !ahead && at_t;
  wire wt_skip = n_see && |(ch & (wt_mask | wt_esc));

  // Every reason to wait is in this one signal.
  wire must_wait = ahead || (need_walk && !place_gone && !settled) || (st_drive && q_full[s2_tid])
                || (is_wait && !wt_end) || (is_pull && in_empty[s2_tid]) || is_ld;     // ld ends as a mov
  wire go        = s2_v && (illegal || !must_wait);

  // ---- values
  wire [21:0] age_full = s2_t[25:4] - trk_time;
  wire        age_max  = renew_lost || !w_known[s2_tid] || w_old[s2_tid] || |age_full[21:16];
  wire [15:0] age      = age_max ? 16'hFFFF : age_full[15:0];
  // GAP counts to the event, and from the last TRK change before it.
  wire [21:0] gap_full = n_time - trk_time;
  wire        gap_max  = renew_lost || !w_known[s2_tid] || w_old[s2_tid] || |gap_full[21:16];
  wire [15:0] gap_n    = gap_max ? 16'hFFFF : gap_full[15:0];
  wire [15:0] b        = (has_src && src == R_AGE) ? age : (rd_gap && trk_none) ? 16'hFFFF : s2_b;

  reg [15:0] alu;
  wire [2:0] alu_op = is_decnz ? 3'd2 : is_st ? 3'd0 : fn;
  always @*
    case (alu_op)
      3'd0:    alu = b;
      3'd1:    alu = s2_a + b;
      3'd2:    alu = s2_a - b;
      3'd3:    alu = s2_a << b[3:0];
      3'd4:    alu = s2_a >> b[3:0];
      3'd5:    alu = s2_a ^ b;
      3'd6:    alu = s2_a & b;
      default: alu = s2_a | b;
    endcase

  // On LOST the thread stands on the newest entry, and the wires are read there.
  function [3:0] mapped(input [9:0] pins, input [15:0] m);
    reg [15:0] p;
    begin
      p = {6'h3F, pins};
      mapped = {p[m[15:12]], p[m[11:8]], p[m[7:4]], p[m[3:0]]};
    end
  endfunction
  wire [3:0] pins_w = renew_lost ? mapped(newest[9:0], map[16*s2_tid +: 16]) : wires;
  wire [1:0] pin_no = cond[1:0] - 2'd3;                     // conditions 7 to 10

  reg truth;
  always @*
    case (cond)
      5'd1, 5'd3, 5'd4, 5'd5, 5'd6, 5'd14, 5'd21: truth = (s2_a == s2_b);
      5'd2:                      truth = (s2_a != s2_b);
      5'd7, 5'd8, 5'd9, 5'd10:   truth = pins_w[pin_no];
      5'd20:                     truth = (s2_a < s2_b);
      5'd22:                     truth = (age < s2_b);
      default:                   truth = s2_flag;
    endcase
  wire [8:0] pc1    = s2_pc + 9'd1;
  wire       st_loop = is_step && s2_ir[5];
  wire       jump    = (is_jmp && (truth != s2_ir[23])) || wt_tmo || wt_out;
  wire [8:0] pc_new  = jump ? s2_ir[8:0] : (st_loop && s2_a[7:0] != 8'd1) ? s2_pc - {5'd0, s2_ir[4:1]} : pc1;

  // The sampled bit, and the bit for CRC and RUN
  wire       samp  = st_samp || (is_wait && s2_ir[21] && (wt_now || wt_ev));
  wire [1:0] s_wire = is_step ? s2_ir[17:16] : s2_ir[20:19];
  wire       s_bit = wt_ev ? n_wires[s_wire] : pins_w[s_wire];
  wire       feed  = (is_step ? s2_ir[15] : s2_ir[18]) && (samp || uses_osr || uses_crc);
  wire       f_bit = samp ? s_bit : uses_osr ? s2_obit : s2_cbit;

  // T. back takes it from the mark in S3, on the same clock as the walker does.
  wire [21:0] now_n   = now + {6'd0, s2_ir[15:0]};
  wire [25:0] t_ahead = s2_t - {now_n, 4'd0};
  wire        keep_t  = !old_e && !behind_e && !t_ahead[25];              // sync: T is the later one
  wire [25:0] t_base  = renew_lost ? {newest[31:10], 4'd0} : s2_t;
  wire [25:0] t_add   = is_adv ? {6'd0, s2_ir[19:0]} : is_advr ? {6'd0, b, s2_bf} : 26'd0;
  // Re-centre: if AGE < PER, both with sixteenths, T is half a PER after the edge.
  wire [25:0] edge_t  = {trk_time, 4'd0};
  wire [25:0] edge_d  = t_q - edge_t;
  wire        recent  = st_trk && w_known[s2_tid] && !w_old[s2_tid] && !(|edge_d[25:20]) && edge_d[19:0] < per20;
  reg [25:0]  t_new;
  always @*
    if (is_sync)                      t_new = keep_t ? s2_t : {now_n, 4'd0};
    else if (renew_lost || is_adv || is_advr) t_new = t_base + t_add;
    else if (recent)                  t_new = edge_t + {7'd0, per20[19:1]};
    else if (wt_ev || wt_out)         t_new = {n_time, 4'd0};
    else if (wt_now)                  t_new = s2_t;
    else                              t_new = t_q;          // STEP, a timeout, and the end of a hunt

  // ================================================================== S3: write everything or nothing
  reg          s3_v;                    // go of S2
  reg [TW-1:0] s3_tid;
  reg [8:0]    s3_pc_new;
  reg [25:0]   s3_t;
  reg [15:0]   s3_r;
  reg [6:0]    s3_wr;                   // one bit per register code 0 to 6
  reg          s3_move;                 // T changes: adv, sync, or a LOST that renews
  reg          s3_renew, s3_renew_gap;  // the place becomes the entry below, which S2 read
  reg [31:0]   s3_entry;
  reg [10:0]   s3_pos;
  reg          s3_mark, s3_mark_old, s3_back, s3_halt, s3_freeze, s3_illegal, s3_lost, s3_sync;
  reg [TW-1:0] s3_src;                  // back: whose mark
  reg          s3_push, s3_push_now;    // queue an action, at T or as late as can be
  reg [9:0]    s3_act;
  reg [3:0]    s3_drv, s3_ever;
  reg          s3_shift, s3_loop, s3_trk, s3_lsb;
  reg          s3_samp, s3_bit, s3_mis, s3_feed, s3_fbit;
  reg          s3_wt, s3_to, s3_ev_we, s3_gap_we, s3_ended;
  reg [3:0]    s3_ev;
  reg          s3_hunt, s3_take, s3_hfree;  // for the walker. These work without fire: they only move the search
  reg [3:0]    s3_hmask;
  reg          s3_pull, s3_send, s3_st, s3_irq;
  reg          s3_ld;                   // works without fire: it only reads
  reg [2:0]    s3_reg;                  // ld: register. push: {to a thread, which}
  reg [8:0]    s3_addr;

  wire [74:0] j_mark = w_mark[75*s3_src +: 75];
`ifdef HS_TRACE
  wire stall = stall_req;
`else
  wire stall = 1'b0;
`endif
  // ---- FIFOs
  reg [2:0]     level [0:NT-1];           // bytes in each input FIFO
  wire [TW-1:0] to       = s3_reg[TW-1:0];
  wire          to_none  = (NT != 4) && s3_reg[1];                  // a thread that is not built: wait for ever
  wire          no_room  = s3_reg[2] ? (to_none || level[to] >= 3'd3 || in_push[to]) : out_full[s3_tid];
  wire [8*NT-1:0] in_dout;
  wire [7:0]    pulled   = in_dout[8*s3_tid +: 8];
  wire fire = s3_v && !stall
           && !(|start) && !kill[s3_tid]    // see "Start" on top
           && !(s3_back && j_mark[74])      // the mark died, or was cleared, after S2: look again next turn
           && !(s3_send && no_room);        // looked at only here, because others can fill the FIFO after S2

  wire        done  = fire && !s3_illegal;
  assign set_irq = (done && s3_irq) ? (4'd1 << s3_reg[1:0]) : 4'd0;

  wire        hunting = s3_hunt && !(|start) && !kill[s3_tid];
  wire [25:0] t_wr  = s3_back ? j_mark[25:0] : s3_t;
  wire        fresh = s3_renew || s3_back;  // a new place, so the thread is not too old any more
  assign set_freeze = done && s3_freeze;

  always @* begin
    set_lost    = {NT{1'b0}};
    set_illegal = {NT{1'b0}};
    set_lost[s3_tid]    = done && s3_lost;
    set_illegal[s3_tid] = fire && s3_illegal;
  end

  // ---- the pipeline
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      s1_v <= 1'b0; s1_tid <= {TW{1'b0}}; s1_pc <= 9'd0; s1_ld <= 1'b0; s1_reg <= 3'd0;
      m_v <= 1'b0; m_we <= 1'b0; m_addr <= 9'd0; m_data <= 16'd0; m_reg <= 3'd0;
      s3_pull <= 1'b0; s3_send <= 1'b0; s3_st <= 1'b0; s3_irq <= 1'b0; s3_ld <= 1'b0; s3_reg <= 3'd0; s3_addr <= 9'd0;
      s2_v <= 1'b0; s2_tid <= {TW{1'b0}}; s2_pc <= 9'd0; s2_ir <= 32'd0;
      s2_a <= 16'd0; s2_b <= 16'd0; s2_bf <= 4'd0; s2_t <= 26'd0; s2_flag <= 1'b0;
      s3_v <= 1'b0; s3_tid <= {TW{1'b0}}; s3_pc_new <= 9'd0; s3_t <= 26'd0; s3_r <= 16'd0; s3_wr <= 7'd0;
      s3_move <= 1'b0; s3_renew <= 1'b0; s3_renew_gap <= 1'b0; s3_entry <= 32'd0; s3_pos <= 11'd0;
      s3_mark <= 1'b0; s3_mark_old <= 1'b0; s3_back <= 1'b0; s3_halt <= 1'b0; s3_freeze <= 1'b0;
      s2_obit <= 1'b0; s2_cbit <= 1'b0; s2_drv <= 4'hF; s2_ever <= 4'd0;
      s3_push <= 1'b0; s3_push_now <= 1'b0; s3_act <= 10'd0; s3_drv <= 4'hF; s3_ever <= 4'd0; s3_shift <= 1'b0;
      s3_loop <= 1'b0; s3_trk <= 1'b0; s3_lsb <= 1'b0; s3_samp <= 1'b0; s3_bit <= 1'b0; s3_mis <= 1'b0;
      s3_feed <= 1'b0; s3_fbit <= 1'b0; s3_wt <= 1'b0; s3_to <= 1'b0; s3_ev_we <= 1'b0; s3_gap_we <= 1'b0;
      s3_ended <= 1'b0; s3_ev <= 4'd0; s3_hunt <= 1'b0; s3_take <= 1'b0; s3_hfree <= 1'b0; s3_hmask <= 4'd0;
      s3_illegal <= 1'b0; s3_lost <= 1'b0; s3_sync <= 1'b0; s3_src <= {TW{1'b0}};
    end else begin
      m_v     <= (s3_ld && !(|start) && !kill[s3_tid]) || (done && s3_st);
      m_we    <= s3_st;
      m_addr  <= s3_addr;
      m_data  <= s3_r;
      m_reg   <= s3_reg;

      s1_v    <= (s0_v || (m_v && !m_we)) && !kill[s0_tid];
      s1_ld   <= m_v;
      s1_reg  <= m_reg;
      s1_tid  <= s0_tid;
      s1_pc   <= pc[s0_tid];

      s2_v    <= s1_v && !kill[s1_tid];
      s2_tid  <= s1_tid;
      s2_pc   <= s1_pc;
      s2_ir   <= ir;
      s2_a    <= a_val;
      s2_b    <= b_val;
      s2_bf   <= (b_code == R_PER) ? perf[s1_tid] : 4'd0;
      s2_t    <= t[s1_tid];
      s2_flag <= flag;
      s2_obit <= ir[0] ? r_osr[0] : r_osr[15];
      s2_cbit <= r_crc[15];
      s2_drv  <= r_drv;
      s2_ever <= r_ever;

      s3_v         <= go && !kill[s2_tid];
      s3_tid       <= s2_tid;
      s3_pc_new    <= pc_new;
      s3_t         <= t_new;
      s3_r         <= is_wait ? gap_n : (is_push && s2_ir[25] && !s2_ir[24]) ? {8'd0, s2_b[15:8]} : is_push ? s2_b : alu;
      s3_wr        <= is_alu ? (7'd1 << s2_ir[25:23]) : is_decnz ? (7'd1 << R_CNT) : 7'd0;
      s3_move      <= is_adv || is_advr || is_sync || is_step || is_wait || renew_lost;
      s3_renew     <= renew_lost || renew_sync;
      s3_renew_gap <= renew_sync;
      s3_entry     <= newest;
      s3_pos       <= seq - 11'd1;
      s3_sync      <= is_sync;
      s3_mark      <= is_mark;
      s3_mark_old  <= behind_e || old_e;      // old_e too: after 2^22 clocks of sleep T looks recent again
      s3_back      <= is_back && !mark_dead;
      s3_src       <= src_mark;
      s3_halt      <= (g == G_CTL) && (fn == 3'd1);
      s3_freeze    <= (g == G_CTL) && (fn == 3'd2);
      s3_illegal   <= illegal;
      s3_lost      <= renew_lost || lost_gap || lost_back;

      s3_pull      <= is_pull;
      s3_send      <= is_push;
      s3_st        <= is_st;
      s3_irq       <= is_irq;
      s3_ld        <= s2_v && is_ld && !illegal && !ahead && !kill[s2_tid];
      s3_reg       <= is_push ? s2_ir[23:21] : is_irq ? {1'b0, s2_ir[1:0]} : s2_ir[25:23];
      s3_addr      <= s2_ir[8:0] + s2_a[8:0];               // wraps at 512

      s3_push      <= st_drive;
      // The queue compares signed times. For a T that is too old that would look like the future, and with trk or LOST the
      // time that counts is not in s3_t. All of these are late, whatever time is given.
      s3_push_now  <= old_e || behind_e || st_trk || renew_lost;
      s3_act       <= act;
      s3_drv       <= drv_n;
      s3_ever      <= ever_n;
      s3_shift     <= uses_osr;
      s3_loop      <= st_loop;
      s3_trk       <= st_trk;
      s3_lsb       <= is_step ? s2_ir[0] : is_pull ? s2_ir[25] : s2_ir[17];
      s3_samp      <= samp;
      s3_bit       <= s_bit;
      s3_mis       <= ever_n[s_wire] && (s_bit != drv_n[s_wire]);
      s3_feed      <= feed;
      s3_fbit      <= f_bit;
      s3_wt        <= is_wait;
      s3_to        <= wt_tmo;
      s3_ev_we     <= is_wait && !wt_tmo;
      s3_ev        <= (wt_ev || wt_out) ? ch : 4'd0;
      s3_gap_we    <= wt_ev || wt_out || (is_wait && renew_lost);
      s3_ended     <= wt_ev || wt_out;
      s3_hunt      <= wt_hunt && !kill[s2_tid];
      s3_take      <= wt_ev || wt_out || (wt_hunt && wt_skip);
      s3_hfree     <= !has_tmo;
      s3_hmask     <= wt_mask | wt_esc;
    end

  // ---- the threads. Only this thread writes these, and only here, so S3 can read them again
  wire [15:0] w_osr = osr[s3_tid], w_isr = isr[s3_tid], w_crc = crc[s3_tid];
  wire [2:0]  w_run = f_run[s3_tid];
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      running <= {NT{1'b0}};
      behind  <= {NT{1'b0}};
      too_old <= {NT{1'b0}};
      past    <= {NT{1'b0}};
      frz     <= 1'b0;
      h_far   <= 1'b0;
      for (k = 0; k < NT; k = k + 1) begin
        pc[k] <= 9'd0;  t[k] <= 26'd0;  x[k] <= 16'd0;  y[k] <= 16'd0;  osr[k] <= 16'd0;  isr[k] <= 16'd0;
        crc[k] <= 16'd0;  cnt[k] <= 8'd0;  per[k] <= 16'd0;  perf[k] <= 4'd0;  gap[k] <= 16'hFFFF;
        f_to[k] <= 1'b0;  f_lin[k] <= 1'b0;  f_mis[k] <= 1'b0;  f_ev[k] <= 4'd0;  f_run[k] <= 3'd0;  f_runv[k] <= 1'b0;
        drv[k] <= 4'hF;  ever[k] <= 4'd0;
      end
    end else begin
      frz   <= frozen;
      h_far <= frz && (h_far || h_age[20]);
      if (s2_v) begin
        past[s2_tid]    <= past_e;
        behind[s2_tid]  <= behind_e;
        too_old[s2_tid] <= old_e;
      end
      if (fire && s3_illegal) running[s3_tid] <= 1'b0;      // PC stays on the word
      if (done) begin
        pc[s3_tid] <= s3_pc_new;
        if (s3_halt) running[s3_tid] <= 1'b0;
        if (s3_move || s3_back) t[s3_tid] <= t_wr;
        if (fresh || s3_sync) behind[s3_tid] <= 1'b0;
        if (fresh || s3_ended) too_old[s3_tid] <= 1'b0;     // after an event the next turn looks at behind again
        if (s3_back) past[s3_tid] <= h_far;                 // if not h_far, the next turn finds out
        else if (s3_sync) past[s3_tid] <= frz;              // T is now or later
        else if (s3_renew) past[s3_tid] <= 1'b0;
        if (s3_push) begin
          drv[s3_tid]  <= s3_drv;
          ever[s3_tid] <= s3_ever;
        end
        if (s3_shift) osr[s3_tid] <= s3_lsb ? {1'b0, w_osr[15:1]} : {w_osr[14:0], 1'b0};
        if (s3_pull)  osr[s3_tid] <= s3_lsb ? {8'd0, pulled} : {pulled, 8'd0};
        if (s3_loop)  cnt[s3_tid] <= cnt[s3_tid] - 8'd1;
        if (s3_samp) begin
          isr[s3_tid]   <= s3_lsb ? {s3_bit, w_isr[15:1]} : {w_isr[14:0], s3_bit};
          f_lin[s3_tid] <= s3_bit;
          f_mis[s3_tid] <= s3_mis;
        end
        if (s3_feed) begin
          crc[s3_tid]    <= {w_crc[14:0], 1'b0} ^ ((w_crc[15] ^ s3_fbit) ? poly[16*s3_tid +: 16] : 16'd0);
          f_run[s3_tid]  <= (w_run == 3'd0 || f_runv[s3_tid] != s3_fbit) ? 3'd1 : w_run + {2'd0, ~&w_run};
          f_runv[s3_tid] <= s3_fbit;
        end
        if (s3_wt)     f_to[s3_tid] <= s3_to;
        if (s3_ev_we)  f_ev[s3_tid] <= s3_ev;
        if (s3_gap_we) gap[s3_tid]  <= s3_r;
        if (s3_wr[R_X[2:0]])    x[s3_tid]    <= s3_r;
        if (s3_wr[R_Y[2:0]])    y[s3_tid]    <= s3_r;
        if (s3_wr[R_OSR[2:0]])  osr[s3_tid]  <= s3_r;
        if (s3_wr[R_CNT[2:0]])  cnt[s3_tid]  <= s3_r[7:0];
        if (s3_wr[R_CRC[2:0]])  crc[s3_tid]  <= s3_r;
        if (s3_wr[R_PER[2:0]])  per[s3_tid]  <= s3_r;
        if (s3_wr[R_PERF[2:0]]) perf[s3_tid] <= s3_r[3:0];
      end
      for (k = 0; k < NT; k = k + 1) begin
        if (stop[k]) running[k] <= 1'b0;
        if (start[k]) begin
          running[k] <= 1'b1;
          behind[k]  <= 1'b0;
          too_old[k] <= 1'b0;
          past[k]    <= frz;
          pc[k] <= start_pc[9*k +: 9];
          t[k]  <= {now + 22'd16, 4'd0};
          x[k] <= 16'd0;  y[k] <= 16'd0;  osr[k] <= 16'd0;  isr[k] <= 16'd0;  crc[k] <= 16'd0;  cnt[k] <= 8'd0;
          per[k] <= 16'd0;  perf[k] <= 4'd0;
          gap[k] <= 16'hFFFF;                               // no pulse is known yet
          f_to[k] <= 1'b0;  f_lin[k] <= 1'b0;  f_mis[k] <= 1'b0;  f_ev[k] <= 4'd0;  f_run[k] <= 3'd0;  f_runv[k] <= 1'b0;
          drv[k] <= 4'hF;  ever[k] <= 4'd0;
        end
      end
    end

  // ================================================================== the walkers
  // S3 commands and the start share one bus: nothing fires while a start is on.
  wire        any_start = |start;
  wire [21:0] c_t     = any_start ? now + 22'd16 : t_wr[25:4];
  wire [31:0] c_entry = any_start ? newest : s3_entry;
  wire [10:0] c_pos   = any_start ? seq - 11'd1 : s3_pos;

  genvar i;
  generate
    for (i = 0; i < NT; i = i + 1) begin : th
      localparam [1:0] ME = i;
      wire        mine     = done && (s3_tid == ME[TW-1:0]);
      wire        own_hunt = hunting && (s3_tid == ME[TW-1:0]);
      hs_walker walker (
          .clk(clk), .rst_n(rst_n), .map(map[16*i +: 16]), .trk(trk[4*i +: 4]),
          .no_age(1'b0),                // docs/isa.md makes no exception for marks while frozen. Question Q18
          .now(now), .horizon(horizon), .seq(seq), .wr_valid(wr_valid), .wr_data(wr_data),
          .rd_req(rd_req[i]), .rd_addr(rd_addr[10*i +: 10]), .rd_gnt(rd_gnt[i]), .rd_data(rd_data),
          // Only STEP sets the target here. WAIT asks about the end of its timeout, but must not go there yet.
          .ask(s2_v && is_step && (s2_tid == ME[TW-1:0])), .q(t_q[25:4]),
          .settled(w_settled[i]), .wires(w_wires[4*i +: 4]), .covers(w_covers[i]), .n_ok(w_n_ok[i]),
          .at_last(w_last[i]), .n_time(w_n_time[22*i +: 22]), .n_wires(w_n_wires[4*i +: 4]), .over(w_over[i]), .trk_known(w_known[i]), .trk_gap(w_gap[i]), .trk_old(w_old[i]),
          .trk_time(w_trk_time[22*i +: 22]),
          .take((mine || own_hunt) && s3_take), .hunt_set(own_hunt), .hunt_free(s3_hfree), .hunt_mask(s3_hmask),
          .recentre(mine && s3_move && !s3_renew), .may_retreat(s3_trk), .t_new(c_t),
          .renew(start[i] || (mine && s3_renew)), .renew_gap(s3_renew_gap && !any_start), .renew_entry(c_entry),
          .renew_pos(c_pos),
          .mark_set(mine && s3_mark), .mark_clr(start[i]), .mark_t(s3_t), .mark_old(s3_mark_old),
          .jump(mine && s3_back), .j_mark(j_mark), .mark(w_mark[75*i +: 75])
      );
      // A start empties both FIFOs. A stop leaves them, so the host can still fetch what the thread has sent.
      wire push_here = done && s3_send && s3_reg[2] && (to == ME[TW-1:0]);
      wire do_pull   = mine && s3_pull;
      wire do_push   = push_here || (in_push[i] && !in_full[i]);
      hs_fifo #(.W(8), .LOG2(2)) in_fifo (
          .clk(clk), .rst_n(rst_n), .flush(start[i]), .push(push_here || in_push[i]), .din(in_push[i] ? in_din : s3_r[7:0]),
          .full(in_full[i]), .pop(do_pull), .dout(in_dout[8*i +: 8]), .empty(in_empty[i])
      );
      hs_fifo #(.W(8), .LOG2(2)) out_fifo (
          .clk(clk), .rst_n(rst_n), .flush(start[i]), .push(mine && s3_send && !s3_reg[2]), .din(s3_r[7:0]),
          .full(out_full[i]), .pop(out_pop[i]), .dout(out_dout[8*i +: 8]), .empty(out_empty[i])
      );
      always @(posedge clk or negedge rst_n)
        if (!rst_n)                  level[i] <= 3'd0;
        else if (start[i])           level[i] <= 3'd0;
        else if (do_push && !do_pull) level[i] <= level[i] + 3'd1;
        else if (do_pull && !do_push) level[i] <= level[i] - 3'd1;
      hs_actq queue (
          .clk(clk), .rst_n(rst_n), .flush(kill[i]), .replay(1'b0),       // replay: Y11
          .now(now), .push(mine && s3_push), .t(s3_push_now ? now : s3_t[25:4]), .act(s3_act), .full(q_full[i]),
          .late(set_late[i]), .val(val[4*i +: 4]), .oe(oe[4*i +: 4])
      );
    end
  endgenerate

  wire _unused = &{1'b0, t_ahead[24:0], h_age[21], h_age[19:0]};

  // ================================================================== what the host can look at
  // One value is taken in one clock. Two values of a running thread may come from different instructions.
  wire [TW-1:0] h_t = st_sel[4 +: TW];
  always @* begin
    st_val = 32'd0;
    if ((NT == 4) || !st_sel[5])
      case (st_sel[3:0])
        4'd0:    st_val[15:0] = x[h_t];
        4'd1:    st_val[15:0] = y[h_t];
        4'd2:    st_val[15:0] = osr[h_t];
        4'd3:    st_val[15:0] = isr[h_t];
        4'd4:    st_val[7:0]  = cnt[h_t];
        4'd5:    st_val[15:0] = crc[h_t];
        4'd6:    st_val[19:0] = {per[h_t], perf[h_t]};
        4'd7:    st_val[25:0] = t[h_t];                       // with its sixteenths, like PER
        4'd8:    st_val[25:0] = w_mark[75*h_t +: 26];
        4'd9:    st_val[8:0]  = pc[h_t];
        4'd10:   st_val[9:0]  = {f_run[h_t], f_ev[h_t], f_mis[h_t], f_lin[h_t], f_to[h_t]};
        4'd11:   st_val[15:0] = gap[h_t];
        default: ;
      endcase
  end

  // ================================================================== trace, for lockstep. Nothing above depends on it
`ifdef HS_TRACE
  reg [8:0]  t3_pc;
  reg [31:0] t3_ir, t2_ir, t4_ir, t5_ir;    // for ld, the word itself comes back from its first turn
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      t3_pc <= 9'd0;  t3_ir <= 32'd0;  t2_ir <= 32'd0;  t4_ir <= 32'd0;  t5_ir <= 32'd0;  tr_valid <= 1'b0;  tr_tid <= 2'd0;  tr_pc <= 9'd0;  tr_ir <= 32'd0;
    end else begin
      t3_pc    <= s2_pc;
      t2_ir    <= s1_ld ? t5_ir : ir;
      t3_ir    <= t2_ir;
      t4_ir    <= t3_ir;
      t5_ir    <= t4_ir;
      tr_valid <= done;
      tr_tid   <= {{(2-TW){1'b0}}, s3_tid};
      tr_pc    <= t3_pc;
      tr_ir    <= t3_ir;
    end
  // The registers were written on the last edge, and this thread writes them again in 4 clocks at the earliest.
  wire [TW-1:0] tt = tr_tid[TW-1:0];
  assign tr_T   = t[tt];
  assign tr_X   = x[tt];
  assign tr_Y   = y[tt];
  assign tr_OSR = osr[tt];
  assign tr_ISR = isr[tt];
  assign tr_CRC = crc[tt];
  assign tr_CNT = cnt[tt];
  assign tr_PER = {per[tt], perf[tt]};
  assign tr_to  = f_to[tt];
  assign tr_lin = f_lin[tt];
  assign tr_mis = f_mis[tt];
  assign tr_ev  = f_ev[tt];
`endif
endmodule
