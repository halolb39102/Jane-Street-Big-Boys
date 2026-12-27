// Stand-in for a chip: only its pins. The tests drive the outputs, so that they can also be wrong.
`default_nettype none
`timescale 1ns / 1ps
module tb_judges (
    input wire       rst_n,
    input wire [7:0] ui_in,
    input wire [7:0] uio_in,
    input wire [7:0] uo_out,
    input wire [7:0] uio_out,
    input wire [7:0] uio_oe
);
endmodule
