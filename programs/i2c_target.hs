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
