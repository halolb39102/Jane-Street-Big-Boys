/*
 * One thread's action queue: 4 entries of {time, action}. Here "an action happens on exactly its clock" becomes true.
 *
 * Clock edge k ends the clock period in which NOW reads k (docs/isa.md). The pad must change on edge T.
 * hs_pads has one register after val and oe, so val and oe must change on edge T-1. The period that ends with edge T-1
 * is the one in which now = T-1. So the head leaves when t = now + 1.
 *
 * Timeline, for an action with t = 100 that is pushed on edge 98, the last edge that is in time:
 *
 *   now (clock period)      98           99           100          101
 *   edge at its end               98           99           100
 *   push                    1            0            0            0
 *   head of the queue       -            t=100        -            -
 *   now + 1                 99           100 = t      101          102
 *   val, oe                 old          old          NEW          NEW      changed on edge 99
 *   pad_out, pad_oe         old          old          old          NEW      changed on edge 100 = T
 *
 * One comparison, d = t - (now + 1) as a signed number, covers every case. d > 0: wait. d = 0: leave, in time.
 * d < 0: leave and raise late. The three ways to be late all end in d < 0 when the action reaches the head:
 *   pushed after its time       t = 100, pushed on edge 105: at the head in period 106, d = 100 - 107 = -7
 *   pushed too close to it      t = 100, pushed on edge 99:  at the head in period 100, d = 100 - 101 = -1
 *   same time as the one before t = 100 twice: the first leaves in period 99, the second is head in 100, d = -1
 *
 * d is right as long as t is less than 2^21 clocks from now. The core stops a thread at 2^19 ahead. For a thread that is
 * far behind, the core must push now as the time, see docs/rtl-notes.md.
 *
 * late is a register. It is high in the clock period in which val and oe first show the late action.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module hs_actq (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        flush,     // empty the queue and release the wires
    input  wire        replay,    // actions leave at once, never late, and the wires stay released
    input  wire [21:0] now,
    input  wire        push,      // ignored when full
    input  wire [21:0] t,
    input  wire [9:0]  act,       // {b_en, b_oe, b_val, b_wire[1:0], a_en, a_oe, a_val, a_wire[1:0]}
    output wire        full,
    output reg         late,
    output reg  [3:0]  val,
    output reg  [3:0]  oe
);
  wire        empty;
  wire [21:0] ht;
  wire [9:0]  ha;

  // t - now - 1 is t + ~now, so this is a single adder.
  wire [21:0] d     = ht + ~now;
  wire        leave = !empty && (replay || d[21] || d == 22'd0);

  hs_fifo #(.W(32), .LOG2(2)) q (
      .clk(clk), .rst_n(rst_n), .flush(flush),
      .push(push), .din({t, act}), .full(full),
      .pop(leave), .dout({ht, ha}), .empty(empty)
  );

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      late <= 1'b0;
      val  <= 4'hF;
      oe   <= 4'h0;
    end else if (flush || replay) begin
      late <= 1'b0;
      val  <= 4'hF;
      oe   <= 4'h0;
    end else begin
      late <= leave && d[21];
      if (leave) begin
        if (ha[4]) begin
          oe[ha[1:0]]  <= ha[3];
          val[ha[1:0]] <= ha[2];
        end
        if (ha[9]) begin               // after A, so B wins if both name the same wire
          oe[ha[6:5]]  <= ha[8];
          val[ha[6:5]] <= ha[7];
        end
      end
    end
endmodule
