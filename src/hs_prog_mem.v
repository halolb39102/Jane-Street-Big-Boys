/*
 * Program memory, 512 x 32 bits, one port. Read data is valid one clock after en and stays until the next read.
 * With en, we chooses: 1 writes din, 0 reads. A write does not change dout. Nobody may rely on what a read returns
 * during a write: there is one port, so whoever shares it must do one or the other.
 * Contents and dout are unknown until the first write and the first read.
 * SRAM = 1 is the IHP macro. SRAM = 0 is the same memory from flip-flops, for simulation and FPGA.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module hs_prog_mem #(
    parameter SRAM = 1
) (
    input  wire        clk,
    input  wire        en,
    input  wire        we,
    input  wire [8:0]  addr,
    input  wire [31:0] din,
    output wire [31:0] dout
);
  generate
    if (SRAM != 0) begin : g_sram
      // Tie-offs as in github.com/TinyTapeout/ttihp-cmos5l-sram-example. A_REN and A_WEN are never both 1.
      RM_IHPSG13_1P_512x32_c2_bm_bist sram (
          .A_CLK      (clk),
          .A_MEN      (en),
          .A_WEN      (we),
          .A_REN      (~we),
          .A_ADDR     (addr),
          .A_DIN      (din),
          .A_DLY      (1'b1),           // must be high, see the macro's data sheet
          .A_DOUT     (dout),
          .A_BM       (32'hFFFF_FFFF),  // write all bits
          .A_BIST_CLK (1'b0),
          .A_BIST_EN  (1'b0),
          .A_BIST_MEN (1'b0),
          .A_BIST_WEN (1'b0),
          .A_BIST_REN (1'b0),
          .A_BIST_ADDR(9'd0),
          .A_BIST_DIN (32'd0),
          .A_BIST_BM  (32'd0)
      );
    end else begin : g_ff
      reg [31:0] mem [0:511];
      reg [31:0] q;
      always @(posedge clk)
        if (en) begin
          if (we) mem[addr] <= din;
          else    q <= mem[addr];
        end
      assign dout = q;
    end
  endgenerate
endmodule
