// hs_fifo: nothing lost, doubled or reordered, for any sequence of push, pop and flush.
// One byte is marked when it enters, at a moment that the solver chooses, and followed to the exit.
// SPDX-License-Identifier: Apache-2.0
`default_nettype none
module prove (input wire clk, input wire rst_n, input wire flush, input wire push, input wire [7:0] din, input wire pop,
              input wire mark_it);
  wire full, empty;
  wire [7:0] dout;
  hs_fifo #(.W(8), .LOG2(2)) dut (.clk(clk), .rst_n(rst_n), .flush(flush), .push(push), .din(din), .full(full),
                                  .pop(pop), .dout(dout), .empty(empty));
  reg past = 0;
  always @(posedge clk) past <= 1;
  always @* if (!past) assume (!rst_n);

  reg [2:0] count;    // bytes inside
  reg       marked;   // the marked byte is inside
  reg [2:0] ahead;    // bytes that must leave before it
  reg [7:0] value;
  wire in = push && count != 4, out = pop && count != 0;
  always @(posedge clk)
    if (!rst_n || flush) begin
      count <= 0; marked <= 0; ahead <= 0;
    end else begin
      count <= count + in - out;
      if (marked) begin
        if (out) begin
          if (ahead == 0) marked <= 0;
          else ahead <= ahead - 1;
        end
      end else if (mark_it && in) begin
        marked <= 1; value <= din; ahead <= count - out;
      end
    end

  always @* if (past && rst_n) begin
    order: assert (!(marked && ahead == 0) || (!empty && dout == value));
    level: assert (empty == (count == 0) && full == (count == 4));
    // The marked byte entered a full-but-one FIFO and is now at the exit, while another byte is pushed.
    c_order: cover (marked && ahead == 0 && count == 4 && push && pop && value == 8'hA5);
  end
  reg was_full = 0;
  always @(posedge clk) was_full <= (was_full || full) && !flush && rst_n;
  always @* c_level: cover (past && rst_n && was_full && empty);
endmodule
