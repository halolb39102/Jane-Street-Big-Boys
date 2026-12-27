"""MicroPython driver. Transport words are MSB first, FIFO data is bytes."""
import time

MASK = (1 << 22) - 1


class BoardSPI:
    """Mode 0 software SPI on TT ui[6:4] and uo[4]."""
    def __init__(self, tt):
        self.tt = tt

    def reset(self):
        tt = self.tt
        tt.uio_oe_pico.value = 0
        tt.shuttle.tt_um_halolb39102_hindsight.enable()
        tt.uio_oe_pico.value = 0
        tt.ui_in.value = 64
        tt.reset_project(True)
        tt.clock_project_PWM(60000000)
        time.sleep(.001)
        tt.reset_project(False)

    def _byte(self, value):
        result = 0
        for shift in range(7,-1,-1):
            mosi = ((value >> shift) & 1) << 5
            self.tt.ui_in.value = mosi
            self.tt.ui_in.value = mosi | 16
            result = result*2 + (int(self.tt.uo_out.value) >> 4 & 1)
            self.tt.ui_in.value = mosi
        return result

    def _transfer(self, space, addr, values, write):
        out = []
        try:
            self._byte((128 if write else 0) | space << 4 | addr >> 8)
            self._byte(addr & 255)
            if not write:
                self._byte(0)
            for value in values:
                word = 0
                for shift in range(0 if space == 3 else 24, -1, -8):
                    word = word << 8 | self._byte(value >> shift)
                if not write:
                    out.append(word)
            return out
        finally:
            self.tt.ui_in.value = 64

    def read(self, space, addr, count=1):
        return self._transfer(space, addr, (0 for _ in range(count)), False)

    def write(self, space, addr, values):
        self._transfer(space, addr, values, True)

    def tick(self, n=1):
        pass


def _ms():
    if hasattr(time, "ticks_ms"):
        return time.ticks_ms()
    return int(time.monotonic()*1000)


class Hindsight:
    def __init__(self, transport):
        self.io = transport
        self.running = 0
        self.config = {}

    def _read(self, addr):
        return self.io.read(0,addr)[0]

    def _write(self, addr, value):
        self.io.write(0,addr,[value])

    def check(self):
        if self._read(0) != 0x48534431 or self._read(1) & self.running != self.running:
            raise RuntimeError("Wrong HSD1 ID or thread stopped. Check flags, reselect, connect and reload.")

    def connect(self):
        self.io.reset()
        self.running = 0
        self.config.clear()
        self.check()
        return self

    def load(self, program):
        self.check()
        self._write(1,240)
        self.running = 0
        if isinstance(program, (bytes,bytearray)):
            if len(program)%4:
                raise ValueError("Incomplete 32-bit word")
            program = [int.from_bytes(program[i:i+4],"big") for i in range(0,len(program),4)]
        if not isinstance(program,dict):
            program = dict(enumerate(program))
        for addr in sorted(program):
            value = program[addr]
            if not 0 <= addr < 512 or not 0 <= value <= 0xffffffff:
                raise ValueError("Invalid program word at %d" % addr)
            self.io.write(1,addr,[value])
            got = self.io.read(1,addr)[0]
            if got != value:
                raise RuntimeError("Word %d expected %08x, read %08x" % (addr,value,got))

    def thread(self,n):
        if not 0 <= n < 4:
            raise ValueError("Thread must be 0..3")
        return _Thread(self,n)

    def history(self):
        self._write(9,self._read(9)|1)
        seq = self._read(7)
        # LOG_SEQ is only 11 bits. After two wraps distinguish unwritten
        # slots by monotonicity from the newest entry, allowing idle stamps.
        raw = self.io.read(2,0,1024)
        newer = None
        count = 0
        for i in range(1024):
            word = raw[(seq-1-i)&1023]
            stamp = word >> 10
            if newer is None:
                ticks = stamp
            else:
                delta = (newer-stamp)&MASK
                if not 0 < delta <= 1<<19:
                    break
                ticks -= delta
            raw[(seq-1-i)&1023] = (ticks,word&1023)
            newer = stamp
            count += 1
        origin = raw[(seq-count)&1023][0]
        result = []
        for index in range(seq-count, seq):
            t, pins = raw[index&1023]
            raw[index&1023] = None
            result.append((((t-origin)*50+1)//3,pins))
        return result

    def to_vcd(self, history, path):
        with open(path,"w") as out:
            out.write("$timescale 1ns $end\n$scope module hindsight $end\n")
            for i in range(10):
                out.write("$var wire 1 %s P%d $end\n" % (chr(65+i),i))
            out.write("$upscope $end\n$enddefinitions $end\n")
            for ns,pins in history:
                out.write("#%d\n" % ns)
                for i in range(10):
                    out.write("%d%s\n" % (pins>>i & 1,chr(65+i)))

    def replay(self, history, program):
        if not 1 <= len(history) <= 1024:
            raise ValueError("Replay needs 1..1024 entries")
        self.load(program)
        self._write(9,8)
        for i,(ns,pins) in enumerate(history):
            tick = (ns*3+25)//50
            self.io.write(2,i,[((tick&MASK)<<10)|pins])
        self._write(10,tick&MASK)
        self._write(11,len(history))
        for n in list(self.config) or [0]:
            self.thread(n).start(*self.config.get(n,()))


class _Thread:
    def __init__(self, device, n):
        self.d, self.n = device,n

    def start(self,pins=(0,1,2,3),open_drain=(),poly=0,start=0,trk=1):
        if len(pins)>4 or any(not 0<=p<=15 for p in pins) or any(w not in range(4) for w in open_drain):
            raise ValueError("Use up to four pads and open-drain wire indices 0..3")
        self.d.config[self.n] = (pins,open_drain,poly,start,trk)
        mapping = sum((pins[i] if i<len(pins) else 15) << (4*i) for i in range(4))
        mapping |= sum(1<<(16+w) for w in set(open_drain)) | trk<<20
        self.d.io.write(0,16+4*self.n,[mapping,poly,start])
        self.d._write(3,0x111 << self.n)
        self.d._write(1,1<<self.n)
        self.d.running |= 1<<self.n
        return self

    def stop(self):
        self.d._write(1,16<<self.n)
        self.d.running &= ~(1<<self.n)
        self.d.config.pop(self.n,None)

    def flags(self):
        s = self.d._read(2)
        return {name:bool(s & (1<<bit)) for name,bit in
                (("late",self.n),("lost",4+self.n),("illegal",8+self.n),
                 ("hosterr",12),("logdrop",13))}

    def _wait(self, bit, start, timeout):
        while not self.d._read(2) & (1<<(bit+self.n)):
            self.d.check()
            now = _ms()
            elapsed = time.ticks_diff(now,start) if hasattr(time,"ticks_diff") else now-start
            if elapsed >= timeout*1000:
                raise TimeoutError("FIFO timeout")
            self.d.io.tick(16)

    def send(self,data,timeout=1):
        start = _ms()
        self.d.check()
        for byte in data:
            self._wait(24,start,timeout)
            self.d.io.write(3,self.n,[byte])

    def receive(self,n,timeout=1):
        start = _ms()
        result = bytearray()
        for _ in range(n):
            self._wait(20,start,timeout)
            result.append(self.d.io.read(3,self.n)[0])
        return bytes(result)
