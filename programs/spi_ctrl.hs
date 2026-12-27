; W0 SCK, W1 MOSI, W2 MISO, W3 active-low CS.
; Mode   idle   change    sample
; 0       0     fall      rise
; 1       0     rise      fall
; 2       1     rise      fall
; 3       1     fall      rise
.def CPOL 0
.def CPHA 0
.def ACTIVE 1-CPOL
; H=4/8/30 for 7.5/3.75/1 MHz. LAG shifts just the replay samples.
; LENGTH=1 expects a nonzero byte count first. Default one CS per byte.
; Two turns/bit drive the burst. BACK rereads MISO from the edge log in
; one turn/bit without blocking outgoing SCK on the sample horizon.
.def H 4
.def LENGTH 0
.def LAG 0
.def PERIOD H*2
mov PER, PERIOD
sync 24
step a=W3:1 b=W0:CPOL
next:
.if LENGTH
pull lsb
mov X, OSR
jmp x0 next
.else
mov X, 1
.endif
pull
sync 48
step a=W3:0
byte: mov CNT, 8
mark
out:
.if CPHA
step adv=H a=W0:ACTIVE b=W1:bit
step adv=H a=W0:CPOL loop=out
.else
step adv=H a=W0:CPOL b=W1:bit
step adv=H a=W0:ACTIVE loop=out
step adv=H a=W0:CPOL
.endif
back
adv LAG
mov CNT, 8
rx: step adv=per in=W2 loop=rx
push
sub X, 1
jmp x0 finish
pull
sync 48
jmp byte
finish: sync 32
step adv=H a=W3:1
jmp next
