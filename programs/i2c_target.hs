.def FULL 0
.if FULL
; Three turns per RX bit. On TX take SCL low 56 clocks after the fall,
; then SYNC, set SDA and release SCL 32 clocks later (8 turns/bit).
; K6 target, FULL=1. W0=SCL, W1=SDA, both configured open drain.
; ADDRESS selects the seven-bit address. Reserve MEM_BASE..MEM_BASE+MEM_MASK.
.def ADDRESS 0x50
.def ADDR_WRITE ADDRESS*2
.def ADDR_READ ADDRESS*2+1
.def MEM_BASE 256
.def MEM_MASK 255
        mov X, 0
idle:   wait fall W1
        jmp !pin0 idle
start:  wait fall W0 esc=W1 -> condition
        mov CNT, 8
address:
        wait rise W0 in=W1
        wait fall W0 esc=W1 -> condition
        jmp decnz address
        jmp isreq ADDR_WRITE accept_write
        jmp !isreq ADDR_READ ignore_low
        jmp accept_read
accept_write:
        step adv=56 a=W0:0 b=W1:0
        step adv=32 a=W0:z
        wait rise W0
        wait fall W0 esc=W1 -> condition
        step adv=56 a=W1:z
        mov Y, 1
receive:
        mov CNT, 8
rxbit:  wait rise W0 in=W1
        wait fall W0 esc=W1 -> condition
        jmp decnz rxbit
        step adv=56 a=W0:0
        jmp !y0 pointer
        mov Y, ISR
        and Y, 255
        st Y, X, MEM_BASE
        add X, 1
        and X, MEM_MASK
        jmp ack_data
pointer:
        mov X, ISR
        and X, MEM_MASK
ack_data:
        sync 24
        step adv=8 a=W1:0
        step adv=32 a=W0:z
        wait rise W0
        wait fall W0 esc=W1 -> condition
        step adv=56 a=W1:z
        mov Y, 0
        jmp receive
accept_read:
        step adv=56 a=W0:0 b=W1:0
        step adv=32 a=W0:z
        wait rise W0
        wait fall W0 esc=W1 -> condition
transmit:
        step adv=56 a=W0:0
        ld OSR, X, MEM_BASE
        shl OSR, 8
        add X, 1
        and X, MEM_MASK
        mov CNT, 8
first_bit:
        sync 24
        step adv=8 a=W1:bit
        step adv=32 a=W0:z
        wait rise W0
        wait fall W0 esc=W1 -> condition
        jmp decnz next_bit
        step adv=56 a=W1:z
        wait rise W0 in=W1
        wait fall W0 esc=W1 -> condition
        jmp !lin transmit
        jmp ignore_low
next_bit:
        step adv=56 a=W0:0
        jmp first_bit
ignore_low:
        wait rise W0
        wait fall W0 esc=W1 -> condition
        jmp ignore_low
condition:
        jmp !pin1 start
        jmp idle
.else
; I2C target at 0x50, write only: acknowledges and passes bytes to the host. W0=SCL W1=SDA (od=3).
; esc=W1 while SCL is high: SDA moving there is a START or a STOP, never data.
idle:   wait fall W1
        jmp  !pin0 idle        ; SDA fell while SCL was low: not a START
start:  mov  CNT, 8
adr:    wait rise W0 in=W1
        jmp  decnz adr
        jmp  !isreq 0xA0 idle
        wait fall W0
ack:    step adv=24 a=W1:0
        wait fall W0
        step adv=24 a=W1:z
        mov  CNT, 8
dat:    wait rise W0 in=W1
        wait fall W0 esc=W1 -> cond
        jmp  decnz dat
        push
        jmp  ack
cond:   jmp  !pin1 start       ; SDA fell: repeated START
        irq  3                 ; SDA rose: STOP
        jmp  idle

.endif
