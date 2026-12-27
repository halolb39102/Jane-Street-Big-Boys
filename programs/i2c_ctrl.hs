.def FULL 0
.if FULL
; Write loop 10 turns/bit. From SCL rise to next low, sample +14 then
; branch, advance and drive in three turns. Read loop 10 turns/bit.
; K6 controller, FULL=1. W0=SCL, W1=SDA, both configured open drain.
; Commands: 1 START, 2 WRITE count bytes..., 3 READ count, 4 STOP.
; Replies: one 0 (ACK) or 1 (NACK) per written byte, and one byte per read.
; IRQ2 with status 2 timeout / 3 arbitration loss / 4 stuck bus.
; The host feeds writes ACK by ACK and sends its next START after a failure.
.def SLOW 0
.def DATA 22
.def REST 60 + 238*SLOW
.def HIGH 68 + 212*SLOW
.def HIGH_REST 54 + 212*SLOW
.def START_HOLD 46 + 214*SLOW
.def SETUP 46 + 248*SLOW
.def FREE 84 + 210*SLOW
        sync 40
        step a=W0:z b=W1:z
idle:   pull lsb
        mov X, OSR
        jmp !xeq 1 idle
        sync 40
quiet:  wait any W0 W1 tmo=4096 -> check
        jmp quiet
check:  jmp !pin0 initial_low
        jmp !pin1 clear_bus
        step adv=60 a=W1:0
        adv START_HOLD
        step a=W0:0
command:
        pull lsb
        mov X, OSR
        sync 32
        jmp xeq 1 restart
        jmp xeq 2 write_cmd
        jmp xeq 3 read_cmd
        jmp xeq 4 normal_stop
        jmp command
restart:
        step adv=DATA a=W1:z
        adv REST
        mov Y, 1
        step a=W0:z
        wait high W0 tmo=245760 -> chunk2
restart_high:
        adv SETUP
        step a=W1:0
        adv START_HOLD
        step a=W0:0
        jmp command
write_cmd:
        pull lsb
        mov X, OSR
write_byte:
        jmp x0 command
        pull
        sync 32
        mov CNT, 8
write_bit:
        step adv=DATA a=W1:bit
        adv REST
        mov Y, 2
        step a=W0:z
        wait high W0 tmo=245760 -> chunk2
write_high:
        step adv=14 in=W1
        jmp mis arbitration
        adv HIGH_REST
        step a=W0:0
        jmp decnz write_bit
        step adv=DATA a=W1:z
        adv REST
        mov Y, 3
        step a=W0:z
        wait high W0 tmo=245760 -> chunk2
write_ack:
        step adv=14 in=W1
        adv HIGH_REST
        step a=W0:0
        jmp lin nack_stop
        mov CRC, X
        mov X, 0
        push x
        mov X, CRC
        sub X, 1
        jmp write_byte
read_cmd:
        pull lsb
        mov X, OSR
read_byte:
        jmp x0 command
        sync 32
        mov CNT, 8
        step adv=DATA a=W1:z
        adv REST
read_rise:
        mov Y, 4
        step a=W0:z
        wait high W0 tmo=245760 -> chunk2
read_high:
        step adv=14 in=W1
        adv HIGH_REST
        step a=W0:0
        jmp decnz read_low
        sub X, 1
        jmp x0 read_nack
        step adv=DATA a=W1:0
        jmp read_ack_low
read_nack:
        step adv=DATA a=W1:z
read_ack_low:
        adv REST
        mov Y, 5
        step a=W0:z
        wait high W0 tmo=245760 -> chunk2
read_ack:
        adv HIGH
        step a=W0:0
        push
        jmp read_byte
read_low:
        adv DATA
        adv REST
        jmp read_rise
nack_stop:
        mov X, 1
        jmp stop
normal_stop:
        mov X, 0
stop:
        step adv=DATA a=W1:0
        adv REST
        mov Y, 6
        step a=W0:z
        wait high W0 tmo=245760 -> chunk2
stop_high:
        adv SETUP
        step a=W1:z
        adv FREE
        jmp x0 idle
        push x
        jmp idle
initial_low:
        mov Y, 7
        jmp clock_high
clear_bus:
        mov CNT, 9
        sync 40
clear_low:
        step a=W0:0
        adv DATA
        adv REST
        mov Y, 8
        step a=W0:z
        wait high W0 tmo=245760 -> chunk2
clear_high:
        step adv=14 in=W1
        adv HIGH_REST
        jmp lin cleared
        jmp decnz clear_low
        ; No STOP is possible while SDA is held low. Report once and
        ; wait for actual release instead of retrying on a queued count.
        mov X, 4
        irq 2
        push x
        wait high W1
        jmp idle
cleared:
        step a=W0:0
        step adv=DATA a=W1:0
        adv REST
        mov Y, 9
        step a=W0:z
        wait high W0 tmo=245760 -> chunk2
clear_stop:
        adv SETUP
        step a=W1:z
        adv FREE
        adv 24
        step a=W1:0
        adv START_HOLD
        step a=W0:0
        jmp command
arbitration:
        ; MIS means our SDA was released. SCL is already released here.
        irq 2
        mov X, 3
        push x
winner:
        wait rise W1
        jmp !pin0 winner
        jmp idle
clock_high:
        wait high W0 tmo=245760 -> chunk2
        jmp resumed
chunk2: wait high W0 tmo=245760 -> chunk3
        jmp resumed
chunk3: wait high W0 tmo=245760 -> chunk4
        jmp resumed
chunk4: wait high W0 tmo=245760 -> chunk5
        jmp resumed
chunk5: wait high W0 tmo=245760 -> chunk6
        jmp resumed
chunk6: wait high W0 tmo=245760 -> chunk7
        jmp resumed
chunk7: wait high W0 tmo=24576 -> chunk8
        jmp resumed
chunk8: wait high W0 tmo=768 -> chunk9
        jmp resumed
chunk9: wait high W0 tmo=96 -> timeout
resumed:
        mov CRC, X
        mov X, Y
        jmp xeq 1 return_start
        jmp xeq 2 return_write
        jmp xeq 3 return_ack
        jmp xeq 4 return_read
        jmp xeq 5 return_rack
        jmp xeq 6 return_stop
        jmp xeq 7 quiet
        jmp xeq 8 return_clear
        mov X, CRC
        jmp clear_stop
return_start:
        mov X, CRC
        jmp restart_high
return_write:
        mov X, CRC
        jmp write_high
return_ack:
        mov X, CRC
        jmp write_ack
return_read:
        mov X, CRC
        jmp read_high
return_rack:
        mov X, CRC
        jmp read_ack
return_stop:
        mov X, CRC
        jmp stop_high
return_clear:
        mov X, CRC
        jmp clear_high
timeout:
        mov X, 2
fail:   step adv=48 a=W0:z b=W1:z
        irq 2
        push x
        jmp idle
.else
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

.endif
