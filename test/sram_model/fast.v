// The two IHP memories as plain flip-flop arrays, for fast runs: make SRAM=0. Same behaviour on the ports that we use:
// read data one clock after A_MEN with A_REN, kept until the next read. BIST and A_DLY are ignored.
// SPDX-License-Identifier: Apache-2.0
`default_nettype none
`timescale 1ns / 1ps
module hs_fast_sram #(parameter AW = 9) (
    input wire clk, input wire men, input wire wen, input wire ren,
    input wire [AW-1:0] addr, input wire [31:0] din, input wire [31:0] bm, output reg [31:0] dout
);
  reg [31:0] mem [0:(1<<AW)-1];
  always @(posedge clk) begin
    if (men && wen) mem[addr] <= (mem[addr] & ~bm) | (din & bm);
    if (men && ren) dout <= mem[addr];
  end
endmodule

module RM_IHPSG13_1P_512x32_c2_bm_bist (
    input wire A_CLK, A_MEN, A_WEN, A_REN, input wire [8:0] A_ADDR, input wire [31:0] A_DIN, input wire A_DLY,
    output wire [31:0] A_DOUT, input wire [31:0] A_BM, input wire A_BIST_CLK, A_BIST_EN, A_BIST_MEN, A_BIST_WEN, A_BIST_REN,
    input wire [8:0] A_BIST_ADDR, input wire [31:0] A_BIST_DIN, A_BIST_BM
);
  hs_fast_sram #(9) m (A_CLK, A_MEN, A_WEN, A_REN, A_ADDR, A_DIN, A_BM, A_DOUT);
endmodule

module RM_IHPSG13_1P_1024x32_c2_bm_bist (
    input wire A_CLK, A_MEN, A_WEN, A_REN, input wire [9:0] A_ADDR, input wire [31:0] A_DIN, input wire A_DLY,
    output wire [31:0] A_DOUT, input wire [31:0] A_BM, input wire A_BIST_CLK, A_BIST_EN, A_BIST_MEN, A_BIST_WEN, A_BIST_REN,
    input wire [9:0] A_BIST_ADDR, input wire [31:0] A_BIST_DIN, A_BIST_BM
);
  hs_fast_sram #(10) m (A_CLK, A_MEN, A_WEN, A_REN, A_ADDR, A_DIN, A_BM, A_DOUT);
endmodule
