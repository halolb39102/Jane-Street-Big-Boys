// Four hs_walker with hs_log and its memory, against the true history of the pads. A stand-in for the core asks and
// commands with the timing of the real one: thread i is in S2 when NOW[1:0] = i + 2, and in S3 one clock later.
//
// The truth is made from the pads, not from anything inside the design. Times and entry numbers here never wrap.
// Built with Verilator, because a million clocks take seconds. +part picks the traffic: 0 to 3 busy, 4 sparse (marks grow
// old, idle entries), 5 overwriting, 6 one jump after another while the log port is nearly always taken by the writer.
`timescale 1ns/1ps
`default_nettype none
module tb_walker;
  bit clk = 0, rst_n = 0;
  bit [9:0] pads = 10'h155;
  wire [21:0] now, horizon;
  wire logdrop, wr_valid, mem_en, mem_we;
  wire [10:0] seq;
  wire [31:0] wr_data, newest, mem_din, dout;
  wire [3:0] rd_req, rd_gnt, rd_valid;
  wire [39:0] rd_addr;
  wire [9:0] mem_addr;
  hs_log log (.clk, .rst_n, .pads, .watch(10'h3FF), .freeze(1'b0), .now, .horizon, .logdrop, .wr_valid, .seq, .wr_data,
              .newest, .rd_req, .rd_addr, .rd_gnt, .rd_valid, .mem_en, .mem_we, .mem_addr, .mem_din, .h_req(1'b0), .h_we(1'b0), .h_addr(10'd0), .h_din(32'd0), .h_gnt());
  hs_log_mem #(.SRAM(0)) mem (.clk, .en(mem_en), .we(mem_we), .addr(mem_addr), .din(mem_din), .dout);

  // per thread
  bit [15:0] map [4];
  bit [3:0]  trk [4];
  bit        ask [4], take [4], recentre [4], renew [4], mark_set [4], jump [4], mark_clr[4];
  bit        renew_gap;
  bit [21:0] q [4], t_new;
  bit [31:0] renew_entry;
  bit [10:0] renew_pos;
  bit [25:0] mark_t;
  bit [1:0]  jfrom;
  wire       settled [4], covers [4], n_ok [4], over [4], trk_known [4], trk_gap [4], trk_old [4];
  wire [3:0] wires [4], n_wires [4];
  wire [21:0] n_time [4], trk_time [4];
  wire [74:0] mk [4];
  generate for (genvar g = 0; g < 4; g++) begin : w
    hs_walker u (.clk, .rst_n, .map(map[g]), .trk(trk[g]), .no_age(1'b0), .now, .horizon, .seq, .wr_valid, .wr_data,
      .rd_req(rd_req[g]), .rd_addr(rd_addr[10*g +: 10]), .rd_gnt(rd_gnt[g]), .rd_data(dout),
      .ask(ask[g]), .q(q[g]), .settled(settled[g]), .wires(wires[g]), .covers(covers[g]), .n_ok(n_ok[g]), .n_time(n_time[g]),
      .n_wires(n_wires[g]), .over(over[g]), .trk_known(trk_known[g]), .trk_gap(trk_gap[g]), .trk_old(trk_old[g]),
      .trk_time(trk_time[g]), .take(take[g]), .at_last(), .hunt_set(1'b0), .hunt_free(1'b0),
      .hunt_mask(4'd0), .may_retreat(1'b1), .recentre(recentre[g]), .t_new, .renew(renew[g]), .renew_gap, .renew_entry,
      .renew_pos, .mark_set(mark_set[g]), .mark_clr(mark_clr[g]), .mark_t, .mark_old(1'b0), .jump(jump[g]), .j_mark(mk[jfrom]), .mark(mk[g]));
  end endgenerate

  int part = 0;
  int nwr0;                        // entries written before this clock
  bit marked_now [4];              // S3 of this clock sets or clears this thread's mark
  bit must_renew [4];              // T is too old for the core's rule: the next sync renews the place

  // ---------------------------------------------------------------- truth
  localparam N = 1 << 22;
  bit [9:0] tp [N];
  longint   tt [N];
  int       ntrue = 0, nwr = 0;
  longint   cyc = 0, lastt = 0;
  bit [9:0] p1, p2, lastp;
  int       warm = 0;
  function automatic void ref_edge();
    if (warm >= 2 && (ntrue == 0 || p2 != lastp || cyc - 2 - lastt == 524288)) begin
      tp[ntrue] = p2; tt[ntrue] = cyc - 2; ntrue++; lastp = p2; lastt = cyc - 2;
    end
    if (warm < 2) warm++;
    p2 = p1; p1 = pads;
  endfunction
  function automatic bit [3:0] mapped(bit [9:0] p, int i);
    bit [15:0] x = {6'h3F, p};
    for (int k = 0; k < 4; k++) mapped[k] = x[map[i][4*k +: 4]];
  endfunction
  function automatic int entry_at(longint t, int hint);     // last entry with time <= t
    int x = hint;
    while (x + 1 < ntrue && tt[x+1] <= t) x++;
    while (x > 0 && tt[x] > t) x--;
    return x;
  endfunction

  // ---------------------------------------------------------------- threads of the stand-in
  typedef enum {SAMPLE, DRIVE, WAITX, MARK, BACK, SYNC, SLEEP} op_t;
  op_t    op [4];
  longint T [4], adv [4], tmo [4], began [4], tried [4];
  bit     trkstep [4], scanning [4];
  // idx: the entry that covers T. TRK changes after entry base count for this thread. The last one up to base is inh, or
  // -1. After back to another thread's mark, inh was found with the other thread's wires.
  int     idx [4], base [4], inh [4], per [4], from [4];
  bit     gapstate [4];
  bit [3:0] wmask [4];
  longint mT [4], mwhen [4]; int mbase [4], minh [4], midx [4]; bit mset [4], mgap [4];
  int     sleep [4];
  bit     pend3 [4];                             // S3 action, filled in S2
  typedef enum {S3_NONE, S3_T, S3_TAKE, S3_RECENTRE, S3_RENEW, S3_JUMP, S3_MARK} s3_t;
  s3_t    s3;  int s3i;  longint s3t; bit s3gap; bit [31:0] s3e; bit [10:0] s3p; int s3from;
  bit     s3clr;

  int errors = 0;
  longint n_samp, n_first, n_future, n_mark, n_back, n_backother, n_backdead, n_lost, n_event, n_tmo, n_recentre, n_retreat,
          n_agedmark, n_overmark, n_wrap, n_far, n_age, n_ageold, n_ageunk, n_skip, n_reads, n_sync, n_take, maxlate, early, maxearly, n_never,
          n_bypass, n_idle, n_walk;
  int     cur_i;
  function automatic void fail(string s);
    errors++;
    if (errors < 15) $display("period %0d thread %0d op %s T %0d: %s", cyc, cur_i, op[cur_i].name(), T[cur_i], s);
  endfunction

  function automatic int rnd(int n); return int'($urandom_range(n - 1)); endfunction

  function automatic void pick(int i);
    int r = rnd(100);
    began[i] = cyc; tried[i] = 0; scanning[i] = 0; trkstep[i] = 0;
    if (part == 4 && rnd(4) == 0) r = 97;                     // sparse: sleep a lot
    if (part == 6 && mset[i] && rnd(3) != 0) r = 80 + rnd(10);  // back, and sometimes sync, right after another one
    if (part == 6 && rnd(8) == 0) r = 72;                       // fresh marks
    if (r < 40) begin
      op[i] = SAMPLE; r = rnd(20);
      adv[i] = r < 14 ? rnd(60) : r < 19 ? rnd(600) : rnd(20000);
      trkstep[i] = rnd(3) == 0; per[i] = 16 * (4 + rnd(rnd(2) ? 60 : 2000)) + rnd(16);
    end else if (r < 48) begin op[i] = DRIVE; adv[i] = rnd(300); end
    else if (r < 72) begin
      op[i] = WAITX; wmask[i] = 4'(1 + rnd(15)); tmo[i] = rnd(3) == 0 ? 0 : 1 + rnd(rnd(2) ? 40 : 4000);
    end
    else if (r < 80) op[i] = MARK;
    else if (r < 88) begin op[i] = BACK; from[i] = rnd(3) == 0 ? rnd(4) : i; end
    else if (r < 92) begin op[i] = SYNC; adv[i] = rnd(rnd(20) == 0 ? 60000 : 200); end
    else begin
      op[i] = SLEEP;
      sleep[i] = part == 4 ? rnd(60000) : rnd(part == 5 ? 6000 : 2000);
    end
  endfunction

  // last TRK change up to entry x, or -1
  function automatic int find_trk(int i, int x, int b, int older);
    for (int k = x; k > b && k > 0; k--)
      if (((mapped(tp[k], i) ^ mapped(tp[k-1], i)) & trk[i]) != 0) return k;
    return older;
  endfunction
  function automatic int last_trk(int i, int x); return find_trk(i, x, base[i], inh[i]); endfunction

  // everything the walker says about time t, against the truth
  function automatic void check_at(int i, longint t);
    int x, k; longint age;
    x = entry_at(t, idx[i]);
    if (t > cyc - 4) fail("settled for a time after the horizon");
    if (wires[i] !== mapped(tp[x], i)) fail("wrong wires");
    if (t[21:0] < tt[x][21:0]) n_wrap++;
    k = last_trk(i, x);
    if (trk_known[i] !== (k >= 0)) fail($sformatf("trk_known %b, k %0d base %0d inh %0d x %0d", trk_known[i], k, base[i], inh[i], x));
    if (k < 0 && trk_gap[i] !== gapstate[i]) fail("trk_gap");
    if (k >= 0) begin
      age = t - tt[k];
      if (!trk_old[i] && 22'(t - trk_time[i]) !== 22'(age)) fail("trk_time");
      if (trk_old[i] && age <= 65535) fail("trk_old too early");
      if (!trk_old[i] && tt[x] - tt[k] > 65535) fail("trk_old missing");
      n_age++; if (trk_old[i]) n_ageold++;
    end else n_ageunk++;
    idx[i] = x;
  endfunction

  function automatic void lost(int i);      // LOST by an instruction that needs the place
    int gone;
    gone = nwr - 1024;             // entries below this number are overwritten (the one written now included)
    // The place may stand a few entries behind the one that covers T, so LOST may come early. Say how much.
    early = idx[i] - gone;
    if (early > maxearly) maxearly = early;
    n_lost++;
    s3 = S3_RENEW; s3i = i; s3gap = 0; s3e = newest; s3p = seq - 11'd1;
    T[i] = tt[nwr0-1]; s3t = T[i]; idx[i] = nwr0 - 1; base[i] = nwr0 - 1; inh[i] = -1; gapstate[i] = 0;
    if (newest !== {T[i][21:0], tp[nwr0-1]}) fail("newest");
  endfunction

  function automatic void s2(int i);
    longint t2, nt; int x, k; bit fin; bit [3:0] ch;
    fin = 0;
    cur_i = i;
    case (op[i])
      SLEEP: begin sleep[i] -= 4; if (sleep[i] <= 0) fin = 1; end
      DRIVE: begin T[i] += adv[i]; s3 = S3_NONE; fin = 1; end
      SYNC: begin
        n_sync++;
        if (over[i] || must_renew[i]) begin
          must_renew[i] = 0;
          s3 = S3_RENEW; s3i = i; s3gap = 1; s3e = newest; s3p = seq - 11'd1;
          idx[i] = nwr0 - 1; base[i] = nwr0 - 1; inh[i] = -1; gapstate[i] = 1;
          T[i] = (T[i] > cyc + adv[i]) ? T[i] : cyc + adv[i];
        end else begin
          if (cyc + adv[i] > T[i]) T[i] = cyc + adv[i];
          s3 = S3_T;                              // the target follows T by ask, see drive_s2
          s3i = i;
        end
        s3t = T[i];
        fin = 1;
      end
      MARK: begin
        s3 = S3_MARK; s3i = i; s3t = T[i];
        mT[i] = T[i]; mwhen[i] = cyc; mbase[i] = base[i]; minh[i] = inh[i]; midx[i] = idx[i]; mset[i] = 1; mgap[i] = gapstate[i]; n_mark++; fin = 1;
      end
      BACK: begin
        x = from[i];
        // The thread before this one is in S3 now. If it sets its mark in this clock, S2 still shows the old one. That is a
        // race that breaks the promise (docs/isa.md, back n), so it has no right answer: try again in the next turn.
        if (marked_now[x] && x != i) return;
        if (mk[x][74]) begin
          n_backdead++;
          if (!mset[x]) n_never++;
          else if (cyc - mT[x] > 1048576) n_agedmark++;
          else n_overmark++;
          // A mark may die early only because its entry, or an entry shortly before, is overwritten.
          if (mset[x] && cyc - mT[x] <= 1048576 && nwr <= 1024) fail($sformatf("mark of thread %0d is dead for no reason. Mark T %0d, saved in %0d", x, mT[x], mwhen[x]));
        end else begin
          if (!mset[x]) fail("a mark that was never set");
          if (cyc - mT[x] > 1048576 + 4) fail("mark too old, but alive");
          s3 = S3_JUMP; s3i = i; s3from = x;
          T[i] = mT[x]; gapstate[i] = mgap[x];
          if (x == i) begin base[i] = mbase[x]; inh[i] = minh[x]; end
          else begin                              // the place in the mark, as a full entry number
            base[i] = nwr0 - 1 - int'(11'(seq - 11'd1 - mk[x][36:26]));
            inh[i] = find_trk(x, base[i], mbase[x], minh[x]);
          end
          idx[i] = entry_at(T[i], midx[x]);
          n_back++; if (x != i) n_backother++;
          if (T[i][21:0] !== mk[x][25:4]) fail("time of the mark");
        end
        fin = 1;
      end
      SAMPLE: begin
        nt = T[i] + adv[i];
        if (over[i]) begin lost(i); fin = 1; end
        else if (settled[i]) begin
          n_samp++; if (tried[i] == 0) n_first++;
          if (adv[i] > 2000) n_far++;
          check_at(i, nt);
          T[i] = nt;
          if (trkstep[i]) begin                   // re-centre, as in docs/isa.md, but only if the AGE is below PER
            k = last_trk(i, idx[i]);
            if (k >= 0 && (nt - tt[k]) * 16 < per[i]) begin
              t2 = tt[k] + per[i] / 32;
              n_recentre++; if (t2 < tt[idx[i]]) n_retreat++;
              s3 = S3_RECENTRE; s3i = i; s3t = t2;
              T[i] = t2;
              // A retreat to an inherited TRK entry: from there on, this thread's own TRK wires count.
              if (t2 < tt[idx[i]] && k <= base[i]) begin base[i] = k; inh[i] = k; end
              idx[i] = entry_at(t2, idx[i]);
            end
          end
          fin = 1;
        end else begin
          if (nt > cyc) n_future++;
          tried[i]++;
        end
      end
      WAITX: begin
        if (over[i]) begin lost(i); fin = 1; end
        else if (n_ok[i]) begin
          // It must be exactly the entry after the one we stand on
          if (!scanning[i]) begin idx[i] = entry_at(T[i], idx[i]); scanning[i] = 1; end
          x = idx[i] + 1;
          if (x >= ntrue || n_time[i] !== 22'(tt[x])) fail("wrong next entry");
          if (n_wires[i] !== mapped(tp[x], i) || wires[i] !== mapped(tp[x-1], i)) fail("wrong wires around next");
          if (tt[x] > cyc - 4) fail("next is after the horizon");
          if (tmo[i] != 0 && tt[x] > T[i] + tmo[i]) begin
            if (!covers[i]) fail("covers does not see that next is late");
            T[i] += tmo[i]; n_tmo++; s3 = S3_RECENTRE; s3i = i; s3t = T[i]; fin = 1;  // only moves the target here
          end else begin
            s3 = S3_TAKE; s3i = i; n_take++;
            idx[i] = x;
            ch = mapped(tp[x], i) ^ mapped(tp[x-1], i);
            if ((ch & wmask[i]) != 0) begin
              k = last_trk(i, x - 1);
              if (trk_known[i] !== (k >= 0)) fail("trk_known before the event");
              if (k >= 0 && !trk_old[i] && trk_time[i] !== 22'(tt[k])) fail("trk_time before the event");
              if (k >= 0 && !trk_old[i] && tt[x-1] - tt[k] > 65535) fail("trk_old before the event");
              T[i] = tt[x]; n_event++; fin = 1;
            end else n_skip++;
          end
        end else if (tmo[i] != 0 && covers[i]) begin
          x = entry_at(T[i] + tmo[i], idx[i]);
          if (scanning[i] ? x != idx[i] : tt[x] > T[i]) fail("timeout, but there was an entry before");
          if (T[i] + tmo[i] > cyc - 4) fail("timeout before the horizon");
          T[i] += tmo[i]; n_tmo++; s3 = S3_RECENTRE; s3i = i; s3t = T[i]; fin = 1; idx[i] = x;
        end else if (cyc - began[i] > 3000 && horizon - 22'(T[i]) < 22'h200000) begin
          fin = 1;                                // nothing happens on these wires. Give up like a stop and a start would
          s3 = S3_RENEW; s3i = i; s3gap = 0; s3e = newest; s3p = seq - 11'd1;
          T[i] = cyc + 16; s3t = T[i]; idx[i] = nwr0 - 1; base[i] = nwr0 - 1; inh[i] = -1; gapstate[i] = 0;
        end
      end
      default: ;
    endcase
    if (!fin && op[i] != SLEEP && cyc - began[i] > 90000 && T[i] + adv[i] < cyc - 90000) begin
      fail("hangs"); fin = 1;
    end
    if (cyc - began[i] > maxlate && op[i] == SAMPLE && fin && T[i] < began[i]) maxlate = cyc - began[i];
    if (fin) begin
      pick(i);
      // stay within what the core allows: at most 2^19 ahead. A thread more than 2^20 behind is renewed by the core.
      if (T[i] > cyc + 100000) begin op[i] = SLEEP; sleep[i] = 40000; end
      if (cyc - T[i] > 900000) begin op[i] = SYNC; adv[i] = 20; must_renew[i] = 1; end
    end
  endfunction

  // ---------------------------------------------------------------- pads
  int mode = 0, left = 0;
  function automatic void drive_pads();
    if (left == 0) begin
      case (part)
        4: begin mode = 6; left = 100000; if (rnd(6) == 0) begin mode = 2; left = 3000; end end
        6: begin mode = rnd(4) == 0 ? 0 : 7; left = 20 + rnd(300); end
        5: begin mode = rnd(3) == 0 ? 1 : 0; left = mode == 1 ? 1 + rnd(1500) : 1000; end
        default: begin mode = rnd(6); left = mode == 1 ? 200 : 100 + rnd(2000); end
      endcase
    end
    left--;
    case (mode)
      0: if (rnd(10) == 0) pads[rnd(10)] ^= 1;
      1: pads[rnd(10)] ^= 1;                             // every clock
      2: if (rnd(40) == 0) pads[rnd(10)] ^= 1;
      3: if (rnd(100) == 0) pads = 10'($urandom);
      4: if (left % 6 == 0) pads[rnd(4)] ^= 1;
      5: if (rnd(500) == 0) pads[rnd(10)] ^= 1;
      6: if (rnd(400000) == 0) pads[rnd(10)] ^= 1;       // almost silent: idle entries, old marks
      7: if (rnd(8) != 0) pads[rnd(10)] ^= 1;            // 7 of 8 clocks
      default: ;
    endcase
  endfunction

  function automatic void new_maps();
    for (int i = 0; i < 4; i++) begin
      for (int k = 0; k < 4; k++) map[i][4*k +: 4] = 4'(rnd(8) == 0 ? 10 + rnd(6) : rnd(10));
      trk[i] = 4'(1 + rnd(15));
    end
  endfunction

  longint clocks, start_cyc;
  int     sel, epoch;
  initial begin
    void'($value$plusargs("part=%d", part));
    clocks = part == 4 ? 20000000 : 5000000;
    new_maps();
    for (int i = 0; i < 4; i++) begin op[i] = SLEEP; sleep[i] = 40; T[i] = 0; end
    repeat (3) begin #5 clk = 1; #5 clk = 0; end
    rst_n = 1;
    start_cyc = 64'd4194304 - 300000;
    cyc = start_cyc; log.now = start_cyc[21:0]; log.horizon = start_cyc[21:0] - 22'd4;
    s3 = S3_NONE;
    while (cyc < start_cyc + clocks && errors < 100) begin
      // clk is low. Commands of the S3 thread, decided one clock ago
      for (int i = 0; i < 4; i++) begin ask[i]=0; take[i]=0; recentre[i]=0; renew[i]=0; mark_set[i]=0; jump[i]=0; mark_clr[i]=0; end
      t_new = s3t[21:0]; renew_gap = s3gap; renew_entry = s3e; renew_pos = s3p; mark_t = {s3t[21:0], 4'h5};
      jfrom = s3from[1:0];
      case (s3)
        S3_TAKE: take[s3i] = 1;
        S3_RECENTRE: recentre[s3i] = 1;
        S3_RENEW: begin renew[s3i] = 1; mark_clr[s3i] = s3clr; end
        S3_JUMP: jump[s3i] = 1;
        S3_MARK: mark_set[s3i] = 1;
        default: ;
      endcase
      for (int i = 0; i < 4; i++) marked_now[i] = mark_set[i] || mark_clr[i];
      s3 = S3_NONE; s3clr = 0;
      // the S2 thread asks
      sel = (int'(cyc[1:0]) + 2) % 4;
      cur_i = sel;
      for (int i = 0; i < 4; i++) q[i] = 22'($urandom);     // nobody may look at q of a thread that is not in S2
      if (cyc < start_cyc + 40) op[sel] = SLEEP;
      case (op[sel])
        SAMPLE, DRIVE: begin q[sel] = 22'(T[sel] + adv[sel]); ask[sel] = 1; end
        WAITX: q[sel] = 22'(T[sel] + tmo[sel]);             // no ask: the target stays at T
        SYNC: begin q[sel] = 22'(T[sel] > cyc + adv[sel] ? T[sel] : cyc + adv[sel]); ask[sel] = 1; end
        default: ;
      endcase
      #1;
      if (now !== cyc[21:0]) fail("bench: now");
      nwr0 = nwr;
      if (wr_valid) nwr++;
      if (rd_gnt != 0) n_reads++;
      if (cyc == start_cyc + 40 + ((sel * 1) % 4) || (cyc > start_cyc + 40 && cyc < start_cyc + 48 && base[sel] == 0)
          || (cyc > start_cyc + 100 && (cyc - start_cyc) % 50000 < 4)) begin
        // start (again) with other pads. The maps change only here
        if (cyc > start_cyc + 100 && (cyc - start_cyc) % 50000 < 4 && (part != 4 || (cyc - start_cyc) % 3000000 < 4)) begin
          for (int k = 0; k < 4; k++) map[sel][4*k +: 4] = 4'(rnd(8) == 0 ? 10 + rnd(6) : rnd(10));
          trk[sel] = 4'(1 + rnd(15)); epoch++;
          s3clr = 1; mset[sel] = 0;
          // Marks of this thread are gone, and marks taken from others were made with other maps: only use own marks now
          s3 = S3_RENEW; s3i = sel; s3gap = 0; s3e = newest; s3p = seq - 11'd1;
          T[sel] = cyc + 16; s3t = T[sel]; idx[sel] = nwr0 - 1; base[sel] = nwr0 - 1; inh[sel] = -1; gapstate[sel] = 0;
          pick(sel);
        end else if (cyc < start_cyc + 48) begin       // the first start of all
          s3clr = 1;
          s3 = S3_RENEW; s3i = sel; s3gap = 0; s3e = newest; s3p = seq - 11'd1;
          T[sel] = cyc + 16; s3t = T[sel]; idx[sel] = nwr0 - 1; base[sel] = nwr0 - 1; inh[sel] = -1; gapstate[sel] = 0;
          pick(sel);
        end else s2(sel);
      end else if (cyc >= start_cyc + 40) s2(sel);
      ref_edge();
      #4 clk = 1; #1;
      drive_pads();
      cyc++;
      #4 clk = 0;
    end
    $display("walker part %0d: %0d clocks, %0d entries, %0d reads. starts %0d", part, cyc - start_cyc, nwr, n_reads, epoch);
    $display("  samples %0d: on the first try %0d, asked for the future %0d, steps over 2000 clocks %0d, T wrapped and entry not %0d",
             n_samp, n_first, n_future, n_far, n_wrap);
    $display("  AGE checked %0d, above 65535 %0d, unknown %0d", n_age, n_ageold, n_ageunk);
    $display("  re-centred %0d, of these back over an entry %0d. sync %0d, mark %0d", n_recentre, n_retreat, n_sync, n_mark);
    $display("  back %0d, to another thread %0d. refused %0d: never set %0d, too old %0d, overwritten %0d",
             n_back, n_backother, n_backdead, n_never, n_agedmark, n_overmark);
    $display("  WAIT: events %0d, timeouts %0d, entries of other wires skipped %0d", n_event, n_tmo, n_skip);
    $display("  LOST %0d, at most %0d entries early. Longest wait for a time already past: %0d clocks", n_lost, maxearly, maxlate);
    if (n_first == 0 || n_future == 0 || n_far == 0 || n_recentre == 0 || n_back == 0 || n_backother == 0 || n_never == 0
        || n_event == 0 || n_tmo == 0 || n_skip == 0 || n_ageunk == 0 || n_sync == 0) fail("a case was never seen");
    if (part != 4 && part != 6 && (n_retreat == 0 || n_lost == 0 || n_overmark == 0)) fail("no overwriting or no retreat");
    if (part == 4 && (n_agedmark == 0 || n_ageold == 0 || n_wrap == 0)) fail("no old mark, no old AGE or no wrap");
    if (errors == 0) $display("PASS tb_walker"); else $display("FAIL tb_walker: %0d errors", errors);
    $finish;
  end
endmodule
