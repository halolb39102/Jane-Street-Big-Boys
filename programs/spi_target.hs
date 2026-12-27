; SPI target, mode 0. W0=SCK W1=MOSI W2=MISO W3=CS. Replies come from the host FIFO.
; esc=W3: if CS moves while we wait for a clock edge, jump to idle at that exact moment.
; The host keeps a reply byte ready; the one already pulled when CS rises is dropped.
.def REACT 18
idle:   sync 24
        step a=W2:z
        pull
        wait low W3
        mov  CNT, 8
        step adv=30 a=W2:bit   ; first bit is out before the first rising edge
bit:    wait rise W0 in=W1 esc=W3 -> idle
        jmp  decnz more
        push
        pull
        mov  CNT, 8
more:   wait fall W0 esc=W3 -> idle
        step adv=REACT a=W2:bit
        jmp  bit
