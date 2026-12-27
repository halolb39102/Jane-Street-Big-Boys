/*
 * SRAM trial (prompt Z2): only the two memories and a host link to write and read them.
 * This branch is never merged. It shows that both macros can be placed, powered, routed and timed in an 8x4 tile.
 *
 * Host link, a subset of docs/interfaces.md: SPI mode 0, most significant bit first, SCK at most clk / 8.
 *   byte 1 {write, space[2:0], addr[11:8]}, byte 2 addr[7:0], one unused byte if reading, then 32-bit words.
 *   space 1 = program memory (512 words), space 2 = log memory (1024 words). The address goes up by one per word.
 *
 * Every memory input comes from a flip-flop, and every memory output goes straight into one.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module tt_um_halolb39102_hindsight (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
  // Reset asserts at once and releases on a clock edge.
  reg [1:0] rst_sync;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) rst_sync <= 2'b00;
    else        rst_sync <= {rst_sync[0], 1'b1};
  wire rst = ~rst_sync[1];

  // Host pins, two flip-flops each, a third on SCK to find its edges
  reg [2:0] sck_q;
  reg [1:0] mosi_q, cs_q;
  always @(posedge clk or posedge rst)
    if (rst) begin
      sck_q  <= 3'b000;
      mosi_q <= 2'b00;
      cs_q   <= 2'b11;
    end else begin
      sck_q  <= {sck_q[1:0], ui_in[4]};
      mosi_q <= {mosi_q[0], ui_in[5]};
      cs_q   <= {cs_q[0], ui_in[6]};
    end
  wire idle = cs_q[1];
  wire rise = (sck_q[2:1] == 2'b01) & ~idle;
  wire fall = (sck_q[2:1] == 2'b10) & ~idle;

  reg        head;      // still in the header (or in the unused byte of a read)
  reg [4:0]  cnt;       // bits taken in this part
  reg [30:0] sh;        // bits taken so far
  reg        wr;
  reg [2:0]  space;
  reg [9:0]  addr;
  reg        req;       // one memory access, one clock long
  reg [31:0] wdata;
  reg [31:0] tx;
  reg        load;      // the next falling edge starts a new word
  wire [31:0] word_in = {sh, mosi_q[1]};
  wire [31:0] rdata;

  always @(posedge clk or posedge rst)
    if (rst) begin
      head  <= 1'b1;
      cnt   <= 5'd0;
      sh    <= 31'd0;
      wr    <= 1'b0;
      space <= 3'd0;
      addr  <= 10'd0;
      req   <= 1'b0;
      wdata <= 32'd0;
      tx    <= 32'd0;
      load  <= 1'b0;
    end else begin
      req <= 1'b0;
      if (req) addr <= addr + 10'd1;
      if (idle) begin
        head <= 1'b1;
        cnt  <= 5'd0;
        load <= 1'b0;
      end else if (rise) begin
        sh  <= word_in[30:0];
        cnt <= cnt + 5'd1;
        if (head && cnt == 5'd15) begin
          wr    <= word_in[15];
          space <= word_in[14:12];
          addr  <= word_in[9:0];
          if (word_in[15]) begin
            head <= 1'b0;
            cnt  <= 5'd0;
          end else
            req <= 1'b1;            // fetch the first word during the unused byte
        end else if (head && cnt == 5'd23) begin
          head <= 1'b0;
          cnt  <= 5'd0;
          load <= 1'b1;
        end else if (!head && cnt == 5'd31) begin
          wdata <= word_in;
          req   <= wr;
          load  <= ~wr;
        end
      end else if (fall) begin
        load <= 1'b0;
        tx   <= load ? rdata : {tx[30:0], 1'b0};
        if (load) req <= 1'b1;      // fetch the word after this one
      end
    end

  // Input registers of each memory. They load only for their own memory, so the tools cannot merge the two sets.
  reg        prog_en, prog_we, log_en, log_we;
  reg [8:0]  prog_addr;
  reg [9:0]  log_addr;
  reg [31:0] prog_din, log_din;
  wire prog_sel = req & (space == 3'd1);
  wire log_sel  = req & (space == 3'd2);
  always @(posedge clk or posedge rst)
    if (rst) begin
      prog_en   <= 1'b0;
      prog_we   <= 1'b0;
      prog_addr <= 9'd0;
      prog_din  <= 32'd0;
      log_en    <= 1'b0;
      log_we    <= 1'b0;
      log_addr  <= 10'd0;
      log_din   <= 32'd0;
    end else begin
      prog_en <= prog_sel;
      log_en  <= log_sel;
      if (prog_sel) begin
        prog_we   <= wr;
        prog_addr <= addr[8:0];
        prog_din  <= wdata;
      end
      if (log_sel) begin
        log_we   <= wr;
        log_addr <= addr;
        log_din  <= wdata;
      end
    end

  // Output registers. The macros hold their output, so these can load on every clock.
  wire [31:0] prog_dout, log_dout;
  reg  [31:0] prog_q, log_q;
  always @(posedge clk) begin
    prog_q <= prog_dout;
    log_q  <= log_dout;
  end
  assign rdata = (space == 3'd1) ? prog_q : (space == 3'd2) ? log_q : 32'd0;

  // The instance names are used by MACROS and PDN_MACRO_CONNECTIONS in src/config.json.
  RM_IHPSG13_1P_512x32_c2_bm_bist prog_sram (
      .A_CLK(clk), .A_MEN(prog_en), .A_WEN(prog_we), .A_REN(~prog_we), .A_ADDR(prog_addr), .A_DIN(prog_din),
      .A_DLY(1'b1), .A_DOUT(prog_dout), .A_BM(32'hFFFFFFFF),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
      .A_BIST_ADDR(9'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
  );
  RM_IHPSG13_1P_1024x32_c2_bm_bist log_sram (
      .A_CLK(clk), .A_MEN(log_en), .A_WEN(log_we), .A_REN(~log_we), .A_ADDR(log_addr), .A_DIN(log_din),
      .A_DLY(1'b1), .A_DOUT(log_dout), .A_BM(32'hFFFFFFFF),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
      .A_BIST_ADDR(10'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
  );

  assign uo_out  = {3'b000, tx[31], 4'b0011};  // MISO on 4. P8 and P9 read as released, as in docs/interfaces.md
  assign uio_out = 8'd0;
  assign uio_oe  = 8'd0;

  wire _unused = &{ena, ui_in[7], ui_in[3:0], uio_in, 1'b0};
endmodule
