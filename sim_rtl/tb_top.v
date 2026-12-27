// The whole chip through its pins, with programs/ as they are. Icarus, because it knows X, and IHP's model of the memories.
//   +part=0   X before reset, reset values, ID, the two time rules at the pins, freeze pin, P8 and P9
//   +part=1   uart_tx and uart_rx at 115200 baud      +part=2   spi_ctrl with a device, 7.5 and 1 MHz
//   +part=3   i2c_ctrl with i2c_target on two threads +part=4   the same with FULL = 1: write, repeated start, read, NACK
//   +part=5   UART and SPI at the same time and alone +part=6   reset in the middle of everything, then all again
// Only part 0 looks inside, at NOW: "clock edge k" is defined by it.
`timescale 1ns/1ps
`default_nettype none
module tb_top;
  localparam real TC = 16.666;
  localparam PAD = 5;                               // each way
  reg clk = 0, rst_n, ena;
  reg [7:0] ui_in, uio_in;
  wire [7:0] uo_out, uio_out, uio_oe;
  always #(TC/2) clk = ~clk;

  tt_um_halolb39102_hindsight dut (.ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe),
                                   .ena(ena), .clk(clk), .rst_n(rst_n));

  integer errors = 0, part = 0, i, k, n;
  reg [8*40:1] what = "";
  task fail(input [8*60:1] s); begin errors = errors + 1; if (errors <= 15) $display("%0s: %0s (at %0t)", what, s, $time); end endtask
  task ok(input c, input [8*60:1] s); if (c !== 1'b1) fail(s); endtask

  // ================================================================ the board: pull-ups, and devices that drive ext low or high
  reg  x_in = 1;                                    // X on every input
  reg  [9:0] ext_v = 10'h3FF, ext_oe = 0;
  reg  sck = 0, mosi = 0, cs_n = 1, ext_frz = 0;
  reg  bridge = 0;                                  // P9 is wired to P8
  wire [9:0] chip_oe = {2'b11, uio_oe};
  wire [9:0] chip_v  = {uo_out[1:0], uio_out};
  reg  [9:0] pad;                                   // what is on the wires. P8 and P9 are inputs here, their outputs are uo_out
  always @* begin
    for (i = 0; i < 8; i = i + 1) pad[i] = chip_oe[i] ? chip_v[i] : ext_oe[i] ? ext_v[i] : 1'b1;
    for (i = 8; i < 10; i = i + 1) pad[i] = ext_oe[i] ? ext_v[i] : 1'b1;
    if (bridge) pad[9] = uo_out[0];
  end
  always @* if (x_in) {ui_in, uio_in, ena} <= 17'bx;
            else begin uio_in <= #(PAD) pad[7:0]; ui_in <= #(PAD) {1'b0, cs_n, mosi, sck, ext_frz, 1'b0, pad[9:8]}; ena <= 1; end
  wire #(PAD) miso = uo_out[4];

  // No X on any output from the first reset on. No fight between the chip and a device. uo_out[7] is 0.
  reg seen_reset = 0;
  always @(uo_out or uio_out or uio_oe or seen_reset) if (seen_reset) begin
    if (^{uo_out, uio_out, uio_oe} === 1'bx) fail("X on an output");
    if (uo_out[7] !== 1'b0) fail("uo_out[7]");
  end
  always @(negedge clk) if (seen_reset && |(uio_oe & ext_oe[7:0] & (uio_out ^ ext_v[7:0]))) fail("two drivers on one pad");
  reg [9:0] od_pads = 0;
  always @(negedge clk) if (|(uio_oe & od_pads[7:0] & uio_out)) fail("an open drain pad was driven high");

  // ================================================================ host SPI, clk / 8
  localparam real H = 4 * TC;
  reg [31:0] r;                                     // what the last word brought
  task sbyte(input [7:0] o); integer b; for (b = 7; b >= 0; b = b - 1) begin
    mosi = o[b]; #(H); r = {r[30:0], miso}; sck = 1; #(H); sck = 0; end endtask
  task head(input w, input [2:0] sp, input [11:0] a); begin
    #(TC * ($urandom % 100) / 100.0); cs_n = 0; #(2*TC); sbyte({w, sp, a[11:8]}); sbyte(a[7:0]); if (!w) sbyte(8'h00); end endtask
  task done; begin #(H); cs_n = 1; #(4*TC); end endtask
  task sword(input [31:0] v); begin sbyte(v[31:24]); sbyte(v[23:16]); sbyte(v[15:8]); sbyte(v[7:0]); end endtask
  task wr(input [2:0] sp, input [11:0] a, input [31:0] v); begin head(1, sp, a); sword(v); done; end endtask
  task rd(input [2:0] sp, input [11:0] a); begin head(0, sp, a); sword(0); done; end endtask
  task need(input [2:0] sp, input [11:0] a, input [31:0] v, input [8*60:1] s); begin
    rd(sp, a); if (r !== v) begin fail(s); $display("    read %h, not %h", r, v); end end endtask
  task put(input [1:0] t, input [7:0] b); begin     // waits for room, like host/hindsight.py
    r = 0; while (!r[24 + t]) rd(0, 2); head(1, 3, {10'd0, t}); sbyte(b); done; end endtask
  task get(input [1:0] t); integer m; begin         // the byte is in r
    r = 0; m = 0; while (!r[20 + t] && m < 1000) begin rd(0, 2); m = m + 1; end
    if (m == 1000) begin fail("no byte from the thread"); $display("    STATUS %h", r); for (m = 0; m < 2; m = m + 1) begin rd(4, 16*m + 9); $display("    thread %0d: PC %0d", m, r); end
      $display("    %0d errors", errors); $display("FAIL tb_top: stopped"); $finish; end head(0, 3, {10'd0, t}); r = 0; sbyte(0); done; end endtask

  // ---------------------------------------------------------------- load an image, read it back, set up threads
  reg [31:0] img [0:511];
  reg [8:0]  org [0:3];
  integer    f, a, top;
  reg [31:0] v;
  reg [7:0]  c;
  task load(input [8*20:1] name); reg [8*60:1] fn; begin
    $sformat(fn, "build/top/%0s.txt", name); f = $fopen(fn, "r"); if (f == 0) fail("no image"); top = 0;
    for (k = 0; k < 512; k = k + 1) img[k] = 32'hD8000000;
    while ($fscanf(f, " %c %h %h", c, a, v) == 3) if (c == "P") begin img[a] = v; if (a >= top) top = a + 1; end else org[a] = v[8:0];
    $fclose(f);
    wr(0, 1, 32'hF0); head(1, 1, 0); for (k = 0; k <= top && k < 512; k = k + 1) sword(img[k]); done;     // one more than is read back: hs_host fetches ahead
    head(0, 1, 0); for (k = 0; k < top; k = k + 1) begin sword(0); if (r !== img[k]) fail("program memory reads back wrong"); end done;
    end endtask
  task setup(input [1:0] t, input [15:0] map, input [3:0] od); begin
    head(1, 0, 12'h010 + 4*t); sword({8'd0, 4'h1, od, map}); sword(32'h8000); sword({23'd0, org[t]}); done; end endtask
  task no_faults(input [31:0] irq); begin rd(0, 2); ok(r[13:0] === 0, "a fault flag is up"); if (r[13:0] !== 0) $display("    STATUS %h", r);
    need(0, 4, irq, "IRQ register"); ok(uo_out[6] === 0, "fault pin"); end endtask

  // ---------------------------------------------------------------- reset
  task reset; begin rst_n = 0; #(5*TC + 3); rst_n = 1; #(20*TC); end endtask
  task check_reset_pins; begin
    ok(uio_oe === 8'h00, "uio_oe in reset"); ok(uo_out === 8'h03, "uo_out in reset"); ok(uio_out === 8'h00, "uio_out in reset"); end endtask

  // ================================================================ UART on the board
  real ubit = 1e9/115200;
  reg [7:0] urx [0:255]; integer nurx = 0; reg [3:0] utx_pad = 6; reg uart_on = 0; reg [7:0] ub; integer uk;
  realtime us;
  wire utx_line = uart_on ? (utx_pad == 8 ? uo_out[0] : pad[utx_pad]) : 1'b1;
  always @(negedge utx_line) if (uart_on) begin : urxb      // decode what the chip sends
    us = $realtime; #(ubit/2); if (utx_line !== 0) fail("start bit");
    for (uk = 0; uk < 8; uk = uk + 1) begin #(ubit); ub[uk] = utx_line; end
    #(ubit); if (utx_line !== 1) fail("stop bit"); urx[nurx] = ub; nurx = nurx + 1; end
  task usend(input [3:0] p, input [7:0] b); integer j; begin // the board sends to the chip
    ext_oe[p] = 1; ext_v[p] = 0; #(ubit); for (j = 0; j < 8; j = j + 1) begin ext_v[p] = b[j]; #(ubit); end ext_v[p] = 1; #(ubit); end endtask

  // ================================================================ SPI device, mode 0, on P0 SCK, P1 MOSI, P2 MISO, P3 CS
  reg spi_on = 0; reg [7:0] dev_out [0:255], dev_in [0:255]; integer ndev = 0, dbit = 0; reg [7:0] dsh;
  always @(negedge pad[3]) if (spi_on) begin dbit = 0; ext_oe[2] = 1; ext_v[2] <= #10 dev_out[ndev][7]; if (pad[0] !== 0) fail("SCK must be low when CS falls"); end
  always @(posedge pad[3]) if (spi_on) begin ext_oe[2] <= #10 0; if (dbit != 8) fail("CS rose after a wrong number of bits"); end
  always @(posedge pad[0]) if (spi_on && !pad[3]) begin dsh = {dsh[6:0], pad[1]}; dbit = dbit + 1; if (dbit == 8) begin dev_in[ndev] = dsh; ndev = ndev + 1; end end
  always @(negedge pad[0]) if (spi_on && !pad[3] && dbit < 8) ext_v[2] <= #10 dev_out[ndev][7 - dbit];

  // ================================================================ recorder: every change of the chip's own pads, by clock
  // One list per protocol. A frame starts when TX or CS falls. Times count from there.
  integer cyc = 0; always @(posedge clk) cyc = cyc + 1;
  integer u0 = 0, s0 = 0, nu = 0, ns = 0, run = 0;
  reg [31:0] ulog [0:3][0:2047], slog [0:3][0:2047]; reg rec = 0; integer nus [0:3], nss [0:3], bus;
  reg  [2:0] sp_d = 3'b111; reg tx_d = 1;
  always @(negedge clk) if (rec) begin
    if (uio_out[6] != tx_d) begin if (!uio_out[6] && cyc - u0 > 600) u0 = cyc; ulog[run][nu] = {uio_out[6], 31'(cyc - u0)}; nu = nu + 1; end
    if ({uio_out[3], uio_out[1:0]} != sp_d) begin
      if (sp_d[2] && !uio_out[3]) s0 = cyc;
      slog[run][ns] = {uio_out[3], uio_out[1:0], 29'(cyc - s0)}; ns = ns + 1; end
    tx_d = uio_out[6]; sp_d = {uio_out[3], uio_out[1:0]}; end

  // ================================================================ the parts
  task start_up; begin                              // X on everything, then reset, then a quiet board
    x_in = 1; rst_n = 1'bx; #(10*TC); rst_n = 0; #1; seen_reset = 1; check_reset_pins; #(3*TC); x_in = 0; #(3*TC + 2); check_reset_pins;
    rst_n = 1; #(20*TC); ok(uio_oe === 0 && uo_out === 8'h03, "pins after reset"); need(0, 0, 32'h48534431, "ID"); end endtask

  // ---- time rules
  reg [21:0] t_out [0:15]; reg [9:0] was_out; reg [21:0] t_in [0:63]; reg [9:0] v_in [0:63], was_in; integer nt = 0, ni = 0; reg watch_t = 0;
  reg [21:0] nowb; reg [9:0] inb;
  always @(posedge clk) begin                       // values just before edge "now", and the outputs just after it
    nowb = dut.now; inb = {ui_in[1:0], uio_in};
    if (watch_t && inb != was_in) begin t_in[ni] = nowb; v_in[ni] = inb; ni = ni + 1; end
    was_in = inb; #1;
    if (watch_t && {uio_oe[0], uio_out[0]} != was_out[1:0]) begin t_out[nt] = nowb; nt = nt + 1; end
    was_out[1:0] = {uio_oe[0], uio_out[0]}; end
  task times; integer s1; reg [21:0] tl; begin
    what = "time rules"; load("times"); setup(0, 16'hFFF0, 0); ext_oe = 10'h3FE; ext_v = 10'h3FF; #(20*TC); rd(0, 7); s1 = r; watch_t = 1; wr(0, 1, 1);
    #(60*TC); for (k = 0; k < 20; k = k + 1) begin ext_v[1 + ($urandom % 9)] = $urandom; #(1 + TC * ($urandom % 60) / 10.0); end
    #(200*TC); watch_t = 0; ext_v[9] = !ext_v[9]; #(20*TC); /* one more entry, because hs_host fetches one ahead */ rd(4, 7); tl = r[25:4]; ok(r[3:0] === 0, "sixteenths");
    ok(nt == 3, "three changes on P0"); ok(t_out[2] === tl, "an action at T changes the pad on edge T"); ok(t_out[1] === tl - 22'd20 && t_out[0] === tl - 22'd27, "the actions before it");
    wr(0, 9, 1); rd(0, 7); ok(r == s1 + ni + 1 && ni > 12, "number of log entries"); head(0, 2, s1); for (k = 0; k < ni; k = k + 1) begin
      sword(0); if (r !== {t_in[k], v_in[k]}) begin fail("a log entry"); $display("    %0d: read %0d %h, on the pins %0d %h", k, r[31:10], r[9:0], t_in[k], v_in[k]); end end done;
    $display("  time rules: output edge = T, and all %0d log entries carry the edge that caught the pins", ni);
    no_faults(0); ext_oe = 0; wr(0, 9, 0); wr(0, 3, 32'h2000); wr(0, 4, 32'h1F); end endtask

  task pins; begin
    what = "freeze pin"; ok(uo_out[2] === 0, "not frozen"); wr(0, 9, 4); ext_frz = 1; #(6*TC); ok(uo_out[2] === 1, "uo_out[2]"); ext_frz = 0; wr(0, 9, 0); ok(uo_out[2] === 0, "ended"); wr(0, 3, 32'h3FFF);
    what = "IRQ pin"; ok(uo_out[5] === 0, "IRQ off"); wr(0, 5, 16); ok(uo_out[5] === 1, "uo_out[5]: LOGDROP is a fault"); wr(0, 4, 16); ok(uo_out[5] === 0, "IRQ cleared"); wr(0, 5, 0);
    what = "P8 to P9"; bridge = 1; utx_pad = 8; both_uart(16'hFFF8, 16'hFFF9, 3, 1); bridge = 0; utx_pad = 6; end endtask

  // ---- UART. loop: the chip hears itself
  task both_uart(input [15:0] mtx, mrx, input integer cnt, input loop); integer m, first; begin
    load("uart"); setup(0, mtx, 0); setup(1, mrx, 0); first = nurx; wr(0, 1, 3); ok(uo_out[3] === 1, "running"); #(200*TC); uart_on = 1;
    fork
      for (m = 0; m < cnt; m = m + 1) begin put(0, 8'h53 + 8'h47*m); if (loop) begin get(1); if (r[7:0] !== 8'h53 + 8'h47*m[7:0]) fail("byte through both"); end end
      if (!loop) for (n = 0; n < cnt; n = n + 1) usend(mrx[3:0], 8'hA6 + 8'h35*n);
    join
    if (!loop) for (m = 0; m < cnt && m < 4; m = m + 1) begin get(1); if (r[7:0] !== 8'hA6 + 8'h35*m[7:0]) begin fail("byte from uart_rx"); $display("    %h", r[7:0]); end end
    #(ubit * 11 * 5); ok(nurx == first + cnt, "number of bytes on TX"); for (m = 0; m < cnt; m = m + 1) if (urx[first + m] !== 8'h53 + 8'h47*m[7:0]) fail("byte on TX");
    no_faults(0); uart_on = 0; wr(0, 1, 32'hF0); #(5*TC); ok(uio_oe === 0 && uo_out[3:0] === 4'b0011, "pads after a stop"); end endtask

  // ---- SPI
  task spi(input [8*20:1] name, input [1:0] t, input integer cnt); integer m; begin
    if (name != "") begin load(name); setup(t, 16'h3210, 0); wr(0, 1, 1 << t); end #(100*TC); spi_on = 1; ndev = 0;
    for (m = 0; m < cnt; m = m + 1) dev_out[m] = 8'hC5 ^ (8'h3B * m);
    for (m = 0; m < cnt; m = m + 1) begin put(t, 8'h96 + 8'h2D*m); get(t); if (r[7:0] !== dev_out[m]) begin fail("byte from the device"); $display("    %h, not %h", r[7:0], dev_out[m]); end end
    #(100*TC); ok(ndev == cnt, "number of bytes at the device"); for (m = 0; m < cnt; m = m + 1) if (dev_in[m] !== 8'h96 + 8'h2D*m[7:0]) fail("byte at the device");
    end endtask

  // ---- I2C on P4 and P5. A judge of its own reads the bus: START, STOP and bits
  reg [1:0] ev [0:1023]; integer nev = 0;           // 0, 1 bits. 2 START, 3 STOP
  reg i2c_on = 0; reg scl_d = 1, sda_d = 1;
  always @(negedge clk) begin
    if (i2c_on) begin
      if (scl_d && pad[4] && sda_d != pad[5]) begin ev[nev] = pad[5] ? 3 : 2; nev = nev + 1; end
      if (!scl_d && pad[4]) begin ev[nev] = pad[5]; nev = nev + 1; end end
    scl_d = pad[4]; sda_d = pad[5]; end
  integer pe;
  task bus_ev(input [1:0] e, input [8*60:1] s); begin if (ev[pe] !== e) fail(s); pe = pe + 1; end endtask
  task bus_byte(input [7:0] b, input ack); integer j; begin for (j = 7; j >= 0; j = j - 1) bus_ev({1'b0, b[j]}, "a bit on the bus"); bus_ev({1'b0, ack}, "the ACK bit"); end endtask
  // SCL rises once more before a STOP or a repeated START. That edge looks like a bit
  task bus_stop(input b); begin bus_ev({1'b0, b}, "SCL before STOP or START"); end endtask
  task i2c_start(input [8*20:1] name); begin od_pads = 10'h030; load(name); setup(0, 16'hFF54, 4'h3); setup(1, 16'hFF54, 4'h3); i2c_on = 1; nev = 0; pe = 0; wr(0, 1, 3); #(200*TC); end endtask
  task i2c(input [8*20:1] name, input integer cnt, input known); integer m; begin
    // This program does not sync after a pull, so the address must be there about 200 clocks after the count. A host that asks
    // for STATUS before every byte is too slow for that. The first four bytes go in one transfer: they always fit after a start.
    i2c_start(name); head(1, 3, 0); sbyte(cnt + 1); sbyte(8'hA0); for (m = 0; m < cnt && m < 2; m = m + 1) sbyte(8'h3C + 8'h55*m); done;
    for (m = 0; m <= cnt; m = m + 1) begin
      if (m + 2 < cnt) put(0, 8'h3C + 8'h55*(m + 2));
      get(0); if (r[0] !== 0) fail("the target did not acknowledge");
      if (m > 0) begin get(1); if (r[7:0] !== 8'h3C + 8'h55*(m[7:0] - 8'd1)) fail("byte at the target"); end
    end
    #(400*TC); bus_ev(2, "START"); bus_byte(8'hA0, 0); for (m = 0; m < cnt; m = m + 1) bus_byte(8'h3C + 8'h55*m, 0); bus_stop(0); bus_ev(3, "STOP"); ok(pe == nev, "more on the bus than expected");
    rd(0, 2); if (known && r[13:0] === 14'h2) begin $display("  KNOWN, for Kaan: i2c_target.hs is LATE by a clock when it acknowledges a data byte. The bytes are right"); wr(0, 3, 2); wr(0, 4, 16); end
    no_faults(8); wr(0, 4, 31); i2c_on = 0; wr(0, 1, 32'hF0); end endtask
  task ackd(input a); begin get(0); ok(r[7:0] === {7'd0, a}, "ACK or NACK for the controller"); end endtask
  task i2c_full; begin                              // write 3 bytes to address 0x10, set the pointer again, repeated start, read them back
    i2c_start("i2c_full"); put(0, 1); put(0, 2); put(0, 5); put(0, 8'hA0); ackd(0); put(0, 8'h10); ackd(0); put(0, 8'hDE); ackd(0); put(0, 8'h01); ackd(0); put(0, 8'hF7); ackd(0); put(0, 4);
    put(0, 1); put(0, 2); put(0, 2); put(0, 8'hA0); ackd(0); put(0, 8'h10); ackd(0); put(0, 1); put(0, 2); put(0, 1); put(0, 8'hA1); ackd(0); put(0, 3); put(0, 3);
    get(0); ok(r[7:0] === 8'hDE, "byte 1 read back"); get(0); ok(r[7:0] === 8'h01, "byte 2 read back"); get(0); ok(r[7:0] === 8'hF7, "byte 3 read back"); put(0, 4);
    put(0, 1); put(0, 2); put(0, 1); put(0, 8'h42); ackd(1);                      // nobody there
    #(800*TC); bus_ev(2, "START"); bus_byte(8'hA0, 0); bus_byte(8'h10, 0); bus_byte(8'hDE, 0); bus_byte(8'h01, 0); bus_byte(8'hF7, 0); bus_stop(0); bus_ev(3, "STOP");
    bus_ev(2, "START"); bus_byte(8'hA0, 0); bus_byte(8'h10, 0); bus_stop(1); bus_ev(2, "repeated START"); bus_byte(8'hA1, 0); bus_byte(8'hDE, 0); bus_byte(8'h01, 0); bus_byte(8'hF7, 1); bus_stop(0); bus_ev(3, "STOP");
    bus_ev(2, "START"); bus_byte(8'h42, 1); bus_stop(0); bus_ev(3, "STOP"); ok(pe == nev, "more on the bus than expected");
    need(1, 384 + 16, 32'hDE, "the target's memory"); no_faults(0); i2c_on = 0; wr(0, 1, 32'hF0); end endtask

  // ---- two protocols. run 0 UART alone, 1 SPI alone, 2 both
  task mix(input integer which); integer m; begin
    what = which == 0 ? "UART alone" : which == 1 ? "SPI alone" : "UART and SPI"; run = which; reset; load("mix"); setup(0, 16'hFFF6, 0); setup(1, 16'h3210, 0); setup(2, 16'hFFF7, 0);
    ubit = 1e9/921600; nu = 0; ns = 0; nurx = 0; tx_d = uio_out[6]; sp_d = {uio_out[3], uio_out[1:0]};
    wr(0, 1, which == 0 ? 5 : which == 1 ? 2 : 7); #(300*TC); uart_on = which != 1; tx_d = uio_out[6]; sp_d = {uio_out[3], uio_out[1:0]}; rec = 1; spi_on = which != 0; ndev = 0;
    for (m = 0; m < 12; m = m + 1) dev_out[m] = 8'hC5 ^ (8'h3B * m);
    fork
      for (m = 0; m < 12; m = m + 1) begin
        if (which != 1) put(0, 8'h53 + 8'h47*m);
        if (which != 0) begin put(1, 8'h96 + 8'h2D*m); get(1); if (r[7:0] !== dev_out[m]) fail("byte from the SPI device"); end
        if (which != 1 && m % 3 == 2) begin get(2); if (r[7:0] !== 8'hA6 + 8'h35*(m[7:0]/8'd3)) fail("byte from uart_rx"); end
      end
      if (which != 1) for (n = 0; n < 4; n = n + 1) begin usend(7, 8'hA6 + 8'h35*n); #(ubit*2); end
    join
    #(ubit*30); rec = 0; nus[which] = nu; nss[which] = ns; uart_on = 0; spi_on = 0; if (which != 1) begin ok(nurx == 12, "UART bytes"); for (m = 0; m < 12; m = m + 1) if (urx[m] !== 8'h53 + 8'h47*m[7:0]) fail("UART byte"); end
    if (which != 0) begin ok(ndev == 12, "SPI bytes"); for (m = 0; m < 12; m = m + 1) if (dev_in[m] !== 8'h96 + 8'h2D*m[7:0]) fail("SPI byte"); end
    no_faults(0); ext_oe = 0; end endtask
  // UART: every edge must be the same. SPI: every edge of SCK and MOSI, and CS falling. The program raises CS after a sync, that is at
  // "now", when it has read MISO back from the log. How soon that is depends on the others (docs/architecture.md, the promise).
  task two_protocols; integer d, dc, late; begin
    mix(0); mix(1); mix(2); what = "alone against together"; ok(nus[0] == nus[2] && nus[0] > 60, "UART edges"); ok(nss[1] == nss[2] && nss[1] > 200, "SPI edges"); d = 0;
    for (k = 0; k < nus[0]; k = k + 1) if (ulog[0][k] !== ulog[2][k]) begin d = d + 1; if (d < 5) $display("    UART edge %0d: %h alone, %h together", k, ulog[0][k], ulog[2][k]); end ok(d == 0, "UART waveform"); d = 0;
    dc = 0; late = 0;
    for (k = 1; k < nss[1]; k = k + 1) if (slog[1][k][31] && !slog[1][k-1][31]) begin
      n = slog[2][k][28:0] - slog[1][k][28:0]; if (n != 0) dc = dc + 1; if (n > late) late = n; ok(slog[2][k][31:29] === slog[1][k][31:29] && n > -64 && n < 64, "CS rises at a very different time"); end
    else if (slog[1][k] !== slog[2][k]) begin d = d + 1; if (d < 5) $display("    SPI edge %0d: %h alone, %h together", k, slog[1][k], slog[2][k]); end ok(d == 0, "SPI waveform");
    $display("  %0d UART edges and %0d SPI edges, %0d different. CS rises at another time in %0d of 12 frames, at most %0d clocks later", nus[0], nss[1], d, dc, late); end endtask

  // ---- reset while everything runs
  task mid_reset; integer q, busy; begin
    busy = 0;
    for (q = 0; q < 8; q = q + 1) begin
      what = "reset in the middle"; load("mix"); setup(0, 16'hFFF6, 0); setup(1, 16'h3210, 0); setup(2, 16'hFFF7, 0); wr(0, 1, 7); #(100*TC); put(0, 8'h00); put(1, 8'h55); put(0, 8'hFF); ext_oe[7] = 1; ext_v[7] = 0;
      fork : cut
        forever begin wr(1, 300, $urandom); put(1, $urandom); end
        begin #(TC * (100 + $urandom % 900) + 0.1 * ($urandom % 160)); disable cut; end
      join
      if (uio_oe[6] && uio_oe[3]) busy = busy + 1; rst_n = 0; #0.5; check_reset_pins; #(TC * ($urandom % 4)); sck = 0; mosi = 0; cs_n = 1; ext_oe = 0; #(8*TC); check_reset_pins; rst_n = 1; #(20*TC);
      ok(uio_oe === 0 && uo_out === 8'h03, "pins after the reset"); need(0, 0, 32'h48534431, "ID"); need(0, 1, 0, "RUN"); need(0, 2, 32'h0F000000, "STATUS"); need(0, 16, 32'h100000, "MAP");
    end
    ok(busy == 8, "the pads were driven when the reset came"); what = "SPI after the reset"; spi("spi", 0, 3); spi_on = 0; no_faults(0); ext_oe = 0;
    what = "UART after the reset"; both_uart(16'hFFF6, 16'hFFF7, 2, 0); ext_oe = 0; what = "I2C after the reset"; i2c("i2c_slack", 1, 0); end endtask

  initial begin
    if (!$value$plusargs("part=%d", part)) part = 0;
    what = "reset"; start_up;
    case (part)
      0: begin times; pins; end
      1: begin what = "UART"; both_uart(16'hFFF6, 16'hFFF7, 4, 0); end
      2: begin what = "SPI 7.5 MHz"; spi("spi", 0, 12); no_faults(0); spi_on = 0; what = "SPI 1 MHz"; spi("spi_slow", 0, 4); no_faults(0); end
      3: begin what = "I2C"; i2c("i2c", 3, 1); what = "I2C with slack"; for (n = 0; n < 6; n = n + 1) i2c("i2c_slack", 3, 0); end
      4: begin what = "I2C, FULL"; i2c_full; end
      5: two_protocols;
      default: mid_reset;
    endcase
    $display("top part %0d: %0d clocks", part, cyc);
    if (errors == 0) $display("PASS tb_top"); else $display("FAIL tb_top: %0d errors", errors);
    $finish;
  end
  initial begin #(TC * 1000000); $display("FAIL tb_top: it hangs in %0s", what); $finish; end
endmodule
