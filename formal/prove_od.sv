// Open drain, first half: if no push asks an open-drain wire to go high, the queue never drives one high, whatever
// it contained. The second half is in prove_pads.sv. That the core never pushes such an action must be proved there.
// SPDX-License-Identifier: Apache-2.0
`default_nettype none
module prove (input wire clk, input wire rst_n, input wire flush, input wire replay, input wire [21:0] now,
              input wire push, input wire [21:0] t, input wire [9:0] act);
  (* anyconst *) reg [3:0] od;
  wire full, late;
  wire [3:0] val, oe;
  hs_actq dut (.clk(clk), .rst_n(rst_n), .flush(flush), .replay(replay), .now(now), .push(push), .t(t), .act(act),
               .full(full), .late(late), .val(val), .oe(oe));
  reg past = 0;
  always @(posedge clk) past <= 1;
  always @* begin
    if (!past) assume (!rst_n);
    if (push && act[4] && od[act[1:0]]) assume (!(act[3] && act[2]));
    if (push && act[9] && od[act[6:5]]) assume (!(act[8] && act[7]));
    if (past) od_queue: assert ((od & oe & val) == 0);
    c_od_queue: cover (past && rst_n && od == 4'b0011 && oe == 4'b0111 && val == 4'b0100);
  end
endmodule
