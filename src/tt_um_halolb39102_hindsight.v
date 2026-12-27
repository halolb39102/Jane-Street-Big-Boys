/*
 * Phase 0 flow test: a fixed UART transmitter.
 * It sends "Hindsight\r\n" for ever on uo_out[0] at 115200 baud, 8N1, from a 50 MHz clock.
 * This file only proves the path from RTL to GDS. The real chip replaces it (docs/architecture.md).
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module tt_um_halolb39102_hindsight (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);
  localparam [8:0] DIV  = 9'd434;  // 50 MHz / 115200 = 434.03
  localparam [3:0] LAST = 4'd10;   // index of the last character

  // Reset asserts at once and releases on a clock edge.
  reg [1:0] rst_sync;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) rst_sync <= 2'b00;
    else        rst_sync <= {rst_sync[0], 1'b1};
  wire rst = ~rst_sync[1];

  reg [8:0] tick;   // clocks left in this bit
  reg [3:0] bitno;  // 0 = start bit, 1-8 = data, 9 = stop bit
  reg [3:0] idx;    // character number
  reg       tx;

  reg [7:0] ch;
  always @* begin
    case (idx)
      4'd0:    ch = "H";
      4'd1:    ch = "i";
      4'd2:    ch = "n";
      4'd3:    ch = "d";
      4'd4:    ch = "s";
      4'd5:    ch = "i";
      4'd6:    ch = "g";
      4'd7:    ch = "h";
      4'd8:    ch = "t";
      4'd9:    ch = 8'h0D;
      default: ch = 8'h0A;
    endcase
  end
  wire [9:0] frame = {1'b1, ch, 1'b0};  // sent from bit 0 up

  always @(posedge clk or posedge rst)
    if (rst) begin
      tick  <= DIV - 9'd1;
      bitno <= 4'd9;       // begin inside a stop bit, so the line starts high
      idx   <= LAST;
      tx    <= 1'b1;
    end else if (tick != 9'd0) begin
      tick <= tick - 9'd1;
    end else begin
      tick <= DIV - 9'd1;
      if (bitno == 4'd9) begin
        bitno <= 4'd0;
        idx   <= (idx == LAST) ? 4'd0 : idx + 4'd1;
        tx    <= 1'b0;     // start bit
      end else begin
        bitno <= bitno + 4'd1;
        tx    <= frame[bitno + 4'd1];
      end
    end

  assign uo_out  = {7'b0, tx};
  assign uio_out = 8'b0;
  assign uio_oe  = 8'b0;

  wire _unused = &{ena, ui_in, uio_in, 1'b0};
endmodule
