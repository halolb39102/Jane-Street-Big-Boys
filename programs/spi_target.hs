; W0 SCK, W1 MOSI, W2 MISO, W3 active-low CS.
; Mode   idle   change    sample
; 0       0     fall      rise
; 1       0     rise      fall
; 2       1     rise      fall
; 3       1     fall      rise
.def CPOL 0
.def CPHA 0
.def ACTIVE 1-CPOL
; 5 turns/bit, plus PUSH, PULL and MOV at byte boundaries. Keep a
; spare reply queued. From change edge to drive is one turn, allow
; 18 clocks plus setup. CS release is scheduled, not asynchronous.
.def REACT 18
idle: sync 24
step a=W2:z
pull
wait low W3
mov CNT, 8
.if CPHA
change:
.if CPOL
wait fall W0 esc=W3 -> idle
.else
wait rise W0 esc=W3 -> idle
.endif
step adv=REACT a=W2:bit
jmp pin3 idle
.if CPOL
wait rise W0 in=W1 esc=W3 -> idle
.else
wait fall W0 in=W1 esc=W3 -> idle
.endif
jmp decnz change
push
pull
mov CNT, 8
jmp change
.else
step adv=30 a=W2:bit
jmp pin3 idle
bit:
.if CPOL
wait fall W0 in=W1 esc=W3 -> idle
.else
wait rise W0 in=W1 esc=W3 -> idle
.endif
jmp decnz more
push
pull
mov CNT, 8
more:
.if CPOL
wait rise W0 esc=W3 -> idle
.else
wait fall W0 esc=W3 -> idle
.endif
step adv=REACT a=W2:bit
jmp pin3 idle
jmp bit
.endif
