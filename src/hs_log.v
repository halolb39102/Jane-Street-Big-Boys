/*
 * Turns pin changes into history: synchronizer, time stamp, burst FIFO, writer of the log memory, and the memory's
 * read port, which the walkers share. The memory itself (hs_log_mem) sits next to this block.
 *
 * Time stamp. A change is caught by s1 on clock edge t, the edge that ends the period in which now = t.
 *
 *   now (clock period)     t         t+1       t+2             t+3                    t+4
 *   pad                    new
 *   s1                     old       new
 *   s2                     old       old       new
 *   compared with last                         differs: push
 *   head of the FIFO                                           on wr_*, memory write
 *   in the memory, and in the registers of a walker that took it from wr_*            yes
 *
 * The comparison happens in period t+2, so the entry's time is now - 2.
 *
 * Horizon. In period c, everything that s1 caught on edges up to c - 4 is in the memory and was on wr_* before. Later
 * edges may still be on their way. So H = now - 4. This needs a FIFO that never holds more than one entry:
 *   it gets at most one entry per clock, and gives one away in every clock in which it is not empty, because writes
 *   win over reads. So it goes from 0 to 1 and never to 2, and LOGDROP cannot be raised by it. The 8 places and the
 *   overflow check only matter if a later change lets something else win over the writer.
 *
 * Freeze. In the first frozen period f nothing is compared any more. The last comparison was in period f-1, for edge
 * f-3. So H goes on to f-3 and stays there. When a freeze ends, changes in between were missed. The block then writes
 * an entry with the pins as they are now, and raises logdrop.
 * The host reads the memory while the log is frozen, and fills it in replay mode. It comes after the writer and before the
 * walkers: it asks once per 32 SCK, and a walker that waits a clock longer changes no result.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module hs_log #(
    parameter NT        = 4,       // walkers: 4 or 2
    parameter FIFO_LOG2 = 3
) (
    input  wire             clk,
    input  wire             rst_n,
    input  wire [9:0]       pads,      // P9 to P0, straight from the pins
    input  wire [9:0]       watch,     // 1 = this pad is logged. The others read 1
    input  wire             freeze,
    output reg  [21:0]      now,
    output reg  [21:0]      horizon,
    output reg              logdrop,   // high for one clock when entries were lost

    // The entry that is being written in this clock. seq counts the entries written, so it is also this entry's number.
    output wire             wr_valid,
    output reg  [10:0]      seq,
    output wire [31:0]      wr_data,   // {time, pins}
    output reg  [31:0]      newest,    // the last entry that was written. Its number is seq - 1

    // Read port. A request with rd_gnt = 1 has its data on the memory's dout in the next clock, with rd_valid.
    input  wire [NT-1:0]    rd_req,
    input  wire [10*NT-1:0] rd_addr,
    output reg  [NT-1:0]    rd_gnt,
    output reg  [NT-1:0]    rd_valid,

    // The host's way to the memory. Hold h_req until h_gnt. hs_host asks only while the log is frozen or in replay mode
    input  wire             h_req,
    input  wire             h_we,
    input  wire [9:0]       h_addr,
    input  wire [31:0]      h_din,
    output wire             h_gnt,

    // To hs_log_mem
    output wire             mem_en,
    output wire             mem_we,
    output reg  [9:0]       mem_addr,
    output wire [31:0]      mem_din
);
  reg [9:0]  s1, s2, last;
  reg [18:0] idle;       // clocks since the last entry
  reg        force_entry;    // write an entry even if nothing changed: after reset and after a freeze
  reg [1:0]  warm;       // after reset, s2 holds real pins from the third period on
  reg        frozen_d;

  wire [9:0] pins   = s2 | ~watch;
  wire       change = (pins != last) || force_entry || (&idle);
  wire       push   = change && warm[1] && !freeze;
  wire       full, empty;

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      now         <= 22'd0;
      s1          <= 10'h3FF;
      s2          <= 10'h3FF;
      last        <= 10'h3FF;
      idle        <= 19'd0;
      force_entry <= 1'b1;
      warm        <= 2'b00;
      frozen_d    <= 1'b0;
      horizon     <= 22'h3FFFFC;                 // now - 4
      logdrop     <= 1'b0;
      seq         <= 11'd0;
      newest      <= 32'h0000_03FF;
    end else begin
      now      <= now + 22'd1;
      s1       <= pads;
      s2       <= s1;
      warm     <= {warm[0], 1'b1};
      frozen_d <= freeze;
      // frozen_d, not freeze: the comparison of the last period before the freeze still counts.
      if (!frozen_d) horizon <= now - 22'd3;     // seen from the next period this is now - 4

      if (push) begin
        last        <= pins;
        idle        <= 19'd0;
        force_entry <= 1'b0;
      end else begin
        idle <= idle + {18'd0, ~&idle};          // stops at the top until the entry is written
        if (freeze) force_entry <= 1'b1;
      end
      logdrop <= (push && full) || (frozen_d && !freeze);
      if (wr_valid) begin
        seq    <= seq + 11'd1;
        newest <= wr_data;
      end
    end

  hs_fifo #(.W(32), .LOG2(FIFO_LOG2)) burst (
      .clk(clk), .rst_n(rst_n), .flush(1'b0),
      .push(push), .din({now - 22'd2, pins}), .full(full),
      .pop(1'b1), .dout(wr_data), .empty(empty)
  );
  assign wr_valid = !empty;

  // The memory has one port. The writer always wins. Readers take turns: the search starts after the last winner.
  // Round robin is for speed only: who waits longer cannot change a result.
  reg [NT-1:0] mask;       // readers that come after the last winner
  reg          found;
  integer      i;
  always @* begin
    rd_gnt   = {NT{1'b0}};
    mem_addr = wr_valid ? seq[9:0] : h_addr;
    found    = wr_valid || h_req;
    for (i = 0; i < NT; i = i + 1)
      if (!found && rd_req[i] && mask[i]) begin
        found     = 1'b1;
        rd_gnt[i] = 1'b1;
        mem_addr  = rd_addr[10*i +: 10];
      end
    for (i = 0; i < NT; i = i + 1)
      if (!found && rd_req[i]) begin
        found     = 1'b1;
        rd_gnt[i] = 1'b1;
        mem_addr  = rd_addr[10*i +: 10];
      end
  end
  assign mem_en  = found;
  assign h_gnt   = h_req && !wr_valid;
  assign mem_we  = wr_valid || (h_req && h_we);
  assign mem_din = wr_valid ? wr_data : h_din;

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      rd_valid <= {NT{1'b0}};
      mask     <= {NT{1'b0}};
    end else begin
      rd_valid <= rd_gnt;
      // After reader k wins, the mask is all readers above k: ~(gnt | (gnt - 1)).
      if (|rd_gnt) mask <= ~(rd_gnt | (rd_gnt - {{(NT-1){1'b0}}, 1'b1}));
    end
endmodule
