; W0 RX, W1 TX, 8N1. One turn per bit each direction.
; Single thread needs an idle frame between requests. After stop validation
; MOV, SHR, SYNC, MOV, STEP cost five turns. TWO=1 routes RX to thread 1
; at origin + 32. PUSH then PULL, SYNC, MOV, STEP permit overlapping frames.
.def P 520
.def F 13
.def TWO 0
mov PER, P
mov PERF, F
hunt: wait fall W0
step adv=half
jmp pin0 hunt
mov CNT, 8
rx: step adv=per in=W0 lsb trk loop=rx
step adv=per
jmp !pin0 bad
.if TWO
push lsb t1
jmp hunt
bad: irq 1
wait high W0
jmp hunt
.org 32
mov PER, P
mov PERF, F
tx: pull lsb
.else
mov OSR, ISR
shr OSR, 8
.endif
sync 48
mov CNT, 8
step a=W1:0
out: step adv=per a=W1:bit lsb loop=out
step adv=per a=W1:1
.if TWO
step adv=per
jmp tx
.else
jmp hunt
bad: irq 1
wait high W0
jmp hunt
.endif
