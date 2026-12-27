/*
 * One thread's place in the log: it answers "what were the wires at time T?".
 *
 * It holds the entry the thread stands on (cur) and the one after it (next). By itself it walks forward until cur
 * covers the target time, and it reads the entry after that from the log memory. A new entry that is being written
 * (wr_*) goes straight into next when the walker stands at the end, so a waiting thread does not wait for the memory.
 *
 * The core talks to it in two stages (docs/rtl-notes.md, section 2):
 *   S2 asks: q is the time it wants to read. settled, wires, n_* and mark answer in the same clock. With ask, q becomes
 *      the target, so that the walker goes there even if the instruction has to wait and try again.
 *   S3 commands, at most one of: recentre, renew, jump. take may come alone, with recentre, or with hunt_set.
 *
 * Hunting is how a WAIT gets past entries that do not matter to it. After hunt_set the walker walks on by itself as long
 * as next changes none of the wires in hunt_mask, and stops before the first entry that does, or that is later than the
 * target (the end of the timeout). Without a timeout nothing is compared with a time: the WAIT may last longer than 22
 * bits can tell. recentre, renew and jump end the hunt.
 *
 * Why settled is never a guess. Entries are in order and have no holes. If next is known and later than q, nothing can
 * come in between. If there is no next (the walker is at the end), the log must be complete through q: H >= q. An entry
 * that is on wr_* right now is later than H, so it does not matter that next does not show it yet.
 *
 * Times are 22 bits and wrap. Every comparison subtracts and looks at the sign. This is right while the two are less than
 * 2^21 clocks apart. Entries are at most 2^19 apart, the core stops a thread at 2^19 ahead, and it renews the place of a
 * thread that was more than 2^20 behind.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module hs_walker (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] map,         // pad of each wire. 10 to 15 read 1
    input  wire [3:0]  trk,         // wires whose changes count for AGE, GAP and trk
    input  wire        no_age,      // marks do not grow old: log frozen or replay

    // from hs_log
    input  wire [21:0] now,
    input  wire [21:0] horizon,
    input  wire [10:0] seq,         // entries written. Also the number of the one on wr_data
    input  wire        wr_valid,
    input  wire [31:0] wr_data,
    output wire        rd_req,
    output wire [9:0]  rd_addr,
    input  wire        rd_gnt,      // data is on rd_data in the next clock
    input  wire [31:0] rd_data,

    // S2: questions, answered in the same clock
    input  wire        ask,
    input  wire [21:0] q,
    output wire        settled,     // wires and trk_* below are final for time q
    output wire [3:0]  wires,       // the thread's wires at cur
    output wire        covers,      // no entry in the log after cur and through q, and there will be none (for timeouts)
    output wire        n_ok,        // next is the first entry after the target time. While hunting: next is known
    output wire        at_last,     // cur is the last entry of the log
    output wire [21:0] n_time,
    output wire [3:0]  n_wires,
    output reg         over,        // overtaken: the entry of this place is overwritten. Nothing is settled any more
    output reg         trk_known,   // a TRK change is known
    output reg         trk_gap,     // none is known because a sync renewed the place: reading AGE or GAP is LOST
    output reg         trk_old,     // the last TRK change is more than 65,535 clocks before cur
    output reg  [21:0] trk_time,

    // S3: commands
    input  wire        take,        // WAIT: move to next, which S2 has seen and which is in hunt_mask
    input  wire        hunt_set,    // WAIT: skip what is not in the mask. t_new = the last time that matters
    input  wire        hunt_free,   // there is no such time
    input  wire [3:0]  hunt_mask,
    input  wire        recentre,    // T is now t_new
    input  wire        may_retreat, // it comes from a STEP with trk, so it may lie before cur
    input  wire [21:0] t_new,
    input  wire        renew,       // new place = the entry that S2 saw as the newest. t_new = the thread's new T
    input  wire        renew_gap,   // sync: 1. start and LOST: 0
    input  wire [31:0] renew_entry,
    input  wire [10:0] renew_pos,
    input  wire        mark_set,    // save this place, together with T
    input  wire        mark_clr,    // start: no mark
    input  wire [25:0] mark_t,
    input  wire        mark_old,    // mark_t is more than 2^20 clocks ago. The core knows it even when 22 bits do not
    input  wire        jump,        // back: go to the mark on j_mark, which is this or another walker's mark output
    input  wire [74:0] j_mark,
    output wire [74:0] mark         // {dead, trk_dead, trk_known, trk_gap, trk_old, trk_pos, trk_time, pos, T}
);
  function [3:0] mapped(input [9:0] pins, input [15:0] m);
    reg [15:0] p;
    begin
      p = {6'h3F, pins};
      mapped = {p[m[15:12]], p[m[11:8]], p[m[7:4]], p[m[3:0]]};
    end
  endfunction

  // ------------------------------------------------------------------ state
  reg [21:0] target;
  reg [10:0] pos;                   // number of cur
  reg        cur_v, next_v;
  reg [31:0] cur, next;             // {time, pins}
  reg        get_cur, get_next;     // the data on rd_data in this clock is for cur or next
  reg [10:0] trk_pos;               // entry of the last TRK change
  reg        trk_dead;              // that entry is overwritten
  reg        hunt, h_free;
  reg [3:0]  h_mask;

  reg        m_dead, m_trk_dead, m_known, m_gap, m_old;
  reg [10:0] m_pos, m_trk_pos;
  reg [21:0] m_trk_time;
  reg [25:0] m_t;

  // ------------------------------------------------------------------ is something being overwritten?
  // The writer reaches the memory word of entry p again with entry p + 1024. An equal address is enough: p itself was
  // written before anybody could stand on it.
  wire hit_cur   = wr_valid && seq[9:0] == pos[9:0];
  wire hit_trk   = wr_valid && seq[9:0] == trk_pos[9:0];
  wire hit_m     = wr_valid && seq[9:0] == m_pos[9:0];
  wire hit_m_trk = wr_valid && seq[9:0] == m_trk_pos[9:0];

  // ------------------------------------------------------------------ answers
  wire [10:0] pos1   = pos + 11'd1;
  wire        at_end = (pos1 == seq);

  wire [21:0] next_q   = q - next[31:10];         // negative: next is later than q
  wire [21:0] h_q      = horizon - q;
  wire [21:0] next_tgt = target - next[31:10];

  assign wires   = mapped(cur[9:0], map);
  assign n_wires = mapped(next[9:0], map);
  assign n_time  = next[31:10];
  assign covers  = cur_v && !over && (next_v ? next_q[21] : (at_end && !h_q[21]));
  assign settled = covers;
  assign n_ok    = cur_v && next_v && !over && (hunt || next_tgt[21]);
  assign at_last = cur_v && !next_v && !over && at_end;

  // ------------------------------------------------------------------ moves
  wire matters = |((wires ^ n_wires) & h_mask);
  wire walk    = cur_v && next_v && !over && (hunt ? !matters && (h_free || !next_tgt[21]) : !next_tgt[21]);
  wire advance = walk || take;

  wire [21:0] back_by  = t_new - cur[31:10];
  // T moved to before cur: go back to the TRK entry. Only a STEP with trk can do that. For the others the comparison may
  // be wrong: cur can be the entry from before a jump, or too old for 22 bits when the log is frozen.
  wire        retreat  = recentre && may_retreat && cur_v && back_by[21];
  wire        leave    = jump || renew || retreat;

  wire        trk_change = |((wires ^ n_wires) & trk);
  wire [21:0] trk_dist   = next[31:10] - trk_time;

  // cur first, then next. A read that is on its way is not asked for again.
  wire want_cur  = !cur_v && !get_cur;
  wire want_next = !next_v && !get_next && !at_end;
  // When next moves into cur, the entry after it is asked for in the same clock. That makes 2 clocks per entry, not 3.
  wire [10:0] pos2       = pos + 11'd2;
  wire        want_after = walk && (pos2 != seq);
  assign rd_req  = !over && (want_cur || want_next || want_after);
  assign rd_addr = want_cur ? pos[9:0] : want_after ? pos2[9:0] : pos1[9:0];

  wire j_dead, j_trk_dead, j_known, j_gap, j_old;
  wire [10:0] j_trk_pos, j_pos;
  wire [21:0] j_trk_time;
  wire [25:0] j_t;
  assign {j_dead, j_trk_dead, j_known, j_gap, j_old, j_trk_pos, j_trk_time, j_pos, j_t} = j_mark;

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      target    <= 22'd0;
      pos       <= 11'd0;
      cur_v     <= 1'b0;
      next_v    <= 1'b0;
      cur       <= 32'h0000_03FF;
      next      <= 32'h0000_03FF;
      get_cur   <= 1'b0;
      get_next  <= 1'b0;
      over      <= 1'b1;            // no place yet, so no reads from a thread that never ran
      trk_known <= 1'b0;
      trk_gap   <= 1'b0;
      trk_old   <= 1'b0;
      trk_dead  <= 1'b0;
      trk_time  <= 22'd0;
      trk_pos   <= 11'd0;
      hunt      <= 1'b0;
      h_free    <= 1'b0;
      h_mask    <= 4'd0;
    end else begin
      if (ask) target <= q;

      // A read that was granted for a place we are leaving in this clock is dropped.
      get_cur  <= rd_gnt && want_cur && !leave;
      get_next <= rd_gnt && !want_cur && !leave;
      if (get_cur) begin
        cur   <= rd_data;
        cur_v <= 1'b1;
      end
      if (get_next) begin
        next   <= rd_data;
        next_v <= 1'b1;
      end
      if (wr_valid && at_end && !next_v) begin
        next   <= wr_data;
        next_v <= 1'b1;
      end

      if (advance) begin
        cur <= next;
        pos <= pos1;
        if (wr_valid && seq == pos2) next <= wr_data;    // the entry after next is being written right now
        else next_v <= 1'b0;
        if (trk_change) begin
          trk_time  <= next[31:10];
          trk_pos   <= pos1;
          trk_known <= 1'b1;
          trk_gap   <= 1'b0;
          trk_old   <= 1'b0;
          trk_dead  <= 1'b0;
        end else begin
          // Entries are at most 2^19 apart, so no distance above 65,535 is missed, however long ago it was.
          if (|trk_dist[21:16]) trk_old <= 1'b1;
          if (hit_trk) trk_dead <= 1'b1;
        end
      end else begin
        if (hit_cur) over <= 1'b1;
        if (hit_trk) trk_dead <= 1'b1;
      end

      if (recentre || renew || hunt_set) target <= t_new;
      if (hunt_set) begin
        hunt   <= 1'b1;
        h_free <= hunt_free;
        h_mask <= hunt_mask;
      end else if (recentre || renew || jump) hunt <= 1'b0;
      if (retreat) begin
        pos    <= trk_pos;
        over   <= trk_dead || hit_trk;
        cur_v  <= 1'b0;
        next_v <= 1'b0;
      end
      if (renew) begin
        pos       <= renew_pos;
        cur       <= renew_entry;
        cur_v     <= 1'b1;
        next_v    <= 1'b0;
        over      <= 1'b0;
        trk_known <= 1'b0;
        trk_gap   <= renew_gap;
        trk_old   <= 1'b0;
      end
      if (jump) begin
        target    <= j_t[25:4];
        pos       <= j_pos;
        cur_v     <= 1'b0;
        next_v    <= 1'b0;
        over      <= j_dead;
        trk_known <= j_known;
        trk_gap   <= j_gap;
        trk_old   <= j_old;
        trk_dead  <= j_trk_dead;
        trk_time  <= j_trk_time;
        trk_pos   <= j_trk_pos;
      end
    end

  // Only the sign of these differences is used, or only the top bits.
  wire _unused = &{1'b0, next_q[20:0], h_q[20:0], next_tgt[20:0], back_by[20:0], trk_dist[15:0], j_t[3:0]};

  // ------------------------------------------------------------------ the mark
  // The place it saves is at or before T, because the target never passes the thread's T. back walks on from there.
  // Its age is compared on every clock and kept: later the 22-bit difference would wrap and look young again.
  wire [21:0] m_age = now - m_t[25:4];
  wire        m_aged = !no_age && !m_age[21] && m_age[20] && |m_age[19:0];     // more than 2^20

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      m_dead     <= 1'b1;
      m_trk_dead <= 1'b0;
      m_known    <= 1'b0;
      m_gap      <= 1'b0;
      m_old      <= 1'b0;
      m_pos      <= 11'd0;
      m_trk_pos  <= 11'd0;
      m_trk_time <= 22'd0;
      m_t        <= 26'd0;
    end else if (mark_clr) begin
      m_dead <= 1'b1;
      m_t    <= 26'd0;
    end else if (mark_set) begin
      m_dead     <= over || hit_cur || mark_old;
      m_trk_dead <= trk_dead || hit_trk;
      m_known    <= trk_known;
      m_gap      <= trk_gap;
      m_old      <= trk_old;
      m_pos      <= pos;
      m_trk_pos  <= trk_pos;
      m_trk_time <= trk_time;
      m_t        <= mark_t;
    end else begin
      if (hit_m || m_aged) m_dead <= 1'b1;
      if (hit_m_trk) m_trk_dead <= 1'b1;
    end

  // hit_m in here: whoever jumps on the very clock in which the entry is overwritten must know it.
  assign mark = {m_dead || hit_m, m_trk_dead || hit_m_trk, m_known, m_gap, m_old, m_trk_pos, m_trk_time, m_pos, m_t};
endmodule
