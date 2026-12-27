; I2C controller, 400 kHz. W0=SCL W1=SDA, both open drain (od=3). PER = one bit, 150 clocks.
; Host sends: count, then that many bytes. The first is address+W.
        mov  PER, 150
        sync 24
        step a=W0:z b=W1:z
xfer:   pull lsb               ; byte count
        mov  X, OSR
        sync 40
        wait high W1           ; bus free
        step adv=per a=W1:0    ; START
        step adv=half
nextb:  jmp  x0 stop
        sub  X, 1
        pull
        mov  CNT, 8
wbit:   step a=W0:0
        step adv=20 a=W1:bit
        step adv=55 a=W0:z
        wait high W0           ; clock stretching: T moves to the real rising edge
        step adv=10 in=W1
        jmp  mis lost          ; I sent 1 and the bus says 0
        step adv=half
        jmp  decnz wbit
        step a=W0:0            ; ACK slot
        step adv=20 a=W1:z
        step adv=55 a=W0:z
        wait high W0
        step adv=10 in=W1      ; sample early, so the work below is done before SCL must fall
        push                   ; bit 0 = ack bit
        step adv=half
        jmp  !lin nextb
stop:   step a=W0:0
        step adv=20 a=W1:0
        step adv=55 a=W0:z
        wait high W0
        step adv=half a=W1:z
        step adv=per
        jmp  xfer
lost:   step a=W1:z b=W0:z
        irq  2
        halt
