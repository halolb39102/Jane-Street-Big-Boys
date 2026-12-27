/*
 * Byte FIFO from flip-flops. dout is valid whenever !empty.
 * A push into a full FIFO is ignored even if there is a pop in the same clock: the pop makes room only for the next
 * clock. A pop from an empty FIFO is ignored too. flush wins over both.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module hs_fifo #(
    parameter W    = 8,
    parameter LOG2 = 2          // 2^LOG2 places
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         flush,
    input  wire         push,
    input  wire [W-1:0] din,
    output wire         full,
    input  wire         pop,
    output wire [W-1:0] dout,
    output wire         empty
);
  // One pointer bit more than the address needs, so that full and empty differ: same address, other top bit = full.
  localparam [LOG2:0] ONE = {{LOG2{1'b0}}, 1'b1};
  reg [LOG2:0] wp, rp;
  reg [W-1:0]  mem [0:(1<<LOG2)-1];   // no reset: never read while empty

  assign empty = (wp == rp);
  assign full  = (wp[LOG2-1:0] == rp[LOG2-1:0]) && (wp[LOG2] != rp[LOG2]);
  assign dout  = mem[rp[LOG2-1:0]];

  wire do_push = push && !full;
  wire do_pop  = pop && !empty;

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      wp <= {(LOG2+1){1'b0}};
      rp <= {(LOG2+1){1'b0}};
    end else if (flush) begin
      wp <= {(LOG2+1){1'b0}};
      rp <= {(LOG2+1){1'b0}};
    end else begin
      if (do_push) wp <= wp + ONE;
      if (do_pop)  rp <= rp + ONE;
    end

  always @(posedge clk)
    if (do_push) mem[wp[LOG2-1:0]] <= din;
endmodule
