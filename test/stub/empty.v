// An empty chip with the right ports. The first test set must fail on it, clearly and without a crash:
// make BACKEND=empty
`default_nettype none
module tt_um_halolb39102_hindsight (
    input  wire [7:0] ui_in,   output wire [7:0] uo_out,
    input  wire [7:0] uio_in,  output wire [7:0] uio_out,  output wire [7:0] uio_oe,
    input  wire ena,  input wire clk,  input wire rst_n
);
  assign uo_out = 8'b0000_0011;  // P8 and P9 released
  assign uio_out = 8'b0;
  assign uio_oe = 8'b0;
  wire _unused = &{ena, clk, rst_n, ui_in, uio_in, 1'b0};
endmodule
