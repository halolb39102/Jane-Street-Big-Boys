// hs_log with its memory against the true history of the pads.
// The truth is taken from the pads themselves, once per clock edge. Times in the bench are 64-bit.
`timescale 1ns/1ps
`default_nettype none
module tb_log;
  parameter SRAM = 0;
  reg clk = 0, rst_n = 0, freeze = 0;
  reg [9:0] pads = 10'h2A5, watch = 10'h3FF;
  wire [21:0] now, horizon;
  wire logdrop, wr_valid, mem_en, mem_we;
  wire [10:0] seq;
  wire [31:0] wr_data, newest, mem_din, dout;
  reg  [3:0]  rd_req = 0;
  reg  [39:0] rd_addr = 0;
  wire [3:0]  rd_gnt, rd_valid;
  wire [9:0]  mem_addr;
  always #5 clk = ~clk;
  hs_log dut (.*, .h_req(1'b0), .h_we(1'b0), .h_addr(10'd0), .h_din(32'd0), .h_gnt());
  hs_log_mem #(.SRAM(SRAM)) mem (.clk(clk), .en(mem_en), .we(mem_we), .addr(mem_addr), .din(mem_din), .dout(dout));

  localparam N = 1 << 21;
  reg [31:0] tr [0:N-1];          // the true entries, {time, pins}
  longint    tt [0:N-1];          // their times, not wrapped
  integer    ntrue = 0, nwr = 0;  // true entries so far, entries written so far
  longint    cyc = 0;             // the period we are in
  longint    H, lastt = 0, start;
  integer    vis = 0;             // true entries with time <= H
  reg [9:0]  p1, p2, lastp;       // pads at the last edges
  integer    warm = 0;
  reg        gap = 1;             // the next entry is forced
  reg        frz_d = 0;
  integer    errors = 0, i, k, part = 0, wr0, mode = 0, left = 0, run = 0;
  integer    n_idle = 0, n_multi = 0, n_b2b = 0, maxb2b = 0, b2b = 0, n_reads = 0, n_block = 0, tight = 0, maxfifo = 0;
  integer    n_watch = 0, n_freeze = 0, n_drop = 0, maxwait = 0;
  integer    rs [0:3];            // which entry each reader asked for
  integer    dl [0:3];            // and which one its data belongs to
  integer    wt [0:3];
  integer    next_seq = 0, nread_seq = 0;      // reader 0 reads every entry in order
  reg        seqbusy = 0;
  reg [9:0]  eff;
  reg [3:0]  gnt_s, req_s;
  reg        inburst = 0;

  task fail(input [8*40-1:0] s);
    begin errors = errors + 1; if (errors < 15) $display("period %0d: %0s", cyc, s); end
  endtask

  // Reference: runs at the edge that ends period cyc. The entry for edge t is decided with WATCH and freeze of t+2.
  task ref_edge;
    begin
      if (warm >= 2 && !freeze) begin
        eff = p2 | ~watch;
        if (gap || eff != lastp || cyc - 2 - lastt == 524288) begin
          if (!gap && eff == lastp) n_idle = n_idle + 1;
          if (!gap && $countones(eff ^ lastp) > 1) n_multi = n_multi + 1;
          b2b = (!gap && lastt == cyc - 3) ? b2b + 1 : 0;
          if (b2b > maxb2b) maxb2b = b2b;
          lastp = eff; lastt = cyc - 2; gap = 0;
          tr[ntrue] = {lastt[21:0], eff}; tt[ntrue] = lastt; ntrue = ntrue + 1;
        end
      end
      if (freeze) gap = 1;
      if (warm < 2) warm = warm + 1;
      p2 = p1; p1 = pads;
    end
  endtask

  task one_clock;
    begin
      @(negedge clk);
      // --- checks in the middle of period cyc
      if (now !== cyc[21:0]) fail("now");
      H = cyc - ((cyc[21:0] - horizon) & 22'h3FFFFF);
      while (vis < ntrue && tt[vis] <= H) vis = vis + 1;
      if (seq !== nwr[10:0]) fail("seq");
      if (nwr > 0 && newest !== tr[nwr-1]) fail("newest");
      if (vis > nwr) fail("H is too high: a change is not in the memory yet");
      if (!freeze && !frz_d && nwr < ntrue && tt[nwr] == H + 1) tight = tight + 1;
      if (wr_valid) begin
        if (nwr >= ntrue) fail("an entry that never happened");
        else if (wr_data !== tr[nwr]) fail("wrong entry on wr_data");
      end
      if (((dut.burst.wp - dut.burst.rp) & 15) > maxfifo) maxfifo = (dut.burst.wp - dut.burst.rp) & 15;
      if (logdrop) n_drop = n_drop + 1;
      for (k = 0; k < 4; k = k + 1)
        if (rd_valid[k]) begin
          n_reads = n_reads + 1;
          if (dout !== tr[dl[k]]) fail("wrong data on the read port");
          if (k == 0) begin
            if (dl[0] != nread_seq) fail("reader 0 out of order");
            nread_seq = nread_seq + 1;
          end
        end
      // --- new requests
      for (k = 0; k < 4; k = k + 1)
        if (!rd_req[k] && nwr > 0) begin
          if (k == 0) begin
            if (next_seq < nwr) begin rs[0] = next_seq; next_seq = next_seq + 1; rd_req[0] = 1; end
          end else if ($urandom % 8 == 0 && mode != 99) begin
            rs[k] = nwr - 1 - $urandom % ((nwr > 400) ? 400 : nwr);
            rd_req[k] = 1;
          end
          rd_addr[10*k +: 10] = rs[k];
        end
      #1;
      gnt_s = rd_gnt; req_s = rd_req;
      if ((gnt_s & ~req_s) != 0 || $countones(gnt_s) > 1 || (wr_valid && gnt_s != 0)) fail("bad grant");
      if (!wr_valid && req_s != 0 && gnt_s == 0) fail("port idle with a request waiting");
      if (wr_valid && req_s != 0) n_block = n_block + 1;
      for (k = 0; k < 4; k = k + 1) begin
        if (gnt_s[k]) begin
          dl[k] = rs[k]; wt[k] = 0;
          if (nwr - rs[k] > 1024) fail("bench: entry already overwritten");
        end else if (req_s[k] && !wr_valid) begin
          wt[k] = wt[k] + 1; if (wt[k] > maxwait) maxwait = wt[k];
        end
      end
      if (wr_valid) nwr = nwr + 1;
      frz_d = freeze;
      ref_edge;
      @(posedge clk);
      #1 cyc = cyc + 1;
      for (k = 0; k < 4; k = k + 1) if (gnt_s[k]) rd_req[k] = 0;
      drive;
    end
  endtask

  // Pads change at a random moment after the edge, in one of several patterns.
  task drive;
    begin
      if (left == 0) begin
        // A burst is followed by a quiet time, so that reader 0 can catch up. It must see every entry.
        if (mode == 1) begin mode = 2; left = 600; end
        else begin mode = $urandom % 6; left = (mode == 1) ? 200 : 20 + $urandom % 300; end
        if (mode == 5) left = 3;
      end
      left = left - 1;
      #($urandom % 4);
      case (mode)
        0: if ($urandom % 10 == 0) pads[$urandom % 10] = $urandom;
        1: pads[0] = ~pads[0];                                 // 200 clocks, a change on each
        2: if ($urandom % 30 == 0) pads = $urandom;
        3: if ($urandom % 12 == 0) pads = ~pads;                // all ten at once
        4: if (left % 8 == 0) pads[3] = ~pads[3];
        5: if (left == 1) pads[7] = ~pads[7];                  // one full clock
           else if (left == 0) pads[7] = ~pads[7];
      endcase
    end
  endtask

  initial begin
    for (k = 0; k < 4; k = k + 1) begin rs[k] = 0; wt[k] = 0; dl[k] = 0; end
    // 20,000 clocks before the 22-bit wrap
    repeat (3) @(negedge clk);
    if (horizon !== 22'h3FFFFC || now !== 0) fail("reset value");
    @(posedge clk); #1 rst_n = 1;
    start = 64'd4194304 - 20000;
    cyc = start; dut.now = start[21:0]; dut.horizon = start[21:0] - 22'd4;
    void'($value$plusargs("part=%d", part));
    repeat (part * 7) i = $urandom;             // another random sequence for each part
    case (part)
      0, 1, 4, 5: repeat (250000) one_clock;
      2: begin                                  // silence, two idle entries
        repeat (1000) one_clock;
        mode = 99; left = 1100000;
        repeat (1100000) one_clock;
      end
      3: begin
        repeat (300) begin                      // WATCH changes while pads move
          n_watch = n_watch + 1; watch = $urandom; repeat (1 + $urandom % 400) one_clock;
        end
        watch = 10'h3FF;
        for (i = 0; i < 300; i = i + 1) begin   // freeze and go on
          repeat (50 + $urandom % 500) one_clock;
          freeze = 1; n_freeze = n_freeze + 1;
          repeat (6) one_clock;
          H = horizon; wr0 = nwr;
          if (nwr != ntrue || seq !== ntrue[10:0]) fail("freeze: an entry was lost");
          if (((cyc - 6 - 3) & 22'h3FFFFF) !== horizon) fail("freeze: wrong H");
          repeat ($urandom % 100) one_clock;
          if (H[21:0] !== horizon || wr0 != nwr) fail("freeze: something moved");
          freeze = 0;
        end
      end
    endcase
    mode = 99; left = 3000;                     // let reader 0 finish
    repeat (3000) one_clock;
    $display("log part %0d: %0d clocks, %0d entries, wraps: time %0d, memory %0d. %0d changes back to back at most",
             part, cyc - start, nwr, cyc / 4194304, nwr / 1024, maxb2b);
    $display("log: several pads at once %0d, idle entries %0d, WATCH changes %0d, freezes %0d, FIFO held at most %0d",
             n_multi, n_idle, n_watch, n_freeze, maxfifo);
    $display("log: %0d reads right, reader 0 read %0d entries in order, blocked by a write %0d times, longest wait behind other readers %0d",
             n_reads, nread_seq, n_block, maxwait);
    $display("log: H = now - %0d. A change at H + 1 was not in the memory yet %0d times, so L cannot be smaller", (cyc[21:0] - horizon) & 22'h3FFFFF, tight);
    if (n_drop != n_freeze) fail("logdrop must rise once per ended freeze, and never else");
    if (cyc < 4194304 || tight == 0 || nwr - nread_seq > 5 || maxfifo != 1 || maxwait > 3
        || (part != 2 && part != 3 && (maxb2b < 199 || nwr < 2048 || n_block == 0)) || (part == 2 && n_idle != 2)) fail("a case was never seen");
    if (errors == 0) $display("PASS tb_log"); else $display("FAIL tb_log: %0d errors", errors);
    $finish;
  end
endmodule
