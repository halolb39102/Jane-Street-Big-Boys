/*
 * Merges 4 threads x 4 wires onto 10 pads: low wins, then high, then released. One output register for the value and
 * one for the enable, and nothing after them.
 *
 * Open drain: a pad's value and enable change on the same edge, but in silicon one of the two always arrives first. If a
 * release also changed the value from 0 to 1, the pad could drive high for a moment. So a released pad keeps its old
 * value, and the value is 0 after reset. A pad that is only ever pulled low then has value 0 all the time, and only its
 * enable moves. P8 and P9 are outputs without an enable: released means 1.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module hs_pads (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] val,       // {thread 3 wires 3:0, ..., thread 0 wires 3:0}
    input  wire [15:0] oe,        // same order
    input  wire [63:0] map,       // 4 bits for each of those 16 wires. 10 to 15 go nowhere
    output reg  [9:0]  pad_out,   // P9 to P0
    output reg  [9:0]  pad_oe
);
  reg [9:0]  low, high;
  reg [15:0] here;
  integer    i, p;

  always @* begin
    low  = 10'd0;
    high = 10'd0;
    here = 16'd0;
    for (p = 0; p < 10; p = p + 1) begin
      for (i = 0; i < 16; i = i + 1)
        here[i] = oe[i] && (map[4*i +: 4] == p[3:0]);
      low[p]  = |(here & ~val);
      high[p] = |(here & val);
    end
  end

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      pad_oe  <= 10'd0;
      pad_out <= 10'h300;
    end else begin
      pad_oe       <= low | high;
      pad_out[7:0] <= ~low[7:0] & (high[7:0] | pad_out[7:0]);
      pad_out[9:8] <= ~low[9:8];
    end
endmodule
