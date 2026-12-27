// Both versions of both memories get the same random traffic and must give the same reads. SRAM = 1 is IHP's own model.
`timescale 1ns/1ps
`default_nettype none
module tb_mem;
  reg clk = 0;
  always #5 clk = ~clk;
  reg pen = 0, pwe = 0, len = 0, lwe = 0;
  reg [8:0] pa = 0;
  reg [9:0] la = 0;
  reg [31:0] pd = 0, ld = 0;
  wire [31:0] p0, p1, l0, l1;
  hs_prog_mem #(.SRAM(0)) pf (.clk(clk), .en(pen), .we(pwe), .addr(pa), .din(pd), .dout(p0));
  hs_prog_mem #(.SRAM(1)) ps (.clk(clk), .en(pen), .we(pwe), .addr(pa), .din(pd), .dout(p1));
  hs_log_mem  #(.SRAM(0)) lf (.clk(clk), .en(len), .we(lwe), .addr(la), .din(ld), .dout(l0));
  hs_log_mem  #(.SRAM(1)) ls (.clk(clk), .en(len), .we(lwe), .addr(la), .din(ld), .dout(l1));

  reg [31:0] pm [0:511], lm [0:1023];
  reg [31:0] pe, le;
  integer i, errors = 0, reads = 0, holds = 0;
  initial begin
    for (i = 0; i < 1024; i = i + 1) begin          // fill, so that nothing is unknown
      @(negedge clk);
      pen = 1; pwe = 1; pa = i; pd = $urandom; pm[pa] = pd;
      len = 1; lwe = 1; la = i; ld = $urandom; lm[la] = ld;
    end
    @(negedge clk) begin pwe = 0; lwe = 0; pa = 5; la = 7; pe = pm[5]; le = lm[7]; end
    for (i = 0; i < 100000; i = i + 1) begin
      @(negedge clk);
      if (p0 !== pe || p1 !== pe || l0 !== le || l1 !== le) begin
        errors = errors + 1;
        if (errors < 10) $display("op %0d: prog %h %h want %h, log %h %h want %h", i, p0, p1, pe, l0, l1, le);
      end
      pen = $urandom; pwe = $urandom; pa = $urandom; pd = $urandom;
      len = $urandom; lwe = $urandom; la = $urandom; ld = $urandom;
      if (i % 3 == 0) begin pa = pa & 7; la = la & 7; end          // hit the same words often
      if (pen && pwe) pm[pa] = pd;
      if (pen && !pwe) begin pe = pm[pa]; reads = reads + 1; end
      if (!pen || pwe) holds = holds + 1;
      if (len && lwe) lm[la] = ld;
      if (len && !lwe) begin le = lm[la]; reads = reads + 1; end
    end
    $display("mem: %0d reads equal in both versions, dout held in %0d clocks", reads, holds);
    if (errors == 0) $display("PASS tb_mem"); else $display("FAIL tb_mem: %0d errors", errors);
    $finish;
  end
endmodule
