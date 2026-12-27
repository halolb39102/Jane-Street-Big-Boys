// hs_fifo against a queue. 100,000 random operations at W=8 LOG2=2, with phases that keep it full or empty.
`timescale 1ns/1ps
`default_nettype none
module tb_fifo;
  reg clk = 0, rst_n = 0, flush = 0, push = 0, pop = 0;
  reg [7:0] din = 0;
  wire full, empty;
  wire [7:0] dout;
  always #5 clk = ~clk;
  hs_fifo #(.W(8), .LOG2(2)) dut (.*);

  reg [7:0] q[$];
  integer i, r, bias, errors = 0;
  integer n_push_full = 0, n_pop_empty = 0, n_both = 0, n_both_full = 0, n_both_empty = 0, n_flush = 0, n_flush_push = 0;
  reg was_full, was_empty;

  initial begin
    repeat (3) @(negedge clk);
    rst_n = 1;
    bias = 50;
    for (i = 0; i < 100000; i = i + 1) begin
      @(negedge clk);
      // outputs, half a clock after the edge
      if (full !== (q.size() == 4) || empty !== (q.size() == 0) || (q.size() != 0 && dout !== q[0])) begin
        errors = errors + 1;
        if (errors < 10) $display("op %0d: full %b empty %b dout %h, queue holds %0d", i, full, empty, dout, q.size());
      end
      if (i % 200 == 0) bias = 10 + $urandom % 81;
      push  = ($urandom % 100) < bias;
      pop   = ($urandom % 100) < 100 - bias;
      flush = ($urandom % 100) == 0;
      din   = $urandom;
      was_full = q.size() == 4;
      was_empty = q.size() == 0;
      if (push && was_full) n_push_full = n_push_full + 1;
      if (pop && was_empty) n_pop_empty = n_pop_empty + 1;
      if (push && pop) n_both = n_both + 1;
      if (push && pop && was_full) n_both_full = n_both_full + 1;
      if (push && pop && was_empty) n_both_empty = n_both_empty + 1;
      if (flush) n_flush = n_flush + 1;
      if (flush && push) n_flush_push = n_flush_push + 1;
      if (flush) q = {};
      else begin
        if (pop && !was_empty) void'(q.pop_front());
        if (push && !was_full) q.push_back(din);
      end
    end
    $display("fifo: 100000 ops. push while full %0d, pop while empty %0d, both %0d (full %0d, empty %0d), flush %0d (with push %0d)",
             n_push_full, n_pop_empty, n_both, n_both_full, n_both_empty, n_flush, n_flush_push);
    if (n_both_full == 0 || n_both_empty == 0 || n_flush_push == 0) errors = errors + 1;
    if (errors == 0) $display("PASS tb_fifo"); else $display("FAIL tb_fifo: %0d errors", errors);
    $finish;
  end
endmodule
