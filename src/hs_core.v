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
 * Not built yet: STEP and WAIT (Y6) and IO (Y7). These words wait for ever. "Y6" and "Y7" mark the places.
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
    output wire [8:0]       pm_addr,
    input  wire [31:0]      pm_dout,

    // host
    input  wire [NT-1:0]    start,      // one clock. Wins over stop
    input  wire [NT-1:0]    stop,       // one clock
    input  wire [9*NT-1:0]  start_pc,
    input  wire [16*NT-1:0] map,
    input  wire [4*NT-1:0]  trk,
    input  wire [NT-1:0]    lost_st,    // LOST bits of STATUS, for jmp lost
    input  wire [NT-1:0]    in_empty,   // no byte from the host, for jmp txempty
    output reg  [NT-1:0]    running,
    output reg  [NT-1:0]    set_lost,   // one clock each, straight from S3
    output reg  [NT-1:0]    set_illegal,
    output wire             set_freeze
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

  localparam [2:0] G_JMP = 3'd2, G_ALU = 3'd3, G_TIME = 3'd4, G_CTL = 3'd6;
  localparam [3:0] R_X = 4'd0, R_Y = 4'd1, R_OSR = 4'd2, R_CNT = 4'd3, R_CRC = 4'd4, R_PER = 4'd5, R_PERF = 4'd6,
                   R_AGE = 4'd7, R_GAP = 4'd8, R_ISR = 4'd9;

  // ================================================================== registers of the threads
  reg [8:0]  pc     [0:NT-1];
  reg [25:0] t      [0:NT-1];           // 22 bits of clocks, 4 of sixteenths
  reg [15:0] x      [0:NT-1];
  reg [15:0] y      [0:NT-1];
  reg [15:0] osr    [0:NT-1];
  reg [15:0] isr    [0:NT-1];           // Y6 writes isr, gap, and all the flags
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
  wire          s0_v    = s0_here && running[s0_tid];
  assign pm_en   = s0_v;
  assign pm_addr = pc[s0_tid];

  // An instruction of a thread that is being started or stopped goes no further.
  wire [NT-1:0] kill = start | stop;

  // ================================================================== S1: operands
  reg          s1_v;
  reg [TW-1:0] s1_tid;
  reg [8:0]    s1_pc;
  wire [31:0]  ir = pm_dout;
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
  wire [255:0] r_all = {96'd0, r_isr, r_gap, 16'd0, r_perf, r_per, r_crc, r_cnt, r_osr, r_y, r_x};   // by register code

  // Every condition that compares numbers becomes one comparison of a with b. decnz is "CNT is not 1".
  always @* begin
    a_code = {1'b0, ir[25:23]};
    b_code = (s1_g == G_ALU) ? ir[22:19] : ir[3:0];
    b_imm  = (s1_g == G_ALU) && ir[18];
    b_num  = ir[15:0];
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
  reg [3:0]    s2_bf;                   // sixteenths that belong to b: only adv PER has them
  reg [25:0]   s2_t;
  reg          s2_flag;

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
  wire not_built = (g == 3'd0) || (g == 3'd1) || (g == 3'd5);     // Y6, Y7

  wire [3:0] src     = is_alu ? s2_ir[22:19] : s2_ir[3:0];
  wire       has_src = (is_alu && !s2_ir[18]) || is_advr;
  wire       rd_age  = is_agelt || (has_src && src == R_AGE);
  wire       rd_gap  = has_src && src == R_GAP;

  // ---- the walker of this thread
  wire [NT-1:0]    w_settled, w_over, w_known, w_gap, w_old;
  wire [4*NT-1:0]  w_wires;
  wire [22*NT-1:0] w_trk_time;
  wire [75*NT-1:0] w_mark;
  wire             trk_none = w_gap[s2_tid];      // a sync renewed the place, and no TRK change since
  wire [3:0]       wires    = w_wires[4*s2_tid +: 4];
  wire [21:0]      trk_time = w_trk_time[22*s2_tid +: 22];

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
  wire need_log   = is_pin || rd_age;
  wire renew_lost = need_log && place_gone;                 // place and T become the newest entry
  wire renew_sync = is_sync && place_gone;
  // The last row of the table: AGE or GAP without a TRK change since a sync. The place stays.
  // For GAP the walker must have come to T first: a TRK change may lie on the way.
  wire need_walk  = need_log || (rd_gap && trk_none);
  wire lost_gap   = (rd_age || rd_gap) && trk_none;

  // back: a mark of this thread or another one. Threads that are not built have none
  wire [1:0]  src_mark2 = s2_ir[25] ? s2_ir[24:23] : {{(2-TW){1'b0}}, s2_tid};
  wire        no_thread = (NT != 4) && src_mark2[1];
  wire [TW-1:0] src_mark = src_mark2[TW-1:0];
  wire        mark_dead = no_thread || w_mark[75*src_mark + 74];
  wire        lost_back = is_back && mark_dead;

  // Every reason to wait is in this one signal.
  wire must_wait = ahead || (need_walk && !place_gone && !settled) || not_built;
  wire go        = s2_v && (illegal || !must_wait);

  // ---- values
  wire [21:0] age_full = s2_t[25:4] - trk_time;
  wire        age_max  = renew_lost || !w_known[s2_tid] || w_old[s2_tid] || |age_full[21:16];
  wire [15:0] age      = age_max ? 16'hFFFF : age_full[15:0];
  wire [15:0] b        = (has_src && src == R_AGE) ? age : (rd_gap && trk_none) ? 16'hFFFF : s2_b;

  reg [15:0] alu;
  wire [2:0] alu_op = is_decnz ? 3'd2 : fn;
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
  wire [8:0] pc_new = (is_jmp && (truth != s2_ir[23])) ? s2_ir[8:0] : pc1;

  // T. back takes it from the mark in S3, on the same clock as the walker does.
  wire [21:0] now_n   = now + {6'd0, s2_ir[15:0]};
  wire [25:0] t_ahead = s2_t - {now_n, 4'd0};
  wire        keep_t  = !old_e && !behind_e && !t_ahead[25];              // sync: T is the later one
  wire [25:0] t_base  = renew_lost ? {newest[31:10], 4'd0} : s2_t;
  wire [25:0] t_add   = is_adv ? {6'd0, s2_ir[19:0]} : is_advr ? {6'd0, b, s2_bf} : 26'd0;
  wire [25:0] t_new   = !is_sync ? t_base + t_add : keep_t ? s2_t : {now_n, 4'd0};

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

  wire [74:0] j_mark = w_mark[75*s3_src +: 75];
`ifdef HS_TRACE
  wire stall = stall_req;
`else
  wire stall = 1'b0;
`endif
  wire fire = s3_v && !stall
           && !(|start) && !kill[s3_tid]    // see "Start" on top
           && !(s3_back && j_mark[74]);     // the mark died, or was cleared, after S2: look again next turn

  wire        done  = fire && !s3_illegal;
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
      s1_v <= 1'b0; s1_tid <= {TW{1'b0}}; s1_pc <= 9'd0;
      s2_v <= 1'b0; s2_tid <= {TW{1'b0}}; s2_pc <= 9'd0; s2_ir <= 32'd0;
      s2_a <= 16'd0; s2_b <= 16'd0; s2_bf <= 4'd0; s2_t <= 26'd0; s2_flag <= 1'b0;
      s3_v <= 1'b0; s3_tid <= {TW{1'b0}}; s3_pc_new <= 9'd0; s3_t <= 26'd0; s3_r <= 16'd0; s3_wr <= 7'd0;
      s3_move <= 1'b0; s3_renew <= 1'b0; s3_renew_gap <= 1'b0; s3_entry <= 32'd0; s3_pos <= 11'd0;
      s3_mark <= 1'b0; s3_mark_old <= 1'b0; s3_back <= 1'b0; s3_halt <= 1'b0; s3_freeze <= 1'b0;
      s3_illegal <= 1'b0; s3_lost <= 1'b0; s3_sync <= 1'b0; s3_src <= {TW{1'b0}};
    end else begin
      s1_v    <= s0_v && !kill[s0_tid];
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

      s3_v         <= go && !kill[s2_tid];
      s3_tid       <= s2_tid;
      s3_pc_new    <= pc_new;
      s3_t         <= t_new;
      s3_r         <= alu;
      s3_wr        <= is_alu ? (7'd1 << s2_ir[25:23]) : is_decnz ? (7'd1 << R_CNT) : 7'd0;
      s3_move      <= is_adv || is_advr || is_sync || renew_lost;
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
    end

  // ---- the threads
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
        if (fresh) too_old[s3_tid] <= 1'b0;
        if (s3_back) past[s3_tid] <= h_far;                 // if not h_far, the next turn finds out
        else if (s3_sync) past[s3_tid] <= frz;              // T is now or later
        else if (s3_renew) past[s3_tid] <= 1'b0;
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
      wire        mine = done && (s3_tid == ME[TW-1:0]);
      wire        covers, n_ok;         // Y6
      wire [21:0] n_time;
      wire [3:0]  n_wires;
      hs_walker walker (
          .clk(clk), .rst_n(rst_n), .map(map[16*i +: 16]), .trk(trk[4*i +: 4]),
          .no_age(1'b0),                // docs/isa.md makes no exception for marks while frozen. Question Q18
          .now(now), .horizon(horizon), .seq(seq), .wr_valid(wr_valid), .wr_data(wr_data),
          .rd_req(rd_req[i]), .rd_addr(rd_addr[10*i +: 10]), .rd_gnt(rd_gnt[i]), .rd_data(rd_data),
          // Everything built so far reads at the present T, where the walker already goes by itself. Y6: STEP asks for
          // T + advance here, with ask = 1.
          .ask(1'b0), .q(s2_t[25:4]),
          .settled(w_settled[i]), .wires(w_wires[4*i +: 4]), .covers(covers), .n_ok(n_ok), .n_time(n_time),
          .n_wires(n_wires), .over(w_over[i]), .trk_known(w_known[i]), .trk_gap(w_gap[i]), .trk_old(w_old[i]),
          .trk_time(w_trk_time[22*i +: 22]),
          .take(1'b0),                  // Y6: WAIT
          // For a T that moves forward, recentre only sets the walker's target.
          .recentre(mine && s3_move && !s3_renew), .t_new(c_t),
          .renew(start[i] || (mine && s3_renew)), .renew_gap(s3_renew_gap && !any_start), .renew_entry(c_entry),
          .renew_pos(c_pos),
          .mark_set(mine && s3_mark), .mark_clr(start[i]), .mark_t(s3_t), .mark_old(s3_mark_old),
          .jump(mine && s3_back), .j_mark(j_mark), .mark(w_mark[75*i +: 75])
      );
      wire _unused = &{1'b0, covers, n_ok, n_time, n_wires};
    end
  endgenerate

  wire _unused = &{1'b0, t_ahead[24:0], h_age[21], h_age[19:0]};

  // ================================================================== trace, for lockstep. Nothing above depends on it
`ifdef HS_TRACE
  reg [8:0]  t3_pc;
  reg [31:0] t3_ir;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      t3_pc <= 9'd0;  t3_ir <= 32'd0;  tr_valid <= 1'b0;  tr_tid <= 2'd0;  tr_pc <= 9'd0;  tr_ir <= 32'd0;
    end else begin
      t3_pc    <= s2_pc;
      t3_ir    <= s2_ir;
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
