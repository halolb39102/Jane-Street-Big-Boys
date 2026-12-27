// One walker crosses 50 edges after a single question. It must do that alone, with one read per entry. Prints the cost.
// Then the shortest path: a walker that stands at the end sees a new entry four clocks after the pad was caught.
`timescale 1ns/1ps
`default_nettype none
module tb_walk50;
  reg clk = 0, rst_n = 0;
  always #5 clk = ~clk;
  reg [9:0] pads = 10'h3FF;
  wire [21:0] now, horizon;
  wire [10:0] seq;
  wire wr_valid, mem_en, mem_we, logdrop;
  wire [31:0] wr_data, newest, mem_din, dout;
  wire [3:0] gnt, rd_valid;
  wire req, settled, n_ok, over;
  wire [9:0] ra, mem_addr;
  wire [3:0] wires;
  reg ask = 0, renew = 0;
  reg [21:0] q = 0;
  hs_log log (.clk(clk), .rst_n(rst_n), .pads(pads), .watch(10'h3FF), .freeze(1'b0), .now(now), .horizon(horizon),
    .logdrop(logdrop), .wr_valid(wr_valid), .seq(seq), .wr_data(wr_data), .newest(newest), .rd_req({3'b0, req}),
    .rd_addr({30'd0, ra}), .rd_gnt(gnt), .rd_valid(rd_valid), .mem_en(mem_en), .mem_we(mem_we), .mem_addr(mem_addr), .mem_din(mem_din), .h_req(1'b0), .h_we(1'b0), .h_addr(10'd0), .h_din(32'd0), .h_gnt());
  hs_log_mem #(.SRAM(0)) mem (.clk(clk), .en(mem_en), .we(mem_we), .addr(mem_addr), .din(mem_din), .dout(dout));
  hs_walker w (.clk(clk), .rst_n(rst_n), .map(16'h3210), .trk(4'h1), .no_age(1'b0), .now(now), .horizon(horizon), .seq(seq),
    .wr_valid(wr_valid), .wr_data(wr_data), .rd_req(req), .rd_addr(ra), .rd_gnt(gnt[0]), .rd_data(dout), .ask(ask), .q(q),
    .settled(settled), .wires(wires), .covers(), .n_ok(n_ok), .n_time(), .n_wires(), .over(over), .trk_known(), .trk_gap(),
    .trk_old(), .trk_time(), .take(1'b0), .at_last(), .hunt_set(1'b0), .hunt_free(1'b0),
    .hunt_mask(4'd0), .may_retreat(1'b0), .recentre(1'b0), .t_new(q), .renew(renew), .renew_gap(1'b0), .renew_entry(newest),
    .renew_pos(seq - 11'd1), .mark_set(1'b0), .mark_clr(1'b0), .mark_t(26'd0), .mark_old(1'b0), .jump(1'b0), .j_mark(75'd0), .mark());
  integer i, reads = 0, clocks = 0, errors = 0;
  reg [21:0] t0;
  always @(posedge clk) if (gnt[0]) reads = reads + 1;
  initial begin
    repeat (3) @(negedge clk); rst_n = 1;
    repeat (20) @(negedge clk);
    renew = 1; q = now; t0 = now; @(negedge clk) renew = 0;
    for (i = 0; i < 50; i = i + 1) begin repeat (10) @(negedge clk); pads[0] = ~pads[0]; end
    repeat (10) @(negedge clk);
    if (n_ok !== 1'b1) errors = errors + 1;       // stands before the first edge, and knows it
    reads = 0; q = now - 22'd6; ask = 1; @(negedge clk) ask = 0;
    while (!settled && clocks < 1000) begin clocks = clocks + 1; @(negedge clk); end
    if (wires !== 4'hF) errors = errors + 1;      // 50 edges: back to 1
    $display("walk50: 50 edges, %0d reads, %0d clocks, no turn of the core", reads, clocks);
    if (reads < 49 || reads > 51) errors = errors + 1;
    // reaction
    repeat (10) @(negedge clk);
    t0 = now; pads[0] = 0; reads = 0;             // caught on edge t0
    while (!n_ok) @(negedge clk);
    $display("walk50: caught on edge t, visible to the core in clock period t+%0d, %0d reads", now - t0, reads);
    if (now - t0 != 4 || reads != 0) errors = errors + 1;
    if (errors == 0) $display("PASS tb_walk50"); else $display("FAIL tb_walk50: %0d errors", errors);
    $finish;
  end
endmodule
