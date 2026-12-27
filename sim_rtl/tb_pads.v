// hs_pads: all 81 combinations of four threads on every pad, then random maps against a plain model.
`timescale 1ns/1ps
`default_nettype none
module tb_pads;
  reg clk = 0, rst_n = 0;
  reg [15:0] val = 0, oe = 0;
  reg [63:0] map = {64{1'b1}};
  wire [9:0] pad_out, pad_oe;
  always #5 clk = ~clk;
  hs_pads dut (.*);

  integer errors = 0, p, c, th, w, s, k, n_od = 0;
  integer st [0:3];
  integer wire_of [0:3];
  reg any_low, any_high;
  reg [9:0] el, eh, prev, od_seen_high;

  task check(input [9:0] lo, input [9:0] hi);
    integer q;
    begin
      prev = pad_out;
      @(posedge clk); #1;
      for (q = 0; q < 10; q = q + 1) begin
        if (pad_oe[q] !== (lo[q] | hi[q])) errors = errors + 1;
        if (lo[q] && pad_out[q] !== 1'b0) errors = errors + 1;
        if (!lo[q] && hi[q] && pad_out[q] !== 1'b1) errors = errors + 1;
        if (!lo[q] && !hi[q] && pad_out[q] !== (q >= 8 ? 1'b1 : prev[q])) errors = errors + 1;
      end
    end
  endtask

  initial begin
    // in reset: all inputs, P8 and P9 high, even with every thread driving
    val = $urandom; oe = 16'hFFFF; map = {4{16'h3210}};
    #22;
    if (pad_oe !== 10'd0 || pad_out !== 10'h300) errors = errors + 1;
    oe = 0; @(negedge clk); rst_n = 1;

    // open drain: only low or released. The value must never be 1, not even while released
    map = {4{16'h3210}};
    for (k = 0; k < 2000; k = k + 1) begin
      @(negedge clk); val = 16'hFFFF; oe = 0;
      for (w = 0; w < 16; w = w + 1) if ($urandom % 4 == 0) begin oe[w] = 1; val[w] = 0; end
      @(posedge clk); #1;
      if (pad_out[7:0] !== 8'd0) errors = errors + 1;
      n_od = n_od + 1;
    end

    for (p = 0; p < 10; p = p + 1)
      for (c = 0; c < 81; c = c + 1) begin
        @(negedge clk);
        st[0] = c % 3; st[1] = (c / 3) % 3; st[2] = (c / 9) % 3; st[3] = (c / 27) % 3;   // 0 released, 1 low, 2 high
        val = $urandom; oe = $urandom;                     // the other wires drive at random, but go nowhere
        any_low = 0; any_high = 0;
        for (w = 0; w < 16; w = w + 1) map[4*w +: 4] = 10 + $urandom % 6;
        for (th = 0; th < 4; th = th + 1) begin
          w = 4 * th + $urandom % 4;
          map[4*w +: 4] = p;
          oe[w] = st[th] != 0;
          if (st[th] != 0) val[w] = st[th] == 2;
          any_low = any_low | (st[th] == 1);
          any_high = any_high | (st[th] == 2);
        end
        el = 0; eh = 0; el[p] = any_low; eh[p] = any_high;
        check(el, eh);
      end

    for (k = 0; k < 50000; k = k + 1) begin
      @(negedge clk);
      val = $urandom; oe = $urandom & $urandom; map = {$urandom, $urandom};
      el = 0; eh = 0;
      for (w = 0; w < 16; w = w + 1)
        if (oe[w] && map[4*w +: 4] < 10) begin
          if (val[w]) eh[map[4*w +: 4]] = 1; else el[map[4*w +: 4]] = 1;
        end
      check(el, eh);
    end
    $display("pads: 10 pads x 81 combinations, 50000 random maps, %0d open-drain clocks without a 1", n_od);
    if (errors == 0) $display("PASS tb_pads"); else $display("FAIL tb_pads: %0d errors", errors);
    $finish;
  end
endmodule
