; W0 RX only. One turn per data bit. At 3 Mbaud the 20 clocks
; allow five turns. Framing and parity failures share IRQ 1.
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
.def SHIFT 16-DATA
.if PARITY == 2
mov Y, 32768
.endif
hunt: wait fall W0
step adv=half
jmp pin0 hunt
mov CNT, DATA
mov CRC, 0
bits: step adv=per in=W0 lsb chk trk loop=bits
mov X, ISR
shr X, SHIFT
.if PARITY
step adv=per in=W0 lsb chk
jmp !crcy bad
.endif
step adv=per
jmp !pin0 bad
.if STOPS == 2
step adv=per
jmp !pin0 bad
.endif
push x
jmp hunt
bad: irq 1
wait high W0
jmp hunt
