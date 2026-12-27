/*
 * Hindsight: the whole chip. This file only connects the blocks, and makes the reset. docs/interfaces.md has the pins.
 *
 *   pads -> hs_log -> log memory -> walkers in hs_core -> hs_actq in hs_core -> hs_pads -> pads
 *   host SPI -> hs_host -> registers, FIFOs, both memories
 *
 * Time at the pins (docs/isa.md, "Time rules"). A pad goes straight to the first flip-flop of hs_log, and the pads are the
 * outputs of the flip-flops in hs_pads. There is no register or gate between them and the pins. So the times of the blocks
 * are the times at the pins, and a pad that the chip drives on edge T is caught as an input on edge T + 1.
 *
 * SIM_NO_SRAM builds the memories from flip-flops, for simulation without IHP's models and for FPGA.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module tt_um_halolb39102_hindsight #(
    parameter NT   = 4,         // threads: 4 or 2
`ifdef SIM_NO_SRAM
    parameter SRAM = 0
`else
    parameter SRAM = 1
`endif
) (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);
  // Reset begins at once, also without a clock, and ends on a clock edge. Two flip-flops, because rst_n can rise at any time.
  reg rst_1, rst_s_n;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      rst_1   <= 1'b0;
      rst_s_n <= 1'b0;
    end else begin
      rst_1   <= 1'b1;
      rst_s_n <= rst_1;
    end

  // ================================================================== wires between the blocks
  // log
  wire [21:0]      now, horizon;
  wire [10:0]      seq;
  wire [31:0]      newest, wr_data;
  wire             wr_valid, logdrop;
  wire [NT-1:0]    rd_req, rd_gnt, rd_valid;
  wire [10*NT-1:0] rd_addr;
  wire             lm_en, lm_we;
  wire [9:0]       lm_addr;
  wire [31:0]      lm_din, lm_dout;
  // program memory
  wire             pm_en, pm_we;
  wire [8:0]       pm_addr;
  wire [31:0]      pm_din, pm_dout;
  // host
  wire             miso, pin_irq, pin_fault, pin_running;
  wire             h_pm_req, h_pm_gnt, h_lm_req, h_lm_gnt, h_we;
  wire [9:0]       h_addr;
  wire [31:0]      h_din;
  wire [NT-1:0]    start, stop, running, lost_st;
  wire [9*NT-1:0]  start_pc;
  wire [16*NT-1:0] map, poly;
  wire [4*NT-1:0]  trk, od;
  wire [5:0]       st_sel;
  wire [31:0]      st_val;
  wire [NT-1:0]    in_push, in_full, out_pop, out_empty;
  wire [7:0]       in_din;
  wire [8*NT-1:0]  out_dout;
  wire [NT-1:0]    set_late, set_lost, set_illegal;
  wire             set_freeze;
  wire [3:0]       set_irq;
  wire [9:0]       watch;
  wire             frozen, replay;
  wire [21:0]      replay_h;
  wire [10:0]      replay_n;
  // pads
  wire [4*NT-1:0]  val, oe;
  wire [9:0]       pad_out, pad_oe;

  // In replay mode the host owns the log memory, so the log takes no entries either.
  wire             log_stop = frozen | replay;

  // ================================================================== pins
  assign uio_out     = pad_out[7:0];
  assign uio_oe      = pad_oe[7:0];
  assign uo_out[1:0] = pad_out[9:8];    // 1 when released
  assign uo_out[2]   = frozen;
  assign uo_out[3]   = pin_running;
  assign uo_out[4]   = miso;
  assign uo_out[5]   = pin_irq;
  assign uo_out[6]   = pin_fault;
  assign uo_out[7]   = 1'b0;

  // ================================================================== blocks
  hs_log #(.NT(NT)) log (
      .clk(clk), .rst_n(rst_s_n), .pads({ui_in[1:0], uio_in}), .watch(watch), .freeze(log_stop),
      .now(now), .horizon(horizon), .logdrop(logdrop),
      .wr_valid(wr_valid), .seq(seq), .wr_data(wr_data), .newest(newest),
      .rd_req(rd_req), .rd_addr(rd_addr), .rd_gnt(rd_gnt), .rd_valid(rd_valid),
      .h_req(h_lm_req), .h_we(h_we), .h_addr(h_addr), .h_din(h_din), .h_gnt(h_lm_gnt),
      .mem_en(lm_en), .mem_we(lm_we), .mem_addr(lm_addr), .mem_din(lm_din)
  );

  hs_log_mem #(.SRAM(SRAM)) log_mem (.clk(clk), .en(lm_en), .we(lm_we), .addr(lm_addr), .din(lm_din), .dout(lm_dout));
  hs_prog_mem #(.SRAM(SRAM)) prog_mem (.clk(clk), .en(pm_en), .we(pm_we), .addr(pm_addr), .din(pm_din), .dout(pm_dout));

`ifdef HS_TRACE
  // The trace port ends here. Tests look at these wires, and may force stall_req.
  wire        stall_req = 1'b0;
  wire        tr_valid, tr_to, tr_lin, tr_mis;
  wire [1:0]  tr_tid;
  wire [8:0]  tr_pc;
  wire [31:0] tr_ir;
  wire [25:0] tr_T;
  wire [15:0] tr_X, tr_Y, tr_OSR, tr_ISR, tr_CRC;
  wire [7:0]  tr_CNT;
  wire [19:0] tr_PER;
  wire [3:0]  tr_ev;
  wire        _unused_trace = &{1'b0, tr_valid, tr_tid, tr_pc, tr_ir, tr_T, tr_X, tr_Y, tr_OSR, tr_ISR, tr_CRC, tr_CNT, tr_PER,
                                tr_to, tr_lin, tr_mis, tr_ev};
`endif

  hs_core #(.NT(NT)) core (
      .clk(clk), .rst_n(rst_s_n),
      .now(now), .horizon(horizon), .frozen(log_stop), .seq(seq), .newest(newest), .wr_valid(wr_valid), .wr_data(wr_data),
      .rd_req(rd_req), .rd_addr(rd_addr), .rd_gnt(rd_gnt), .rd_data(lm_dout),
      .pm_en(pm_en), .pm_we(pm_we), .pm_addr(pm_addr), .pm_din(pm_din), .pm_dout(pm_dout),
      .h_req(h_pm_req), .h_we(h_we), .h_addr(h_addr[8:0]), .h_din(h_din), .h_gnt(h_pm_gnt),
      .start(start), .stop(stop), .start_pc(start_pc), .map(map), .trk(trk), .od(od), .poly(poly), .lost_st(lost_st),
      .in_push(in_push), .in_din(in_din), .in_full(in_full), .out_pop(out_pop), .out_dout(out_dout), .out_empty(out_empty),
      .set_irq(set_irq), .running(running), .set_lost(set_lost), .set_illegal(set_illegal), .set_freeze(set_freeze),
      .set_late(set_late), .st_sel(st_sel), .st_val(st_val),
`ifdef HS_TRACE
      .stall_req(stall_req), .tr_valid(tr_valid), .tr_tid(tr_tid), .tr_pc(tr_pc), .tr_ir(tr_ir), .tr_T(tr_T), .tr_X(tr_X),
      .tr_Y(tr_Y), .tr_OSR(tr_OSR), .tr_ISR(tr_ISR), .tr_CRC(tr_CRC), .tr_CNT(tr_CNT), .tr_PER(tr_PER), .tr_to(tr_to),
      .tr_lin(tr_lin), .tr_mis(tr_mis), .tr_ev(tr_ev),
`endif
      .val(val), .oe(oe)
  );

  hs_pads pads (
      .clk(clk), .rst_n(rst_s_n),
      .val({{(16-4*NT){1'b0}}, val}), .oe({{(16-4*NT){1'b0}}, oe}), .map({{(64-16*NT){1'b0}}, map}),
      .pad_out(pad_out), .pad_oe(pad_oe)
  );

  hs_host #(.NT(NT)) host (
      .clk(clk), .rst_n(rst_s_n),
      .sck(ui_in[4]), .mosi(ui_in[5]), .cs_n(ui_in[6]), .ext_freeze(ui_in[3]),
      .miso(miso), .pin_irq(pin_irq), .pin_fault(pin_fault), .pin_running(pin_running),
      .pm_req(h_pm_req), .pm_gnt(h_pm_gnt), .pm_dout(pm_dout), .lm_req(h_lm_req), .lm_gnt(h_lm_gnt), .lm_dout(lm_dout),
      .m_we(h_we), .m_addr(h_addr), .m_din(h_din),
      .start(start), .stop(stop), .start_pc(start_pc), .map(map), .trk(trk), .od(od), .poly(poly),
      .running(running), .lost_st(lost_st), .st_sel(st_sel), .st_val(st_val),
      .in_push(in_push), .in_din(in_din), .in_full(in_full), .out_pop(out_pop), .out_dout(out_dout), .out_empty(out_empty),
      .set_late(set_late), .set_lost(set_lost), .set_illegal(set_illegal), .set_logdrop(logdrop), .set_freeze(set_freeze),
      .set_irq(set_irq), .now(now), .seq(seq), .watch(watch), .frozen(frozen), .replay(replay),
      .replay_h(replay_h), .replay_n(replay_n)
  );

  // P8 and P9 are outputs without an enable. rd_valid is for test benches. The replay registers are used from Y11 on.
  wire _unused = &{1'b0, ena, ui_in[7], ui_in[2], pad_oe[9:8], rd_valid, replay_h, replay_n};
endmodule
