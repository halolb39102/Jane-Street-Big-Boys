; UART receiver, 8N1. W0 = RX. Every data edge re-centres T, so clock error does not add up.
        mov  PER, 520
        mov  PERF, 13
hunt:   wait fall W0
        step adv=half
        jmp  pin0 hunt         ; high again in mid start bit: a glitch
        mov  CNT, 8
bits:   step adv=per in=W0 lsb trk loop=bits
        step adv=per in=W0 lsb ; stop bit; the byte moves down one place
        jmp  !lin bad
        mov  X, ISR
        shr  X, 7
        push x
        jmp  hunt
bad:    irq  1
        wait high W0
        jmp  hunt
