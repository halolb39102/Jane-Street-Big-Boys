// hs_core with hs_log and both memories. gen_core.py makes the programs and the traces they must give.
//   +part=0..3  every fourth case file: each thread alone, all together, and together with random stall_req
//   +part=4     every kind of legal and illegal word
//   +part=5     start, stop, restart at every phase, marks, overtaken places, the limit of 2^19 ahead
//   +part=6     threads that sleep for 1 to 5 million clocks, and a frozen log
//   +part=11    reaction time, a WAIT next to a busy bus, turns per STEP. Prints what it measures
//   +part=12,13 WAIT and STEP after 3 and 5 million clocks of silence, overtaken, and frozen
//   +part=14    uart_rx, uart_tx, uart_autobaud and spi_ctrl from programs/, with simple devices, with and without stalls
//   +part=15    FIFO chains, several writers, ld and st, the host next to them
//   +part=16    a pull that waits for 3 million clocks
// Times and entry numbers in here never wrap. Built with Verilator. NT = 2 runs parts 0 to 4.
`timescale 1ns/1ps
`default_nettype none
module tb_core;
  parameter NT = 4;
  bit clk = 0, rst_n = 0;
  bit [9:0] pads = '1;
  bit freeze = 0, stall_req = 0;
  bit [NT-1:0] start = 0, stop = 0, lost_st = 0, in_push = 0, out_pop = 0;
  bit [9*NT-1:0] start_pc = 0;
  bit [16*NT-1:0] map = 0;
  bit [4*NT-1:0] trk = 0, od = 0;
  bit [16*NT-1:0] poly = 0;
  wire [NT-1:0] set_late;
  wire [4*NT-1:0] val, oe;
  wire [9:0] pad_out, pad_oe;
  bit [7:0] in_din = 0;
  wire [NT-1:0] in_full, out_empty;
  wire [8*NT-1:0] out_dout;
  wire [3:0] set_irq;
  bit h_req = 0, h_we = 0;  bit [8:0] h_addr = 0;  bit [31:0] h_din = 0;  wire h_gnt, pm_we;  wire [31:0] pm_din;
  bit [9:0] ext = '1;              // what the world drives. With loop = 1 a pad that the chip drives reads what it drives
  bit loop = 0;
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
    .newest, .rd_req, .rd_addr, .rd_gnt, .rd_valid, .mem_en, .mem_we, .mem_addr, .mem_din, .h_req(1'b0), .h_we(1'b0), .h_addr(10'd0), .h_din(32'd0), .h_gnt());
  hs_log_mem #(.SRAM(0)) mem (.clk, .en(mem_en), .we(mem_we), .addr(mem_addr), .din(mem_din), .dout);
  hs_prog_mem #(.SRAM(0)) prog (.clk, .en(pm_en), .we(pm_we), .addr(pm_addr), .din(pm_din), .dout(pm_dout));
  hs_core #(.NT(NT)) core (.clk, .rst_n, .now, .horizon, .frozen(freeze), .seq, .newest, .wr_valid, .wr_data, .rd_req,
    .rd_addr, .rd_gnt, .rd_data(dout), .pm_en, .pm_addr, .pm_dout, .start, .stop, .start_pc, .map, .trk, .od, .poly, .lost_st, .in_push, .in_din, .in_full, .out_pop, .out_dout,
    .out_empty, .set_irq, .pm_we, .pm_din, .h_req, .h_we, .h_addr, .h_din, .h_gnt,
    .running, .set_lost, .set_illegal, .set_freeze, .set_late, .st_sel(6'd0), .st_val(), .val, .oe, .stall_req, .tr_valid, .tr_tid, .tr_pc, .tr_ir, .tr_T, .tr_X, .tr_Y,
    .tr_OSR, .tr_ISR, .tr_CRC, .tr_CNT, .tr_PER, .tr_to, .tr_lin, .tr_mis, .tr_ev);

  hs_pads outs (.clk, .rst_n, .val(16'(val)), .oe(16'(oe)), .map(64'(map)), .pad_out, .pad_oe);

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
  int     nlost [4], nill [4], nlate [4];
  typedef struct { bit [31:0] t; bit [9:0] act; } act_t;
  act_t   acts [4][$];             // what went into the queues
  longint pch [$];                 // every change of a pad
  bit [9:0] pads_d = '1;
  bit [7:0] got [4][$], give [4][$]; int nirq [4], irqs [4][$], wirqs [4][$];   // the host side of the FIFOs. nirq counts by the number of the irq
  int       drain = 100;           // how eagerly the host empties the output FIFOs, in percent
  int       hammer = 0;            // the host reads and rewrites program memory that no program uses, all the time
  bit       used [512]; bit [31:0] img [512]; bit [31:0] shadow [512];
  longint   n_hw, n_hr, h_since, h_max; bit h_rd, h_done; int n_tw; bit [8:0] h_rda;   // n_tw: words that threads have written
  bit     was_stalled;
  bit     blind [4]; longint n_blind, n_full;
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
    // Known: when a WAIT finds an event of 2^22 clocks ago or more, T looks young (docs/rtl-notes.md, Q23).
    if (blind[i] && oldw[i]) begin n_blind++; oldw[i] = core.old_e; return; end
    if (core.old_e !== oldw[i]) fail($sformatf("thread %0d: too old is %b, T is %0d behind", i, core.old_e, d));
    if (d < 4194304 && core.behind_e !== (d > 1048576)) fail($sformatf("thread %0d: behind is %b, T is %0d behind", i, core.behind_e, d));
    if (d < 4194304 && core.ahead !== (-d > 524288)) fail($sformatf("thread %0d: ahead is %b, T is %0d behind", i, core.ahead, d));
    n_ahead += longint'(core.ahead); n_old += longint'(oldw[i]); n_behind += longint'(d > 1048576);
  endfunction

  bit wait_new [4], wait_ev [4];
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
      if (wait_ev[i]) begin           // a WAIT may have lasted for ever: look for the change it found
        for (int k = pch.size() - 1; k >= 0 && pch[k] > near; k--) if (pch[k][21:0] == tr_T[25:4]) Tw[i] = pch[k];
        if (Tw[i] <= near) fail("a WAIT ended on something that is not a change after T");
        oldw[i] = 0;
        blind[i] = cyc - Tw[i] >= 4194304;
      end
      if (wait_new[i]) oldw[i] = 0;
      if (tr_ir[31:26] == 6'b110_000) case (tr_ir[25:22])     // nop with a message for the bench, see gen_core.py
        1: core.isr[i[$clog2(NT)-1:0]]    = tr_ir[15:0];
        2: core.gap[i[$clog2(NT)-1:0]]    = tr_ir[15:0];
        3: core.f_to[i[$clog2(NT)-1:0]]   = tr_ir[0];
        4: core.f_lin[i[$clog2(NT)-1:0]]  = tr_ir[0];
        5: core.f_mis[i[$clog2(NT)-1:0]]  = tr_ir[0];
        6: core.f_ev[i[$clog2(NT)-1:0]]   = tr_ir[3:0];
        7: {core.f_runv[i[$clog2(NT)-1:0]], core.f_run[i[$clog2(NT)-1:0]]} = tr_ir[3:0];
        8: begin in_push = 0; in_push[i[$clog2(NT)-1:0]] = 1; in_din = tr_ir[7:0]; end      // before the thread's next S1
        9: lost_st[i[$clog2(NT)-1:0]] = tr_ir[0];
        default: ;
      endcase
    end
    for (int k = 0; k < 4; k++) if (set_irq[k]) nirq[k]++;
    if (set_irq != 0) begin if (!$onehot(set_irq)) fail("two irq bits"); irqs[core.s3_tid].push_back(set_irq[3] ? 3 : set_irq[2] ? 2 : set_irq[1] ? 1 : 0); end
    // host and memory port
    if (pm_en && pm_we && !h_gnt) n_tw++;
    if (h_rd && pm_dout !== shadow[h_rda]) fail($sformatf("the host read %h at %0d, not %h", pm_dout, h_rda, shadow[h_rda]));
    h_rd = 0;
    if (h_req && h_gnt) begin
      if (cyc - h_since > h_max) h_max = cyc - h_since;
      if (h_we) begin shadow[h_addr] = h_din; n_hw++; end else begin h_rd = 1; h_rda = h_addr; n_hr++; end
    end
    h_done = h_req && h_gnt;
    for (int k = 0; k < NT; k++) begin
      if (core.done && int'(core.s3_tid) == k && core.fresh) blind[k] = 0;
      wait_new[k] = core.done && int'(core.s3_tid) == k && (core.s3_renew || core.s3_back);
      wait_ev[k] = core.done && int'(core.s3_tid) == k && core.s3_ended;
      if (set_lost[k]) begin nlost[k]++; end
      if (set_late[k]) nlate[k]++;
      if (core.done && core.s3_push && int'(core.s3_tid) == k && core.q_full[k]) fail("an action was pushed into a full queue");
      if (core.q_full[k]) n_full++;
      if (core.done && core.s3_push && int'(core.s3_tid) == k)
        acts[k].push_back('{core.s3_push_now ? 32'hFFFFFFFF : 32'(core.s3_t[25:4]), core.s3_act});
      if (set_illegal[k]) nill[k]++;
    end
    check_turn();
  endfunction

  // ---------------------------------------------------------------- devices for the real programs
  int     uart = 0; real ubit; longint ustart; bit [7:0] ub [$];         // sends ub[] on P0
  int     spi = 0; bit [7:0] sin, sout, sgot [$], ssend [$]; int sbits; bit sck_d, cs_d = 1;   // mode 0 target. P0 SCK, P1 MOSI, P2 MISO, P3 CS
  bit by_hand = 0;                           // a test sets in_push itself
  function automatic void host();
    int k;
    if (by_hand) return;
    in_push = 0; out_pop = 0;
    for (k = 0; k < NT; k++) begin
      if (in_push == 0 && give[k].size() != 0 && !in_full[k]) begin in_push[k[$clog2(NT)-1:0]] = 1; in_din = give[k].pop_front(); end
      if (!out_empty[k] && rnd(100) < drain) begin out_pop[k[$clog2(NT)-1:0]] = 1; got[k].push_back(out_dout[8*k +: 8]); end
    end
    if (h_done) h_req = 0;
    if (hammer != 0 && !h_req && rnd(100) < hammer) begin
      k = rnd(512);
      if (!used[k]) begin h_req = 1; h_we = 1'(rnd(2)); h_addr = 9'(k); h_din = $urandom; h_since = cyc; end
    end
  endfunction
  task automatic give_all(); for (int k = 0; k < NT; k++) give[k].push_back(8'd0); endtask
  int     urx = 0; longint urt; bit [9:0] urb; bit [7:0] ugot [$];      // listens to a UART on P0, with ubit
  function automatic void devices();
    if (urx == 1 && !pads_d[0]) begin urx = 2; urt = cyc; end
    else if (urx >= 2 && real'(cyc - urt) >= ubit * (real'(urx - 2) + 0.5)) begin
      urb[urx-2] = pads_d[0]; urx++;
      if (urx == 12) begin ugot.push_back(urb[8:1]); if (urb[0] || !urb[9]) fail("UART framing"); urx = 1; end
    end
    if (uart != 0) begin
      int n = cyc < ustart ? -1 : int'($floor(real'(cyc - ustart) / ubit));
      int f = n / 10, b = n % 10;
      ext[0] = (n < 0 || f >= ub.size() || b == 9) ? 1'b1 : b == 0 ? 1'b0 : ub[f][b-1];
    end
    if (spi != 0) begin
      bit sck = pads_d[0], cs = pads_d[3];
      if (cs) begin ext[2] = 1; sbits = 0; end
      else begin
        if (cs_d) begin sout = ssend.pop_front(); ext[2] = sout[7]; end
        if (sck && !sck_d) begin sin = {sin[6:0], pads_d[1]}; sbits++; if (sbits == 8) sgot.push_back(sin); end
        if (!sck && sck_d) begin sout <<= 1; ext[2] = sout[7]; end
      end
      sck_d = sck; cs_d = cs;
    end
  endfunction
  int busy = 0;                    // P4 to P7 change in so many of 8 clocks
  bit [NT-1:0] lost_d;
  task automatic tick();                     // one clock. Inputs are set while clk is low
    devices(); host();
    if (wi < wt.size() && wt[wi] == cyc) begin ext = wp[wi]; wi++; end
    if (toggle > 0 && cyc % toggle == 0) begin ext[0] ^= 1; chg.push_back(cyc); end
    pads = loop ? (pad_oe & pad_out) | (~pad_oe & ext) : ext;
    if (pads != pads_d) pch.push_back(cyc);
    pads_d = pads;
    stall_req = (stallp > 0) && rnd(100) < stallp;
    #1;
    if (now !== cyc[21:0]) fail("bench: now");
    see();
    was_stalled = stall_req; lost_d = set_lost;
    for (int k = 0; k < NT; k++) begin
      if (stop[k]) live[k] = 0;
      if (start[k]) begin live[k] = 1; blind[k] = 0; Tw[k] = cyc + 16; oldw[k] = 0; tr[k].delete(); acts[k].delete(); nlost[k] = 0; nill[k] = 0; nlate[k] = 0; end
    end
    if ((int'(cyc[2:0]) * 3) % 8 < busy) ext[7:4] = 4'(ext[7:4] + 1);
    #4 clk = 1; #1;
    lost_st |= lost_d; start = 0; stop = 0; cyc++; total++;
    #4 clk = 0;
  endtask
  task automatic ticks(int n); repeat (n) tick(); endtask

  task automatic reset(longint t0);
    rst_n = 0; start = 0; stop = 0; freeze = 0; lost_st = 0; in_push = 0; out_pop = 0; h_req = 0; hammer = 0; drain = 100; urx = 0; ugot.delete(); toggle = 0; chg.delete(); pch.delete();
    uart = 0; spi = 0; busy = 0; loop = 0; ext = '1; pads_d = '1; cs_d = 1; sck_d = 0; ssend.delete(); sgot.delete(); ub.delete();
    repeat (2) begin #5 clk = 1; #5 clk = 0; end
    for (int k = 0; k < 4; k++) begin tr[k].delete(); live[k] = 0; wait_new[k] = 0; wait_ev[k] = 0; oldw[k] = 0; nlost[k] = 0; nill[k] = 0; nlate[k] = 0;
      acts[k].delete(); got[k].delete(); give[k].delete(); nirq[k] = 0; irqs[k].delete(); end
    n_tw = 0;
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
  act_t wacts [4][$];
  longint n_acts, n_bytes, n_irqs, n_sts;
  bit [7:0] wsent [4][$];
  int   tpc [4];
  // a side that is not enabled says nothing
  function automatic bit [9:0] real_act(bit [9:0] a); return a & {{5{a[9]}}, {5{a[4]}}}; endfunction
  longint n_ins, n_runs;
  task automatic load(string name, output bit ok);
    int f, a, b, c, d, e, g; string kind; rec_t r; int fl; string s;
    f = $fopen(name, "r"); ok = f != 0;
    if (!ok) return;
    for (int k = 0; k < 4; k++) begin want[k].delete(); wacts[k].delete(); wsent[k].delete(); wirqs[k].delete(); end
    for (int k = 0; k < 512; k++) begin img[k] = 0; used[k] = (k % 128) >= 120; end
    wt.delete(); wp.delete(); label.delete();
    while ($fscanf(f, "%s", kind) == 1) case (kind)
      "P": begin void'($fscanf(f, "%h %h", a, b)); prog.g_ff.mem[a[8:0]] = b; img[a[8:0]] = b; used[a[8:0]] = 1; end
      "B": begin void'($fscanf(f, "%h %h", a, b)); wsent[a].push_back(b[7:0]); end
      "I": begin void'($fscanf(f, "%h %h", a, b)); wirqs[a].push_back(int'(b)); end
      "L": begin void'($fscanf(f, "%s %h", s, a)); label[s] = a; end
      "A": begin void'($fscanf(f, "%h %h %h", a, b, c)); wacts[a].push_back('{b, c[9:0]}); end
      "M": begin void'($fscanf(f, "%h %h %h %h %h %h", a, b, c, d, e, g));
             if (a < NT) begin map[16*a +: 16] = b[15:0]; trk[4*a +: 4] = c[3:0]; od[4*a +: 4] = e[3:0]; poly[16*a +: 16] = g[15:0]; end tpc[a] = d; end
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
    n_bytes += longint'(got[i].size());
    if (got[i] != wsent[i]) fail($sformatf("thread %0d pushed %p, not %p", i, got[i], wsent[i]));
    n_irqs += longint'(irqs[i].size());
    if (irqs[i] != wirqs[i]) fail($sformatf("thread %0d raised irq %p, not %p", i, irqs[i], wirqs[i]));
    if (acts[i].size() != wacts[i].size()) fail($sformatf("thread %0d: %0d actions, not %0d", i, acts[i].size(), wacts[i].size()));
    foreach (acts[i][n]) if (n < wacts[i].size()) begin
      n_acts++;
      if (acts[i][n].t != wacts[i][n].t || real_act(acts[i][n].act) != real_act(wacts[i][n].act)) begin fail($sformatf("thread %0d, action %0d: %p, not %p", i, n, acts[i][n], wacts[i][n])); break; end
    end
  endfunction
  task automatic restore(); for (int k = 0; k < 512; k++) begin prog.g_ff.mem[k] = img[k]; shadow[k] = img[k]; end endtask
  task automatic run_case(int mask, int stalls, int hm = 0);
    int n;
    longint t0 = S - 300;
    n_runs++;
    reset(t0); stallp = stalls; drain = 20; hammer = hm; restore();
    while (cyc < S) tick();
    for (int i = 0; i < NT; i++) if (mask[i]) go(i, tpc[i]);
    until_done(400000); stallp = 0; hammer = 0; drain = 100; ticks(10); n = 0;
    for (int i = 0; i < NT; i++) foreach (tr[i][m]) if (tr[i][m].ir[31:26] == 6'b101_011) n++;
    if (n != n_tw) fail($sformatf("%0d st finished, %0d words written", n, n_tw));
    n_sts += longint'(n);
    for (int i = 0; i < NT; i++) if (mask[i]) compare(i); else if (tr[i].size() != 0) fail("a thread that was not started ran");
  endtask

  // One thread is started again and again, and stopped at times. The others must still give their exact traces.
  task automatic run_disturbed(int victim);
    longint t0 = S - 300; int n = 0; bit [NT-1:0] others;
    n_runs++; reset(t0); drain = 20; restore();
    while (cyc < S) tick();
    for (int i = 0; i < NT; i++) go(i, tpc[i]);
    others = '1; others[victim[$clog2(NT)-1:0]] = 0;
    tick();
    while ((running & others) != 0 && n < 400000) begin
      if (rnd(12) == 0) begin if (rnd(4) == 0) stop[victim[$clog2(NT)-1:0]] = 1; else go(victim, tpc[victim]); n_restart++; end
      tick(); n++;
    end
    drain = 100; ticks(10);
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
      what = $sformatf("case %0d, host in program memory", c); run_case(f, 0, 60);
      if (f == (1 << NT) - 1) begin what = $sformatf("case %0d, one thread restarted", c); run_disturbed(c / 4 % NT); end
      if (errors > 10) return;
    end
  endtask

  task automatic illegal_words();
    int f, w, kind, i, n1, n2, n4, fx; bit [15:0] mx; bit [31:0] halt = 6 << 29 | 1 << 26;
    f = $fopen({dir, "/words.txt"}, "r");
    map = {NT{16'h3210}}; trk = {NT{4'h1}}; what = "words";
    reset(1000); ticks(60);
    while ($fscanf(f, "%h %d", w, kind) == 2) begin
      i = rnd(NT); what = $sformatf("word %08x", w);
      for (int k = 0; k < 512; k++) prog.g_ff.mem[k] = 6 << 29 | 1 << 26;   // halt, wherever a jump goes, and after any st
      prog.g_ff.mem[100] = 3 << 29 | 1 << 18 | 32'h5A5A;          // mov X, 0x5A5A. Then the word
      prog.g_ff.mem[101] = w; go(i, 100); if (rnd(2) == 0) give[i].push_back(8'($urandom));
      fx = nirq[0] + nirq[1] + nirq[2] + nirq[3] + got[i].size();
      ticks(12);                                                // two turns are enough for what needs no waiting
      mx = core.x[i[$clog2(NT)-1:0]];
      if (kind == 1) begin
        n1++; ticks(4);                                         // a write would come one clock after the instruction
        if (nirq[0] + nirq[1] + nirq[2] + nirq[3] + got[i].size() != fx || core.level[(i + 1) % NT] != 0) fail("an illegal word must not send");
        for (int k = 0; k < 512; k++) if (k != 100 && k != 101 && prog.g_ff.mem[k] != halt) fail("an illegal word must not write");
        if (prog.g_ff.mem[101] != w) fail("an illegal word must not write");
        if (nill[i] != 1 || running[i[$clog2(NT)-1:0]] || tr[i].size() != 1 || core.pc[i[$clog2(NT)-1:0]] != 101 || mx != 16'h5A5A) fail("must be illegal");
      end else begin
        ticks(28);                                              // T is 16 ahead at the start, so a pin takes a while
        if (nill[i] != 0) fail("must be legal");
        if (kind == 0) begin n2++; if (tr[i].size() < 2 || tr[i][1].ir != w || tr[i][1].pc != 101) fail("must finish"); end
        else n4++;
      end
      stop[i[$clog2(NT)-1:0]] = 1; tick();
    end
    $fclose(f);
    $display("  words: %0d illegal, %0d legal, %0d STEP, WAIT, pull and push, which may wait", n1, n2, n4);
    if (n1 < 100 || n2 < 100) fail("too few words");
  endtask

  task automatic directed_setup(string s, longint t0);
    what = s; map = {NT{16'h3210}}; trk = {NT{4'h1}}; reset(t0); ticks(60); od = 0; poly = 0;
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
    give_all(); ticks(200); stop[3] = 1; tick(); until_done(500); toggle = 0;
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
    ticks(50); toggle = 1; ticks(1500); toggle = 0; ticks(20); give_all(); until_done(3000);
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
    ticks(len); give_all(); rel = cyc; ticks(1000);
    expect_ok(running == 0, "a thread hangs after a long sleep");
    // sync gives now + 100 and no LOST. AGE after it is LOST if sync had to renew the place
    expect_lost(0, len > 1048576 ? 1 : 0);
    r = find(0, "s_sync", 1); expect_ok(Tw[0] >= rel + 100 && Tw[0] <= rel + 120 && r.T[3:0] == 0, "sync");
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
    ticks(len); give_all(); rel = cyc; toggle = 64; ticks(1000); toggle = 0;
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
    ticks(6); ext[0] = 0; ticks(40); freeze = 1; ticks(10); ext[0] = 1;
    ticks(len); give_all(); rel = cyc; ticks(400);
    r = last(0); expect_lost(0, 0); expect_ok(!running[0] && r.Y == 1 && r.X == 10, "reading a frozen log: P0 fell 10 clocks before T");
    expect_ok(running[1] && Tw[1] >= rel + 100 && Tw[1] <= rel + 120, "sync while frozen, then a pin: waits for ever");
    expect_lost(1, 0);
    r = last(2); expect_ok(!running[2] && r.T == {22'(s0 + 216), 4'd8}, "a thread that only computes, while frozen");
    expect_ok(nlost[3] == (len > 1048576 ? 1 : 0), "docs/isa.md makes no exception for marks while frozen");
    // started now, T is past the frozen horizon, however long the freeze has been. So is a mark that is set now
    golab(2, "f_pin"); golab(3, "f_back"); golab(0, "s_adv"); tick(); give[0].push_back(0); ticks(500);
    expect_ok(running[2] && tr[2].size() == 0 && running[3] && tr[3].size() == 3, "reading past a frozen horizon must wait");
    expect_ok(!running[0] && nlost[0] + nlost[2] + nlost[3] == 0, "computing past a frozen horizon must not wait");
    what = "long tests";
  endtask

  // ---------------------------------------------------------------- Y6
  // Clocks from a pad change to the earliest action it can cause. The bench sees the pad itself, one register behind hs_pads
  task automatic reaction(int traffic, output int worst);
    longint e, seen; bit ok; int smallest;
    worst = 0;
    for (int ph = 0; ph < (traffic == 0 ? 4 : 400); ph++) begin
      smallest = 0;
      for (int n = 6; n < 40 && smallest == 0; n++) begin
        directed_setup($sformatf("reaction, traffic %0d, phase %0d, N %0d", traffic, ph, n), 200000);
        prog.g_ff.mem[label["react"] + 1] = (prog.g_ff.mem[label["react"] + 1] & ~(63 << 6)) | n << 6;
        void'($urandom(ph + 1)); ext[0] = 0; ticks(20);          // the same traffic for every N
        golab(0, "react"); tick();
        repeat (40 + ph) begin if (traffic == 1 && rnd(6) == 0) ext[4 + rnd(4)] ^= 1; tick(); end
        e = cyc; ext[0] = 1; seen = 0;
        repeat (60) begin
          if (traffic == 1 && rnd(6) == 0) ext[4 + rnd(4)] ^= 1;
          tick();
          if (pad_oe[1] && seen == 0) seen = cyc - 1;            // the edge that has just passed
        end
        ok = nlate[0] == 0;
        expect_ok(seen != 0 && Tw[0] == e + n && (ok ? seen == e + n : seen > e + n), $sformatf("pad changed on edge %0d", seen - e));
        if (ok) smallest = n;
      end
      if (traffic == 0) $display("  reaction: WAIT turn %0d: smallest N that is never LATE is %0d", ph, smallest);
      if (smallest == 0) fail("always LATE");
      if (smallest > worst) worst = smallest;
    end
  endtask
  task automatic measure();
    int w; rec_t a, b; longint e;
    reaction(0, w); $display("  reaction: worst case on a quiet bus %0d clocks", w); if (w > 18) fail("slower than 18");
    reaction(1, w); $display("  reaction: worst case of 400 with other pads changing every 6 clocks %0d clocks", w); if (w > 18) fail("slower than 18");
    // Threads wait while other pads change in n of 8 clocks. The bus of our own SPI controller is about 1.5 of 8 on average
    // and 3 of 8 at most. LOST is allowed when the bus is too much, a wrong event never is.
    for (int nw = 1; nw < 4; nw += 2) for (int n = 1; n < 9; n++) begin
      directed_setup($sformatf("busy bus, %0d of 8, %0d waiting", n, nw), 300000);
      busy = n; ticks(200); for (int i = 0; i < nw; i++) golab(i, "w_long"); ticks(20000);
      ext[0] = 0; e = cyc; ticks(3000); ext[0] = 1; ticks(300); busy = 0; ticks(3000);
      w = 0; for (int i = 0; i < nw; i++) begin
        w += nlost[i];
        if (nlost[i] == 0) begin
          expect_ok(!running[i[1:0]] && Tw[i] == e + 3000 && last(i).Y == 3000, "WAIT on a busy bus");
          if (tr[i].size() > 0) a = tr[i][0]; end
      end
      $display("  busy bus, %0d of 8 clocks, %0d waiting: %0d LOST%s", n, nw, w,
               w == 0 ? $sformatf(", event taken %0d clocks after the edge", a.at - 2 - e) : "");
      if (w != 0 && n <= (nw == 1 ? 3 : 2)) fail("LOST on a bus that must be possible");
      for (int i = 0; i < nw; i++) stop[i[1:0]] = 1;
      tick();
    end
    // turns per STEP when it works through old log entries
    for (int k = 0; k < 3; k++) begin
      directed_setup("turns per STEP", 400000);
      golab(0, "read"); ticks(16); if (k == 1) toggle = 16; if (k == 2) toggle = 8;
      ticks(1000); toggle = 0; give_all(); until_done(3000); expect_lost(0, 0);
      a = tr[0][tr[0].size() - 92]; b = tr[0][tr[0].size() - 12];
      $display("  STEP over old entries, %0s: %0.2f turns per STEP", k == 0 ? "no edges" : k == 1 ? "an edge every second STEP" : "an edge every STEP", real'(b.at - a.at) / 320.0);
    end
  endtask

  task automatic long_waits(int len);
    rec_t r; longint s0, e1, rel;
    // ---- alive the whole time. T stays far behind, idle entries go by
    directed_setup($sformatf("WAIT for %0d", len), 4194304 - 400000);
    golab(0, "w_long"); golab(1, "w_tmo"); golab(2, "w_high"); golab(3, "s_adv"); s0 = cyc + 16; ticks(len);
    expect_ok(!running[1] === 1'b0 && tr[1].size() == 1 && tr[1][0].fl[6] && tr[1][0].T == {22'(s0 + 245760), 4'd0}, "the longest timeout");
    expect_ok(tr[0].size() == 0 && tr[2].size() == 0, "a WAIT ended by itself");
    ext[1] = 0; ticks(50); ext[0] = 0; e1 = cyc; ticks(100); ext[0] = 1; ticks(100);
    for (int i = 0; i < 3; i++) begin expect_ok(!running[i[1:0]], "still waiting"); expect_lost(i, 0); end
    expect_ok(tr[0][0].T == {22'(e1), 4'd0} && tr[0][1].X == 65535 && tr[0][3].Y == 100, "event and GAP after a long WAIT");
    expect_ok(Tw[1] == e1 && last(2).Y == 5 && Tw[2] == e1 - 50, "the second WAIT, and the escape");

    // ---- catching up: the edges are old, but still in the log. WAIT finds them. A STEP that reads is LOST, one that drives is LATE
    directed_setup($sformatf("catch up after %0d", len), 4194304 - 200000);
    golab(0, "w_catch"); golab(1, "w_step"); golab(2, "w_drive"); golab(3, "w_trk"); s0 = cyc + 16;
    ticks(100); ext[0] = 0; e1 = cyc; ticks(len); ext[0] = 1; ticks(20); give_all(); rel = cyc; ticks(2000);
    expect_ok(running == 0, "a thread hangs"); expect_lost(0, 0);
    expect_ok(find(0, "w_catch", 1).T == {22'(e1), 4'd0} && last(0).X == 65535 && Tw[0] == e1 + len, "WAIT must catch up");
    expect_lost(1, 1); expect_ok(Tw[1] == e1 + len && find(1, "w_step", 1).fl[5] && last(1).Y == 7, "STEP that reads: newest entry");
    expect_lost(2, 0); expect_ok(nlate[2] == 1 && last(2).T == {22'(s0 + 8), 4'd0} && pad_oe[2:1] == 3 && pad_out[2:1] == 2'b01, "a drive that is too old is LATE and happens");
    // sync renewed the place, and no TRK change came after it: trk is LOST and does nothing
    expect_lost(3, 1); expect_ok(Tw[3] >= rel + 100 && last(3).Y == 9, "trk after a sync");

    // ---- overtaken
    directed_setup("WAIT, overtaken", 500000);
    golab(0, "w_gone"); ticks(30); busy = 8; ticks(1500); busy = 0; ticks(10); give_all(); until_done(200);
    expect_lost(0, 1); r = find(0, "w_gone", 1);
    expect_ok(Tw[0] == pch[$] && r.fl == {1'b0, r.fl[5:4], 4'd0} && last(0).X == 65535 && last(0).Y == 8, "WAIT that lost its place");

    // ---- frozen: no timeout and no event may be made up. What is in the log is found
    directed_setup($sformatf("WAIT, frozen for %0d", len), 4194304 - 100000);
    golab(0, "w_tmo"); golab(1, "w_long"); golab(3, "w_step"); ticks(50); ext[0] = 0; e1 = cyc; ticks(20); freeze = 1; ticks(len);
    expect_ok(!running[0] && Tw[0] == e1 && tr[1].size() == 2 && running[1], "an event before the freeze");
    golab(0, "w_tmo"); golab(2, "w_long"); give_all(); ticks(300000);
    expect_ok(running[0] && tr[0].size() == 0 && running[2] && tr[2].size() == 0, "a WAIT that starts after the freeze");
    expect_ok(!running[3] && tr[3].size() > 3 && last(3).Y == 7 && find(3, "w_step", 1).fl[5], "a STEP that reads the frozen log");
    expect_ok(nlost[0] + nlost[1] + nlost[2] + nlost[3] == 0, "LOST while frozen");
    what = "long waits";
  endtask

  task automatic prog_load(string name); bit ok; load({dir, "/", name, ".txt"}, ok); if (!ok) fail({"no ", name}); endtask
  task automatic programs();
    bit [7:0] b, sent [$], reply [$]; int n;
    for (int st = 0; st < 3; st++) begin
      n = st == 0 ? 0 : st == 1 ? 25 : 60;
      for (int fast = 0; fast < 2; fast++) begin
        prog_load(fast != 0 ? "uart_rx_fast" : "uart_rx_slow"); directed_setup($sformatf("uart_rx, fast %0d, stalls %0d", fast, n), 4194304 - 20000);
        stallp = (fast != 0 && n == 60) ? 25 : n;         // 3 Mbaud leaves 5 turns per bit
        for (int k = 0; k < 40; k++) ub.push_back(k == 0 ? 8'h00 : k == 1 ? 8'hFF : 8'($urandom));
        sent = ub; ubit = fast != 0 ? 20.0 : 60e6 / 115200.0; uart = 1; ustart = cyc + 200; go(0, 0);
        ticks(int'(ubit * 401.0) + 3000); stallp = 0;
        expect_ok(got[0] == sent, $sformatf("bytes: %p, sent %p", got[0], sent)); expect_lost(0, 0); expect_ok(nirq[1] == 0, "framing error");
      end
      for (int fast = 0; fast < 2; fast++) begin
        prog_load(fast != 0 ? "uart_tx_fast" : "uart_tx_slow"); directed_setup($sformatf("uart_tx, fast %0d, stalls %0d", fast, n), 4194304 - 20000);
        stallp = (fast != 0 && n == 60) ? 25 : n; loop = 1; ubit = fast != 0 ? 20.0 : 60e6 / 115200.0;
        sent.delete(); for (int k = 0; k < 40; k++) sent.push_back(8'($urandom));
        go(0, 0); ticks(200); urx = 1; give[0] = sent; ticks(int'(ubit * 401.0) + 8000); stallp = 0;
        expect_ok(ugot == sent, $sformatf("bytes: %p, sent %p", ugot, sent)); expect_lost(0, 0); expect_ok(nlate[0] == 0, "LATE");
        stop[0] = 1; tick();
      end
      for (int rate = 0; rate < 3; rate++) begin
        prog_load("autobaud"); directed_setup($sformatf("uart_autobaud, rate %0d, stalls %0d", rate, n), 4194304 - 5000);
        stallp = n == 60 ? 40 : n;
        for (int k = 0; k < 16; k++) ub.push_back(k == 0 ? 8'h55 : 8'($urandom)); sent = ub;
        ubit = rate == 0 ? 37.0 : rate == 1 ? 520.0 : 3000.0; uart = 1; ustart = cyc + 300; go(0, 0);
        ticks(int'(ubit * 161.0) + 8000); stallp = 0;
        expect_ok(got[0] == sent, $sformatf("bytes: %p, sent %p", got[0], sent)); expect_lost(0, 0);
      end
      for (int fast = 0; fast < (st == 0 ? 2 : 1); fast++) begin
        prog_load(fast != 0 ? "spi_fast" : "spi_slow"); directed_setup($sformatf("spi_ctrl, fast %0d, stalls %0d", fast, n), 4194304 - 3000);
        stallp = st == 2 ? 40 : n; loop = 1; spi = 1; sent.delete(); reply.delete();
        for (int k = 0; k < 60; k++) begin b = 8'($urandom); sent.push_back(b); b = 8'($urandom); reply.push_back(b); end
        go(0, 0); tick(); give[0] = sent; ssend = reply;     // after the start, which empties the FIFO
        for (int k = 0; k < 60000 && got[0].size() < 40; k++) tick();
        stallp = 0; stop[0] = 1; ticks(3);
        expect_ok(got[0].size() == 40 && sgot.size() >= 40, "too few bytes");
        for (int k = 0; k < 40; k++) if (got[0][k] != reply[k] || sgot[k] != sent[k]) begin fail($sformatf("byte %0d: read %h, wanted %h. MOSI %h, wanted %h", k, got[0][k], reply[k], sgot[k], sent[k])); break; end
        expect_lost(0, 0); if (nlate[0] != 0) fail($sformatf("%0d LATE", nlate[0]));
      end
    end
    $display("  uart_rx and uart_tx 240 bytes each, uart_autobaud 144 bytes at three speeds, spi_ctrl 160 bytes each way: all right");
  endtask

  // ---------------------------------------------------------------- Y7
  task automatic fifos();
    bit [7:0] sent [$], b; int n, c0, c1, ch, cw, nx; longint at0 [4][$]; bit sees;
    for (int st = 0; st < 3; st++) begin
      // ---- 1,000 bytes through three threads. The host feeds and drains when it likes
      directed_setup($sformatf("chain, stalls %0d", st * 30), 4194304 - 30000);
      golab(0, "c_0"); golab(1, "c_1"); golab(2, "c_2"); tick(); stallp = st * 30; sent.delete();
      for (n = 0; n < 200000 && got[2].size() < 1000; n++) begin
        if (sent.size() < 1000 && give[0].size() == 0 && rnd(sent.size() % 200 < 100 ? 15 : 90) == 0) begin b = 8'($urandom); sent.push_back(b); give[0].push_back(b); end
        if (n % 700 == 0) drain = rnd(3) == 0 ? 0 : 1 + rnd(20);
        tick();
      end
      drain = 100; ticks(400); stallp = 0;
      expect_ok(got[2] == sent && got[2].size() == 1000, $sformatf("%0d bytes arrived, or they differ", got[2].size()));
      n_bytes += longint'(got[2].size());

      // ---- two threads and the host write into the same FIFO. The host looks at STATUS, and writes 40 clocks later
      directed_setup($sformatf("three writers, stalls %0d", st * 30), 4194304 - 30000);
      golab(0, "c_n0"); golab(1, "c_m0"); golab(2, "c_2"); tick(); stallp = st * 30; sees = 0; cw = 0; n = 0; nx = 0; drain = 30;
      while (n < 60000 && got[2].size() < 3000) begin
        if (n % 1500 == 0) drain = rnd(2) == 0 ? 2 : 60;
        if (n == nx) begin                                      // at any phase of the turns
          nx = n + 30 + rnd(24);
          if (sees) begin if (in_full[2]) fail("the host saw room, but the FIFO is full now"); give[2].push_back(8'h80 | 8'(cw % 128)); cw++; end
          sees = 1'(rnd(3) != 0) && !in_full[2] && give[2].size() == 0;
        end
        tick(); n++;
      end
      stop = '1; tick(); stallp = 0; c0 = 0; c1 = 0; ch = 0;
      foreach (got[2][k]) begin b = got[2][k];
        if (b[7]) begin if (b[6:0] != 7'(ch)) fail("the host's bytes are not in order"); ch++; end
        else if (b[6]) begin if (b[5:0] != 6'(c1)) fail("thread 1's bytes are not in order"); c1++; end
        else begin if (b[5:0] != 6'(c0)) fail("thread 0's bytes are not in order"); c0++; end
      end
      // without stalls the turns are in lock step, and the fixed order may let thread 0 win every time. Only the order is checked then
      expect_ok(c0 > 100 && (c1 > 100 || (st == 0 && c1 > 0)) && ch > 50 && cw - ch <= 9, $sformatf("bytes: %0d, %0d, host %0d of %0d", c0, c1, ch, cw));
      n_bytes += longint'(got[2].size());
      if (st == 0) $display("  three writers on one FIFO: %0d and %0d from threads, %0d from the host, all in order", c0, c1, ch);
    end
    // ---- a thread that pushes into its own FIFO
    directed_setup("own FIFO", 5000); golab(3, "c_self"); ticks(4000); n = 0;
    foreach (tr[3][k]) if (int'(tr[3][k].pc) == label["c_self"] + 3) begin n++; expect_ok(tr[3][k].Y == ((tr[3][k].X - 1) & 255), "own byte"); end
    expect_ok(n > 100, "own FIFO"); stop = '1; tick();
    // ---- start empties both FIFOs, stop does not
    directed_setup("start and stop", 6000); drain = 0;
    golab(0, "c_n0"); golab(2, "c_2"); ticks(400);
    expect_ok(!out_empty[2] && core.level[2] == 3, "FIFOs should be full"); stop = '1; tick(); ticks(5);
    expect_ok(!out_empty[2] && core.level[2] == 3, "a stop must leave the FIFOs");
    by_hand = 1; in_push[2] = 1; in_din = 8'hA1; tick(); expect_ok(in_full[2] && core.level[2] == 4, "the host may use the last place");
    in_push[2] = 1; in_din = 8'hA2; tick(); expect_ok(in_full[2] && core.level[2] == 4, "a push into a full FIFO is ignored"); by_hand = 0; in_push = 0; golab(2, "count"); ticks(2);
    expect_ok(out_empty[2] && core.in_empty[2] && core.level[2] == 0, "a start must empty the FIFOs"); stop = '1; tick();

    // ---- ld and st cost the thread one turn, and the others none. Then the host, with a free turn and without
    for (int k = 0; k < 5; k++) begin                               // the last run: ld, st and the host together
      directed_setup($sformatf("turns, run %0d", k), 7000);
      for (int j = 0; j < 512; j++) begin used[j] = j < 400 || j == 500; shadow[j] = prog.g_ff.mem[j]; end
      for (int i = 1; i < 4; i++) golab(i, "count");
      if (k == 1 || k == 4) golab(0, "m_mem"); if (k == 3) golab(0, "count");
      tick(); h_max = 0; n = int'(n_hw + n_hr); if (k >= 2) hammer = k == 4 ? 100 : 10; if (k == 1) prog.g_ff.mem[500] = '1; ticks(4000); hammer = 0; ticks(20); n = int'(n_hw + n_hr) - n;
      c0 = 0;
      for (int i = 1; i < 4; i++) begin
        if (k == 0) foreach (tr[i][m]) at0[i].push_back(tr[i][m].at);
        else c0 += at0[i].size() - tr[i].size();
        if (k == 1 || k == 2) foreach (tr[i][m]) if (tr[i][m].at != at0[i][m]) begin fail($sformatf("thread %0d lost a turn", i)); break; end
      end
      if (k == 1) expect_ok(tr[0][40].at - tr[0][0].at == 280, $sformatf("ld, ld, st, jmp take %0d clocks, not 28", (tr[0][40].at - tr[0][0].at) / 10));
      if (k == 2) begin expect_ok(n > 40 && h_max <= 3, "a free turn within 4 clocks"); $display("  one thread stopped: %0d host accesses, longest wait %0d clocks, no turn lost", n, h_max); end
      if (k == 3) begin c0 += at0[1].size() - tr[0].size(); expect_ok(n > 40 && h_max <= 4 && c0 <= n + 1, "stolen turns"); $display("  all threads running: %0d host accesses, longest wait %0d clocks, %0d turns lost", n, h_max, c0); end
      if (k == 1 || k == 4) expect_ok(prog.g_ff.mem[500] == {16'd0, prog.g_ff.mem[0][15:0]}, "st writes 16 bits and clears the rest");
      if (k == 4) for (int j = 0; j < 512; j++) if (j != 500 && prog.g_ff.mem[j] !== shadow[j]) begin fail($sformatf("word %0d is not what the host wrote", j)); break; end
      stop = '1; tick();
    end
    // ---- a start in the middle of ld and st, at every phase
    for (int k = 0; k < 64; k++) begin
      directed_setup($sformatf("restart during ld and st, %0d", k), 8000);
      golab(0, "m_mem"); golab(1, "count"); ticks(60 + k); golab(0, "m_mem"); ticks(100);
      foreach (tr[0][m]) if (int'(tr[0][m].pc) != label["m_mem"] + m % 4) begin fail("wrong order after a restart"); break; end
      expect_ok(tr[0].size() > 10, "did not restart"); foreach (tr[1][m]) if (int'(tr[1][m].pc) != label["count"] + m % 3) begin fail("the other thread"); break; end
      stop = '1; tick(); foreach (img[a]) if (used[a] && a < 400 && a != 500 && prog.g_ff.mem[a] != img[a] && int'(a) != label["react"] + 1) begin fail($sformatf("word %0d changed", a)); break; end
    end
    // ---- the same, but another program starts: nothing of the old ld or st may be left over
    for (int k = 0; k < 64; k++) begin
      directed_setup($sformatf("another program after ld and st, %0d", k), 8000);
      golab(0, "m_mem"); golab(1, "count"); ticks(60 + k); golab(0, "count"); ticks(60);
      expect_ok(tr[0].size() > 10, "did not restart");
      foreach (tr[0][m]) if (int'(tr[0][m].pc) != label["count"] + m % 3 || tr[0][m].ir != tr[1][m].ir || tr[0][m].X != tr[1][m].X || tr[0][m].Y != tr[1][m].Y) begin fail("the new program differs"); break; end
      stop = '1; tick();
    end
    // ---- a stop at every phase: st has written if and only if it is in the trace
    for (int k = 0; k < 64; k++) begin
      directed_setup($sformatf("stop during st, %0d", k), 9000);
      golab(0, "m_mem"); ticks(30 + k); stop[0] = 1; tick(); ticks(8); n = 0;
      foreach (tr[0][m]) if (tr[0][m].ir[31:26] == 6'b101_011) n++;
      expect_ok(n > 0 && n == n_tw, $sformatf("%0d st finished, %0d words written", n, n_tw));
    end
    what = "fifos";
  endtask

  task automatic long_pull();
    bit [7:0] sent [$];
    prog_load("uart_tx_slow"); directed_setup("a pull that waits for 3 million clocks", 4194304 - 1500000);
    loop = 1; ubit = 60e6 / 115200.0; go(0, 0);
    for (int k = 0; k < 3; k++) begin
      ticks(k == 2 ? 5000000 : 3000000); urx = 1; sent.push_back(8'h5A + 8'(k)); give[0].push_back(sent[k]); ticks(8000);
      expect_ok(ugot == sent, $sformatf("bytes: %p, sent %p", ugot, sent)); expect_lost(0, 0); expect_ok(nlate[0] == 0, "LATE");
    end
    what = "long pull";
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
      else if (part >= 6 && part <= 10 && NT == 4) long_tests(part - 6);
      else if (part == 11) measure();
      else if (part == 12) long_waits(3000000);
      else if (part == 13) long_waits(5000000);
      else if (part == 14) programs();
      else if (part == 15) fifos();
      else if (part == 16) long_pull();
    end
    $display("core part %0d, NT = %0d: %0d clocks, %0d case runs, %0d instructions, %0d actions, %0d bytes, %0d irq and %0d st compared", part, NT, total, n_runs, n_ins, n_acts, n_bytes, n_irqs, n_sts);
    if (n_hw != 0) $display("  host in program memory: %0d writes, %0d reads, longest wait %0d clocks", n_hw, n_hr, h_max);
    $display("  queue full for %0d clocks. restarts next to running threads %0d. turns checked %0d: ahead %0d, more than 2^20 behind %0d, too old %0d", n_full, n_restart, n_turn, n_ahead, n_behind, n_old);
    if (n_blind != 0) $display("  KNOWN DEVIATION, Q23: %0d turns where an event over 2^22 clocks old should count as too old, and does not", n_blind);
    if (part < 4 && n_ins == 0) fail("nothing was compared");
    if (part >= 7 && part <= 13 && part != 11 && (n_old == 0 || n_behind == 0)) fail("nothing was too old");
    if (errors == 0) $display("PASS tb_core"); else $display("FAIL tb_core: %0d errors", errors);
    $finish;
  end
endmodule
