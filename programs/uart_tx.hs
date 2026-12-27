; W0 TX. One turn per data bit of five available at 3 Mbaud.
; Ready PULL to start takes 3 more turns (4 with parity), after SYNC.
; 60 MHz. Baud -> PER/PERF, actual baud error in ppm
; 9600 6250/0 0, 115200 520/13 +40, 921600 65/2 -320, 3000000 20/0 0.
; PARITY 0 none, 1 even, 2 odd. Set POLY=0x8000. Only the CRC top
; bit survives each shift, XORed with the new bit. Seed 1 inverts parity.
.def P 520
.def F 13
.def DATA 8
.def PARITY 0
.def STOPS 1
mov PER, P
mov PERF, F
sync 24
step a=W0:1
next: pull lsb
sync 24
mov CNT, DATA
.if PARITY
.if PARITY == 2
mov CRC, 32768
.else
mov CRC, 0
.endif
.endif
step adv=per a=W0:0
bits: step adv=per a=W0:bit lsb chk loop=bits
.if PARITY
step adv=per a=W0:crc
.endif
step adv=per a=W0:1
.if STOPS == 2
step adv=per
.endif
jmp next
