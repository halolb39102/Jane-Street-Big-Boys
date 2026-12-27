// hs_host with the real core, log and memories, driven only by an SPI controller that has its own time base.
//   +part=0      registers, STATUS, IRQ, RUN, freeze, thread state
//   +part=1      512 words of program memory and 1,024 of log memory in one burst, also next to threads that use ld and st. FIFOs
//   +part=2      CS goes high after every possible bit, then a good transfer
//   +part=3..9   1,000 random transfers each at one SCK rate, next to running threads
//   +part=10     looks for the fastest SCK
// The pads take 5 ns each way. The controller looks at MISO 5 ns before SCK rises, and again at the end of the high phase.
// Built with Verilator. Times are picoseconds.
`timescale 1ps/1ps
`default_nettype none
module tb_host;
  parameter NT = 4;
  localparam int TC = 16666;                        // 60 MHz
  localparam int PAD = 5000;
  bit clk = 0, rst_n = 0, sck_c = 0, mosi_c = 0, cs_c = 1, ext = 0;
  always #(TC/2) clk = ~clk;
  wire sck, mosi, cs_n, miso, miso_c;
  assign #(PAD) sck = sck_c;
  assign #(PAD) mosi = mosi_c;
  assign #(PAD) cs_n = cs_c;
  assign #(PAD) miso_c = miso;

  wire pin_irq, pin_fault, pin_running, pm_req, pm_gnt, lm_req, lm_gnt, m_we, frozen, replay;
  wire [31:0] pm_dout, lm_dout, m_din, st_val, newest, wr_data, mem_din, pmem_din;
  wire [9:0]  m_addr, watch, mem_addr;
  wire [NT-1:0] start, stop, running, lost_st, in_push, in_full, out_pop, out_empty, c_late, c_lost, c_ill, rd_req, rd_gnt, rd_valid;
  wire [9*NT-1:0] start_pc;  wire [16*NT-1:0] map, poly;  wire [4*NT-1:0] trk, od, val, oe;
  wire [5:0] st_sel;  wire [7:0] in_din;  wire [8*NT-1:0] out_dout;  wire [3:0] c_irq;
  wire c_freeze, logdrop, wr_valid, mem_en, mem_we, pm_en, pm_we;
  wire [21:0] now, horizon, replay_h;  wire [10:0] seq, replay_n;  wire [8:0] pm_addr;  wire [10*NT-1:0] rd_addr;
  bit [9:0] pads = '1;  bit wiggle = 0;

  // slow = 1: each request waits up to 40 clocks more before the core or the log sees it. There is time for 60
  bit slow = 0;  int hc = 0;
  wire hold = slow && hc != 0, pm_gnt_c, lm_gnt_c;
  always @(posedge clk) if (!(pm_req || lm_req) || pm_gnt || lm_gnt) hc <= int'($urandom_range(40)); else if (hc > 0) hc <= hc - 1;
  assign pm_gnt = pm_gnt_c && !hold;
  assign lm_gnt = lm_gnt_c && !hold;

  // events that the bench adds. inj_c: exactly in the clock in which the host clears something
  bit [13:0] inj = 0, inj_c = 0;  bit [3:0] inji = 0, inji_c = 0;  bit inj_f = 0;
  wire       clearing = (dut.clr != 0) || (dut.clr_i != 0);
  wire [13:0] ev  = inj | (clearing ? inj_c : 14'd0);
  wire [3:0]  evi = inji | (clearing ? inji_c : 4'd0);

  hs_host #(.NT(NT)) dut (.clk, .rst_n, .sck, .mosi, .cs_n, .ext_freeze(ext), .miso, .pin_irq, .pin_fault, .pin_running,
    .pm_req, .pm_gnt, .pm_dout, .lm_req, .lm_gnt, .lm_dout, .m_we, .m_addr, .m_din, .start, .stop, .start_pc, .map, .trk, .od,
    .poly, .running, .lost_st, .st_sel, .st_val, .in_push, .in_din, .in_full, .out_pop, .out_dout, .out_empty,
    .set_late(c_late | ev[0 +: NT]), .set_lost(c_lost | ev[4 +: NT]), .set_illegal(c_ill | ev[8 +: NT]),
    .set_logdrop(logdrop | ev[13]), .set_freeze(c_freeze | inj_f), .set_irq(c_irq | evi), .now, .seq, .watch, .frozen, .replay,
    .replay_h, .replay_n);
  hs_log #(.NT(NT)) log (.clk, .rst_n, .pads, .watch, .freeze(frozen | replay), .now, .horizon, .logdrop, .wr_valid, .seq, .wr_data,
    .newest, .rd_req, .rd_addr, .rd_gnt, .rd_valid, .mem_en, .mem_we, .mem_addr, .mem_din,
    .h_req(lm_req && !hold), .h_we(m_we), .h_addr(m_addr), .h_din(m_din), .h_gnt(lm_gnt_c));
  hs_log_mem  #(.SRAM(0)) mem (.clk, .en(mem_en), .we(mem_we), .addr(mem_addr), .din(mem_din), .dout(lm_dout));
  hs_prog_mem #(.SRAM(0)) prog (.clk, .en(pm_en), .we(pm_we), .addr(pm_addr), .din(pmem_din), .dout(pm_dout));
  hs_core #(.NT(NT)) core (.clk, .rst_n, .now, .horizon, .frozen, .seq, .newest, .wr_valid, .wr_data, .rd_req, .rd_addr, .rd_gnt,
    .rd_data(lm_dout), .pm_en, .pm_we, .pm_addr, .pm_din(pmem_din), .pm_dout, .h_req(pm_req && !hold), .h_we(m_we), .h_addr(m_addr[8:0]),
    .h_din(m_din), .h_gnt(pm_gnt_c), .start, .stop, .start_pc, .map, .trk, .od, .poly, .lost_st, .in_push, .in_din, .in_full,
    .out_pop, .out_dout, .out_empty, .set_irq(c_irq), .running, .set_lost(c_lost), .set_illegal(c_ill), .set_freeze(c_freeze),
    .set_late(c_late), .st_sel, .st_val, .val, .oe);

  int errors = 0, n_xfer = 0, n_words = 0, part = 0;
  string what = "", dir;
  task automatic fail(string s); errors++; if (errors <= 12) $display("%s: %s", what, s); endtask
  task automatic ok(bit c, string s); if (!c) fail(s); endtask
  function automatic int rnd(int n); return int'($urandom_range(n - 1)); endfunction
  function automatic bit [31:0] wide(bit [16*NT-1:0] v); return 32'(v); endfunction

  // longest wait of the host for a memory
  int pw = 0, pwmax = 0;
  always @(posedge clk) begin
    if (pm_req && !pm_gnt) pw++; else begin if (pm_req && pw + 1 > pwmax) pwmax = pw + 1; pw = 0; end
    if (wiggle && $urandom_range(5) == 0) pads <= 10'($urandom);
  end
  // MISO is 0 while CS is high. The synchronizer needs 3 clocks to see it
  int csh = 0;
  always @(posedge clk) begin
    csh <= cs_n ? csh + 1 : 0;
    if (rst_n && csh > 4 && miso) fail("MISO must be 0 while CS is high");
  end

  // ================================================================ the controller
  int lo = 4*TC, hi = 4*TC, setup = 5000;           // SCK low and high, in ps
  bit unstable = 0;
  task automatic rate(real r, real duty = 0.5); lo = int'(r * TC * (1.0 - duty)); hi = int'(r * TC) - lo; endtask
  task automatic sbit(bit o, output bit i);
    bit j;
    mosi_c = o; #(lo - setup); i = miso_c; #(setup); sck_c = 1; #(hi - 1); j = miso_c; #1; sck_c = 0;
    if (i !== j) unstable = 1;
  endtask
  task automatic sel(); #(1 + rnd(3 * TC)); cs_c = 0; #(TC + 1 + rnd(TC)); endtask
  task automatic desel(); #(lo); cs_c = 1; mosi_c = 1'($urandom); #(4 * TC + rnd(TC)); n_xfer++; endtask
  task automatic sbyte(bit [7:0] o, output bit [7:0] i); for (int k = 7; k >= 0; k--) sbit(o[k], i[k]); endtask
  task automatic head(bit w, int space, int addr);
    bit [7:0] d;
    sel(); sbyte({w, 3'(space), 4'(addr >> 8)}, d); ok(d == 0, "MISO during byte 1"); sbyte(8'(addr), d); ok(d == 0, "MISO during byte 2");
    if (!w) begin sbyte(8'($urandom), d); ok(d == 0, "MISO during byte 3"); end
  endtask
  task automatic word(bit [31:0] o, output bit [31:0] i); for (int k = 31; k >= 0; k--) sbit(o[k], i[k]); n_words++; endtask
  bit [31:0] buff [$];
  task automatic rd(int space, int addr, int n);
    bit [31:0] d; buff.delete(); head(0, space, addr); repeat (n) begin word($urandom, d); buff.push_back(d); end desel();
  endtask
  task automatic wrn(int space, int addr);          // writes buff
    bit [31:0] d; head(1, space, addr); foreach (buff[k]) begin word(buff[k], d); ok(d == 0, "MISO during a write"); end desel();
  endtask
  task automatic wr1(int space, int addr, bit [31:0] v); buff.delete(); buff.push_back(v); wrn(space, addr); endtask
  task automatic rd1(int space, int addr, output bit [31:0] v); rd(space, addr, 1); v = buff[0]; endtask
  task automatic expect1(int space, int addr, bit [31:0] v, string s);
    bit [31:0] d; rd1(space, addr, d); ok(d === v, $sformatf("%s: read %h, not %h", s, d, v));
  endtask
  bit [7:0] bytes [$];
  task automatic frd(int thr, int n); bit [7:0] d; bytes.delete(); head(0, 3, thr); repeat (n) begin sbyte(8'($urandom), d); bytes.push_back(d); end desel(); endtask
  task automatic fwr(int thr); bit [7:0] d; head(1, 3, thr); foreach (bytes[k]) sbyte(bytes[k], d); desel(); endtask
  task automatic idle(int n); repeat (n) @(negedge clk); endtask
  task automatic reset(); cs_c = 1; sck_c = 0; #(3*PAD); rst_n = 0; idle(4); rst_n = 1; idle(20); endtask

  // ================================================================ programs
  int label [string]; bit [31:0] img [512];
  task automatic load_file();
    int f, a; bit [31:0] b; string k, s;
    foreach (img[i]) img[i] = 0;
    f = $fopen({dir, "/directed.txt"}, "r"); if (f == 0) begin fail("no directed.txt"); return; end
    while ($fscanf(f, "%s", k) == 1)
      if (k == "P") begin void'($fscanf(f, "%h %h", a, b)); img[a] = b; end
      else begin void'($fscanf(f, "%s %h", s, a)); label[s] = a; end
    $fclose(f);
  endtask
  task automatic load_prog(); buff.delete(); foreach (img[i]) buff.push_back(img[i]); wrn(1, 0); endtask
  task automatic go(int mask, string l); if (!label.exists(l)) fail({"no label ", l}); for (int t = 0; t < NT; t++) if (mask[t]) wr1(0, 18 + 4*t, label[l]); wr1(0, 1, mask); endtask

  // ================================================================ part 0
  function automatic bit [31:0] mask_of(int a);     // bits that can be written and read back
    if (a == 5) return 31;  if (a == 8) return 'h3FF;  if (a == 9) return 'hF;  if (a == 10) return 'h3FFFFF;  if (a == 11) return 'h7FF;
    if (a >= 16 && a < 16 + 4*NT) case (a % 4) 0: return 'hFFFFFF; 1: return 'hFFFF; 2: return 'h1FF; default: return 0; endcase
    return 0;
  endfunction
  function automatic bit [31:0] reset_of(int a);
    if (a == 0) return 'h48534431;  if (a == 2) return ((1 << NT) - 1) << 24;  if (a == 8) return 'h3FF;
    if (a >= 16 && a < 16 + 4*NT && a % 4 == 0) return 'h100000;
    return 0;
  endfunction
  task automatic registers();
    bit [31:0] v, d, m [32]; int n0; bit [21:0] n1;
    what = "reset values"; load_file();
    ok(watch == '1 && !pin_irq && !pin_fault && !pin_running && !frozen, "pins after reset");
    rd(0, 0, 4096);
    foreach (buff[a]) if (a != 6 && a != 7) ok(buff[a] === reset_of(a), $sformatf("register %h reads %h, not %h", a, buff[a], reset_of(a)));
    ok(buff[7] != 0 && buff[7] < 100, "LOG_SEQ");
    what = "write and read back";
    for (int r = 0; r < 12; r++) begin
      for (int a = 0; a < 32; a++) m[a] = reset_of(a);
      if (r > 0) for (int a = 5; a < 32; a++) begin   // RUN, CLEAR and IRQ are below
        v = r == 1 ? '1 : r == 2 ? 0 : r < 8 ? $urandom : 32'd1 << (4*r - 32 + rnd(4)); if (a == 9) v &= ~32'd9;
        wr1(0, a, v); m[a] = mask_of(a) == 0 ? reset_of(a) : v & mask_of(a);
      end
      rd(0, 5, 27); foreach (buff[k]) if (k != 1 && k != 2) ok(buff[k] === m[k+5], $sformatf("register %h reads %h, not %h", k+5, buff[k], m[k+5]));
      ok(watch == m[8][9:0] && replay_h == m[10][21:0] && replay_n == m[11][10:0] && !frozen, "outputs");
      for (int t = 0; t < NT; t++) ok({trk[4*t +: 4], od[4*t +: 4], map[16*t +: 16]} == m[16+4*t][23:0] && poly[16*t +: 16] == m[17+4*t][15:0]
                                      && start_pc[9*t +: 9] == m[18+4*t][8:0], "thread outputs");
    end
    what = "addresses that do not exist";
    buff.delete(); for (int k = 0; k < 300; k++) buff.push_back('1); wrn(0, 32);
    for (int s = 4; s < 8; s++) begin buff.delete(); for (int k = 0; k < 70; k++) buff.push_back('1); wrn(s, 0); end
    wr1(0, 2, '1); wr1(0, 6, '1); wr1(0, 7, '1); wr1(0, 'h13, '1); wr1(0, 'h801, '1);
    for (int s = 5; s < 8; s++) begin rd(s, 0, 40); foreach (buff[k]) ok(buff[k] === 0, "a space that does not exist"); end
    rd(0, 'h101, 40); foreach (buff[k]) ok(buff[k] === 0, "a register that does not exist");
    rd(0, 5, 27); foreach (buff[k]) if (k != 1 && k != 2) ok(buff[k] === m[k+5], "it changed something else");
    ok(running == 0 && dut.status == 0, "it changed something else");

    what = "NOW and LOG_SEQ"; reset();
    for (int k = 0; k < 50; k++) begin
      fork rd1(0, 6, v); begin @(posedge dut.act); @(negedge clk); n1 = now; end join
      ok(v == 32'(n1), $sformatf("NOW reads %h, it was %h", v, n1));
    end
    wiggle = 1; for (int k = 0; k < 50; k++) begin
      fork rd1(0, 7, v); begin @(posedge dut.act); @(negedge clk); n1 = 22'(seq); end join
      ok(v == 32'(n1), $sformatf("LOG_SEQ reads %h, it was %h", v, n1));
    end wiggle = 0;

    // ---- STATUS. Every bit alone, sticky, cleared alone, and set in the clock of the clear
    for (int b = 0; b < 14; b++) if (b == 12 || b == 13 || b % 4 < NT) for (int e = 0; e < 5; e++) if (b != 12) begin
      what = $sformatf("STATUS bit %0d", b); reset(); wr1(0, 5, 'h10);
      ok(!pin_fault && !pin_irq, "pins"); @(negedge clk) inj = 14'd1 << b; @(negedge clk) inj = 0; idle(3);
      ok(pin_fault && pin_irq, "pins must be high"); expect1(0, 2, reset_of(2) | 32'd1 << b, "set"); expect1(0, 4, 'h10, "IRQ 4");
      wr1(0, 3, 32'hFFFFFFFF ^ (32'd1 << b)); expect1(0, 2, reset_of(2) | 32'd1 << b, "sticky"); expect1(0, 3, 0, "CLEAR reads");
      if (b >= 4 && b < 8) ok(lost_st == NT'(1 << (b - 4)), "lost_st");
      wr1(0, 4, 'h10); idle(3); ok(!pin_irq && pin_fault, "IRQ is cleared alone"); expect1(0, 4, 0, "IRQ 4 cleared");
      inj_c = 14'd1 << b; wr1(0, 3, 32'd1 << b); inj_c = 0; expect1(0, 2, reset_of(2) | 32'd1 << b, "set and clear in one clock");
      expect1(0, 4, 'h10, "IRQ 4 again");
      inj_c = 14'd1 << b; wr1(0, 4, 'h10); inj_c = 0; expect1(0, 4, 'h10, "IRQ 4: set and clear in one clock");
      wr1(0, 3, 32'd1 << b); wr1(0, 4, 'h1F); expect1(0, 2, reset_of(2), "cleared"); expect1(0, 4, 0, "IRQ cleared"); idle(3); ok(!pin_fault && !pin_irq, "pins must be low");
    end
    for (int b = 0; b < 4; b++) begin
      what = $sformatf("IRQ bit %0d", b); @(negedge clk) inji = 4'd1 << b; @(negedge clk) inji = 0; idle(3); expect1(0, 4, 1 << b, "set");
      wr1(0, 5, 'h1F ^ (1 << b)); ok(!pin_irq, "not enabled"); wr1(0, 5, 1 << b); ok(pin_irq, "enabled");
      wr1(0, 4, 'h1F ^ (1 << b)); expect1(0, 4, 1 << b, "sticky"); inji_c = 4'd1 << b; wr1(0, 4, 'h1F); inji_c = 0; expect1(0, 4, 1 << b, "set and clear in one clock");
      wr1(0, 4, 1 << b); expect1(0, 4, 0, "cleared"); ok(!pin_irq && !pin_fault, "pins");
    end

    // ---- freeze
    for (int w = 0; w < 6; w++) begin
      what = $sformatf("freeze, way %0d", w); reset(); wr1(0, 9, w == 2 ? 2 : w == 3 ? 4 : 0); expect1(0, 9, w == 2 ? 2 : w == 3 ? 4 : 0, "LOGCTL");
      wiggle = 1;
      if (w == 0) wr1(0, 9, 1);
      if (w == 1) begin @(negedge clk) inj_f = 1; @(negedge clk) inj_f = 0; end
      if (w == 2 || w == 4) begin @(negedge clk) inj = 14'h10; @(negedge clk) inj = 0; end
      if (w == 3 || w == 5) begin #(rnd(TC)); ext = 1; #(3*TC); ext = 0; end
      idle(8); ok(frozen == (w < 4), "frozen"); n0 = int'(seq); idle(100); ok((int'(seq) == n0) == (w < 4), "the log");
      expect1(0, 2, reset_of(2) | (w < 4 ? 'h10000 : 0) | (w == 2 || w == 4 ? 'h10 : 0), "STATUS"); rd1(0, 9, v); ok(v[0] == (w < 4), "LOGCTL bit 0 is the state");
      if (w == 0) begin
        @(negedge clk); fork wr1(0, 9, 0); begin @(posedge dut.wr_ctl); inj_f = 1; @(negedge clk); @(negedge clk); inj_f = 0; end join
        ok(frozen, "a freeze in the clock in which the host ends it");
      end
      wr1(0, 9, 0); ok(!frozen, "the host ends it"); idle(100); ok(int'(seq) != n0, "the log goes on"); wiggle = 0;
      if (w < 4) begin rd1(0, 2, v); ok(v[13], "LOGDROP after a freeze, see Q17"); end
    end
    what = "freeze pin high at reset"; ext = 1; reset(); wr1(0, 9, 4); idle(10); ok(!frozen, "no edge, no freeze"); ext = 0; idle(5); ok(!frozen, "falling edge"); ext = 1; idle(5); ok(frozen, "rising edge"); ext = 0;

    // ---- RUN
    what = "RUN"; reset(); load_prog(); for (int t = 0; t < NT; t++) wr1(0, 18 + 4*t, label["count"]);
    for (int k = 0; k < 40; k++) begin
      bit [NT-1:0] was, st, sp; bit [25:0] t0; bit seen; was = running; st = NT'($urandom); sp = NT'($urandom); seen = 0;
      fork wr1(0, 1, {24'($urandom), 4'(sp), 4'(st)}); begin
        while (start == 0 && stop == 0 && !(st == 0 && sp == 0)) @(negedge clk);
        ok(start == st && stop == sp, "one clock for all"); t0 = {now + 22'd16, 4'd0}; @(negedge clk); ok(start == 0 && stop == 0 || (st | sp) == 0, "one clock long");
        for (int t = 0; t < NT; t++) if (st[t]) ok(core.t[t] == t0, "threads of one write must have the same T");
      end join
      ok(running == ((was & ~sp) | st), "running"); expect1(0, 1, 32'(running), "RUN reads"); ok(pin_running == (running != 0), "pin");
    end
    wr1(0, 1, 'hF0); wr1(0, 1, 'hFFFFFF00); expect1(0, 1, 0, "all stopped");

    // ---- space 4
    what = "thread state";
    for (int r = 0; r < 6; r++) begin
      @(negedge clk);
      for (int t = 0; t < NT; t++) begin
        core.x[t] = 16'($urandom); core.y[t] = 16'($urandom); core.osr[t] = 16'($urandom); core.isr[t] = 16'($urandom); core.cnt[t] = 8'($urandom);
        core.crc[t] = 16'($urandom); core.per[t] = 16'($urandom); core.perf[t] = 4'($urandom); core.t[t] = 26'($urandom); core.pc[t] = 9'($urandom);
        core.f_run[t] = 3'($urandom); core.f_ev[t] = 4'($urandom); core.f_mis[t] = 1'($urandom); core.f_lin[t] = 1'($urandom); core.f_to[t] = 1'($urandom); core.gap[t] = 16'($urandom);
      end
      rd(4, 0, 80);
      foreach (buff[a]) begin
        int t; t = a / 16; v = 0;
        if (t < NT) case (a % 16)
          0: v = 32'(core.x[t]); 1: v = 32'(core.y[t]); 2: v = 32'(core.osr[t]); 3: v = 32'(core.isr[t]); 4: v = 32'(core.cnt[t]); 5: v = 32'(core.crc[t]);
          6: v = {12'd0, core.per[t], core.perf[t]}; 7: v = 32'(core.t[t]); 8: v = 32'(core.w_mark[75*t +: 26]); 9: v = 32'(core.pc[t]);
          10: v = {22'd0, core.f_run[t], core.f_ev[t], core.f_mis[t], core.f_lin[t], core.f_to[t]}; 11: v = 32'(core.gap[t]); default: ;
        endcase
        ok(buff[a] === v, $sformatf("n = %0d of thread %0d reads %h, not %h", a % 16, t, buff[a], v));
      end
    end
    // MARK of a thread that has one
    go(1, "o_mark"); idle(200); wr1(0, 1, 'hF0); rd1(4, 8, v); ok(v != 0 && v == 32'(core.w_mark[25:0]), "MARK");
  endtask

  // ================================================================ part 1
  task automatic memories();
    bit [31:0] a [1024], v; int n; bit [7:0] sent [$];
    load_file(); what = "512 words in one burst";
    for (int r = 0; r < 3; r++) begin
      if (r == 2) begin load_prog(); go((1 << NT) - 1, "m_mem"); end                // every thread uses ld and st all the time
      for (int k = 0; k < 512; k++) a[k] = (r == 2 && k < 505) ? prog.g_ff.mem[k] : $urandom;
      buff.delete(); for (int k = (r == 2 ? 505 : 0); k < 512; k++) buff.push_back(a[k]);
      if (r == 2) begin wrn(1, 505); end
      else begin for (int k = 0; k < 8; k++) buff.push_back('1); wrn(1, 0); end      // 8 words too many: they must not wrap to 0
      for (int k = 0; k < 512; k++) if (r != 2 || k != 500) ok(prog.g_ff.mem[k] === a[k], $sformatf("word %0d is %h, not %h", k, prog.g_ff.mem[k], a[k]));
      rd(1, 0, 520); foreach (buff[k]) if (r != 2 || k != 500) ok(buff[k] === (k < 512 ? a[k] : 0), $sformatf("word %0d reads %h", k, buff[k]));
    end
    ok(running == '1, "threads must go on"); $display("  next to %0d threads that use ld and st all the time, the host waits at most %0d clocks for program memory", NT, pwmax);
    ok(pwmax <= 12, "the host waits too long for program memory");

    what = "log memory"; wiggle = 1; reset(); load_prog();
    rd(2, 0, 20); foreach (buff[k]) ok(buff[k] === 0, "not frozen: reads 0");
    idle(8000); ok(seq > 1024 || now > 6000, "log"); go((1 << NT) - 1, "s_gap"); wr1(0, 9, 1); idle(4);
    for (int k = 0; k < 1024; k++) a[k] = mem.g_ff.mem[k];
    wr1(2, 5, '1);                                                                   // not in replay mode: no write
    rd(2, 0, 1030); foreach (buff[k]) ok(buff[k] === (k < 1024 ? a[k] : 0), $sformatf("log word %0d reads %h, not %h", k, buff[k], a[k % 1024]));
    wr1(0, 9, 8);                                                                    // replay mode
    buff.delete(); for (int k = 0; k < 1026; k++) begin v = $urandom; if (k < 1024) a[k] = v; buff.push_back(v); end wrn(2, 0);
    for (int k = 0; k < 1024; k++) ok(mem.g_ff.mem[k] === a[k], "writing the log in replay mode");
    rd(2, 0, 1024); foreach (buff[k]) ok(buff[k] === a[k], "reading it back"); wiggle = 0;

    what = "FIFOs"; reset(); load_prog();
    for (int t = 0; t < NT; t++) begin
      bytes = '{8'h11, 8'h82, 8'hF3, 8'h04}; foreach (bytes[k]) bytes[k] ^= 8'(t); fwr(t); expect1(0, 2, ((1 << NT) - 1 - (1 << t)) << 24, "four bytes fill it");
      bytes = '{8'hEE}; fwr(t); expect1(0, 2, (((1 << NT) - 1 - (1 << t)) << 24) | 'h1000, "a fifth sets HOSTERR"); wr1(0, 3, 'h1000);
      ok(core.level[t] == 4, "level");
      frd(t, 1); ok(bytes[0] == 0, "empty reads 0"); expect1(0, 2, (((1 << NT) - 1 - (1 << t)) << 24) | 'h1000, "reading an empty one sets HOSTERR"); wr1(0, 3, 'h1000);
      wr1(0, 1, 16 << t); wr1(0, 18 + 4*t, label["h_echo"]); core.running[t] = 1; core.pc[t] = 9'(label["h_echo"]);    // a start would empty the FIFO
      idle(200); expect1(0, 2, reset_of(2) | 1 << (20 + t), "it comes back"); frd(t, 4);
      foreach (bytes[k]) ok(bytes[k] == ({8'h11, 8'h82, 8'hF3, 8'h04}[8*(3-k) +: 8] ^ 8'(t)), $sformatf("byte %0d is %h", k, bytes[k])); expect1(0, 2, reset_of(2), "no error, empty again");
    end
    go((1 << NT) - 1, "h_echo"); expect1(3, 4, 0, "FIFO that does not exist"); bytes = '{8'h55}; fwr(4); fwr(2047); idle(200); expect1(0, 2, reset_of(2), "no FIFO, no error");
    // a burst longer than the FIFO: the thread empties it during the burst
    sent.delete(); bytes.delete(); repeat (200) bytes.push_back(8'($urandom)); sent = bytes;
    fork fwr(1); begin
      n = 0; repeat (100000) begin @(negedge clk); if (n < 200 && !out_empty[1]) begin ok(out_dout[15:8] == sent[n], "byte in a burst"); force core.th[1].out_fifo.pop = 1; @(negedge clk); release core.th[1].out_fifo.pop; n++; end if (n == 200) break; end
    end join
    ok(n == 200, $sformatf("%0d of 200 bytes", n)); expect1(0, 2, reset_of(2), "no error in a long burst");
  endtask

  // ================================================================ part 2
  task automatic cut(bit w, int space, int addr, int n, bit [95:0] data);   // n bits, then CS goes high
    bit [119:0] s; bit d; int m; s = {w, 3'(space), 12'(addr), w ? {data, 8'd0} : {8'd0, data}}; m = rnd(4);
    sel(); for (int k = 0; k < n; k++) sbit(s[119-k], d);
    if (m == 0) begin cs_c = 1; #(2*TC); end                         // CS rises together with the last falling edge
    else if (m == 1 && n > 0) begin #(lo/2); cs_c = 1; #(2*TC); end
    else desel();
    // CS high for 2 clocks only, then the next transfer
  endtask
  task automatic cuts();
    bit [31:0] g, a, b; bit [95:0] data; int done;
    load_file(); load_prog();
    for (int r = 0; r < 4; r++) begin                 // round 3: the memories answer late
      slow = (r == 3); rate(r == 2 ? 23.7 : 8.0);
      go((1 << NT) - 1, r == 0 ? "count" : "m_mem");
      for (int n = 0; n <= 112; n++) begin
        what = $sformatf("cut after %0d bits, round %0d", n, r); g = $urandom; data = {$urandom, $urandom, $urandom};
        // write into program memory: only complete words
        for (int k = 0; k < 3; k++) prog.g_ff.mem[505 + k] = 32'hAAAA0000 + k;
        cut(1, 1, 505, n, data); wr1(0, 10, g); expect1(0, 10, g & 'h3FFFFF, "the next transfer");
        done = n < 16 ? 0 : (n - 16) / 32;
        for (int k = 0; k < 3; k++) ok(prog.g_ff.mem[505 + k] === (k < done ? data[32*(2-k) +: 32] : 32'hAAAA0000 + k), $sformatf("word %0d is %h", k, prog.g_ff.mem[505 + k]));
        // write registers
        wr1(0, 16, 0); wr1(0, 17, 0); cut(1, 0, 16, n, data); expect1(0, 16, done > 0 ? 32'(data[87:64]) : 0, "MAP"); expect1(0, 17, done > 1 ? 32'(data[47:32]) : 0, "POLY");
        // read, and then read something else at once
        for (int k = 0; k < 4; k++) prog.g_ff.mem[505 + k] = 32'hFFFFFFFF; cut(0, 1, 505, n, 0); expect1(0, 10, g & 'h3FFFFF, "read after a cut read");
        cut(0, 0, 10, n, 0); expect1(1, 505, '1, "memory after a cut read");
      end
      wr1(0, 1, 'hF0);
      // FIFOs: a byte that was not seen to its end stays
      wr1(0, 5, 'h1F);
      for (int n = 0; n <= 56; n++) begin
        what = $sformatf("FIFO cut after %0d bits, round %0d", n, r); go(1, "h_echo"); wr1(0, 3, '1);
        data = {24'h5AC396, 72'd0}; cut(1, 3, 0, n < 16 + 24 ? n : 40, data); idle(120);
        done = n < 16 ? 0 : n >= 40 ? 3 : (n - 16) / 8; expect1(0, 2, reset_of(2) | (done > 0 ? 'h100000 : 0), "STATUS after a cut write");
        if (n >= 40) begin
          int seen; seen = 0; cut(0, 3, 0, n - 16, 0); seen = n - 16 < 24 ? 0 : (n - 40) / 8; idle(10);
          expect1(0, 2, reset_of(2) | (seen < 3 ? 'h100000 : 0), "STATUS after a cut read"); frd(0, 3 - seen + 1);
          foreach (bytes[k]) ok(bytes[k] == (k + seen < 3 ? 8'(24'h5AC396 >> (16 - 8*(k + seen))) : 8'd0), $sformatf("byte %0d after a cut read is %h", k, bytes[k]));
          expect1(0, 2, reset_of(2) | 'h1000, "only the byte that was not there sets HOSTERR");
        end
      end
    end
  endtask

  // ================================================================ rates
  bit [31:0] sh [512];
  int nerr;
  task automatic traffic(int n);                    // compares everything, counts in nerr
    bit [31:0] v, r10; int a, m; bit [7:0] sent [$];
    r10 = 0; nerr = 0; unstable = 0; load_file(); load_prog(); foreach (sh[k]) sh[k] = img[k];
    wr1(0, 10, 0);
    if (NT == 4) begin go(4'b1011, "m_mem"); go(4'b0100, "h_echo"); end else begin go(1, "m_mem"); go(2, "h_echo"); end
    repeat (n) case (rnd(6))
      0: begin r10 = $urandom & 'h3FFFFF; wr1(0, 10, r10); end
      1: begin rd1(0, 10, v); if (v !== r10) nerr++; end
      2: begin a = 505 + rnd(4); m = 1 + rnd(3); buff.delete(); for (int k = 0; k < m; k++) begin v = $urandom; sh[a+k] = v; buff.push_back(v); end wrn(1, a); end
      3: begin a = rnd(490); m = 1 + rnd(5); rd(1, a, m); foreach (buff[k]) if (buff[k] !== sh[a+k]) nerr++; end
      4: begin rd(1, 505, 7); foreach (buff[k]) if (buff[k] !== sh[505+k]) nerr++; end
      default: begin
        bytes.delete(); repeat (1 + rnd(3)) bytes.push_back(8'($urandom)); sent = bytes; fwr(NT == 4 ? 2 : 1); idle(150);
        frd(NT == 4 ? 2 : 1, sent.size()); if (bytes != sent) nerr++;
      end
    endcase
    rd1(0, 2, v); if (v !== reset_of(2)) nerr++;
    if (unstable) nerr++;
  endtask

  real rates [7] = '{8.0, 8.013, 8.37, 9.5, 11.31, 16.7, 61.3};
  initial begin
    int n0, best; bit b;
    void'($value$plusargs("part=%d", part)); if (!$value$plusargs("dir=%s", dir)) dir = "build/core";
    reset(); rate(8.0);
    case (part)
      0: registers();
      1: memories();
      2: cuts();
      10: begin
        // The controller takes MISO exactly at the rising edge. Every step has its own reset, because a wrong bit can do anything
        setup = 0; best = 0;
        for (int p = 800; p >= 620; p -= 5) begin
          n0 = errors; reset(); rate(p / 100.0); traffic(300); b = (nerr == 0) && (errors == n0); errors = n0;
          $display("  SCK = clk / %0d.%02d = %0.2f MHz: %s", p / 100, p % 100, 6000.0 / p, b ? "no error in 300 transfers" : "ERRORS");
          if (!b) break;
          best = p;
        end
        errors = 0; what = "sweep"; ok(best != 0 && best <= 750, "clk / 8 needs some room");
        $display("  fastest SCK without an error: clk / %0.2f = %0.2f MHz, with 10 ns of pads", best / 100.0, 6000.0 / best);
      end
      default: for (int d = 0; d < (part == 8 ? 2 : 1); d++) begin
        slow = 1; reset(); rate(rates[part - 3], d == 1 ? 0.25 : 0.5); what = $sformatf("SCK = clk / %0.3f", rates[part - 3]); n0 = n_xfer; traffic(1000);
        ok(nerr == 0, $sformatf("%0d wrong transfers", nerr)); $display("  SCK = clk / %0.3f, high for %0.0f%%: %0d transfers right", rates[part-3], d == 1 ? 25.0 : 50.0, n_xfer - n0);
      end
    endcase
    $display("host part %0d, NT = %0d: %0d transfers, %0d words, %0d clocks", part, NT, n_xfer, n_words, $time / TC);
    if (errors == 0) $display("PASS tb_host"); else $display("FAIL tb_host: %0d errors", errors);
    $finish;
  end
endmodule
