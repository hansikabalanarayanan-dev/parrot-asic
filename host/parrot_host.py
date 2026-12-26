"""Drive Parrot from a Raspberry Pi Pico (MicroPython), over the chip's SPI host link.

Copy this file, tools/parrot_asm.py and tools/protocols.py onto the Pico, then:
    from parrot_host import *
    demo_loopback()      # jumper P0 to P1
    demo_mystery()       # jumper Pico GP0 to P2

Wiring: GP18 = SCK, GP17 = CS, GP19 = MOSI, GP16 = MISO, GND = GND. 3.3 V signals only.
"""
from machine import Pin, SPI, UART
import time
import protocols as P

CLK_HZ = 27_000_000          # the Tang Nano 20K crystal. The real chip runs at 60_000_000

class Parrot:
    def __init__(self, sck=18, mosi=19, miso=16, cs=17, baud=2_000_000):   # keep under CLK_HZ / 8
        self.cs = Pin(cs, Pin.OUT, value=1)
        self.spi = SPI(0, baudrate=baud, polarity=0, phase=0, sck=Pin(sck), mosi=Pin(mosi), miso=Pin(miso))
        ident = self.read(0)[0]
        if ident != 0xB2: raise OSError("no Parrot found (read %02x, wanted b2): check wiring and reset" % ident)
        self.write(1, 0)
    def write(self, addr, *data):
        self.cs(0); self.spi.write(bytes([0x80 | addr]) + bytes(data)); self.cs(1)
    def read(self, addr, n=1):
        out = bytearray(n + 1)
        self.cs(0); self.spi.write_readinto(bytes([addr]) + bytes(n), out); self.cs(1)
        return out[1:]
    def load(self, engine, prog, period, mask, jpin=0, trap=None, match=0):
        """Load while the engine is stopped. trap = (pin, level_pin or None, level)."""
        self.write(4, engine << 6)
        self.write(5, *[b for w in prog for b in (w >> 8, w & 255)])
        t, lp, lv = trap or (0, 0, 0)
        self.write(0x10 + 8 * engine, period & 255, period >> 8, mask)
        self.write(0x14 + 8 * engine, jpin | (0x80 if trap else 0) | (0x40 if lp is None else 0) | lv << 5,
                   match, prog.labels.get("edge", 0), t | (lp or 0) << 3)
    def run(self, engines): self.write(1, engines)          # bit 0 = engine 0, bit 1 = engine 1
    def send(self, engine, data, timeout_ms=1000):
        for b in data:
            end = time.ticks_add(time.ticks_ms(), timeout_ms)
            while self.read(0x15 + 8 * engine)[0] >> 4 >= 4:
                if time.ticks_diff(end, time.ticks_ms()) <= 0: raise OSError("send queue stuck")
            self.write(0x13 + 8 * engine, b)
    def recv(self, engine, n, timeout_ms=1000):
        out = bytearray(); end = time.ticks_add(time.ticks_ms(), timeout_ms)
        while len(out) < n and time.ticks_diff(end, time.ticks_ms()) > 0:
            if self.read(0x15 + 8 * engine)[0] & 7: out += self.read(0x13 + 8 * engine)
        return bytes(out)
    def listen(self, wires=0xFF, filt=1):
        self.run(0); self.write(0x20, wires, 0, filt); self.write(1, 0x0C)
    def recording(self):
        """Stop listening. Returns [levels before, [levels, clocks since last change], ...]"""
        n, level0 = self.read(0x23, 2); self.run(0); self.write(0x25, 0); b = self.read(0x26, 384)
        return [level0] + [[b[i], b[i + 1] << 8 | b[i + 2]] for i in range(384 - 3 * n, 384, 3)]

def demo_loopback():
    """Engine 0 sends UART on P0, engine 1 receives on P1. Jumper P0 to P1."""
    chip = Parrot(); bit = CLK_HZ // 115200
    chip.load(0, P.uart_tx(0), bit, 1 << 0); chip.load(1, P.uart_rx(1), bit, 0, jpin=1); chip.run(3)
    got = b""
    for b in b"Hi from Parrot":                 # read as we go: the chip's queues hold only 4 bytes
        chip.send(0, bytes([b])); got += chip.recv(1, 1, 50)
    print("sent 'Hi from Parrot', received", got); return got

def demo_mystery():
    """The Pico plays an unknown device on GP0. Jumper GP0 to P2."""
    uart = UART(0, baudrate=57600, tx=Pin(0), rx=Pin(1)); chip = Parrot()
    time.sleep_ms(5); chip.listen(1 << 2); uart.write(b"Who am I?"); time.sleep_ms(30)
    rec = chip.recording(); print("Paste the next line into tools/guess_recording.py on your computer:"); print(rec); return rec
