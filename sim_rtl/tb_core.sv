// hs_core with hs_log and both memories. gen_core.py makes the programs and the traces they must give.
//   +part=0..3  every fourth case file: each thread alone, all together, and together with random stall_req
//   +part=4     every kind of legal and illegal word
//   +part=5     start, stop, restart at every phase, marks, overtaken places, the limit of 2^19 ahead
//   +part=6     threads that sleep for 1 to 5 million clocks, and a frozen log
// Times and entry numbers in here never wrap. Built with Verilator. NT = 2 runs parts 0 to 4.
`timescale 1ns/1ps
`default_nettype none
module tb_core;
  parameter NT = 4;
  bit clk = 0, rst_n = 0;
  bit [9:0] pads = '1;
  bit freeze = 0, stall_req = 0;
  bit [NT-1:0] start = 0, stop = 0, lost_st = 0, in_empty = '1;
  bit [9*NT-1:0] start_pc = 0;
  bit [16*NT-1:0] map = 0;
  bit [4*NT-1:0] trk = 0;
  wire [21:0] now, horizon;
  wire logdrop, wr_valid, mem_en, mem_we, pm_en, set_freeze;
  wire [10:0] seq;
  wire [31:0] wr_data, newest, mem_din, dout, pm_dout;
  wire [NT-1:0] rd_req, rd_gnt, rd_valid, running, set_lost, set_illegal;
  wire [10*NT-1:0] rd_addr;
  wire [9:0] mem_addr;
  wire [8:0] pm_addr;
  wire tr_valid, tr_to, tr_lin, tr_mis;
  wire [1:0] tr_tid;  wire [8:0] tr_pc;  wire [31:0] tr_ir;  wire [25:0] tr_T;
  wire [15:0] tr_X, tr_Y, tr_OSR, tr_ISR, tr_CRC;  wire [7:0] tr_CNT;  wire [19:0] tr_PER;  wire [3:0] tr_ev;
  hs_log #(.NT(NT)) log (.clk, .rst_n, .pads, .watch(10'h3FF), .freeze, .now, .horizon, .logdrop, .wr_valid, .seq, .wr_data,
    .newest, .rd_req, .rd_addr, .rd_gnt, .rd_valid, .mem_en, .mem_we, .mem_addr, .mem_din);
  hs_log_mem #(.SRAM(0)) mem (.clk, .en(mem_en), .we(mem_we), .addr(mem_addr), .din(mem_din), .dout);
  hs_prog_mem #(.SRAM(0)) prog (.clk, .en(pm_en), .we(1'b0), .addr(pm_addr), .din(32'd0), .dout(pm_dout));
  hs_core #(.NT(NT)) core (.clk, .rst_n, .now, .horizon, .frozen(freeze), .seq, .newest, .wr_valid, .wr_data, .rd_req,
    .rd_addr, .rd_gnt, .rd_data(dout), .pm_en, .pm_addr, .pm_dout, .start, .stop, .start_pc, .map, .trk, .lost_st, .in_empty,
    .running, .set_lost, .set_illegal, .set_freeze, .stall_req, .tr_valid, .tr_tid, .tr_pc, .tr_ir, .tr_T, .tr_X, .tr_Y,
    .tr_OSR, .tr_ISR, .tr_CRC, .tr_CNT, .tr_PER, .tr_to, .tr_lin, .tr_mis, .tr_ev);

  int errors = 0;
  string what = "";
  longint cyc = 0, total = 0;
  function automatic void fail(string s);
    errors++; if (errors < 20) $display("%s, period %0d: %s", what, cyc, s);
  endfunction
  function automatic int rnd(int n); return int'($urandom_range(n - 1)); endfunction

  // ---------------------------------------------------------------- the trace, and T without wrapping
  typedef struct { bit [8:0] pc; bit [31:0] ir; bit [25:0] T; bit [15:0] X, Y, OSR, ISR, CRC; bit [7:0] CNT; bit [19:0] PER;
                   bit [6:0] fl; longint at; } rec_t;
  rec_t   tr [4][$];
  longint Tw [4];                  // the thread's T in whole clocks
  bit     oldw [4], live [4];      // what "too old" must be
  int     nlost [4], nill [4];
  bit     was_stalled;
  longint n_ahead, n_old, n_behind, n_turn;
  int     stallp = 0;              // percent of clocks with stall_req
  // pads: played from a list, or toggled
  longint wt [$]; bit [9:0] wp [$]; int wi;
  int     toggle = 0;              // > 0: P0 changes every so many clocks
  longint chg [$];                 // times of the changes of P0

  // Is T, seen from this turn, where the core believes it is? Runs in S2 of every turn, in every test.
  function automatic void check_turn();
    int i = int'(core.s2_tid);
    longint d = cyc - Tw[i];
    if (!core.s2_v || !live[i]) return;
    n_turn++;
    if (d > 1048576 && !freeze) oldw[i] = 1;
    if (core.old_e !== oldw[i]) fail($sformatf("thread %0d: too old is %b, T is %0d behind", i, core.old_e, d));
    if (d < 4194304 && core.behind_e !== (d > 1048576)) fail($sformatf("thread %0d: behind is %b, T is %0d behind", i, core.behind_e, d));
    if (d < 4194304 && core.ahead !== (-d > 524288)) fail($sformatf("thread %0d: ahead is %b, T is %0d behind", i, core.ahead, d));
    n_ahead += longint'(core.ahead); n_old += longint'(oldw[i]); n_behind += longint'(d > 1048576);
  endfunction

  bit wait_new [4];
  function automatic void see();   // clk is low: look at the outputs of this period
    rec_t r; int i; longint near;
    if (tr_valid) begin
      i = int'(tr_tid);
      if (was_stalled) fail("an instruction finished during stall_req");
      if (!live[i]) fail($sformatf("thread %0d finished something, but does not run", i));
      r = '{tr_pc, tr_ir, tr_T, tr_X, tr_Y, tr_OSR, tr_ISR, tr_CRC, tr_CNT, tr_PER, {tr_to, tr_lin, tr_mis, tr_ev}, cyc};
      tr[i].push_back(r);
      // sync and a renewed place bring T next to now. Everything else moves it from where it was.
      near = (tr_ir[31:26] == 6'b100_100 || wait_new[i]) ? cyc : Tw[i];
      Tw[i] = near + longint'($signed(tr_T[25:4] - near[21:0]));
      if (wait_new[i]) oldw[i] = 0;
      if (tr_ir[31:26] == 6'b110_000) case (tr_ir[25:22])     // nop with a message for the bench, see gen_core.py
        1: core.isr[i[$clog2(NT)-1:0]]    = tr_ir[15:0];
        2: core.gap[i[$clog2(NT)-1:0]]    = tr_ir[15:0];
        3: core.f_to[i[$clog2(NT)-1:0]]   = tr_ir[0];
        4: core.f_lin[i[$clog2(NT)-1:0]]  = tr_ir[0];
        5: core.f_mis[i[$clog2(NT)-1:0]]  = tr_ir[0];
        6: core.f_ev[i[$clog2(NT)-1:0]]   = tr_ir[3:0];
        7: {core.f_runv[i[$clog2(NT)-1:0]], core.f_run[i[$clog2(NT)-1:0]]} = tr_ir[3:0];
        8: in_empty[i[$clog2(NT)-1:0]] = tr_ir[0];
        9: lost_st[i[$clog2(NT)-1:0]] = tr_ir[0];
        default: ;
      endcase
    end
    for (int k = 0; k < NT; k++) begin
      wait_new[k] = core.done && int'(core.s3_tid) == k && (core.s3_renew || core.s3_back);
      if (set_lost[k]) begin nlost[k]++; end
      if (set_illegal[k]) nill[k]++;
    end
    check_turn();
  endfunction

  bit [NT-1:0] lost_d;
  task automatic tick();                     // one clock. Inputs are set while clk is low
    if (wi < wt.size() && wt[wi] == cyc) begin pads = wp[wi]; wi++; end
    if (toggle > 0 && cyc % toggle == 0) begin pads[0] ^= 1; chg.push_back(cyc); end
    stall_req = (stallp > 0) && rnd(100) < stallp;
    #1;
    if (now !== cyc[21:0]) fail("bench: now");
    see();
    was_stalled = stall_req; lost_d = set_lost;
    for (int k = 0; k < NT; k++) begin
      if (stop[k]) live[k] = 0;
      if (start[k]) begin live[k] = 1; Tw[k] = cyc + 16; oldw[k] = 0; tr[k].delete(); nlost[k] = 0; nill[k] = 0; end
    end
    #4 clk = 1; #1;
    lost_st |= lost_d; start = 0; stop = 0; cyc++; total++;
    #4 clk = 0;
  endtask
  task automatic ticks(int n); repeat (n) tick(); endtask

  task automatic reset(longint t0);
    rst_n = 0; start = 0; stop = 0; freeze = 0; in_empty = '1; lost_st = 0; toggle = 0; chg.delete();
    repeat (2) begin #5 clk = 1; #5 clk = 0; end
    for (int k = 0; k < 4; k++) begin tr[k].delete(); live[k] = 0; wait_new[k] = 0; oldw[k] = 0; nlost[k] = 0; nill[k] = 0; end
    was_stalled = 0; wi = 0;
    rst_n = 1; cyc = t0; log.now = t0[21:0]; log.horizon = t0[21:0] - 22'd4;
  endtask
  task automatic go(int i, int pc); start[i[$clog2(NT)-1:0]] = 1; start_pc[9*i +: 9] = 9'(pc); endtask
  task automatic until_done(int limit);      // until every thread has halted
    int n = 0;
    while ((running != 0 || start != 0) && n < limit) begin tick(); n++; end
    if (n == limit) fail($sformatf("still running: %b", running));
    ticks(3);                      // the last trace comes one clock after the halt
  endtask

  // ---------------------------------------------------------------- case files
  longint n_restart;
  int    label [string];
  string dir;
  rec_t want [4][$];
  int   tpc [4];
  longint n_ins, n_runs;
  task automatic load(string name, output bit ok);
    int f, a, b, c, d; string kind; rec_t r; int fl; string s;
    f = $fopen(name, "r"); ok = f != 0;
    if (!ok) return;
    for (int k = 0; k < 4; k++) begin want[k].delete(); end
    wt.delete(); wp.delete(); label.delete();
    while ($fscanf(f, "%s", kind) == 1) case (kind)
      "P": begin void'($fscanf(f, "%h %h", a, b)); prog.g_ff.mem[a[8:0]] = b; end
      "L": begin void'($fscanf(f, "%s %h", s, a)); label[s] = a; end
      "M": begin void'($fscanf(f, "%h %h %h %h", a, b, c, d));
             if (a < NT) begin map[16*a +: 16] = b[15:0]; trk[4*a +: 4] = c[3:0]; end tpc[a] = d; end
      "W": begin void'($fscanf(f, "%h %h", a, b)); wt.push_back(longint'(a)); wp.push_back(b[9:0]); end
      "E": begin
        void'($fscanf(f, "%h %h %h %h %h %h %h %h %h %h %h %h", a, r.pc, r.ir, r.T, r.X, r.Y, r.OSR, r.ISR, r.CRC, r.CNT, r.PER, fl));
        r.fl = fl[6:0]; r.at = 0; want[a].push_back(r); end
      default: fail({"bench: bad line ", kind});
    endcase
    $fclose(f);
  endtask
  localparam longint S = 'h3FFF00;
  function automatic void compare(int i);
    rec_t a, b;
    if (tr[i].size() != want[i].size()) fail($sformatf("thread %0d: %0d instructions, not %0d", i, tr[i].size(), want[i].size()));
    foreach (tr[i][n]) if (n < want[i].size()) begin
      a = tr[i][n]; b = want[i][n]; a.at = 0; n_ins++;
      if (a != b) begin
        fail($sformatf("thread %0d, instruction %0d differs. Got, then wanted:\n  %p\n  %p", i, n, a, b)); break; end
    end
    if (nlost[i] != 0 || nill[i] != 0) fail("LOST or ILLEGAL");
  endfunction
  task automatic run_case(int mask, int stalls);
    longint t0 = S - 300;
    n_runs++;
    reset(t0); pads = '1; stallp = stalls;
    while (cyc < S) tick();
    for (int i = 0; i < NT; i++) if (mask[i]) go(i, tpc[i]);
    until_done(400000); stallp = 0;
    for (int i = 0; i < NT; i++) if (mask[i]) compare(i); else if (tr[i].size() != 0) fail("a thread that was not started ran");
  endtask

  // One thread is started again and again, and stopped at times. The others must still give their exact traces.
  task automatic run_disturbed(int victim);
    longint t0 = S - 300; int n = 0; bit [NT-1:0] others;
    n_runs++; reset(t0); pads = '1;
    while (cyc < S) tick();
    for (int i = 0; i < NT; i++) go(i, tpc[i]);
    others = '1; others[victim[$clog2(NT)-1:0]] = 0;
    tick();
    while ((running & others) != 0 && n < 400000) begin
      if (rnd(12) == 0) begin if (rnd(4) == 0) stop[victim[$clog2(NT)-1:0]] = 1; else go(victim, tpc[victim]); n_restart++; end
      tick(); n++;
    end
    ticks(3);
    for (int i = 0; i < NT; i++) if (i != victim) compare(i);
  endtask
  // one directed program on thread i
  task automatic golab(int i, string l); if (!label.exists(l)) fail({"bench: no label ", l}); go(i, label[l]); endtask
  function automatic rec_t last(int i);
    if (tr[i].size() == 0) begin fail($sformatf("thread %0d has no trace", i)); last.pc = 0; end else last = tr[i][$];
  endfunction
  function automatic void expect_lost(int i, int n);
    if (nlost[i] != n) fail($sformatf("thread %0d: %0d LOST, not %0d", i, nlost[i], n));
  endfunction
  function automatic void expect_ok(bit c, string s); if (!c) fail(s); endfunction
  function automatic rec_t find(int i, string l, int off);    // the record of the word at label + off
    foreach (tr[i][n]) if (int'(tr[i][n].pc) == label[l] + off) find = tr[i][n];
    if (find.at == 0) fail($sformatf("thread %0d never ran %s+%0d", i, l, off));
  endfunction

  // ---------------------------------------------------------------- parts
  task automatic cases(int part);
    bit ok; int f, n;
    f = $fopen({dir, "/count.txt"}, "r"); void'($fscanf(f, "%d", n)); $fclose(f);
    for (int c = part; c < n; c += 4) begin
      what = $sformatf("case %0d", c);
      load($sformatf("%s/case%0d.txt", dir, c), ok);
      if (!ok) begin fail("no such case"); return; end
      for (int i = 0; i < NT; i++) if (want[i].size() != 0) begin what = $sformatf("case %0d, thread %0d alone", c, i); run_case(1 << i, 0); end
      f = 0; for (int i = 0; i < NT; i++) if (want[i].size() != 0) f |= 1 << i;
      what = $sformatf("case %0d, together", c);       run_case(f, 0);
      what = $sformatf("case %0d, 25%% stalls", c);    run_case(f, 25);
      what = $sformatf("case %0d, 90%% stalls", c);    run_case(f, 90);
      if (f == (1 << NT) - 1) begin what = $sformatf("case %0d, one thread restarted", c); run_disturbed(c / 4 % NT); end
      if (errors > 10) return;
    end
  endtask

  task automatic illegal_words();
    int f, w, kind, i, n1, n2, n3; rec_t r; bit [15:0] mx;
    f = $fopen({dir, "/words.txt"}, "r");
    map = {NT{16'h3210}}; trk = {NT{4'h1}}; what = "words";
    reset(1000); ticks(60);
    prog.g_ff.mem[100] = 3 << 29 | 1 << 18 | 32'h5A5A;          // mov X, 0x5A5A. Then the word
    while ($fscanf(f, "%h %d", w, kind) == 2) begin
      i = rnd(NT); what = $sformatf("word %08x", w);
      prog.g_ff.mem[101] = w; go(i, 100); in_empty = NT'($urandom);
      ticks(12);                                                // two turns are enough for what needs no waiting
      mx = core.x[i[$clog2(NT)-1:0]];
      if (kind == 1) begin
        n1++;
        if (nill[i] != 1 || running[i[$clog2(NT)-1:0]] || tr[i].size() != 1 || core.pc[i[$clog2(NT)-1:0]] != 101 || mx != 16'h5A5A) fail("must be illegal");
      end else begin
        ticks(28);                                              // T is 16 ahead at the start, so a pin takes a while
        if (nill[i] != 0) fail("must be legal");
        if (kind == 0) begin n2++; if (tr[i].size() < 2 || tr[i][1].ir != w || tr[i][1].pc != 101) fail("must finish"); end
        else begin n3++; if (tr[i].size() != 1 || !running[i[$clog2(NT)-1:0]]) fail("is not built yet, so it must wait"); end
      end
      stop[i[$clog2(NT)-1:0]] = 1; tick();
    end
    $fclose(f);
    $display("  words: %0d illegal, %0d legal, %0d of STEP, WAIT and IO, which wait until they are built", n1, n2, n3);
    if (n1 < 100 || n2 < 100) fail("too few words");
  endtask

  task automatic directed_setup(string s, longint t0);
    what = s; map = {NT{16'h3210}}; trk = {NT{4'h1}}; reset(t0); pads = '1; ticks(60);
  endtask

  task automatic short_tests();
    rec_t r, q; longint s0; int n; bit [15:0] c;
    // ---- the limit of 2^19 ahead. check_turn compares it on every turn, to the clock
    directed_setup("ahead", 5000);
    golab(1, "ahead"); golab(2, "ahead_ill"); s0 = cyc; ticks(120);
    expect_ok(nill[2] == 1 && !running[2] && Tw[2] - cyc > 524288, "an illegal word must not wait, also when far ahead");
    ticks(600000);
    expect_ok(n_ahead > 1000 && Tw[1] - cyc <= 524288 + 65535 && Tw[1] - cyc > 500000, "far ahead");

    // ---- all four start in one clock: same T, same place
    for (int ph = 0; ph < 4; ph++) begin
      directed_setup("start together", 70000 + ph);
      toggle = 3;                                 // the newest entry changes all the time
      ticks(50); for (int i = 0; i < 4; i++) golab(i, "count");
      tick();
      for (int i = 1; i < 4; i++) begin
        expect_ok(core.t[i] == core.t[0], "T differs after a common start"); end
      expect_ok(core.th[0].walker.pos == core.th[1].walker.pos && core.th[0].walker.pos == core.th[NT/2].walker.pos
        && core.th[0].walker.pos == core.th[NT-1].walker.pos && core.th[0].walker.cur == core.th[NT-1].walker.cur, "place differs after a common start");
      expect_ok(core.t[0] == {22'(cyc - 1 + 16), 4'd0}, "T = NOW + 16");
    end

    // ---- restart and stop at every phase. The other threads must not notice
    for (int k = 0; k < 64; k++) begin
      directed_setup($sformatf("restart, phase %0d", k), 90000);
      for (int i = 0; i < 4; i++) golab(i, "count");
      ticks(100 + k % 4);                         // every stage of every thread
      n = k / 4 % 4;
      if (k < 32) begin
        golab(n, "count"); if (k % 5 == 0) stop[n[1:0]] = 1;       // start wins over stop
        s0 = cyc; ticks(60);
        expect_ok(tr[n].size() > 5 && int'(tr[n][0].pc) == label["count"] && tr[n][0].X == 1 && tr[n][0].T == {22'(s0 + 16), 4'd0}
          && tr[n][0].at <= s0 + 9, "restart does not begin cleanly");
      end else begin
        stop[n[1:0]] = 1; tick(); q.X = core.x[n[1:0]]; ticks(40);  // see() fails if a stopped thread finishes something
        expect_ok(!running[n[1:0]] && core.x[n[1:0]] == q.X, "stop");
      end
      for (int i = 0; i < 4; i++) begin             // nobody skipped or repeated anything
        c = 0; foreach (tr[i][m]) begin
          if (int'(tr[i][m].pc) != label["count"] + m % 3) fail($sformatf("thread %0d jumps", i));
          if (m % 3 == 0) c++;
          if (tr[i][m].X != c) fail($sformatf("thread %0d X", i));
        end
        if ((k < 32 || i != n) && running[i[1:0]] !== 1) fail("a thread stopped");
      end
    end

    // ---- a start clears registers and the mark
    directed_setup("start clears", 100000);
    golab(0, "m_t0"); golab(1, "st_back"); until_done(500);
    expect_lost(1, 1); r = find(1, "st_back", 1); expect_ok(r.X == 65535 && r.Y == 0, "GAP after a start");
    golab(0, "st_back"); until_done(500); expect_lost(0, 1);
    r = tr[0][0]; expect_ok(r.X == 0 && r.CNT == 0 && r.PER == 0 && r.fl == 0, "registers after a start");
    r = find(0, "st_back", 2); expect_ok(r.T == tr[0][0].T, "back without a mark must leave T alone");

    // ---- marks of other threads
    directed_setup("back n", 110000);
    toggle = 100; golab(0, "m_t0"); s0 = cyc; golab(1, "m_b0"); golab(2, "m_b3"); golab(3, "count"); ticks(400);
    in_empty = 0; ticks(200); stop[3] = 1; tick(); until_done(500); toggle = 0;
    r = find(1, "m_b0", 1); expect_ok(Tw[1] == s0 + 16 + 20 && r.T[3:0] == 8, "back 0: T of the other thread's mark");
    expect_lost(1, 0); expect_lost(2, 1);
    r = last(2); expect_ok(Tw[2] == s0 + 16 + 3, "back to a mark that was never set must leave T alone");

    // ---- the owner of a mark is started again while another thread jumps to that mark. A start clears the mark, also
    //      between S2 and S3 of the back. T may become the old mark, the new mark, or stay. Never anything else
    for (int ph = 0; ph < 16; ph++) begin
      longint m1, m2, own; bit [21:0] tt;
      directed_setup($sformatf("back n against a start, phase %0d", ph), 115000);
      n = 1 + ph / 4 % 3;
      golab(0, "m_t0"); m1 = cyc + 36; ticks(40);
      golab(n, "m_loop"); own = cyc + 16; ticks(60 + ph % 4);
      golab(0, "m_t0"); m2 = cyc + 36; ticks(60);
      expect_ok(tr[n].size() > 20 && nlost[n] > 0, "the back never met a cleared mark");
      foreach (tr[n][m]) begin
        tt = tr[n][m].T[25:4];
        if (tt != m1[21:0] && tt != m2[21:0] && tt != own[21:0]) fail($sformatf("T came from a cleared mark: %0d", tt));
      end
      stop[n[1:0]] = 1; tick();
    end

    // ---- overtaken: 1500 entries while the threads wait
    directed_setup("overtaken", 120000);
    golab(0, "s_pin"); golab(1, "o_mark"); golab(2, "o_sync"); golab(3, "o_late"); s0 = cyc;
    ticks(50); toggle = 1; ticks(1500); toggle = 0; ticks(20); in_empty = 0; until_done(3000);
    expect_lost(0, 1); r = find(0, "s_pin", 1);
    expect_ok(Tw[0] == chg[$] && r.T[3:0] == 0, "LOST: T becomes the time of the newest entry");
    r = find(0, "s_pin", 3); expect_ok(last(0).Y == 2, "jmp lost must see it");
    expect_lost(1, 2); r = find(1, "o_m1", 1); expect_ok(r.T == {22'(s0 + 16), 4'd0}, "back to a mark that is gone must leave T alone");
    expect_lost(2, 0); expect_ok(Tw[2] > cyc - 200, "sync after overtaking");
    expect_lost(3, 1);                                            // its mark was set while overtaken
    what = "short tests";
  endtask

  task automatic long_tests(int which);
    rec_t r; longint s0, rel; int len;
    case (which) 0: len = 1040000; 1: len = 1060000; 2: len = 1700000; 3: len = 3000000; default: len = 4300000; endcase
    // ---- asleep on a quiet bus
    directed_setup($sformatf("asleep for %0d", len), 4194304 - 500000);
    golab(0, "s_sync"); golab(1, "s_pin"); golab(2, "s_mark"); golab(3, "s_adv"); s0 = cyc;
    ticks(len); in_empty = 0; rel = cyc; ticks(1000);
    expect_ok(running == 0, "a thread hangs after a long sleep");
    // sync gives now + 100 and no LOST. AGE after it is LOST if sync had to renew the place
    expect_lost(0, len > 1048576 ? 1 : 0);
    r = find(0, "s_sync", 1); expect_ok(Tw[0] >= rel + 100 && Tw[0] <= rel + 116 && r.T[3:0] == 0, "sync");
    r = last(0); expect_ok(r.X == 65535 && r.Y == 7, "AGE after sync");
    expect_lost(1, len > 1048576 ? 1 : 0);
    r = last(1); expect_ok(r.Y == (len > 1048576 ? 2 : 0), "LOST once, and the program goes on");
    expect_lost(2, len > 1048576 ? 1 : 0);                        // GAP is fine, back to a mark that is born old is not
    r = last(2); expect_ok(r.T == {22'(s0 + 24), 4'd0} && r.X == 65535 && r.Y == 3, "mark and back after a long sleep");
    expect_lost(3, 0);                                            // it never needs the log
    r = last(3); expect_ok(r.T == {22'(s0 + 16 + 200), 4'd8} && r.Y == 4 && r.at < rel + 60, "a thread that only computes must not wait");

    // ---- asleep, then a sync, and the wire changes before the new T: AGE and GAP are known again
    directed_setup($sformatf("asleep for %0d, then edges", len), 4194304 - 300000);
    golab(0, "s_gap"); golab(1, "s_advage"); golab(2, "m_own"); golab(3, "s_gap"); trk[15:12] = 4'h8; s0 = cyc;
    ticks(len); in_empty = 0; rel = cyc; toggle = 64; ticks(1000); toggle = 0;
    expect_ok(running == 0, "a thread hangs");
    expect_lost(0, 0); r = last(0); expect_ok(r.Y < 64 && r.X == 65535, "AGE after a sync and an edge");
    begin longint e = 0; foreach (chg[n]) if (chg[n] <= Tw[0]) e = chg[n]; expect_ok(longint'(r.Y) == Tw[0] - e, "AGE value"); end
    expect_lost(3, len > 1048576 ? 2 : 0);                        // its TRK wire is quiet: GAP and AGE are both LOST
    r = last(3); expect_ok(r.X == 65535 && r.Y == 65535, "GAP and AGE without an edge");
    expect_lost(1, len > 1048576 ? 1 : 0);
    r = last(1); if (len > 1048576) expect_ok(r.T[3:0] == 0 && Tw[1] - 65535 <= cyc && Tw[1] - 65535 > cyc - 524288 - 2000, "adv AGE with LOST: newest entry + 65535");
    else expect_ok(r.T == {22'(s0 + 16 + 65535), 4'd0}, "adv AGE");
    expect_lost(2, len > 1048576 ? 1 : 0);                        // the mark grew old
    r = last(2); if (len <= 1048576) expect_ok(r.T == {22'(s0 + 21), 4'd4}, "back to a mark that is just young enough");

    // ---- the same with the log frozen: nothing is too old, and what is in the log can be read
    directed_setup($sformatf("frozen for %0d", len), 4194304 - 700000);
    golab(0, "f_read"); golab(1, "s_sync"); golab(2, "s_adv"); golab(3, "m_own"); s0 = cyc;
    ticks(6); pads[0] = 0; ticks(40); freeze = 1; ticks(10); pads[0] = 1;
    ticks(len); in_empty = 0; rel = cyc; ticks(400);
    r = last(0); expect_lost(0, 0); expect_ok(!running[0] && r.Y == 1 && r.X == 10, "reading a frozen log: P0 fell 10 clocks before T");
    expect_ok(running[1] && Tw[1] >= rel + 100 && Tw[1] <= rel + 116, "sync while frozen, then a pin: waits for ever");
    expect_lost(1, 0);
    r = last(2); expect_ok(!running[2] && r.T == {22'(s0 + 216), 4'd8}, "a thread that only computes, while frozen");
    expect_ok(nlost[3] == (len > 1048576 ? 1 : 0), "docs/isa.md makes no exception for marks while frozen");
    // started now, T is past the frozen horizon, however long the freeze has been. So is a mark that is set now
    golab(2, "f_pin"); golab(3, "f_back"); golab(0, "s_adv"); ticks(500);
    expect_ok(running[2] && tr[2].size() == 0 && running[3] && tr[3].size() == 3, "reading past a frozen horizon must wait");
    expect_ok(!running[0] && nlost[0] + nlost[2] + nlost[3] == 0, "computing past a frozen horizon must not wait");
    what = "long tests";
  endtask

  int part = 0; bit ok;
  initial begin
    void'($value$plusargs("part=%d", part));
    if (!$value$plusargs("dir=%s", dir)) dir = "build/core";
    if (part < 4) cases(part);
    else begin
      load({dir, "/directed.txt"}, ok); if (!ok) fail("no directed.txt");
      if (part == 4) illegal_words();
      else if (part == 5 && NT == 4) short_tests();
      else if (part >= 6 && NT == 4) long_tests(part - 6);
    end
    $display("core part %0d, NT = %0d: %0d clocks, %0d case runs, %0d instructions compared", part, NT, total, n_runs, n_ins);
    $display("  restarts next to running threads %0d. turns checked %0d: ahead %0d, more than 2^20 behind %0d, too old %0d", n_restart, n_turn, n_ahead, n_behind, n_old);
    if (part < 4 && n_ins == 0) fail("nothing was compared");
    if (part >= 7 && (n_old == 0 || n_behind == 0)) fail("nothing was too old");
    if (errors == 0) $display("PASS tb_core"); else $display("FAIL tb_core: %0d errors", errors);
    $finish;
  end
endmodule
