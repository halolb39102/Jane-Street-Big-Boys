// hs_pads: low wins, then high, then released. All inputs are free, for one pad that the solver chooses.
// SPDX-License-Identifier: Apache-2.0
`default_nettype none
module prove (input wire clk, input wire rst_n, input wire [15:0] val, input wire [15:0] oe, input wire [63:0] map);
  (* anyconst *) reg [3:0]  p;
  (* anyconst *) reg [15:0] od;    // open-drain wires
  wire [9:0] pad_out, pad_oe;
  hs_pads dut (.clk(clk), .rst_n(rst_n), .val(val), .oe(oe), .map(map), .pad_out(pad_out), .pad_oe(pad_oe));
  reg past = 0;
  always @(posedge clk) past <= 1;

  reg [15:0] mine;
  integer i;
  always @* for (i = 0; i < 16; i = i + 1) mine[i] = map[4*i +: 4] == p;
  reg was_low, was_high, was_reset, was_od;
  reg [9:0] old_out;
  always @(posedge clk) begin
    was_reset <= !rst_n;
    old_out   <= pad_out;
    was_low   <= |(mine & oe & ~val);
    was_high  <= |(mine & oe & val);
    was_od    <= (mine & ~od) == 0;                      // only open-drain wires use this pad
  end
  always @* begin
    assume (p < 10);
    assume ((od & oe & val) == 0);                       // what prove_od.sv shows
    if (past && !was_reset && rst_n) begin
      low_wins: assert (!was_low || (pad_oe[p] && !pad_out[p]));
      high: assert (was_low || !was_high || (pad_oe[p] && pad_out[p]));
      release_: assert (was_low || was_high || (!pad_oe[p] && (p < 8 || pad_out[p])));
      // The enable may arrive later than the value. If a release changed the value, the pad could drive high for a moment.
      hold: assert (was_low || was_high || p >= 8 || pad_out[p] == old_out[p]);
      od_pad: assert (!was_od || !(pad_oe[p] && pad_out[p]));
    end
    // From any state, one clock of reset releases every pad.
    if (past && was_reset) reset_: assert (pad_oe == 0 && pad_out == 10'h300);
    c_low_wins: cover (past && !was_reset && rst_n && was_low && was_high && p == 9);
    c_high: cover (past && !was_reset && rst_n && was_high && !was_low && pad_out[p]);
    c_release: cover (past && !was_reset && rst_n && !was_high && !was_low && !pad_oe[p]);
    c_od_pad: cover (past && !was_reset && rst_n && was_od && was_low && pad_oe[p]);
    c_reset: cover (past && was_reset && rst_n);
  end
endmodule
