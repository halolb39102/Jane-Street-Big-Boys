// hs_actq against docs/isa.md, "Outputs", and the comment at the port list in docs/interfaces.md.
// The reference is a plain list: g0 is the oldest action. NOW starts anywhere and counts, so its wrap is covered.
// SPDX-License-Identifier: Apache-2.0
`default_nettype none
module prove (input wire clk, input wire rst_n, input wire flush, input wire replay, input wire push,
              input wire [21:0] t, input wire [9:0] act);
  reg [21:0] now;     // no first value: the solver chooses it
  always @(posedge clk) now <= now + 1;
  wire full, late;
  wire [3:0] val, oe;
  hs_actq dut (.clk(clk), .rst_n(rst_n), .flush(flush), .replay(replay), .now(now), .push(push), .t(t), .act(act),
               .full(full), .late(late), .val(val), .oe(oe));
  reg past = 0;
  always @(posedge clk) past <= 1;
  always @* if (!past) assume (!rst_n);

  reg [2:0]  count;
  reg [31:0] g0, g1, g2, g3;
  // Clock edge T ends the period with NOW = T. val and oe change one edge earlier, so the action leaves when NOW + 1 = T.
  wire [21:0] left  = g0[31:10] - now - 22'd1;
  wire        gone  = left[21];                         // its time has passed
  wire        leave = count != 0 && (replay || gone || left == 0);
  wire        in    = push && count != 4;
  wire [2:0]  place = count - leave;
  always @(posedge clk)
    if (!rst_n || flush) count <= 0;
    else begin
      count <= count + in - leave;
      if (leave) begin g0 <= g1; g1 <= g2; g2 <= g3; end
      if (in && place == 0) g0 <= {t, act};
      if (in && place == 1) g1 <= {t, act};
      if (in && place == 2) g2 <= {t, act};
      if (in && place == 3) g3 <= {t, act};
    end

  // What the wires must be after this clock. A first, then B, so B wins on the same wire.
  reg [3:0] val_next, oe_next;
  always @* begin
    val_next = val; oe_next = oe;
    if (g0[4]) begin val_next[g0[1:0]] = g0[2]; oe_next[g0[1:0]] = g0[3]; end
    if (g0[9]) begin val_next[g0[6:5]] = g0[7]; oe_next[g0[6:5]] = g0[8]; end
  end
  reg was_leave, was_gone, was_clear, was_reset;
  reg [3:0] want_val, want_oe, old_val, old_oe;
  always @(posedge clk) begin
    was_reset <= !rst_n;
    was_clear <= flush || replay;
    was_leave <= leave;
    was_gone  <= gone;
    want_val <= val_next; want_oe <= oe_next; old_val <= val; old_oe <= oe;
  end
  wire normal = past && !was_reset && !was_clear && rst_n;

  always @* begin
    if (past && rst_n) level: assert (full == (count == 4));
    // An action changes the wires on exactly its clock, the oldest first, one per clock ...
    if (normal && was_leave) exact: assert (val == want_val && oe == want_oe);
    // ... and nothing else ever changes them.
    if (normal && !was_leave) still: assert (val == old_val && oe == old_oe);
    // LATE if and only if an action left after its time.
    if (normal) late_iff: assert (late == (was_leave && was_gone));
    // After a flush, in replay mode and after a reset, from any state: released and not late.
    if (past && (was_clear || was_reset)) released: assert (oe == 0 && !late);

    c_exact: cover (normal && was_leave && !was_gone && now == 0 && oe == 4'b0110);   // on its clock, over the wrap
    c_late: cover (normal && late && count == 2);
    c_full: cover (past && rst_n && full && leave && push);
    c_released: cover (past && was_clear && !was_reset && old_oe == 4'b1111);
  end

`ifdef LEMMAS
  // Induction needs to know how the FIFO inside stores the list.
  (* hierconn *) wire [2:0] \dut.q.wp ;
  (* hierconn *) wire [2:0] \dut.q.rp ;
  (* hierconn *) wire [127:0] \dut.q.all ;
  wire [2:0] used = \dut.q.wp - \dut.q.rp ;
  function [31:0] at(input [1:0] a);
    at = \dut.q.all [32*a +: 32];
  endfunction
  wire [1:0] r = \dut.q.rp [1:0];
  always @* if (past && rst_n) begin
    lemma_count: assert (used == count && count <= 4);
    lemma_g0: assert (count < 1 || g0 == at(r));
    lemma_g1: assert (count < 2 || g1 == at(r + 2'd1));
    lemma_g2: assert (count < 3 || g2 == at(r + 2'd2));
    lemma_g3: assert (count < 4 || g3 == at(r + 2'd3));
  end
`endif
endmodule
