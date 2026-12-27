// hs_actq followed by hs_pads. The reference does not copy the queue: it computes for every action the edge on which
// the pad must change, from the rules in docs/isa.md:
//   E = max(T, push edge + 2, E of the action before + 1),   late if E > T.
// Times in the reference are 64-bit, so they never wrap. The chip sees the low 22 bits.
`timescale 1ns/1ps
`default_nettype none
module tb_actq;
  reg clk = 0, rst_n = 0, flush = 0, replay = 0, push = 0;
  reg [21:0] t = 0;
  reg [9:0]  act = 0;
  wire full, late;
  wire [3:0] val, oe;
  wire [9:0] pad_out, pad_oe;
  longint cyc = 0;                 // the clock period we are in. NOW is its low 22 bits
  wire [21:0] now = cyc[21:0];
  always #5 clk = ~clk;

  hs_actq dut (.*);
  // This thread's wires 0 to 3 on pads 0 to 3. The other three threads are not connected.
  hs_pads pads (.clk(clk), .rst_n(rst_n), .val({12'hFFF, val}), .oe({12'h0, oe}),
                .map({48'hFFFF_FFFF_FFFF, 16'h3210}), .pad_out(pad_out), .pad_oe(pad_oe));

  // one entry per accepted action that has not reached the pad yet
  longint qE[$];
  reg [9:0] qa[$];
  reg       ql[$];
  longint lastE, T, E;
  reg [3:0] wv = 4'hF, wo = 0, pv = 4'hF, po = 0;     // wires and pads by the reference
  reg [9:0] a0;
  reg exp_late = 0;
  integer errors = 0, pushed = 0, n_late = 0, n_exact = 0, n_too_late0 = 0, n_too_late1 = 0, n_same = 0, n_full = 0, n_old = 0;
  integer n_wrap = 0, n_sampled = 0, n_same_wire = 0, n_flush = 0, n_flush_busy = 0;
  integer seg, target, mode, k, occ;

  task step_ref;      // what the edge at the end of period cyc does
    begin
      pv = wv; po = wo;
      exp_late = 0;
      if (qE.size() != 0 && qE[0] == cyc + 1) begin   // val and oe change one edge before the pad
        a0 = qa[0];
        if (a0[4]) begin wo[a0[1:0]] = a0[3]; wv[a0[1:0]] = a0[2]; end
        if (a0[9]) begin wo[a0[6:5]] = a0[8]; wv[a0[6:5]] = a0[7]; end
        exp_late = ql[0];
        void'(qE.pop_front()); void'(qa.pop_front()); void'(ql.pop_front());
      end
    end
  endtask

  task check;         // in the middle of period cyc
    begin
      if (val !== wv || oe !== wo || late !== exp_late || full !== (qE.size() == 4) || pad_oe !== {6'd0, po}
          || ((pad_out[3:0] ^ pv) & po) !== 4'd0) begin
        errors = errors + 1;
        if (errors < 10)
          $display("period %0d: val %h/%h oe %h/%h late %b/%b full %b/%0d pad_oe %h/%h pad_out %h/%h (chip/reference)",
                   cyc, val, wv, oe, wo, late, exp_late, full, qE.size(), pad_oe[3:0], po, pad_out[3:0], pv);
      end
    end
  endtask

  task one_clock(input bit want_push);
    bit accepted;
    begin
      @(negedge clk);
      check;
      push = want_push;
      if (want_push) begin
        case (mode)
          0: T = (lastE > cyc + 2 ? lastE : cyc + 1) + 1 + $urandom % 60;    // in order and in time
          1: T = cyc + 1 + $urandom % 200;                                    // 1 to 200 ahead, any order
          2: T = cyc + $urandom % 4;                                          // around the last moment
          3: T = lastE;                                                       // same time as the one before
          4: T = cyc - $urandom % 1000000;                                    // long gone
          default: T = cyc + 2;
        endcase
        t = T[21:0];
        act = $urandom;
        #1;
      end
      accepted = want_push && !full;
      if (want_push && full) n_full = n_full + 1;
      if (flush && qE.size() != 0) n_flush_busy = n_flush_busy + 1;
      step_ref;
      if (flush) begin
        qE = {}; qa = {}; ql = {}; wv = 4'hF; wo = 0; exp_late = 0; lastE = cyc;
        n_flush = n_flush + 1;
      end else if (accepted) begin
        E = T;
        if (E < cyc + 2) E = cyc + 2;
        if (E < lastE + 1) E = lastE + 1;
        qE.push_back(E); qa.push_back(act); ql.push_back(E > T);
        pushed = pushed + 1;
        if (E > T) n_late = n_late + 1; else n_exact = n_exact + 1;
        if (T == cyc + 1) n_too_late1 = n_too_late1 + 1;
        if (T == cyc) n_too_late0 = n_too_late0 + 1;
        if (T == lastE) n_same = n_same + 1;
        if (T < cyc) n_old = n_old + 1;
        if (T[21:0] < cyc[21:0] && T > cyc) n_wrap = n_wrap + 1;
        if (act[4] && act[9] && act[1:0] == act[6:5]) n_same_wire = n_same_wire + 1;
        lastE = E;
      end
      @(posedge clk);
      #1 cyc = cyc + 1;
    end
  endtask

  initial begin
    // every segment starts shortly before the 22-bit wrap
    cyc = 64'd4194304 - 3000; lastE = cyc;
    repeat (2) @(negedge clk);
    rst_n = 1;
    @(posedge clk); #1;
    for (seg = 0; seg < 12; seg = seg + 1) begin
      push = 0; flush = 0;
      while (qE.size() != 0) one_clock(0);
      one_clock(0); one_clock(0);
      cyc = 64'd4194304 * (seg + 1) - 3000; lastE = cyc;
      target = pushed + 2500;
      while (pushed < target) begin
        if ($urandom % 50 == 0) mode = $urandom % 6;
        if (mode === 1'bx) mode = 0;
        flush = ($urandom % 2000) == 0;
        one_clock(mode >= 2 ? ($urandom % 3 == 0) : ($urandom % 100 < 40));
      end
      flush = 0;
    end
    while (qE.size() != 0) one_clock(0);
    one_clock(0);

    // replay: pushed far ahead, must leave at once, no late, wires released
    replay = 1; mode = 1;
    @(negedge clk); push = 0; @(negedge clk);
    for (k = 0; k < 300; k = k + 1) begin
      push = 1; t = $urandom; act = $urandom;
      @(negedge clk);
      if (full || late || oe !== 4'd0) errors = errors + 1;
    end
    push = 0;

    $display("actq: %0d actions. on their clock %0d, late %0d: pushed 1 clock too late %0d, 2 too late %0d, long gone %0d, same time as before %0d",
             pushed, n_exact, n_late, n_too_late1, n_too_late0, n_old, n_same);
    $display("actq: across the wrap %0d, A and B on one wire %0d, push while full %0d, flush %0d (not empty %0d)",
             n_wrap, n_same_wire, n_full, n_flush, n_flush_busy);
    if (n_wrap == 0 || n_too_late0 == 0 || n_too_late1 == 0 || n_same == 0 || n_full == 0 || n_flush_busy == 0 || n_exact < 10000)
      begin errors = errors + 1; $display("a case was never seen"); end
    if (errors == 0) $display("PASS tb_actq"); else $display("FAIL tb_actq: %0d errors", errors);
    $finish;
  end
endmodule
