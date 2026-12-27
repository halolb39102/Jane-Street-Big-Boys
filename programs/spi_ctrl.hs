; SPI controller, mode 0. W0=SCK W1=MOSI W2=MISO W3=CS. Half a bit is H clocks.
; Drives the whole byte first, then goes back and reads MISO at the moments SCK rose.
.def H 4
        sync 24
        step a=W3:1 b=W0:0
next:   pull
        sync 40
        mov  CNT, 8
        step a=W3:0
        mark
out:    step adv=H a=W0:0 b=W1:bit
        step adv=H a=W0:1 loop=out
        step adv=H a=W0:0
        step adv=H a=W3:1
        back
        step adv=H
        step adv=H in=W2       ; first rising edge
        mov  CNT, 7
in:     step adv=H
        step adv=H in=W2 loop=in
        push
        jmp  next
