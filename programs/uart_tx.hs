; UART transmitter, 8N1. W0 = TX. PER = one bit.
; STEP moves T forward first, then acts at the new T.
        mov  PER, 520          ; 115200 baud at 60 MHz = 520.83 clocks
        mov  PERF, 13          ; .81
        sync 24
        step a=W0:1            ; idle high
next:   pull lsb               ; blocks until the host sends a byte
        sync 24                ; T = max(T, now + 24): moves only if the line went idle
        mov  CNT, 8
        step adv=per a=W0:0    ; start bit
bits:   step adv=per a=W0:bit lsb loop=bits
        step adv=per a=W0:1    ; stop bit
        jmp  next
