; 10 Mbit/s Manchester receiver (10BASE-T line code, IEEE polarity). W0 = data after the receiver chip.
; 60 MHz gives 6 clocks per bit. The loop needs 12 clocks per bit, so it falls behind and catches up later.
idle:   wait any W0            ; first preamble edge
        mov  X, 4
sync:   wait any W0 tmo=12 -> idle
        mov  Y, GAP
        jmp  !xlty sync        ; the preamble has gaps of 6 clocks, from mid-bit to mid-bit
sfd:    step adv=4
        wait any W0 in=W0 lsb tmo=12 -> idle
        mov  Y, ISR
        shr  Y, 8
        mov  X, 0xD5           ; start-of-frame byte
        jmp  xeqy data
        jmp  sfd
data:   mov  CNT, 8
bits:   step adv=4
        wait any W0 in=W0 lsb tmo=12 -> eof
        jmp  decnz bits
        push lsb
        jmp  data
eof:    irq  0
        jmp  idle
