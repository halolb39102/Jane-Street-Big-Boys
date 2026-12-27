; Unknown baud rate, first byte kept. Listen, measure, go BACK, decode. W0 = RX.
; One RX turn/bit. Needs a single-bit pulse among the first 24 edges.
.def REWIND 1
        wait fall W0
        mark                   ; remember this moment
        mov  X, 65535          ; X = shortest gap seen
        mov  CNT, 24           ; look at 24 edges
look:   wait any W0
        mov  Y, GAP
        jmp  xlty keep
        mov  X, Y
keep:   jmp  decnz look
        mov  PER, X            ; shortest gap = one bit
        .if REWIND
        back
        .else
        jmp hunt
        .endif
        jmp  first
hunt:   wait fall W0
first:  step adv=half
        mov  CNT, 8
bits:   step adv=per in=W0 lsb trk loop=bits
        step adv=per
        jmp !pin0 bad
        push lsb
        jmp  hunt
bad:    irq 1
        wait high W0
        jmp hunt
