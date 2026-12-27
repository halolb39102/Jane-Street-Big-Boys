/*
 * The host's side: SPI target (mode 0, most significant bit first), registers, and the way to memories, FIFOs and
 * thread state. docs/interfaces.md has the map.
 *
 * Clocks. SCK, MOSI and CS have nothing to do with clk, and SCK is never used as a clock. Each passes two flip-flops. A third
 * one on SCK finds the edges:
 *
 *   edge of clk            k          k+1        k+2
 *   SCK falls before k     s1 = 0     s2 = 0     miso has the next bit       (s2 = 0 and s3 = 1 between k+1 and k+2)
 *
 * SCK can fall just after an edge of clk, so MISO changes up to 3 clocks after SCK fell. The controller reads it at the next
 * rise, half an SCK period later. With 10 ns for the pads, both ways together, half a period must be at least
 * 3 * 16.67 + 10 = 60 ns, plus the setup time of the controller. SCK = clk / 8 has 66.7 ns. MISO never changes while SCK is
 * high: a controller in software may read it late in that phase.
 *
 * Two 32-bit registers change roles:
 *            command      write                      read
 *   rx       shifts in    shifts in                  the word after the one that is being sent
 *   tx       -            the finished word, held    shifts out
 * A write is carried out while the next word shifts in, and a read is fetched while the one before shifts out. The memories
 * can need about 10 clocks, and there are at least 64 (one byte).
 *
 * A word to be read is copied in one clock, long before its first bit leaves. So it is never half old and half new.
 *
 * FIFOs (space 3) go byte by byte and have side effects. So a byte is not fetched ahead: it is copied when its first bit
 * leaves, and taken out of the FIFO when the host has seen its last bit. CS high in the middle leaves it in the FIFO.
 *
 * STATUS and IRQ bits: a new event in the clock of a clear wins.
 * Freeze: LOGCTL bit 0 is the state itself. The host, a program, a fault or the pin set it. Only the host clears it.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module hs_host #(
    parameter NT = 4                    // threads: 4 or 2. Registers and state of threads that are not built read 0
) (
    input  wire             clk,
    input  wire             rst_n,

    // pins
    input  wire             sck,
    input  wire             mosi,
    input  wire             cs_n,
    input  wire             ext_freeze, // ui_in[3]
    output reg              miso,       // 0 while cs_n is 1
    output reg              pin_irq,
    output reg              pin_fault,
    output reg              pin_running,

    // program memory, through hs_core. Hold pm_req until pm_gnt. What was read is on pm_dout in the next clock
    output wire             pm_req,
    input  wire             pm_gnt,
    input  wire [31:0]      pm_dout,
    // log memory, through hs_log, in the same way
    output wire             lm_req,
    input  wire             lm_gnt,
    input  wire [31:0]      lm_dout,
    output wire             m_we,       // for both
    output wire [9:0]       m_addr,
    output wire [31:0]      m_din,

    // threads
    output reg  [NT-1:0]    start,      // one clock
    output reg  [NT-1:0]    stop,
    output reg  [9*NT-1:0]  start_pc,
    output reg  [16*NT-1:0] map,
    output reg  [4*NT-1:0]  trk,
    output reg  [4*NT-1:0]  od,
    output reg  [16*NT-1:0] poly,
    input  wire [NT-1:0]    running,
    output wire [NT-1:0]    lost_st,    // LOST bits of STATUS
    output wire [5:0]       st_sel,     // {thread, n} of space 4
    input  wire [31:0]      st_val,

    // FIFOs
    output reg  [NT-1:0]    in_push,
    output wire [7:0]       in_din,
    input  wire [NT-1:0]    in_full,
    output reg  [NT-1:0]    out_pop,
    input  wire [8*NT-1:0]  out_dout,
    input  wire [NT-1:0]    out_empty,

    // events, one clock each
    input  wire [NT-1:0]    set_late,
    input  wire [NT-1:0]    set_lost,
    input  wire [NT-1:0]    set_illegal,
    input  wire             set_logdrop,
    input  wire             set_freeze, // a program ran freeze
    input  wire [3:0]       set_irq,

    // log
    input  wire [21:0]      now,
    input  wire [10:0]      seq,
    output reg  [9:0]       watch,
    output reg              frozen,
    output reg              replay,
    output reg  [21:0]      replay_h,
    output reg  [10:0]      replay_n
);
  localparam [2:0] SP_REG = 3'd0, SP_PM = 3'd1, SP_LM = 3'd2, SP_FIFO = 3'd3, SP_ST = 3'd4;
  localparam [1:0] CMD = 2'd0, DUMMY = 2'd1, DATA = 2'd2;
  integer k, m, n;                      // loops: registers, FIFOs, the read multiplexer

  // ================================================================== pins
  reg sck1, sck2, sck3, mosi1, mosi2, cs1, cs2, ext1, ext2, ext3;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      sck1 <= 1'b0; sck2 <= 1'b0; sck3 <= 1'b0; mosi1 <= 1'b0; mosi2 <= 1'b0; cs1 <= 1'b1; cs2 <= 1'b1;
      ext1 <= 1'b1; ext2 <= 1'b1; ext3 <= 1'b1;             // a pin that is high from the beginning is not a rising edge
    end else begin
      sck1 <= sck; sck2 <= sck1; sck3 <= sck2;
      mosi1 <= mosi; mosi2 <= mosi1;
      cs1 <= cs_n; cs2 <= cs1;
      ext1 <= ext_freeze; ext2 <= ext1; ext3 <= ext2;
    end
  wire rise = !cs2 && sck2 && !sck3;
  wire fall = !cs2 && !sck2 && sck3;

  // ================================================================== the transfer
  reg [1:0]  phase;
  reg [4:0]  cnt;                       // bits of this phase or word that have come
  reg        wr;
  reg [2:0]  space;
  reg [11:0] addr;                      // of the word that is being fetched or carried out
  reg [31:0] rx, tx;
  reg        pend;                      // a read or write is waiting to be done
  reg        cap_pm, cap_lm;            // memory data is there in this clock
  reg        have;                      // the FIFO byte that is being sent is a real one

  wire       fifo    = (space == SP_FIFO);
  wire       last    = fifo ? (&cnt[2:0]) : (&cnt);
  wire       load    = fall && (phase == DATA) && !wr && (cnt == 5'd0);

  // ---- where the address points
  wire       thr_ok  = (NT == 4) || !addr[1];               // space 3
  wire       fifo_ok = fifo && (addr[11:2] == 10'd0) && thr_ok;
  wire       pm_ok   = (space == SP_PM) && (addr[11:9] == 3'd0);
  wire       lm_ok   = (space == SP_LM) && (addr[11:10] == 2'd0) && (replay || (frozen && !wr));
  wire       reg_lo  = (space == SP_REG) && (addr[11:4] == 8'd0);
  wire       reg_th  = (space == SP_REG) && (addr[11:4] == 8'd1) && ((NT == 4) || !addr[3]);
  wire       st_ok   = (space == SP_ST) && (addr[11:6] == 6'd0);

  assign pm_req = pend && pm_ok;
  assign lm_req = pend && lm_ok;
  assign m_we   = wr;
  assign m_addr = addr[9:0];
  assign m_din  = tx;
  assign st_sel = addr[5:0];
  wire   act    = pend && (!pm_ok || pm_gnt) && (!lm_ok || lm_gnt);     // it happens in this clock
  wire   act_wr = act && wr;

  // ---- FIFOs
  reg        f_empty, f_full;
  reg [7:0]  f_dout;
  always @* begin
    f_empty = 1'b1; f_full = 1'b0; f_dout = 8'd0;
    in_push = {NT{1'b0}}; out_pop = {NT{1'b0}};
    for (m = 0; m < NT; m = m + 1)
      if (fifo_ok && (addr[1:0] == m[1:0])) begin
        f_empty    = out_empty[m];
        f_full     = in_full[m];
        f_dout     = out_dout[8*m +: 8];
        in_push[m] = act_wr;                                // ignored when full
        out_pop[m] = rise && (phase == DATA) && !wr && last && have;
      end
  end
  assign in_din = tx[7:0];
  wire set_hosterr = fifo_ok && ((act_wr && f_full) || (rise && (phase == DATA) && !wr && last && !have));

  wire [31:0] first = !fifo ? rx : f_empty ? 32'd0 : {f_dout, 24'd0};    // what is sent next
  reg  [31:0] rdata;

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      phase <= CMD; cnt <= 5'd0; wr <= 1'b0; space <= 3'd0; addr <= 12'd0; rx <= 32'd0; tx <= 32'd0;
      pend <= 1'b0; cap_pm <= 1'b0; cap_lm <= 1'b0; have <= 1'b0; miso <= 1'b0;
    end else begin
      // ---- carry out. This does not look at CS: a word that came completely is written, also if CS goes high now
      cap_pm <= act && !wr && pm_ok;
      cap_lm <= act && !wr && lm_ok;
      if (act) begin
        pend <= 1'b0;
        if (wr && !fifo) addr <= addr + 12'd1;
        if (!wr) rx <= rdata;
      end
      if (cap_pm) rx <= pm_dout;
      if (cap_lm) rx <= lm_dout;

      // ---- bits
      if (cs2) begin
        phase <= CMD;
        cnt   <= 5'd0;
        miso  <= 1'b0;
        have  <= 1'b0;
        // A read that nobody waits for any more must not write into rx when the next command is on its way.
        if (!wr) pend <= 1'b0;
        cap_pm <= 1'b0;
        cap_lm <= 1'b0;
      end else begin
        if (rise) begin
          cnt <= cnt + 5'd1;
          if (phase == CMD || wr) rx <= {rx[30:0], mosi2};
          case (phase)
            CMD:
              if (cnt == 5'd15) begin
                cnt   <= 5'd0;
                wr    <= rx[14];
                space <= rx[13:11];
                addr  <= {rx[10:0], mosi2};
                phase <= rx[14] ? DATA : DUMMY;
                pend  <= !rx[14];
              end
            DUMMY:
              if (cnt == 5'd7) begin
                cnt   <= 5'd0;
                phase <= DATA;
              end
            default:
              if (last) begin
                cnt <= 5'd0;
                if (wr) begin
                  tx   <= {rx[30:0], mosi2};
                  pend <= 1'b1;
                end
              end
          endcase
        end
        if (load) begin
          miso <= first[31];
          tx   <= {first[30:0], 1'b0};
          have <= !f_empty;
          if (!fifo) begin                                  // fetch the next word
            addr <= addr + 12'd1;
            pend <= 1'b1;
          end
        end else if (fall && (phase == DATA) && !wr) begin
          miso <= tx[31];
          tx   <= {tx[30:0], 1'b0};
        end
      end
    end

  // ================================================================== registers
  reg [13:0] status;
  reg [4:0]  irq, irq_en;
  reg        on_fault, on_pin;
  wire [3:0] set_late4 = {{(4-NT){1'b0}}, set_late};
  wire [3:0] set_lost4 = {{(4-NT){1'b0}}, set_lost};
  wire [3:0] set_ill4  = {{(4-NT){1'b0}}, set_illegal};
  wire [13:0] set    = {set_logdrop, set_hosterr, set_ill4, set_lost4, set_late4};
  wire        wr_lo  = act_wr && reg_lo;
  wire        wr_th  = act_wr && reg_th;
  wire [13:0] clr    = (wr_lo && addr[3:0] == 4'h3) ? tx[13:0] : 14'd0;
  wire [4:0]  clr_i  = (wr_lo && addr[3:0] == 4'h4) ? tx[4:0]  : 5'd0;
  wire        wr_ctl = wr_lo && addr[3:0] == 4'h9;
  assign lost_st = status[4 +: NT];

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      status <= 14'd0; irq <= 5'd0; irq_en <= 5'd0; watch <= 10'h3FF;
      frozen <= 1'b0; on_fault <= 1'b0; on_pin <= 1'b0; replay <= 1'b0; replay_h <= 22'd0; replay_n <= 11'd0;
      start <= {NT{1'b0}}; stop <= {NT{1'b0}};
      start_pc <= {9*NT{1'b0}}; map <= {16*NT{1'b0}}; od <= {4*NT{1'b0}}; trk <= {NT{4'h1}}; poly <= {16*NT{1'b0}};
      pin_irq <= 1'b0; pin_fault <= 1'b0; pin_running <= 1'b0;
    end else begin
      status <= (status & ~clr) | set;
      irq    <= (irq & ~clr_i) | {|set, set_irq};
      frozen <= (wr_ctl ? tx[0] : frozen) || set_freeze || (on_fault && |set) || (on_pin && ext2 && !ext3);
      start  <= (wr_lo && addr[3:0] == 4'h1) ? tx[0 +: NT] : {NT{1'b0}};     // one write, one clock, one NOW
      stop   <= (wr_lo && addr[3:0] == 4'h1) ? tx[4 +: NT] : {NT{1'b0}};
      if (wr_lo)
        case (addr[3:0])
          4'h5:    irq_en   <= tx[4:0];
          4'h8:    watch    <= tx[9:0];
          4'h9:    {replay, on_pin, on_fault} <= tx[3:1];
          4'hA:    replay_h <= tx[21:0];
          4'hB:    replay_n <= tx[10:0];
          default: ;
        endcase
      if (wr_th)
        for (k = 0; k < NT; k = k + 1)
          if (addr[3:2] == k[1:0])
            case (addr[1:0])
              2'd0:    {trk[4*k +: 4], od[4*k +: 4], map[16*k +: 16]} <= tx[23:0];
              2'd1:    poly[16*k +: 16]    <= tx[15:0];
              2'd2:    start_pc[9*k +: 9]  <= tx[8:0];
              default: ;
            endcase
      pin_irq     <= |(irq & irq_en);
      pin_fault   <= |status;
      pin_running <= |running;
    end

  always @* begin
    rdata = 32'd0;
    if (st_ok) rdata = st_val;
    if (reg_lo)
      case (addr[3:0])
        4'h0:    rdata = 32'h4853_4431;                     // "HSD1"
        4'h1:    rdata[NT-1:0] = running;
        4'h2: begin
          rdata[13:0]     = status;
          rdata[16]       = frozen;
          rdata[20 +: NT] = ~out_empty;
          rdata[24 +: NT] = ~in_full;
        end
        4'h4:    rdata[4:0]  = irq;
        4'h5:    rdata[4:0]  = irq_en;
        4'h6:    rdata[21:0] = now;
        4'h7:    rdata[10:0] = seq;
        4'h8:    rdata[9:0]  = watch;
        4'h9:    rdata[3:0]  = {replay, on_pin, on_fault, frozen};
        4'hA:    rdata[21:0] = replay_h;
        4'hB:    rdata[10:0] = replay_n;
        default: ;
      endcase
    // The loop runs always. Inside an if, its counter would keep its value, and tools would make a latch for it.
    for (n = 0; n < NT; n = n + 1)
      if (reg_th && (addr[3:2] == n[1:0]))
        case (addr[1:0])
          2'd0:    rdata[23:0] = {trk[4*n +: 4], od[4*n +: 4], map[16*n +: 16]};
          2'd1:    rdata[15:0] = poly[16*n +: 16];
          2'd2:    rdata[8:0]  = start_pc[9*n +: 9];
          default: ;
        endcase
  end
endmodule
