// hs_log against docs/isa.md: "A log entry (t, pins) means: clock edge t is the first one at which the input flip-flop
// caught these pins", and "The log is complete through H". Free pads, freeze and read requests. WATCH stays constant.
// SPDX-License-Identifier: Apache-2.0
`default_nettype none
module prove (input wire clk, input wire rst_n, input wire [9:0] pads, input wire freeze, input wire [3:0] rd_req,
              input wire [39:0] rd_addr);
  (* anyconst *) reg [9:0] watch;
  wire [21:0] now, horizon;
  wire logdrop, wr_valid, mem_en, mem_we;
  wire [10:0] seq;
  wire [31:0] wr_data, newest, mem_din;
  wire [3:0] rd_gnt, rd_valid;
  wire [9:0] mem_addr;
  hs_log dut (.clk(clk), .rst_n(rst_n), .pads(pads), .watch(watch), .freeze(freeze), .now(now), .horizon(horizon),
              .logdrop(logdrop), .wr_valid(wr_valid), .seq(seq), .wr_data(wr_data), .newest(newest), .rd_req(rd_req),
              .rd_addr(rd_addr), .rd_gnt(rd_gnt), .rd_valid(rd_valid), .mem_en(mem_en), .mem_we(mem_we),
              .mem_addr(mem_addr), .mem_din(mem_din));
  localparam [19:0] LONGEST = 20'h80000;
  reg past = 0;
  always @(posedge clk) past <= 1;
  always @* if (!past) assume (!rst_n);

  // c0 to c3: the pads at clock edges NOW - 1 to NOW - 4, as the log should see them.
  reg [9:0]  c0, c1, c2, c3;
  reg [2:0]  age;                                        // clocks since reset, stops at 7
  reg        froze;                                      // freeze was high in the last clock
  reg [2:0]  cold;                                       // clocks with freeze high, stops at 7
  reg [10:0] entries;
  reg [21:0] last_time;
  reg        any;                                        // there is an entry
  reg [19:0] since;                                      // clocks since the last entry, stops at the top
  reg        iced;                                       // freeze was high since the last entry
  reg [3:0]  gnt_d;
  reg [21:0] old_horizon;
  reg        froze_d;                                    // froze, one clock ago
  reg [21:0] old_now;
  reg        was_reset;
  (* anyconst *) reg [1:0] who;                           // a reader that the solver chooses
  reg [1:0]  winner;                                     // the last reader that got the memory
  reg [2:0]  waited;                                     // how often others got it while `who` asked
  always @(posedge clk) begin
    c0 <= pads | ~watch; c1 <= c0; c2 <= c1; c3 <= c2;
    old_horizon <= horizon; old_now <= now; was_reset <= !rst_n;
    froze_d <= rst_n && froze;
    if (!rst_n) begin
      age <= 0; froze <= 0; cold <= 0; entries <= 0; any <= 0; since <= 0; iced <= 0; gnt_d <= 0; winner <= 3; waited <= 0;
    end else begin
      age <= age + (age != 7);
      froze <= freeze;
      cold <= freeze ? cold + (cold != 7) : 0;
      entries <= entries + wr_valid;
      gnt_d <= rd_gnt;
      if (rd_gnt != 0) winner <= rd_gnt[3] ? 3 : rd_gnt[2] ? 2 : rd_gnt[1] ? 1 : 0;
      waited <= !rd_req[who] || rd_gnt[who] ? 0 : waited + (rd_gnt != 0);
      iced <= freeze || (iced && !wr_valid);
      since <= wr_valid ? 1 : since + (since != 20'hFFFFF);
      if (wr_valid) begin any <= 1; last_time <= wr_data[31:10]; end
    end
  end

  always @* if (past && rst_n) begin
    // Every entry has the right time and the pins of exactly that clock edge.
    stamp: assert (!wr_valid || (wr_data[31:10] == now - 22'd3 && wr_data[9:0] == c2));
    // Every change gets an entry, unless the log was frozen in the clock that compared it.
    complete: assert (!(age >= 4 && !froze && c2 != c3) || wr_valid);
    // In this clock the entry for edge NOW - 3 is written, so everything up to NOW - 4 can be read.
    horizon_live: assert (!(age >= 1 && !froze_d) || horizon == now - 22'd4);
    // It stands still in a freeze, from one clock after the freeze begins until one clock after it ends.
    horizon_frozen: assert (!froze_d || horizon == old_horizon);
    // One entry after at most 2^19 clocks, so that time stamps cannot be confused.
    alive: assert (!(any && !iced) || since <= LONGEST);
    // Entries go to rising places, one after another, and the write always gets the memory.
    place: assert (seq == entries && mem_we == wr_valid && (!wr_valid || (mem_en && mem_addr == seq[9:0] && mem_din == wr_data)));
    newest_: assert (!any || newest[31:10] == last_time);
    // No entry without a reason, because each one pushes the oldest out of the memory.
    sparse: assert (!wr_valid || !any || iced || wr_data[9:0] != newest[9:0] || since == LONGEST);
    // LOGDROP comes exactly when a freeze ends. At any other time nothing is lost (complete).
    drop: assert (logdrop == (froze_d && !froze));
    counts: assert (was_reset || now == old_now + 22'd1);
    // Readers: at most one, never during a write, with its own address, and rd_valid one clock later.
    grant: assert ((rd_gnt & (rd_gnt - 4'd1)) == 0 && (rd_gnt & ~rd_req) == 0 && !(wr_valid && rd_gnt != 0)
                   && (rd_gnt == 0) == (wr_valid || rd_req == 0));
    grant_addr: assert ((!rd_gnt[0] || mem_addr == rd_addr[9:0]) && (!rd_gnt[1] || mem_addr == rd_addr[19:10])
                   && (!rd_gnt[2] || mem_addr == rd_addr[29:20]) && (!rd_gnt[3] || mem_addr == rd_addr[39:30]));
    valid: assert (rd_valid == gnt_d);
    // Nobody starves: whoever keeps asking sees each of the other three win once at most.
    turn: assert (waited <= 3);
    // From the third clock of a freeze on, nothing is written.
    frozen: assert (!(cold >= 2) || !wr_valid);
    c_stamp: cover (wr_valid && wr_data[9:0] == 10'h155 && entries == 3 && freeze);
    c_thaw: cover (cold == 0 && iced && wr_valid && age == 7 && c2 != c3);
    c_grant: cover (gnt_d == 4'b0100 && rd_gnt == 4'b1000 && rd_req == 4'b1111);
    c_drop: cover (logdrop);
    c_frozen: cover (cold == 5 && entries == 2);
  end

  // One clock of reset, from any state.
  always @* if (past && was_reset)
    reset_: assert (now == 0 && horizon == 22'h3FFFFC && seq == 0 && !wr_valid && !logdrop && rd_valid == 0);

`ifdef LEMMAS
  (* hierconn *) wire [9:0] \dut.s1 ;
  (* hierconn *) wire [9:0] \dut.s2 ;
  (* hierconn *) wire [9:0] \dut.last ;
  (* hierconn *) wire [18:0] \dut.idle ;
  (* hierconn *) wire \dut.force_entry ;
  (* hierconn *) wire [1:0] \dut.warm ;
  (* hierconn *) wire \dut.frozen_d ;
  (* hierconn *) wire [3:0] \dut.burst.wp ;
  (* hierconn *) wire [3:0] \dut.burst.rp ;
  (* hierconn *) wire [31:0] \dut.burst.head ;
  (* hierconn *) wire [3:0] \dut.mask ;
  wire [1:0] distance = who - winner - 2'd1;              // readers that come before `who`
  wire [3:0] used = \dut.burst.wp - \dut.burst.rp ;
  always @* if (past && rst_n) begin
    lemma_sync: assert ((age < 1 || (\dut.s1 | ~watch) == c0) && (age < 2 || (\dut.s2 | ~watch) == c1));
    lemma_warm: assert (\dut.warm == (age == 0 ? 2'b00 : age == 1 ? 2'b01 : 2'b11));
    lemma_frozen: assert (\dut.frozen_d == froze && froze == (cold != 0) && (!froze || iced));
    lemma_force: assert (!(age <= 2 || froze) || \dut.force_entry );
    lemma_last: assert (!(age >= 3 && !froze) || \dut.last == c2);
    lemma_fifo: assert (used <= 1 && (used == 0 || (age >= 3 && !froze && \dut.burst.head == {now - 22'd3, c2})));
    lemma_idle: assert (!any || iced || (wr_valid ? \dut.idle == 0 : (since < LONGEST && \dut.idle == since[18:0])));
    lemma_any: assert (!any || since != 0);
    lemma_newest: assert (!any || iced || \dut.last == (wr_valid ? wr_data[9:0] : newest[9:0]));
    lemma_reason: assert (! \dut.force_entry || (!any && !wr_valid) || iced);
    lemma_mask: assert ( \dut.mask == (winner == 0 ? 4'b1110 : winner == 1 ? 4'b1100 : winner == 2 ? 4'b1000 : 4'b0000));
    lemma_turn: assert (waited + distance <= 3);
  end
`endif
endmodule
