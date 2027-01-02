"""The surprise-protocol exam: docs/EXAM.md has the rule.   python3 test/exam/exam.py [rounds] [-v] [--spoil] [name ...]

Each entry makes random data, picks a program, and says what sigrok's decoder must read. clock = how fast the simulated chip is
clocked; a slow protocol runs on a slower chip to save time, and the check below makes sure that the real 60 MHz chip could do it too."""
import random, sys
from functools import reduce
from chip import Chip, sigrok
import programs as G
from protocols import replay, replay_ir
import timing
import copycat
E = {}
def protocol(f): E[f.__name__] = f; return f
def bits(v, n): return [v >> (n - 1 - i) & 1 for i in range(n)]                          # high bit first
def msb(b): b = b + [0] * (-len(b) % 8); return [int("".join(map(str, b[i:i + 8])), 2) for i in range(0, len(b), 8)]
def lsb(b, pad=0): b = b + [pad] * (-len(b) % 8); return [sum(x << k for k, x in enumerate(b[i:i + 8])) for i in range(0, len(b), 8)]
def T(sec, clock): return round(sec * clock)
def par(b): return sum(b) & 1

@protocol
def am230x(r):
    h, t = r.randrange(1000), r.randrange(800); d = [h >> 8, h & 255, t >> 8, t & 255]; d.append(sum(d) & 255); c = [0] * 40 + [1] + [0] * 3 + [1] * 3
    for b in d:
        for x in bits(b, 8): c += [0, 0] + [1] * (3 if x else 1)
    return dict(prog=G.cells(0, 1), clock=4e6, tick=25e-6, data=lsb(c + [0, 0], 1), hz=1e6, dec="am230x:sda=0", ann="am230x=humidity:temperature:checksum",
        want=[f"Humidity: {h / 10:.1f} %", f"Temperature: {t / 10:.1f} °C", "Checksum: OK"])
@protocol
def cec(r):
    m = [r.choice([0x04, 0x40, 0x05, 0x50])] + [r.randrange(256) for _ in range(r.randrange(1, 5))]; c = [0] * 12 + [1] * 3
    for i, b in enumerate(m):
        for x in bits(b, 8) + [int(i == len(m) - 1), 0]: c += [0] * 2 + [1] * 6 if x else [0] * 5 + [1] * 3
    return dict(prog=G.cells(0, 1), clock=1e6, tick=300e-6, data=lsb(c + [0] * 2, 1), hz=1e5, dec="cec:cec=0", ann="cec=frames", want=[":".join(f"{b:02x}" for b in m)])
@protocol
def dcf77(r):
    mi, h, d, w, mo, y = r.randrange(60), r.randrange(24), r.randrange(1, 29), r.randrange(1, 8), r.randrange(1, 13), r.randrange(100)
    bcd = lambda v, n: [(v // 10 << 4 | v % 10) >> i & 1 for i in range(n)]; p = lambda b: b + [par(b)]
    date = bcd(d, 6) + bcd(w, 3) + bcd(mo, 5) + bcd(y, 8); b = [0] + [r.randrange(2) for _ in range(14)] + [0, 0, 0, 1, 0, 1] + p(bcd(mi, 7)) + p(bcd(h, 6)) + p(date)
    us = [2e5, 18e5]                                                                            # the gap that marks a new minute
    for x in b: us += [2e5, 8e5] if x else [1e5, 9e5]
    return dict(copy=us, prog=replay(0, 0), clock=20e3, hz=1e3, dec="dcf77:data=0", ann="dcf77=minute:hour:day:day-of-week:month:year:minute-parity:hour-parity:date-parity",
        want=[f"Minutes: {mi}", "Minute parity: OK", f"Hours: {h}", "Hour parity: OK", f"Day: {d}", None, None, f"Year: {y}", "Date parity: OK"])
@protocol
def dmx512(r):
    d = [0] + [r.randrange(256) for _ in range(12)]
    return dict(prog=G.dmx(0), clock=12e6, tick=4e-6, data=d, hz=2e6, dec="dmx512:dmx=0", ann="dmx512=data:error", want=[f"{b} / 0x{b:x}" for b in d])
@protocol
def dsi(r):
    v = r.randrange(256); b = [0] + bits(v, 8)                                       # each bit: its opposite, then itself
    return dict(prog=G.manchester(0, 1), clock=1e6, tick=1.6667e-3 / 2, data=[len(b) - 1] + msb([1 - x for x in b]), hz=1e5, dec="dsi:dsi=0:polarity=active-low", ann="dsi=raw", want=["Startbit: 0", f"Data: {v:02X}"])
@protocol
def em4100(r):
    n = [r.randrange(16) for _ in range(10)]; row = [bits(x, 4) for x in n]; col = [par([a[i] for a in row]) for i in range(4)]
    b = [1] * 9 + sum([a + [par(a)] for a in row], []) + col + [0]; b = b + b
    return dict(prog=G.manchester(0, 0), clock=2e6, tick=64 / 125e3 / 2, data=[len(b) - 1] + msb(b), hz=5e5, dec="em4100:data=0", ann="em4100=tag", want=["Tag: " + "".join(f"{x:X}" for x in n)])
def _rfid(b, zero, one, gap, lead, tail): us = [lead * 8, gap * 8]; [us.extend([(one if x else zero) * 8, gap * 8]) for x in b]; return us + [tail * 8, 100]
@protocol
def t55xx(r):
    d, a = r.randrange(1 << 32), r.randrange(3, 7); b = [1, 0, 0] + bits(d, 32) + bits(a, 3)
    return dict(copy=_rfid(b, 24, 56, 24, 100, 200), carrier=125e3, prog=replay_ir(0), clock=20e6, hz=1e6, dec="t55xx:data=0", ann="t55xx=opcode:lock:data:address", want=["Opcode: 10", "Lock: 0", f"Data: {d:X}", f"Addr: {a:X}"])
@protocol
def em4305(r):
    by, a = [r.randrange(256) for _ in range(4)], r.choice([3, 7, 8, 9]); row = [bits(x, 8) for x in by]; ad = [a >> i & 1 for i in range(4)] + [0, 0]
    b = [0, 0, 1, 0, 1] + ad + [par(ad)] + sum([x + [par(x)] for x in row], []) + [par([x[i] for x in row]) for i in range(8)] + [0]
    if "1" * 9 in "".join(map(str, b)): return em4305(r)                                       # sigrok takes nine ones in a row for the end of the message
    us = [3200, 55 * 8]; run = 0                                                                # a 0 opens a gap; ones only let time pass
    for x in b:
        if x: run += 32.6
        else: us += [(run + 18) * 8, 18 * 8]; run = 0
    return dict(copy=us + [3200, 160], carrier=125e3, prog=replay_ir(0), clock=20e6, hz=1e6, dec="em4305:data=0", ann="em4305=opcode:data:address", want=lambda g: f"Addr: {a}" in g and [x for x in g if x.startswith("Data: ")] == [f"Data: {x:X}" for x in by] and "Write word" in g)
@protocol
def flexray(r):
    def crc(b, poly, n, iv):
        for x in b: iv = (iv << 1 ^ (poly if (iv >> n - 1 & 1) ^ x else 0)) & ((1 << n) - 1)
        return iv
    pay = [r.randrange(256) for _ in range(2 * r.randrange(1, 5))]; h = [0, 1] + [0] + [1, 0, 0][:0]
    head = [0, 0, 1, 0, 0]; hc = [0, 0] + bits(r.randrange(1, 2048), 11) + bits(len(pay) // 2, 7); ident = int("".join(map(str, hc[2:13])), 2)
    b = head[:3] + hc + bits(crc(hc, 0x385, 11, 0x1A), 11) + bits(r.randrange(64), 6) + sum([bits(x, 8) for x in pay], []); b += bits(crc(b, 0x5D6DCB, 24, 0xFEDCBA), 24)
    return dict(prog=G.flexray(0), clock=60e6, tick=.4e-6, data=msb(b), hz=20e6, dec="flexray:channel=0:bitrate=2500000", ann="flexray=id:data-byte:header-crc:frame-crc:warnings",
        want=lambda g: f"Frame ID: {ident}" in g and [x.split(": ")[1] for x in g if x.startswith("Data byte")] == [f"0x{x:02x}" for x in pay] and sum("(OK)" in x for x in g) == 2)
@protocol
def ir_rc5(r):
    a, c, t = r.randrange(32), r.randrange(64), r.randrange(2); b = [1, 1, t] + bits(a, 5) + bits(c, 6)            # a 1 is dark, then light
    return dict(prog=G.manchester(0, 1), clock=1e6, tick=889e-6, data=[13] + msb(b), hz=1e5, dec="ir_rc5:ir=0", ann="ir_rc5=address:command", want=lambda g: [x.split(" (")[0] for x in g] == [f"Address: {a}", f"Command: {c}"])
@protocol
def ir_rc6(r):
    a, c = r.randrange(256), r.randrange(256); half = lambda x, n=1: [0] * n + [1] * n if x else [1] * n + [0] * n
    k = [0] * 6 + [1] * 2 + half(1) + half(0) * 3 + half(r.randrange(2), 2) + sum([half(x) for x in bits(a, 8) + bits(c, 8)], [])
    return dict(prog=G.cells(0, 1), clock=1e6, tick=444.4e-6, data=lsb(k, 1), hz=1e5, dec="ir_rc6:ir=0", ann="ir_rc6=address:command", want=[f"Address: {a:02X}", f"Data: {c:02X}"])
@protocol
def miller(r):
    b = [0] + [r.randrange(2) for _ in range(15)]; c, prev = [], 0                       # ISO 14443: a short gap in the middle for 1, at the start for 0
    for x in b + [0]: c += [1, 1, 0, 1] if x else ([0, 1, 1, 1] if not prev else [1] * 4); prev = x
    s = "".join(map(str, b))
    return dict(prog=G.cells(0, 1), clock=30e6, tick=1 / 106e3 / 4, data=lsb(c, 1), hz=106e3 * 40, dec="miller:data=0", ann="miller=bitstring", want=lambda g: len(g) == 1 and g[0].replace(" ", "").startswith(s) and len(g[0].replace(" ", "")) <= 18)
@protocol
def morse(r):
    code = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. -- -. --- .--. --.- .-. ... - ..- ...- .-- -..- -.-- --..".split())); w = "".join(r.choice(list(code)) for _ in range(5)); u = []
    for ch in w:
        for s in code[ch]: u += [1 if s == "." else 3, 1]
        u[-1] = 3
    u[-1] = 7
    return dict(copy=[x * 1e5 for x in u] + [1e5], prog=replay(0, 0), clock=20e3, hz=1e3, dec="morse:data=0", ann="morse=word", want=[w.lower()])
@protocol
def qi(r):
    n = r.randrange(256); p = [r.choice([1, 4, 5]), n]; p.append(p[0] ^ p[1]); b = [1] * 14 + sum([[0] + [x >> i & 1 for i in range(8)] + [1 - par(bits(x, 8)), 1] for x in p], []) + [1] * 9
    name = {1: "Signal Strength", 4: "Received Power", 5: "Charge Status"}[p[0]]
    return dict(prog=G.biphase_mark(0), clock=1e6, tick=250e-6, data=lsb(b, 1), hz=2e5, dec="qi:qi=0", ann="qi=packets-data:packets-checksum-ok:packets-checksum-err:bytes-errors", want=lambda g: f"{name}: {n}" in g and not any("rror" in x for x in g) and any("hecksum" in x for x in g))
@protocol
def rc_encode(r):
    s = [r.choice("01f") for _ in range(12)]; c = sum([{"0": [1, 0, 0, 0] * 2, "1": [1, 1, 1, 0] * 2, "f": [1, 0, 0, 0, 1, 1, 1, 0]}[x] for x in s], []) + [1] + [0] * 31
    return dict(prog=G.cells(0, 0), clock=2e6, tick=350e-6, data=lsb(c), hz=1e5, dec="rc_encode:data=0", ann="rc_encode=bit-0:bit-1:bit-f:bit-U", want=s)
@protocol
def spdif(r):
    s = [r.randrange(1 << 24) for _ in range(4)]; c, lv = [], 0
    pre = dict(B=[1, 1, 1, 0, 1, 0, 0, 0], M=[1, 1, 1, 0, 0, 0, 1, 0], W=[1, 1, 1, 0, 0, 1, 0, 0])
    for i, v in enumerate([0] + s + [0]):
        for x in pre["BWMWMW"[i]]: c.append(x ^ lv)
        b = [v >> k & 1 for k in range(24)] + [0, 0, 0]; b.append(par(b)); lv = c[-1]
        for x in b: c += [1 - lv, lv if x else 1 - lv]; lv = c[-1]
    return dict(prog=G.cells(0, 0), clock=60e6, tick=15 / 60e6, every=120, joined=True, data=lsb(c), hz=60e6, dec="spdif:data=0", ann="spdif=samples", want=lambda g: [x for x in g if x.startswith("Audio")][-len(s) - 1:][:4] == [f"Audio 0x{v:x}" for v in s] or [x for x in g][1:5] == [f"Audio 0x{v:x}" for v in s])
@protocol
def swim(r):
    a, d = r.randrange(1 << 16), [r.randrange(256) for _ in range(r.randrange(1, 4))]; us, tk = [16, 100], 1 / 8     # entry is left out: only commands
    def bit(x): return [2 * tk, 20 * tk] if x else [20 * tk, 2 * tk]                                          # HSI / 1 at 8 MHz
    def send(v, n): b = bits(v, n); return sum([bit(x) for x in [0] + b + [par(b)]], []) + bit(1)
    us = send(2, 3); [us.extend(send(v, 8)) for v in [len(d), 0, a >> 8, a & 255] + d]; c = sum([[k % 2] * round(x * 4) for k, x in enumerate(us)], [])
    return dict(prog=G.cells(0, 1), clock=60e6, tick=.25e-6, every=120, data=lsb(c, 1), hz=20e6, dec="swim:swim=0", ann="swim=cmd:bytes:address:data-write", want=["write on-the-fly", f"byte count 0x{len(d):02x}", f"address 0x{a:06x}"] + [f"0x{x:02x}" for x in d])
@protocol
def usb_power_delivery(r):
    import zlib
    b45 = [0x1E, 0x09, 0x14, 0x15, 0x0A, 0x0B, 0x0E, 0x0F, 0x12, 0x13, 0x16, 0x17, 0x1A, 0x1B, 0x1C, 0x1D]; o = r.randrange(1, 1 << 16) << 10
    h = 1 << 12 | 1 << 6 | 1 << 5 | r.randrange(8) << 9 | 1; raw = h.to_bytes(2, "little") + o.to_bytes(4, "little"); raw += zlib.crc32(raw).to_bytes(4, "little"); five = lambda v: [v >> i & 1 for i in range(5)]
    b = [0, 1] * 32 + five(0x18) * 3 + five(0x11) + sum([five(b45[x & 15]) + five(b45[x >> 4]) for x in raw], []) + five(0x0D)
    return dict(prog=G.biphase_mark(0), clock=60e6, tick=100 / 60e6, data=lsb(b), hz=6e6, dec="usb_power_delivery:cc1=0", ann="usb_power_delivery=header:data:crc:warnings:eop", after=3e-3, want=[f"H:{h:04x}", f"[0]{o:08x}", None, "EOP"])

@protocol
def ac97(r):
    slot = [0x8000 | 0x6000] + [r.choice([2, 4, 6, 0x10, 0x18]) << 12, r.randrange(1 << 16) << 4]; b = bits(slot[0], 16) + bits(slot[1], 20) + bits(slot[2], 20) + [0] * 200; f = [1] * 16 + [0] * 240
    sync = [0] * 8 + f[0:] ; sync = [0] * 7 + f + [1] * 16 + [0] * 9; out = [0] * 8 + b + [0] * 24                      # sync leads the data by one bit
    return dict(prog=G.pairs(0, 1, 2), clock=60e6, tick=1.2e-6, data=msb(sum([[x, y] for x, y in zip(sync, out)], [])), hz=10e6, dec="ac97:clk=0:sync=1:out=2", ann="ac97=slot-out-cmd-addr:slot-out-cmd-data", want=["WRITE", f"ADDR: {slot[1] >> 12:2x}", f"DATA: {slot[2] >> 4:4x}"])
@protocol
def aud(r):
    a = [r.randrange(1 << 32) for _ in range(3)]; d = [0x13] * 3
    for v in a: d += [0x1B] + [v >> 4 * i & 15 for i in range(8)]
    return dict(prog=G.nibbles(0, 1, [5, 4, 3, 2]), clock=30e6, tick=8e-6, data=d + [0x13] * 2, hz=5e6, dec="aud:audck=0:naudsync=1:audata3=2:audata2=3:audata1=4:audata0=5", ann="aud", want=[f"0x{v:08X}" for v in a])
@protocol
def lpc(r):
    a, v = r.randrange(1 << 16), r.randrange(256); n = [2] + [a >> 12 - 4 * i & 15 for i in range(4)] + [15, 15, 0] + [v & 15, v >> 4] + [15, 15]
    n = [2] + [a >> 12 - 4 * i & 15 for i in range(4)] + [15, 15, 0, v & 15, v >> 4, 15, 15]
    return dict(prog=G.nibbles(0, 1, [2, 3, 4, 5]), clock=30e6, tick=8e-6, data=[0x1F] * 3 + [0x00, 0x00, 0x10] + [16 | x for x in n] + [0x1F] * 3, hz=5e6, dec="lpc:lclk=0:lframe=1:lad0=2:lad1=3:lad2=4:lad3=5", ann="lpc=cycle-type:addr:data:warnings", want=["Cycle type: I/O write", f"Address: 0x{a:04x}", f"DATA: 0x{v:02x}"])
@protocol
def avr_pdi(r):
    a, v = r.randrange(1 << 16), r.randrange(256); ch = lambda x: [0] + [x >> i & 1 for i in range(8)] + [par(bits(x, 8)), 1, 1]; b = [1] * 16
    for x in [0x44, a & 255, a >> 8, v]: b += ch(x)
    return dict(prog=G.clocked(0, 1), clock=30e6, tick=2e-6, data=msb(b + [1] * 12), hz=5e6, dec="avr_pdi:reset=0:data=1", ann="avr_pdi=cmd-data", want=lambda g: len(g) == 1 and "STS" in g[0] and f"{a:04x}" in g[0].lower() and f"{v:02x}" in g[0].lower())
@protocol
def mdio(r):
    p, g, v = r.randrange(32), r.randrange(32), r.randrange(1 << 16); b = [1] * 32 + [0, 1, 0, 1] + bits(p, 5) + bits(g, 5) + [1, 0] + bits(v, 16)
    return dict(prog=G.clocked(0, 1), clock=30e6, tick=2e-6, data=msb(b) + [255], hz=5e6, dec="mdio:mdc=0:mdio=1", ann="mdio=decode", want=[f"WRITE: {v:04X} PHYAD: {p:02d} REGAD: {g:02d}"])
@protocol
def microwire(r):
    b = [1] + [r.randrange(2) for _ in range(24)]
    return dict(prog=G.frame(0, 1, 2, 1), clock=30e6, tick=2e-6, data=[len(b) - 1] + msb(b), hz=5e6, dec="microwire:sk=0:si=1:cs=2:so=3", ann="microwire=start-bit:si-bit:warning", want=["Start bit"] + [f"SI bit: {x}" for x in b[1:]])
@protocol
def sda2506(r):
    a, v = r.randrange(128), r.randrange(256); b = bits(v, 8)[::-1] + bits(a, 7)[::-1] + [1]                         # lowest bit first, control bit last
    return dict(prog=G.frame(0, 1, 2, 1), clock=30e6, tick=2e-6, data=[15] + msb(b) + [0, 0], hz=5e6, dec="sda2506:clk=0:d=1:ce=2", ann="sda2506", want=lambda g: f"addr: {a:02X}" in g and "CB: 01" in g and (f"data: {v:02X}" in g or b[-1:] == [1] and f"addr: {a:02X}" in g))
@protocol
def sdcard_sd(r):
    c, a = r.choice([7, 13, 55]), r.randrange(1 << 32); b = [0, 1] + bits(c, 6) + bits(a, 32); k = 0
    for x in b: k = (k << 1 ^ (9 if (k >> 6 & 1) ^ x else 0)) & 127
    return dict(prog=G.clocked(0, 1), clock=30e6, tick=2e-6, data=[255] + msb(b + bits(k, 7) + [1]) + [255], hz=5e6, dec="sdcard_sd:clk=0:cmd=1", ann="sdcard_sd=field-transmission:field-cmd:field-arg:field-crc:field-end", want=lambda g: "Transmission: host" in g and any(f"({c})" in x for x in g) and f"Argument: 0x{a:08x}" in g and f"CRC: 0x{k:x}" in g)
@protocol
def st7735(r):
    c, d = r.choice([0x2A, 0x2B, 0x2C, 0x36]), [r.randrange(256) for _ in range(4)]
    return dict(prog=G.frame(0, 1, 2, 0, 3), clock=30e6, tick=2e-6, data=[0, 7, c, 1, 31] + d, hz=5e6, dec="st7735:clk=0:mosi=1:cs=2:dc=3", ann="st7735=command:data", want=[f"{x:02X}" for x in [c] + d])
@protocol
def tlc5620(r):
    ch, g, v = r.randrange(4), r.randrange(2), r.randrange(256); b = bits(ch, 2) + [g] + bits(v, 8)
    return dict(prog=G.frame(0, 1, 2, 1, edge=0), clock=30e6, tick=2e-6, data=[10] + msb(b), hz=5e6, dec="tlc5620:clk=0:data=1:load=2", ann="tlc5620=dac-select:gain:value", want=[f"DAC select: DAC{'ABCD'[ch]}", f"Gain: x{1 + g}", f"DAC value: {v}"])
@protocol
def tdm_audio(r):
    s = [r.randrange(1 << 16) for _ in range(8)]; b = sum([bits(x, 16) for x in s], []) * 1; f = ([1] + [0] * 127); f = [0] * 7 + f + [0]; d = [0] * 8 + b
    return dict(prog=G.pairs(0, 1, 2), clock=60e6, tick=1.2e-6, data=msb(sum([[x, y] for x, y in zip(f, d)], [])), hz=10e6, dec="tdm_audio:clock=0:frame=1:data=2", ann="tdm_audio", want=lambda g: [x.split(": ")[1] for x in g][-8:] == [f"{x:04x}" for x in s])
@protocol
def graycode(r):
    n, v = [0], 0
    for _ in range(20): v = (v + r.choice([1, -1])) % 8; n.append(v)
    return dict(prog=G.port([0, 1, 2], 0), clock=12e6, tick=20e-6, data=[x ^ x >> 1 for x in n + [(v + 1) % 8]], hz=1e6, dec="graycode:d0=0:d1=1:d2=2", ann="graycode=phase", want=lambda g: "".join(map(str, n)) in "".join(g))
@protocol
def stepper_motor(r):
    d, pos = [r.randrange(2) for _ in range(16)], 0; data, want = [], []
    for x in d: data += [x << 1, x << 1 | 1]; want.append(f"{pos} steps"); pos += 1 if x else -1
    want = [f"{sum(1 if x else -1 for x in d[:k + 1])} steps" for k in range(len(d) - 1)]
    return dict(prog=G.port([0, 1], 0), clock=12e6, tick=20e-6, data=data, hz=1e6, dec="stepper_motor:step=0:dir=1", ann="stepper_motor=position", want=want)
@protocol
def seven_segment(r):
    seg = [0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F]; n = [r.randrange(10)]
    while len(n) < 10: x = r.randrange(10); n += [x] if x != n[-1] else []
    return dict(prog=G.port(range(8), 0), clock=60e6, tick=200e-6, data=[seg[x] for x in n] + [0], hz=50e3, dec="seven_segment:a=0:b=1:c=2:d=3:e=4:f=5:g=6:dp=7", ann="seven_segment", want=lambda g: [x for x in g if x != " "] == list(map(str, n)))
@protocol
def wiegand(r):
    f, c = r.randrange(256), r.randrange(1 << 16); m = bits(f, 8) + bits(c, 16); b = [par(m[:12])] + m + [1 - par(m[12:])]
    return dict(prog=G.port([0, 1], 3), clock=20e6, tick=100e-6, data=sum([[1 if x else 2] + [3] * 4 for x in b], []), hz=1e5, dec="wiegand:d0=0:d1=1:bitwidth_ms=1", ann="wiegand=state", want=["26 bits " + "".join(map(str, b))], after=2e-3)
@protocol
def iec(r):
    m = [r.randrange(0x20, 0x7F) for _ in range(4)]; s = []                                        # wires: data, clk, atn
    for x in m:
        s += [0b110, 0b110, 0b111, 0b111]
        for i in range(8): s += [4 | x >> i & 1, 6 | x >> i & 1, 4 | x >> i & 1]
        s += [0b100] * 2
    return dict(prog=G.port([0, 1, 2], 7), clock=12e6, tick=20e-6, data=s, hz=1e6, dec="iec:data=0:clk=1:atn=2", ann="iec=items", want=[f"{x:02X}" for x in m])
@protocol
def maple_bus(r):
    p = [r.randrange(1, 32), 0x20, 0x00] + [r.randrange(256) for _ in range(4)]; p = [p[0], p[1], p[2], 1] + p[3:]; w = lambda b: sum([b[i:i + 4][::-1] for i in range(0, len(b), 4)], [])
    d = [1] + p[:3] + p[4:]; d.append(reduce(lambda a, b: a ^ b, d)); s = [3, 2] + [0, 2] * 4 + [2, 3, 1 | 0]            # A low, four pulses on B
    s = [3, 2, 0, 2, 0, 2, 0, 2, 0, 2, 3]
    for x in d:
        b = bits(x, 8)
        for i in range(0, 8, 2): s += [1 | b[i] << 1, b[i] << 1, 2 | b[i + 1], b[i + 1]]
    s += [1 | 2, 3, 1, 0, 1, 0, 1, 3]
    return dict(prog=G.port([0, 1], 3), clock=60e6, tick=4e-6, data=s, hz=5e6, dec="maple_bus:sdcka=0:sdckb=1", ann="maple_bus", want=lambda g: [x.split(": ")[-1] for x in g if ": " in x and not x.startswith("Bit")] == [f"{x:02X}" for x in d] and not any("rror" in x for x in g))

known = {}
def shortest(prog):
    """The shortest tick this program can never miss, in clocks of the chip (tools/timing.py)."""
    k = tuple(prog)
    if k not in known:
        given = None
        if k == tuple(replay_ir(0)): ends = {prog.labels["low"], prog.labels["end"]}; given = lambda pc, taken, n: taken or pc not in ends or n <= 7     # no empty stretch
        known[k] = timing.least(timing.walk(prog, None, given))
    return known[k]

def run(chip, name, seed, spoil=False):
    q = E[name](random.Random(f"{name} {seed}")); clock = q["clock"]
    if "copy" in q:                                                                             # the copycat program: the host lists the moments
        n = [T(u * 1e-6, clock) for u in q["copy"]]
        if spoil: i = random.Random(seed).randrange(2, len(n) - 2); n[i] *= 3                   # one stretch three times too long
        steps = max(q.get("steps", 32), int(min(n) * 60e6 / clock / 60000) + 1); tick, data = copycat.infrared(n, clock, q["carrier"]) if "carrier" in q else copycat.wire(n, steps); real = tick * 60e6 / clock; after = n[-1] + 40 * tick
    else: tick, data = T(q["tick"], clock), q["data"]; real = q["tick"] * 60e6; after = 40 * tick
    if spoil and "copy" not in q:                                                                # turn over one used bit somewhere: the exam must notice
        z = random.Random(seed); data = list(data); m = 0; [m := m | x for x in data]; i = z.randrange(1, len(data)); data[i] ^= z.choice([1 << k for k in range(8) if m >> k & 1])
    assert shortest(q["prog"]) <= (tick * 60e6 / clock if "copy" in q else int(q["tick"] * 60e6 + 1e-6)), "this program cannot keep its ticks"    # proven, not tried
    assert tick >= 6 and real <= 65535, f"{name}: the real chip cannot tick this slowly or fast"
    try: log, end, late = chip.play(q["prog"], tick, 255, data, int(after + q.get("after", 0) * clock), q.get("every", 0))
    except RuntimeError as e: return False, False, [str(e)], q["want"]
    if q.get("joined"): t0 = log[1][0] - 1; log = [(t - t0, x) for t, x in log]; end -= t0                      # the analyzer joins a running stream
    g = sigrok(log, end, clock, q["hz"], q["dec"], q["ann"]); w = q["want"]
    ok = w(g) if callable(w) else len(w) == len(g) and all(a is None or a == b for a, b in zip(w, g))
    return bool(ok) and not late, late, g, w

if __name__ == "__main__":
    a = sys.argv[1:]; v, spoil = "-v" in a, "--spoil" in a; a = [x for x in a if x[0] != "-"]; rounds = int(a.pop(0)) if a and a[0].isdigit() else 1; chip, good, total = Chip(), 0, 0
    for name in a or sorted(E):
        res = [run(chip, name, s, spoil) for s in range(rounds)]; n = sum(x[0] for x in res); good += n == rounds; total += n; print(f"{name:20s} {n} of {rounds}{'  LATE' if any(x[1] for x in res) else ''}", flush=True)
        if v and n < rounds: bad = next(x for x in res if not x[0]); print("     read", bad[2][:14], "\n     want", bad[3] if not callable(bad[3]) else "(a rule)")
    if spoil: print(f"{rounds * len(a or E) - total} of {rounds * len(a or E)} spoiled messages noticed"); sys.exit(0)
    print(f"{good} of {len(a or E)} protocols read exactly as sent, {rounds} random messages each"); sys.exit(good != len(a or E))
