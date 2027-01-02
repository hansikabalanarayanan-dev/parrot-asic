# SPDX-License-Identifier: Apache-2.0
"""Parrot tests. The outside devices are written independently of the chip's programs."""
import json, os, random, re, sys, zlib
from pathlib import Path
import cocotb, cocotb.utils
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Event, FallingEdge, First, RisingEdge, SimTimeoutError, Timer, ValueChange, with_timeout
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import copycat, ethernet
import protocols as P
from evaluate import spi
from guesser import Capture, guess, investigate
from parrot_asm import assemble

CLK_NS, CLK_HZ = 16.666, 60_000_000
BUS_LOG = os.environ.get("BUS_LOG")
GATES = os.environ.get("GATES") == "yes"     # the official run on the final gates: GitHub stops it after six hours, and some of its machines are half as fast as others
SEED = int(os.environ.get("SEED", "1")); rnd = random.Random(SEED)
ns = lambda t: Timer(max(1, round(t * 1000)), unit="ps")
now = lambda: cocotb.utils.get_sim_time("ns")

class Chip:
    """Host driver: only uses the chip's pins, like a real microcontroller would."""
    running = None
    def __init__(s, dut): s.d = dut; s.ui = 2; s.half = 100
    async def reset(s):
        d = s.d; d.ena.value = 1; d.ui_in.value = 2; d.ext.value = 0; d.ext_oe.value = 0
        s.e = s.oe = 0
        if Chip.running: Chip.running.cancel()              # after a second boot() there must still be only one clock
        s.clock = Chip.running = cocotb.start_soon(Clock(d.clk, 16666, unit="ps").start())
        d.rst_n.value = 0; await ClockCycles(d.clk, 5); await ns(3)
        d.rst_n.value = 1; await ClockCycles(d.clk, 5); await ns(7)
        s.wave, s.t0 = [], 0
        if BUS_LOG: cocotb.start_soon(s.log_bus())
        return s
    # ---- with BUS_LOG=file, note what was really said so that sigrok_check.py can compare it with other people's decoders
    async def log_bus(s):
        while True: s.wave.append((now(), str(s.d.uio_in.value))); await ValueChange(s.d.uio_in)
    def mark(s): s.t0 = now()
    def note(s, kind, pins, said, **opt):
        if BUS_LOG:
            before = [w for w in s.wave if w[0] <= s.t0][-1:]; part = [(s.t0, before[0][1])] + [w for w in s.wave if w[0] > s.t0]
            with open(BUS_LOG, "a") as f: f.write(json.dumps(dict(kind=kind, pins=pins, said=said, opt=opt, end=now(), wave=part)) + "\n")
    def pin(s, b, v): s.ui = s.ui & ~(1 << b) | v << b; s.d.ui_in.value = s.ui
    async def xfer(s, data):
        s.pin(1, 0); await ns(s.half); r = []
        for b in data:
            v = 0
            for i in range(7, -1, -1):
                s.pin(2, b >> i & 1); await ns(s.half)
                v = v << 1 | (int(s.d.uo_out.value) & 1)
                s.pin(0, 1); await ns(s.half); s.pin(0, 0)
            r.append(v)
        await ns(s.half); s.pin(1, 1); await ns(s.half * 2); return r
    async def wr(s, a, *v): await s.xfer([0x80 | a, *v])
    async def rd(s, a, n=1): return (await s.xfer([a] + [0] * n))[1:]
    async def load(s, e, prog, period, mask, jpin=0, trap=None, match=0):
        """trap = (pin, level_pin or None, level): jump to label 'edge' when pin changes"""
        await s.wr(4, e << 6); await s.wr(5, *[b for w in prog for b in (w >> 8, w & 255)])
        b = 0x10 + 8 * e
        await s.wr(b, period & 255, period >> 8, mask)
        t, lp, lv = trap or (0, 0, 0)
        await s.wr(b + 4, jpin | bool(trap) << 7 | (lp is None) << 6 | lv << 5, match, prog.labels.get("edge", 0), t | (lp or 0) << 3)
    async def send(s, e, *v):
        for x in v:
            while (await s.rd(0x15 + 8 * e))[0] >> 4 & 7 >= 4: pass
            await s.wr(0x13 + 8 * e, x)
    async def recv(s, e, n=1):
        r = []
        while len(r) < n:
            if (await s.rd(0x15 + 8 * e))[0] & 7: r += await s.rd(0x13 + 8 * e)
        return r
    # ---- outside world
    def drive(s, p, v):      # v: 0, 1 or None (let go)
        s.oe = s.oe & ~(1 << p) | (v is not None) << p; s.e = s.e & ~(1 << p) | (v or 0) << p
        s.d.ext.value = s.e; s.d.ext_oe.value = s.oe
    def bus(s, p): return int(s.d.uio_in.value) >> p & 1
    async def edge(s, p, v=None):
        old = s.bus(p)
        while True:
            await ValueChange(s.d.uio_in); await ns(.001); new = s.bus(p)
            if new != old and v in (None, new): return
            old = new
    async def listen(s, traffic, quiet=0, filt=0, wires=255):
        """Record while the traffic happens, then hand the recording to the guesser."""
        await s.wr(1, 0); await s.wr(0x20, wires, quiet, filt); await s.wr(1, 0x0C); await traffic()
        n, level0 = await s.rd(0x23, 2); await s.wr(1, 0); await s.wr(0x25, 0)
        b = await s.rd(0x26, 3 * 128); assert not any(b[:3 * (128 - n)]); b = b[3 * (128 - n):]     # oldest first, after empty slots
        return Capture(level0, [(b[i], b[i + 1] << 8 | b[i + 2]) for i in range(0, 3 * n, 3)], CLK_HZ)

async def boot(dut): return await Chip(dut).reset()

# ---------------- independent device models
async def uart_send(c, p, data, bit, stop=1):
    for b in data:
        for v in [0] + [b >> i & 1 for i in range(8)] + [stop]: c.drive(p, v); await ns(bit)
        c.drive(p, 1); await ns(bit * .5)
async def uart_get(c, p, n, bit):
    r = []
    for _ in range(n):
        while c.bus(p): await c.edge(p, 0)
        await ns(bit * 1.5); v = 0
        for i in range(8): v |= c.bus(p) << i; await ns(bit)
        assert c.bus(p) == 1, "bad stop bit"; r.append(v)
    return r

class SpiDevice:
    """Answers each byte with (previous byte ^ 0xA5), starting with 0x3C."""
    def __init__(s, c, mode, sck, mosi, miso, cs):
        s.c, s.got, s.miso = c, [], miso; s.t = cocotb.start_soon(s.run(mode, sck, mosi, miso, cs))
    async def run(s, mode, sck, mosi, miso, cs):
        c = s.c; cpol, cpha = mode >> 1, mode & 1
        while True:
            while c.bus(cs): await c.edge(cs, 0)
            assert c.bus(sck) == cpol, "clock idles at wrong level"
            tx, rx, n = 0x3C, 0, 0
            if not cpha: c.drive(miso, tx >> 7)
            old = c.bus(sck)
            while True:
                await ValueChange(c.d.uio_in); await ns(.001)
                if c.bus(cs): break
                k = c.bus(sck)
                if k == old: continue
                old = k; lead = k != cpol
                if lead == (not cpha):
                    rx = rx << 1 | c.bus(mosi); n += 1
                    if n % 8 == 0: s.got.append(rx & 255); tx = rx & 255 ^ 0xA5; 
                else:
                    c.drive(miso, tx >> (7 - n % 8) & 1)
            assert n % 8 == 0, f"{n} clocks"; c.drive(miso, None)
async def spi_talk(c, mode, sck, mosi, cs, data, h):
    cpol, cpha = mode >> 1, mode & 1; c.drive(cs, 0); await ns(h)
    for b in data:
        for i in range(7, -1, -1):
            if not cpha: c.drive(mosi, b >> i & 1)
            await ns(h); c.drive(sck, 1 - cpol)
            if cpha: await ns(h * .1); c.drive(mosi, b >> i & 1); await ns(h * .9)
            else: await ns(h)
            c.drive(sck, cpol)
            if not cpha: await ns(h * .1)
        await ns(h)
    await ns(h); c.drive(cs, 1); await ns(4 * h)

class Eeprom:
    """I2C memory at 0x50 with optional clock stretching. Checks bus timing."""
    def __init__(s, c, sda, scl, stretch=0, tlow=1300, thigh=600):
        s.c, s.sda, s.scl, s.stretch, s.lim = c, sda, scl, stretch, (tlow, thigh)
        s.mem = {i: i * 7 + 3 & 255 for i in range(256)}; s.ptr = 0; s.starts = s.stops = 0
        s.t = cocotb.start_soon(s.run())
    async def run(s):
        c = s.c; k, d = c.bus(s.scl), c.bus(s.sda); st = "idle"; t = now(); n = sh = 0; first = rd = ack = False
        while True:
            await ValueChange(c.d.uio_in); await ns(.001)
            k2, d2 = c.bus(s.scl), c.bus(s.sda)
            if k and k2 and d != d2:
                if d2 == 0: s.starts += 1; st, n, sh, first, rd = "rx", 0, 0, True, False; addr = True
                else: s.stops += 1; st = "idle"
            elif k != k2:
                w = now() - t; t = now()
                if st != "idle": assert w >= s.lim[0 if k2 else 1] - 1, f"SCL {'low' if k2 else 'high'} only {w} ns"
                if k2:                                  # rising: sample
                    if n < 8 and st == "rx": sh = sh << 1 | d2
                    if n == 8 and st == "tx" and d2: st = "idle"; c.drive(s.sda, None)
                    n += 1
                elif st != "idle":                      # falling: change data
                    if s.stretch and n == 8:
                        c.drive(s.scl, 0); await ns(s.stretch); c.drive(s.scl, None)
                    if n == 8:
                        if st == "rx":
                            sh &= 255; ok = True
                            if addr: ok = sh >> 1 == 0x50; rd = sh & 1
                            elif first: s.ptr = sh; first = False
                            else: s.mem[s.ptr] = sh; s.ptr = s.ptr + 1 & 255
                            c.drive(s.sda, 0 if ok else None)
                            if not ok: st = "idle"
                            addr = False
                        else: c.drive(s.sda, None)
                    elif n == 9 or (st == "tx" and n < 8):
                        if n == 9:
                            n = sh = 0
                            if rd:
                                st = "tx"; s.cur = s.mem[s.ptr]; s.ptr = s.ptr + 1 & 255
                            else: c.drive(s.sda, None)
                        if st == "tx": c.drive(s.sda, None if s.cur >> (7 - n) & 1 else 0)
            k, d = c.bus(s.scl), c.bus(s.sda)
async def i2c_talk(c, sda, scl, data, q):
    od = lambda p, v: c.drive(p, None if v else 0)
    od(sda, 0); await ns(q); od(scl, 0); await ns(q)
    for b in data:
        for v in [b >> i & 1 for i in range(7, -1, -1)] + [0]:
            od(sda, v); await ns(q); od(scl, 1); await ns(2 * q); od(scl, 0); await ns(q)
    od(sda, 0); await ns(q); od(scl, 1); await ns(q); od(sda, 1); await ns(4 * q)
async def thermometer(c, sda, scl, q=1500):
    """Reading a cheap I2C thermometer, as a real USB stick does it: its controller skips the last acknowledge clock and stops at once."""
    od = lambda p, v: c.drive(p, None if v else 0); data = [0x9F, rnd.randrange(20, 30), rnd.choice((0, 128))]
    od(sda, 0); await ns(q); od(scl, 0); await ns(q)
    for v in [v for b in data for v in [b >> i & 1 for i in range(7, -1, -1)] + [0]][:-1]:
        od(sda, v); await ns(q); od(scl, 1); await ns(2 * q); od(scl, 0); await ns(q)
    od(sda, 0); await ns(q); od(scl, 1); await ns(q); od(sda, 1); await ns(4 * q); return data
async def i2c_ctl(c, e, pairs, again=0):
    async def tx():
        await c.send(e, len(pairs) - 1)
        for i, (d, a) in enumerate(pairs):
            await c.send(e, d, a); r = await c.recv(e, 2); out.append((r[0], r[1] & 1))
    out = []; await tx(); await c.send(e, again); return out
async def eeprom_check(c, e, ee, bit_ns):
    d = [rnd.randrange(256) for _ in range(3)]; a = rnd.randrange(200)
    r = await i2c_ctl(c, e, [(0xA0, 255), (a, 255)] + [(x, 255) for x in d])
    assert [x[1] for x in r] == [0] * 5, "missing ACK"
    await ns(bit_ns * 3); assert [ee.mem[a + i] for i in range(3)] == d
    await i2c_ctl(c, e, [(0xA0, 255), (a, 255)], again=1)          # repeated START
    r = await i2c_ctl(c, e, [(0xA1, 255), (255, 0), (255, 0), (255, 255)])
    assert [x[0] for x in r[1:]] == d, f"read back {r}, wanted {d}"
    r = await i2c_ctl(c, e, [(0x42, 255)]); assert r[0][1] == 1, "absent device must NACK"
    await ns(bit_ns * 3); assert (ee.starts, ee.stops) == (4, 3)
    return ["START", "W50", "ACK", a, "ACK"] + [v for x in d for v in (x, "ACK")] + ["STOP", "START", "W50", "ACK", a, "ACK", "RESTART", "R50", "ACK",
            d[0], "ACK", d[1], "ACK", d[2], "NACK", "STOP", "START", "W21", "NACK", "STOP"]

# ---------------- tests
@cocotb.test()
async def test_host_link_and_reset(dut):
    c = await boot(dut)
    assert await c.rd(0) == [0xB2] and int(dut.uio_oe.value) == 0
    assert await c.rd(1, 2) == [0, 0]

@cocotb.test()
async def test_uart_tx(dut):
    c = await boot(dut)
    for baud in (9600, 115200, 1_000_000):
        await c.wr(1, 0); await c.load(0, P.uart_tx(3), round(CLK_HZ / baud), 1 << 3)
        await c.wr(1, 1); c.mark(); data = [0x55, 0, 255, rnd.randrange(256), rnd.randrange(256)][:2 if GATES and baud == 9600 else 5]
        g = cocotb.start_soon(uart_get(c, 3, len(data), 1e9 / baud)); await c.send(0, *data)
        assert await g == data; assert (await c.rd(2))[0] == 0, "late or halted"
        await ns(1e9 / baud); c.note("uart", dict(tx=3), data, baudrate=baud)

@cocotb.test()
async def test_uart_rx(dut):
    c = await boot(dut); c.drive(5, 1)
    for baud, err in ((115200, 1.02), (115200, .98), (1_000_000, 1)):
        await c.wr(1, 0); await c.load(1, P.uart_rx(5), round(CLK_HZ / baud), 0, 5); await c.wr(1, 2)
        data = [rnd.randrange(256) for _ in range(4)]; bit = 1e9 / baud * err
        c.drive(5, 0); await ns(bit * .2); c.drive(5, 1); await ns(bit * 2)     # glitch: ignore
        await uart_send(c, 5, data, bit); assert await c.recv(1, 4) == data
        assert (await c.rd(2))[0] == 0
        await uart_send(c, 5, [0], bit, stop=0); assert (await c.rd(2))[0] & 8, "framing error not flagged"

@cocotb.test()
async def test_spi_all_modes(dut):
    c = await boot(dut)
    for mode in range(4):
        for half in (30, 6):
            await c.wr(1, 0); await c.load(0, P.spi(mode, 0, 1, 2, 3), half, 0b1011); await c.wr(1, 1)
            await ns(500); c.mark(); dev = SpiDevice(c, mode, 0, 1, 2, 3)
            data = [rnd.randrange(256) for _ in range(4)]
            await c.send(0, 3, *data); r = await c.recv(0, 4); await ns(half * 80)
            assert dev.got == data, f"mode {mode}: device got {dev.got}, wanted {data}"
            assert r == [0x3C] + [x ^ 0xA5 for x in data[:3]], f"mode {mode} half {half}: read {r}"
            c.note("spi", dict(clk=0, mosi=1, miso=2, cs=3), dict(mosi=data, miso=r), cpol=mode >> 1, cpha=mode & 1)
            dev.t.cancel(); c.drive(2, None)

@cocotb.test()
async def test_i2c(dut):
    c = await boot(dut)
    for khz, stretch, lim in ((400, 0, (1300, 600)), (400, 9000, (1300, 600)), (100, 0, (4700, 4000))):
        per = CLK_HZ // (khz * 1000 * 5)
        await c.wr(1, 0); await c.load(1, P.i2c(6, 7), per, 0xC0); await c.wr(1, 2); await ns(500)
        c.mark(); ee = Eeprom(c, 6, 7, stretch, *lim); said = await eeprom_check(c, 1, ee, 1e6 / khz); ee.t.cancel()
        c.note("i2c", dict(sda=6, scl=7), said)

@cocotb.test()
async def test_new_protocol_ws2812(dut):
    """LED strip data: the hardware knows nothing about it, only a program was added."""
    c = await boot(dut); await c.load(0, P.ws2812(4), 24, 16); await c.wr(1, 1); await ns(200)
    data = [rnd.randrange(256) for _ in range(3)]; bits = []; c.mark()
    async def watch():
        while True:
            await c.edge(4, 1); t = now(); await c.edge(4, 0); bits.append(now() - t)
    w = cocotb.start_soon(watch()); await c.send(0, *data); await ns(35000); w.cancel()
    assert all(min(abs(b - 400), abs(b - 800)) <= 40 for b in bits), bits
    assert [b > 600 for b in bits] == [bool(d >> i & 1) for d in data for i in range(7, -1, -1)]
    await ns(60000); c.note("ws2812", dict(din=4), data)

@cocotb.test()
async def test_i2s_audio(dut):
    """A model of an audio converter: it reads on rising clocks, finds words from the word-select wire alone, and measures the timing."""
    c = await boot(dut)
    for rate, tick in ((8000, 117), (44100, 21)):
        sck, ws, sd = rnd.sample(range(8), 3); half = tick * CLK_NS; moved = {ws: 0, sd: 0}; rises, words, cur = [], [], None
        assert abs(1e9 / (64 * half) / rate - 1) < .013         # whole clocks per tick: at 44.1 kHz the pitch is 1.2% high
        await c.wr(1, 0); await c.load(0, P.i2s(sck, ws, sd), tick, 1 << sck | 1 << ws | 1 << sd); await c.wr(1, 1); await ns(2000)
        async def converter():
            nonlocal cur
            old = [c.bus(p) for p in (sck, ws, sd)]; side = old[1]
            while True:
                await ValueChange(c.d.uio_in); await ns(.001); new = [c.bus(p) for p in (sck, ws, sd)]
                for p, a, b in zip((ws, sd), old[1:], new[1:]):
                    if a != b: assert not new[0], "a wire moved while the clock was high"; moved[p] = now()
                if new[0] and not old[0]:
                    t = now(); assert all(t - m > .4 * half for m in moved.values()), "no time to settle before the clock rises"
                    if rises: assert abs(t - rises[-1] - 2 * half) < 20, "uneven clock"
                    rises.append(t)
                    if cur is not None: cur.append(new[2])
                    if new[1] != side:                          # this was the last bit of a word; the next one is for the other side
                        if cur is not None: words.append((side, cur))
                        side, cur = new[1], []
                old = new
        frames = [(0x8000, 0x7FFF), (1, 0xFFFE)] + [(rnd.randrange(65536), rnd.randrange(65536)) for _ in range(3)]
        data = [b for f in frames for v in f for b in (v >> 8, v & 255)]; todo = list(data); c.mark(); t = cocotb.start_soon(converter())
        while todo:                                             # as many bytes as fit, in one transfer
            room = 4 - ((await c.rd(0x15))[0] >> 4 & 7)
            if room: await c.wr(0x13, *todo[:room]); todo = todo[room:]
        await ns(44 * 2 * half)                                 # up to five bytes are still on their way
        assert [(s, sum(b << 15 - i for i, b in enumerate(w)), len(w)) for s, w in words] == [(s, v, 16) for f in frames for s, v in enumerate(f)]
        assert not (await c.rd(2))[0] >> 4 & 1; t.cancel()
        await c.send(0, 1, 2); await ns(20 * 2 * half)          # the sound had a gap: the chip must say so
        assert (await c.rd(2))[0] >> 4 & 1, "a gap in the sound was not reported"
        c.note("i2s", dict(sck=sck, ws=ws, sd=sd), [list(f) for f in frames])     # sigrok reports a word when the next one starts, so log that too

async def eth_send(c, pin, f, middle, pad):
    """One frame, with the host's link at its fastest: chip clock / 8. The host only knows when it started the engine. -> [(clock, level)]"""
    data, due, log = ethernet.host_bytes(f, middle), ethernet.due(middle, pad), []; slow, c.half = c.half, 4 * CLK_NS
    async def watch():
        old = None
        while True:
            v = c.bus(pin)
            if v != old: log.append((now() / CLK_NS, v)); old = v
            await ValueChange(c.d.uio_in); await ns(.001)
    async def byte(b):
        for i in range(7, -1, -1): c.pin(2, b >> i & 1); await ns(c.half); c.pin(0, 1); await ns(c.half); c.pin(0, 0)
    w = cocotb.start_soon(watch()); await c.wr(1, 1); t0 = now() / CLK_NS - 12
    c.pin(1, 0); await ns(c.half); await byte(0x93)
    for k, b in enumerate(data):
        wait = t0 + due[k - 4] + 6 - 56 - now() / CLK_NS if k > 3 else 0
        if wait > 0: await ns(wait * CLK_NS)
        await byte(b)
    await ns(c.half); c.pin(1, 1); await ns(max(0, t0 + 78 * 48 - now() / CLK_NS) * CLK_NS + 1000); w.cancel(); c.half = slow; return log

@cocotb.test()
async def test_ethernet_frame(dut):
    """10 Mbit Ethernet: short broadcast frames. The receiver knows only the standard: preamble, Manchester code, check sum."""
    c = await boot(dut)
    for n in (7,) if GATES else (7, 1, 4):
        pin = rnd.randrange(8); src = [2] + [rnd.randrange(256) for _ in range(5)]; f, middle, pad = ethernet.frame(src, 0x88B5, [rnd.randrange(256) for _ in range(n)])
        await c.wr(1, 0); await c.load(0, P.eth_tx(pin, middle, pad), 3, 1 << pin); log = await eth_send(c, pin, f, middle, pad)
        got, error = ethernet.receive(log); assert got == f and len(got) == 64 and zlib.crc32(got) == 0x2144DF1C, got.hex()      # what a right frame always gives
        assert error < 5 and not (await c.rd(2))[0] >> 4 & 1

async def dali_talk(c, dut, half, real):
    from usb_packet import flip
    tx, rx = rnd.sample(range(8), 2); me, other = rnd.sample(range(64), 2); lamp = dict(v=1, level=0, cut=None); heard, ends, begins = [], [], []
    async def bus():                                        # the wire is low if anyone pulls it low
        while True: c.drive(rx, c.bus(tx) & lamp["v"]); await ValueChange(dut.uio_in)
    def pull(v): lamp["v"] = v; c.drive(rx, c.bus(tx) & v)
    async def gear(own):                                    # own: this lamp's idea of half a bit
        while True:
            while c.bus(tx): await c.edge(tx, 0)
            begins.append(now()); halves, v, t = [], 0, now()
            while True:                                     # measure the time between edges until the wire rests
                try: await with_timeout(c.edge(tx), max(1, round(2.5 * half)), "ns")
                except SimTimeoutError: break
                n = round((now() - t) / half); assert n in (1, 2) and abs((now() - t) / half - n) < .01, "pulse of the wrong length"
                halves += [v] * n; v, t = c.bus(tx), now()
            assert v == 1, "the wire must rest high"; halves += [1] * (len(halves) % 2); ends.append(t if halves[-2] else t + half)
            pairs = list(zip(halves[::2], halves[1::2])); assert all(a != b for a, b in pairs) and pairs[0] == (0, 1), "not Manchester code"
            bits = [b for _, b in pairs[1:]]; assert len(bits) == 16, bits; a, d = [int("".join(map(str, bits[i:i + 8])), 2) for i in (0, 8)]; heard.append((a, d))
            if a >> 1 != me: continue
            if not a & 1: lamp["level"] = d                 # last address bit 0: the second byte is a brightness
            elif d == 0xA0:                                 # QUERY ACTUAL LEVEL
                await ns(ends[-1] + (4 + rnd.uniform(7, 20)) * half - now())
                for b in ([1] + [lamp["level"] >> i & 1 for i in range(7, -1, -1)])[:lamp["cut"]]: pull(1 - b); await ns(own); pull(b); await ns(own)
                pull(1)
    await c.load(0, P.dali_tx(tx), round(half / CLK_NS), 1 << tx); await c.load(1, P.dali_rx(rx), round(half / CLK_NS / 32), 0, rx)
    c.drive(rx, 1); wire = cocotb.start_soon(bus()); await c.wr(1, 3); await ns(3 * half)
    async def say(a, d, wait=50):                           # one frame, then everything heard until the bus has rested
        await c.send(0, 1, *flip([a, d])); await ns((34 + 4 + wait) * half); n = (await c.rd(0x1D))[0] & 7; return await c.recv(1, n) if n else []
    for own, level in ((1.08, rnd.randrange(256)),) if real else ((1.08, 0), (.92, 0xFF), (.92, 0x55)):
        g = cocotb.start_soon(gear(own * half)); c.mark()
        assert await say(me << 1, level) == [me << 1, level], "did not hear its own command"; assert lamp["level"] == level
        assert await say(me << 1 | 1, 0xA0) == [me << 1 | 1, 0xA0, level], "wrong answer from the lamp"
        if real: c.note("dali", dict(dali=rx), [me << 1, level, me << 1 | 1, 0xA0, level])
        g.cancel()
    if real: wire.cancel(); return
    g = cocotb.start_soon(gear(half)); assert await say(other << 1 | 1, 0xA0) == [other << 1 | 1, 0xA0], "nobody has this address"
    await c.send(0, 1, *flip([me << 1, 7])); await c.send(0, 1, *flip([me << 1, 9])); await ns(140 * half)      # two commands queued at once
    assert await c.recv(1, 4) == [me << 1, 7, me << 1, 9] and lamp["level"] == 9 and begins[-1] - ends[-2] > 25.9 * half, "no pause between commands"
    assert (await c.rd(2))[0] == 0, "late, or an error reported without a reason"
    lamp["cut"] = 5; assert await say(me << 1 | 1, 0xA0) == [me << 1 | 1, 0xA0]; assert (await c.rd(2))[0] == 8, "a broken answer must raise the flag"
    lamp["cut"] = None; assert await say(me << 1 | 1, 0xA0) == [me << 1 | 1, 0xA0, 9], "did not recover"
    g.cancel(); wire.cancel()

async def dali_overheard(c, half, fast):
    """Before Parrot says anything: somebody else's controller dims a lamp and questions it. The chip records, the guesser must name the
    bus and read every byte. Both senders have their own clock. The recording is played `fast` times too fast, so its clock counts as slower."""
    async def frame(p, h, by, up):
        for b in [1] + [x >> i & 1 for x in by for i in range(7, -1, -1)]:
            for v in (1 - b, b): c.drive(p, v ^ (not up)); await ns(h)
        c.drive(p, int(up))
    async def hear(p, frames, up):
        c.drive(p, int(up)); await ns(half)
        async def talk():
            for h, by, wait in frames: await frame(p, h * half, by, up); await ns(wait * half)
        r = await c.listen(talk); c.drive(p, None); r.hz = CLK_HZ // fast; return r
    for up in (True, False):                                 # some interface circuits turn the signal upside down
        p = rnd.randrange(8); by = [[rnd.randrange(256) for _ in range(n)] for n in (2, 2, 1, 3)]; r = await hear(p, [(1.09, by[0], 30), (1.09, by[1], 9), (.92, by[2], 30), (1.09, by[3], 30)], up); late = Capture(r.log[0][0], r.log[1:], r.hz); g = guess(r)
        assert len(g) == 1 and g[0]["protocol"] == "dali" and g[0]["pins"] == dict(data=p) and g[0]["data"] == by and g[0]["inverted"] != up, g
        g = guess(late); assert g[0]["protocol"] == "dali" and g[0]["data"] == by[1:] and g[0]["inverted"] != up, ("recording began inside a frame", g)
    # DSI, DALI's older relative, has the same code and speed but only ever 9 bits. A bus a quarter slower is not DALI either.
    p = rnd.randrange(8); assert "dali" not in [x["protocol"] for x in guess(await hear(p, [(1, [rnd.randrange(256)], 30) for _ in range(5)], True))]
    assert "dali" not in [x["protocol"] for x in guess(await hear(p, [(1.25, [0x35, rnd.randrange(256)], 30) for _ in range(3)], True))]

@cocotb.test()
async def test_dali_lights(dut):
    """DALI, the lighting bus in buildings. First the guesser must recognise somebody else's lamps. Then a model lamp with
    its own clock checks every pulse, dims, and answers questions; another address must get silence. One command lasts 16 ms, so only the first exchange runs at the real speed and the rest
    40 times faster (on gates, all of it, 80 times faster)."""
    quick = 80 if GATES else 40; await dali_overheard(await boot(dut), 1e9 / 2400 / quick, quick)
    for fast in (quick,) if GATES or os.environ.get("FAST") == "yes" else (1, quick): await dali_talk(await boot(dut), dut, 1e9 / 2400 / fast, fast == 1)

@cocotb.test()
async def test_tv_remote(dut):
    """NEC infrared: one engine flashes an LED at 38 kHz, a model of a receiver module strips the carrier, the other engine decodes.
    The gate-level run plays it 15 times faster, because a real code lasts 68 ms."""
    c = await boot(dut); led, rx = rnd.sample(range(8), 2); fast = 15 if GATES else 10 if os.environ.get("FAST") == "yes" else 1; u = 562.5e3 / fast
    c.drive(rx, 1); tick = round(789 / fast)
    await c.load(0, P.nec_tx(led), tick, 1 << led, led); await c.load(1, P.nec_rx(rx), 50625 // fast, 0, rx); await c.wr(1, 3); await ns(2000)
    ups, light, marks = [], False, []
    async def module():                                     # light = six carrier flashes in a row; dark = none for six cycles
        nonlocal light
        cyc = 1e9 / 38e3 / fast
        while True:
            try: await with_timeout(c.edge(led, 1), max(1, round(cyc * 6)), "ns")
            except SimTimeoutError:
                ups.clear()
                if light: light = False; c.drive(rx, 1); marks.append((now(), 1))
                continue
            ups.append(now())
            if len(ups) > 1: assert abs((ups[-1] - ups[-2]) / cyc - 1) < .01, "carrier is not 38 kHz"
            if len(ups) >= 6 and not light: light = True; c.drive(rx, 0); marks.append((now(), 0))
    m = cocotb.start_soon(module()); a, k = rnd.randrange(256), rnd.randrange(256); code = [a, a ^ 255, k, k ^ 255]
    c.mark(); await c.send(0, *code); assert await c.recv(1, 4) == code
    await ns(3 * u); t = [y[0] - x[0] for x, y in zip(marks, marks[1:])]       # light, dark, light, dark ...
    assert len(marks) == 68 and abs(t[0] / u - 16) < .5 and abs(t[1] / u - 8) < .5
    bits = [t[i + 1] / u for i in range(2, 66, 2)]
    assert all(abs(t[i] / u - 1) < .25 for i in range(2, 67, 2)) and all(min(abs(b - 1), abs(b - 3)) < .25 for b in bits), "outside NEC timing"
    assert [b > 2 for b in bits] == [bool(b >> i & 1) for b in code for i in range(8)]
    if fast == 1: c.note("nec", dict(ir=led), code)
    assert (await c.rd(2))[0] & 0x30 == 0, "late"
    async def flash(on, off): c.drive(rx, 0); await ns(on * u); c.drive(rx, 1); await ns(off * u)
    m.cancel(); await flash(16, 4); await flash(1, 12); await flash(1, 12)      # key held, then a stray flash
    assert (await c.rd(0x1D))[0] & 7 == 0, "made up a byte"

@cocotb.test()
async def test_real_tv_remotes(dut):
    """Real button presses, played 100 times faster: two remotes recorded by the sigrok project (public domain) and two
    recorded on an Elegoo Uno by Hansika Balanarayanan, for which the published codes of the buttons are the expected answer.
    The last one speaks Samsung's version of NEC, which the same program reads.
    sigrok's own reading is the expected answer. It gives up after two bytes of the ceiling light's longer addresses,
    so there the code's built-in check (last byte = opposite of the third) covers the rest."""
    files = json.loads((Path(__file__).resolve().parent / "real_remotes.json").read_text())
    for f in files[1:2] if GATES else files:        # gates are slow to simulate: one remote is enough
        c = await boot(dut); rx = rnd.randrange(8); c.drive(rx, 1); got = []; v = 1
        await c.load(0, P.nec_rx(rx), 506, 0, rx); await c.wr(1, 1); await ns(1000)
        async def host():
            while True:
                if (await c.rd(0x15))[0] & 7: got.extend(await c.rd(0x13))
        h = cocotb.start_soon(host())
        for t in f["us"]: v = 1 - v; c.drive(rx, v); await ns(t * 10)
        c.drive(rx, 1); await ns(20000); h.cancel(); codes = [got[i:i + 4] for i in range(0, len(got), 4)]
        dut._log.info(f"{f['file']}: {codes}")
        assert len(codes) == len(f["sigrok"]) and all(a[:len(b)] == b for a, b in zip(codes, f["sigrok"])), f"sigrok says {f['sigrok']}"
        assert all(a[2] ^ a[3] == 255 for a in codes)

def usb_wire(name, *v):                                  # an independent USB coder: packet -> list of (D+, D-), one per bit
    def crc(bits, poly, n):                                # long division from the USB specification, not the host tool's code
        r = [1] * n
        for b in bits:
            top = r[0] ^ b; r = r[1:] + [0]
            if top: r = [x ^ p for x, p in zip(r, poly)]
        return [1 - x for x in r]
    le = lambda x, n: [x >> i & 1 for i in range(n)]
    pid = dict(OUT="1000", IN="1001", SETUP="1011", DATA0="1100", DATA1="1101", ACK="0100", NAK="0101")[name]; pid = [int(x) for x in pid]
    bits = [0] * 7 + [1] + pid + [1 - x for x in pid]
    if name in ("OUT", "IN", "SETUP"): f = le(v[0], 7) + le(v[1], 4); bits += f + crc(f, (0, 0, 1, 0, 1), 5)
    if name.startswith("DATA"): f = sum((le(x, 8) for x in v[0]), []); bits += f + crc(f, (1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 1), 16)
    out, k, run = [], 0, 0
    for b in bits:
        for x in (b, 0) if run == 5 and b else (b,):       # after six 1s a 0 is stuffed in
            k ^= 1 - x; out.append((k, 1 - k)); run = run + 1 if x else 0
    return out + [(0, 0), (0, 0), (0, 1)]

@cocotb.test()
async def test_usb_low_speed_host(dut):
    """Set up a USB device: SETUP, read its descriptor, acknowledge, give it an address. The device's clock is 1.2% off.
    The chip must do NRZI, bit stuffing, end of packet and the reply time by itself; the model checks every bit it sends."""
    import usb_packet as U
    dp, dm = rnd.sample(range(8), 2); c = await boot(dut); c.half = 68; bit = 1e9 / 1.5e6
    c.drive(dp, 0); c.drive(dm, 1)
    dev = dict(drive=None); seen, gaps = [], []; pins = lambda: (c.bus(dp), c.bus(dm))
    async def pulls():                                      # the resistors: D+ falls low and D- high when nobody drives
        while True:
            for p, rest in ((dp, 0), (dm, 1)):
                own = int(dut.uio_oe.value) >> p & 1; assert not (own and dev["drive"]), "both ends drive the bus"
                c.drive(p, dev["drive"][p == dm] if dev["drive"] else None if own else rest)
            await First(ValueChange(dut.uio_oe), wake.wait()); wake.clear()
    wake = Event(); cocotb.start_soon(pulls())
    async def hear(b):                                      # sample mid-bit; an edge near the bit boundary re-centres the clock
        while pins() != (1, 0): await ValueChange(dut.uio_in)
        got, start = [], now(); await ns(b / 2)
        while True:
            got.append(pins()); assert len(got) < 200, "no end of packet"
            if got[-3:] == [(0, 0), (0, 0), (0, 1)]: return got, start
            try: await with_timeout(ValueChange(dut.uio_in), round(.75 * b * 1000), "ps"); await ns(b / 2)
            except SimTimeoutError: await ns(b / 4)
    async def say(*pk):
        for v in usb_wire(*pk): dev["drive"] = v; wake.set(); await ns(bit * 1.012)
        dev["drive"] = None; wake.set()
    show = lambda name, *v: f"{name} ADDR {v[0]} EP {v[1]}" if len(v) == 2 else f"{name} [ {''.join(f'{x:02X} ' for x in v[0])}]" if v else name
    descriptor = [18, 1, 0x10, 1, 0, 0, 0, 8]; address = rnd.randrange(1, 128)
    async def device():
        for expect, answer in ((("SETUP", 0, 0), None), (("DATA0", [0x80, 6, 0, 1, 0, 0, 8, 0]), ("ACK",)), (("IN", 0, 0), ("DATA1", descriptor)), (("ACK",), None),
                               (("OUT", 0, 0), None), (("DATA1", []), ("ACK",)), (("SETUP", 0, 0), None), (("DATA0", [0, 5, address, 0, 0, 0, 0, 0]), ("ACK",)),
                               (("OUT", address, 2), None), (("DATA0", [0xFF] * 8), ("ACK",)),
                               (("IN", address, 1), ("DATA0", [0xFF] * 8)), (("ACK",), None), (("IN", address, 1), ("NAK",))):
            got, start = await hear(bit * 1.012); assert got == usb_wire(*expect), f"wanted {expect}"
            if expect == ("ACK",): gaps.append((start - t0) / bit + 1)
            seen.extend(show(*p) for p in (expect, answer) if p); await ns(bit * 3)
            if answer: await say(*answer); t0 = now()
    per = round(CLK_HZ / 1.5e6); await c.load(0, P.usb_reset(dp, dm), per, 1 << dp | 1 << dm); await ns(1000); assert pins() == (0, 1)
    await c.wr(1, 1); await ns(1000); assert pins() == (0, 0); await c.wr(1, 0); await ns(1000); assert pins() == (0, 1)   # reset, then let go
    d = cocotb.start_soon(device())
    await c.load(0, P.usb_tx(dp, dm), per, 1 << dp | 1 << dm, dp); await c.load(1, P.usb_rx(dp, dm), per, 0, dm, trap=(dp, None, 0))
    await c.wr(1, 3); rx = []
    async def pump(want):                                   # keep reading: the listener also hears what we send ourselves
        while len(rx) < want:
            n = (await c.rd(0x1D))[0] & 7
            if n: rx.extend(U.flip(await c.rd(0x1B, n)))
    async def send(*packets, reply=0):
        rx.clear(); total = 0
        for k, b in enumerate(packets):
            total += sum(1 for _ in b); i = 0
            while i < len(b):
                n = min(4 - ((await c.rd(0x15))[0] >> 4 & 7), len(b) - i)
                if n: await c.wr(0x13, *b[i:i + n]); i += n
                if (m := (await c.rd(0x1D))[0] & 7): rx.extend(U.flip(await c.rd(0x1B, m)))
            await pump(total)
        return total
    def answer(n): return U.parse(rx[n:])
    get, addr = U.data("DATA0", [0x80, 6, 0, 1, 0, 0, 8, 0]), U.data("DATA0", [0, 5, address, 0, 0, 0, 0, 0])
    async def say_and_hear(packets, n_answer, ack=False):
        n = await send(*packets)
        if ack: await c.wr(0x13, 1, *U.handshake("ACK"))    # waits in the chip until the device has finished
        await pump(n + n_answer + 2 * ack); r = U.parse(rx[n:n + n_answer]); await ns(8 * bit); return r
    c.mark()
    assert await say_and_hear([U.token("SETUP", 0, 0), get], 2) == ("ACK", [])
    assert await say_and_hear([U.token("IN", 0, 0)], 12, True) == ("DATA1", descriptor)
    assert await say_and_hear([U.token("OUT", 0, 0), U.data("DATA1", [])], 2) == ("ACK", [])
    assert await say_and_hear([U.token("SETUP", 0, 0), addr], 2) == ("ACK", [])
    assert await say_and_hear([U.token("OUT", address, 2), U.data("DATA0", [0xFF] * 8)], 2) == ("ACK", [])   # most stuffing possible
    assert await say_and_hear([U.token("IN", address, 1)], 12, True) == ("DATA0", [0xFF] * 8)
    assert await say_and_hear([U.token("IN", address, 1)], 2) == ("NAK", [])
    await d; assert (await c.rd(2))[0] & 0x30 == 0, "late"
    assert all(2 <= g <= 7.5 for g in gaps), f"ACK must follow within 2 to 7.5 bit times: {gaps}"
    dut._log.info(f"ACK sent {gaps} bit times after the device's packet"); c.note("usb", dict(dp=dp, dm=dm), seen)

def lookalike(kind):
    """Recordings of two signals the guesser was never taught, straight into it (no chip involved): an RC-5 remote seen on two wires, its
    raw 36 kHz flicker beside the receiver module's output (which may switch while the flicker is on, "remote A", or off, "remote B"), and a card reader (Wiegand) that pulses one wire for a 0 and the other for a 1."""
    a, b = rnd.sample(range(8), 2); caps = []; us = lambda x: x * rnd.uniform(.98, 1.02)
    for _ in range(3):
        t, ev = 0, []                                                       # (time in us, wire, level)
        if kind != "card reader":
            lag = 4 * 27.8 + (9 if kind == "remote A" else -4)
            for n in (32, *rnd.choices((32, 64), k=3)):
                t0 = t; ev += [(t0 + us(lag), b, 0), (t0 + n * 27.8 + us(lag), b, 1)]
                for k in range(n): ev += [(t0 + k * 27.8, a, 0), (t0 + k * 27.8 + us(18), a, 1)]
                t += n * 27.8 + rnd.choice((889, 1778))
        else:
            for bit in rnd.sample([0, 1] * 18, 36): ev += [(t, (a, b)[bit], 0), (t + us(400), (a, b)[bit], 1)]; t += us(1490)
        v = 1 << a | 1 << b; log = []; last = 0
        for t, w, lv in sorted(ev)[:128]: v = v & ~(1 << w) | lv << w; log.append((v, max(1, round((t - last) * CLK_HZ / 1e6)))); last = t
        caps.append(Capture(1 << a | 1 << b, log, CLK_HZ))
    return caps

async def quiet_neighbour(dut, mouse):
    """A quiet neighbour: a thermometer on two other wires, and an LED that is on while it talks. The mouse fills the recorder first, so the
    guesser has to ask again without the mouse's wires, and must not take the LED for an SPI select."""
    c = await boot(dut); dp, dm, sda, scl, led = pins = rnd.sample(range(8), 5); have, asked = {}, []
    for p in pins: c.drive(p, p != dp)
    await ns(500)
    async def both():
        await mouse(c, dp, dm); c.drive(dp, 0); c.drive(dm, 1); await ns(2000); c.drive(led, 0); await ns(2000); said.append(await thermometer(c, sda, scl)); await ns(2000); c.drive(led, 1); await ns(2000)
    class Ask(Exception): pass
    def record(mask, slow):
        if (mask, slow) not in have: raise Ask(mask, slow)
        return [Capture(*x) for x in have[mask, slow]]
    while True:
        try: g = investigate(record); break
        except Ask as a:
            mask, slow = a.args; assert slow == 1; asked.append(mask); said = []; r = [await c.listen(both, wires=mask) for _ in range(2)]; have[mask, slow] = [(x.level0, x.log, CLK_HZ) for x in r]
    dut._log.info(f"a mouse and something else -> {g} after recordings {asked}")
    assert not any(e for x in have[255, 1] for q, e in Capture(*x).edges.items() if q in (sda, scl)), "the thermometer was meant to be drowned out"
    assert asked == [255, 255 & ~(1 << dp | 1 << dm)] and [x["protocol"] for x in g] == ["usb", "i2c"] and g[0]["pins"] == dict(dp=dp, dm=dm) and g[1]["pins"] == dict(sda=sda, scl=scl), g
    assert g[1]["data"] in said and g[1]["address"] == 0x4F, (g[1], said)

@cocotb.test()
async def test_identify_usb_and_remote(dut):
    """Lookalikes must not be given a wrong name. Then the chip records a real mouse, a mouse beside a quieter bus, and a real TV remote on unknown wires; the guesser names protocol and wires and reads them.
    The remote is played ten times faster (on gates 30), which is the same as running the chip that much slower, as the host would."""
    for k in (36, 461, 552):                                 # noisy SPI that keeps many of I2C's rules by chance, but never sends one whole message
        g = guess(spi(random.Random(k), .04)[0].capture(.05, 4))[0]; assert g["protocol"] == "spi", f"noisy SPI {k} was called {g}"
    for kind in ("remote A", "remote B", "card reader"):
        g = guess(*lookalike(kind)); assert {x["protocol"] for x in g} <= {"unknown", "pwm"}, f"{kind} was called {g}"
    here = Path(__file__).resolve().parent; dp, dm, ir = rnd.sample(range(8), 3)
    f = json.loads((here / "real_usb.json").read_text())[1]; c = await boot(dut); c.drive(dp, 0); c.drive(dm, 1); await ns(500)
    async def mouse(c, dp, dm):
        for t, p, m in f["wave"][:140]: await ns(max(t, .1)); c.drive(dp, p); c.drive(dm, m)
    g = guess(await c.listen(lambda: mouse(c, dp, dm))); dut._log.info(f"unknown wires -> {g}")
    assert [x["protocol"] for x in g] == ["usb"] and g[0]["pins"] == dict(dp=dp, dm=dm) and g[0]["data"][0][0] == "IN"
    assert abs(g[0]["period"] - CLK_HZ / 1.5e6) < 1
    if not GATES: await quiet_neighbour(dut, mouse)      # tests the host's software, and the official run has little time left
    f = json.loads((here / "real_remotes.json").read_text())[1]; c = await boot(dut); c.drive(ir, 1); await ns(500)
    fast = 30 if GATES else 10
    async def remote():
        v = 1
        for t in f["us"][:80]: v = 1 - v; c.drive(ir, v); await ns(t * 1000 / fast)
    r = await c.listen(remote); g = guess(Capture(r.level0, r.log, CLK_HZ // fast)); dut._log.info(f"unknown wire -> {g}")
    assert [x["protocol"] for x in g] == ["nec"] and g[0]["pins"] == dict(ir=ir) and g[0]["data"][0][:len(f["sigrok"][0])] == f["sigrok"][0]

async def play_back(c, dut, rec, w):
    """One recording: listen, fail to name it, then say it again on wire w. -> (worst timing error in ns, tick in ns, late flag)"""
    # A slow signal is played faster, which is the same as running the chip slower. A fast one is never slowed down.
    src = rnd.choice([p for p in range(8) if p != w]); us = rec["us"]; clk = CLK_NS / 1000
    speed = max(1, min(min(us) / (128 * clk), sorted(us)[len(us) // 4] / (900 * clk))); us = [min(x / speed, 1300) for x in us]    # the recorder's timer stops at 1,092 us
    c.drive(src, rec["start"]); await ns(500)
    async def device():
        v = rec["start"]
        for t in [0] + us: await ns(max(t * 1000, .1)); v = 1 - v; c.drive(src, v)
    cap = await c.listen(device); raw = Capture(cap.level0, cap.log, CLK_HZ); g = guess(cap); lengths = copycat.changes(raw, src)
    tick, data = copycat.wire(lengths); idle = rec["start"]; await c.load(0, P.replay(w, idle), tick, 1 << w)
    seen, prev = [], None
    async def watch():
        while True: await c.edge(w); seen.append((now(), c.bus(w)))
    await c.wr(1, 1); await ns(100); m = cocotb.start_soon(watch()); i = 0
    while i < len(data):
        n = min(4 - ((await c.rd(0x15))[0] >> 4 & 7), len(data) - i)
        if n: await c.wr(0x13, *data[i:i + n]); i += n
    while (await c.rd(0x15))[0] >> 4 & 7: pass
    await ns(lengths[-1] * CLK_NS + 2000); m.cancel(); late = bool((await c.rd(2))[0] & 0x10); await c.wr(1, 0); c.drive(src, None)
    want = [0]
    for t in us: want.append(want[-1] + min(t * 1000, 65535 * CLK_NS))       # the recorder's timer stops at 65535
    ok = len(seen) == len(want) and [v for _, v in seen] == [(idle + 1 + k) % 2 for k in range(len(seen))]
    worst = max(abs(t - seen[0][0] - x) for (t, _), x in zip(seen, want)) if ok else 1e9
    return g, worst, tick * CLK_NS, late

@cocotb.test()
async def test_copycat(dut):
    """Real signals the guesser cannot name: a humidity sensor, a radio clock, a model train, a phone charger ... (sigrok project,
    public domain, chosen by rule: the first unnamed one-wire recording of
    each kind with no pulse under 1 us and at most a quarter under 15 us, which the host link can keep up with; a radio clock is left out
    only because it takes minutes to simulate). The chip hears each one and repeats it."""
    files = json.loads(Path(os.environ.get("COPY_FILE") or Path(__file__).resolve().parent / "real_unknown.json").read_text())
    if GATES: files = [{**files[0], "us": files[0]["us"][:40]}]      # the official run may take six hours at most
    if os.environ.get("FAST") == "yes": files = files[:3]
    good = 0
    for f in files:
        c = await boot(dut); g, worst, tick, late = await play_back(c, dut, f, rnd.randrange(8)); good += worst <= tick + 40 and not late
        dut._log.info(f"COPY {f['file']}: guess {[x['protocol'] for x in g]}, worst error {worst:.0f} ns, tick {tick:.0f} ns, late {late}")
        if not os.environ.get("COPY_FILE"):
            assert g[0]["protocol"] == "unknown"; assert worst <= tick + 40 and not late, f["file"]
    dut._log.info(f"COPY total {good} of {len(files)}")

@cocotb.test(skip=GATES)       # 40 minutes on gates, too long for the official run
async def test_copycat_infrared(dut):
    """A remote is copied without decoding it: its recorded flashes go out through an infrared LED with the 38 kHz carrier put back,
    and a model of a receiver module, then the chip's own NEC program, must read the same button."""
    f = json.loads((Path(__file__).resolve().parent / "real_remotes.json").read_text())[-1]; fast = 10   # the remote that once fooled the guesser
    c = await boot(dut); ir, led, rx = rnd.sample(range(8), 3); c.drive(ir, 1); c.drive(rx, 1); await ns(500)
    async def remote():
        v = 1
        for t in [0] + f["us"][:67]: await ns(max(.1, t * 1000 / fast)); v = 1 - v; c.drive(ir, v)
    cap = await c.listen(remote); tick, data = copycat.infrared(copycat.changes(cap, ir), CLK_HZ, 38e3 * fast)
    await c.load(0, P.replay_ir(led), tick, 1 << led); await c.load(1, P.nec_rx(rx), 50625 // fast, 0, rx)
    async def module():
        cyc = 1e9 / 38e3 / fast; n = 0
        while True:
            try: await with_timeout(c.edge(led, 1), round(cyc * 3), "ns"); n += 1
            except SimTimeoutError: n = 0; c.drive(rx, 1); continue
            if n == 3: c.drive(rx, 0)
    cocotb.start_soon(module()); await c.wr(1, 3); await c.send(0, *data)
    assert await c.recv(1, 4) == f["sigrok"][0]

@cocotb.test()
async def test_real_usb_traffic(dut):
    """Real low-speed USB at its real speed: a Logitech mouse and a device being set up, recorded by the sigrok project
    (public domain, see real_usb.json; long pauses shortened). sigrok's packet decoder says what should be heard."""
    import usb_packet as U
    files = json.loads((Path(__file__).resolve().parent / "real_usb.json").read_text())
    def text(b):
        name, v = U.parse(b) or ("BAD", b)
        if name in ("IN", "OUT", "SETUP"): return f"{name} ADDR {v[0]} EP {v[1]}"
        return f"{name} [ {''.join(f'{x:02X} ' for x in v)}]" if name.startswith("DATA") or name == "BAD" else name
    for f in files[::2] if GATES else files:                   # the second is the same mouse as the first
        dp, dm = rnd.sample(range(8), 2); c = await boot(dut); c.half = 68; c.drive(dp, 0); c.drive(dm, 1); got, last = [], [0]
        await c.load(1, P.usb_rx(dp, dm), round(CLK_HZ / 1.5e6), 0, dm, trap=(dp, None, 0)); await c.wr(1, 2); await ns(1000)
        async def host():
            while True:
                n = (await c.rd(0x1D))[0] & 7
                if n: got.extend(U.flip(await c.rd(0x1B, n)))
        h = cocotb.start_soon(host())
        for t, p, m in f["wave"]: await ns(max(t, .1)); c.drive(dp, p); c.drive(dm, m)
        await ns(20000); h.cancel(); heard = [text(b) for b in U.split(got)]
        dut._log.info(f"{f['file']}: {len(heard)} packets")
        assert heard == f["packets"]

@cocotb.test()
async def test_two_protocols_at_once_and_pin_guard(dut):
    c = await boot(dut)
    await c.load(0, P.uart_tx(0), 60, 1); await c.load(1, P.spi(0, 4, 5, 6, 7), 30, 0b10110000)
    await c.wr(1, 3); await ns(500); dev = SpiDevice(c, 0, 4, 5, 6, 7)
    a = [rnd.randrange(256) for _ in range(4)]; b = [rnd.randrange(256) for _ in range(4)]
    g = cocotb.start_soon(uart_get(c, 0, 4, 1000)); await c.send(1, 3); await c.send(0, *a)
    await c.send(1, *b); assert await g == a; await c.recv(1, 4); await ns(3000); assert dev.got == b
    for e in (0, 1):                      # engines get no pins: they must not drive any
        await c.wr(1, 0); await c.wr(0x12 + 8 * e, 0); await c.wr(1, 1 << e); await ns(500)
        assert int(dut.uio_oe.value) == 0, f"engine {e} drove a pin it was not given"

@cocotb.test()
async def test_late_flag(dut):
    c = await boot(dut)
    await c.load(0, assemble("a: @ set 0 t\n nop\n nop\n nop\n nop\n jmp a"), 3, 1); await c.wr(1, 1)
    await ns(1000); assert (await c.rd(2))[0] & 0x10, "impossible timing not reported"

@cocotb.test()
async def test_listen_then_talk_uart(dut):
    for baud in (9600, 115200, 250_000 + rnd.randrange(200_000))[GATES:]:        # on gates 9600 takes half an hour; test_uart_tx has it there
        c = await boot(dut); p = rnd.randrange(8); q = (p + 3) % 8; bit = 1e9 / baud; c.drive(p, 1); await ns(500)
        g = guess(await c.listen(lambda: uart_send(c, p, b"Hello", bit)))[0]; assert bytes(g["data"]) == b"Hello"
        dut._log.info(f"unknown wire -> {g}")
        assert g["protocol"] == "uart" and g["pins"]["rx"] == p and abs(g["period"] * CLK_NS / bit - 1) < .02
        await c.load(0, P.uart_rx(p), g["period"], 0, p); await c.load(1, P.uart_tx(q), g["period"], 1 << q)
        await c.wr(1, 3); await ns(bit); await uart_send(c, p, b"Hi!", bit)
        heard = await c.recv(0, 3); assert bytes(heard) == b"Hi!"
        t = cocotb.start_soon(uart_get(c, q, 3, bit)); await c.send(1, *heard); assert bytes(await t) == b"Hi!"
        c.clock.cancel()

@cocotb.test()
async def test_listen_then_talk_spi(dut):
    for mode in range(4):
        c = await boot(dut); k, o, i, s = rnd.sample(range(8), 4); half = rnd.randrange(300, 1500)
        c.drive(k, mode >> 1); c.drive(o, 0); c.drive(s, 1); await ns(500)
        dev = SpiDevice(c, mode, k, o, i, s)
        g = guess(await c.listen(lambda: spi_talk(c, mode, k, o, s, [0x9F, 0x12, 0xE5], half)))[0]; w = g["pins"]
        dut._log.info(f"unknown wires -> {g}")
        assert g["protocol"] == "spi" and (g["mode"], w["sck"], w["cs"]) == (mode, k, s) and sorted(w["data"]) == sorted((o, i))
        assert g["data"][o] == [0x9F, 0x12, 0xE5]
        for p in (k, o, s): c.drive(p, None)
        dev.got.clear(); dev.t.cancel()
        # which data wire is which cannot be known by listening alone: the user picks
        await c.load(0, P.spi(g["mode"], k, o, i, s), g["half_period"], 1 << k | 1 << o | 1 << s)
        await c.wr(1, 1); await ns(500); dev = SpiDevice(c, mode, k, o, i, s)
        await c.send(0, 1, 0xAB, 0xCD); r = await c.recv(0, 2); await ns(half * 6)
        assert dev.got == [0xAB, 0xCD] and r == [0x3C, 0xAB ^ 0xA5]; dev.t.cancel(); c.clock.cancel()

@cocotb.test()
async def test_listen_then_talk_i2c(dut):
    for khz in (100, 400):
        c = await boot(dut); d, k = rnd.sample(range(8), 2); await ns(500)
        g = guess(await c.listen(lambda: i2c_talk(c, d, k, [0xA0, 0x10, 0x5A], 250_000 / khz)))[0]; w = g["pins"]
        dut._log.info(f"unknown wires -> {g}")
        assert g["protocol"] == "i2c" and (w["sda"], w["scl"]) == (d, k) and g["data"] == [0xA0, 0x10, 0x5A]
        await c.load(0, P.i2c(w["sda"], w["scl"]), CLK_HZ // (khz * 5000), 1 << d | 1 << k); await c.wr(1, 1)
        await ns(500); ee = Eeprom(c, d, k, 0, *((4700, 4000) if khz == 100 else (1300, 600)))
        await eeprom_check(c, 0, ee, 1e6 / khz); ee.t.cancel(); c.clock.cancel()

async def i2c_master(c, sda, scl, addr, wr=(), nrd=0, q=700):
    """Independent I2C controller that waits for clock stretching."""
    od = lambda p, v: c.drive(p, None if v else 0)
    async def clk(v):
        od(sda, v); await ns(q); od(scl, 1); await ns(1)
        while not c.bus(scl): await ns(50)
        await ns(q); r = c.bus(sda); await ns(q); assert c.bus(sda) == r, "SDA moved while SCL high"
        od(scl, 0); await ns(q); return r
    async def byte(b, ack=1):
        v = 0
        for i in range(7, -1, -1): v = v << 1 | await clk(b >> i & 1)
        return v, await clk(ack)
    od(sda, 0); await ns(q); od(scl, 0); await ns(q)
    acks = [(await byte(addr << 1 | bool(nrd)))[1]]; got = []
    if not acks[0]:
        for b in wr: acks.append((await byte(b))[1])
        for i in range(nrd): got.append((await byte(255, i == nrd - 1))[0])
    od(sda, 0); await ns(q); od(scl, 1); await ns(q); od(sda, 1); await ns(4 * q); return acks, got

@cocotb.test()
async def test_pretend_to_be_i2c_device(dut):
    c = await boot(dut); d, k = 2, 5
    await c.load(0, P.i2c_target(d, k), 100, 1 << d | 1 << k, jpin=d, trap=(d, k, 1), match=0x3A << 1)
    await c.wr(1, 1); await ns(500)
    data = [rnd.randrange(256) for _ in range(3)]
    acks, _ = await i2c_master(c, d, k, 0x3A, data); assert acks == [0] * 4, acks
    assert await c.recv(0, 3) == data
    acks, _ = await i2c_master(c, d, k, 0x3B, data); assert acks == [1], "answered someone else's address"
    t = cocotb.start_soon(i2c_master(c, d, k, 0x3A, nrd=3)); await ns(40000); await c.send(0, *data)   # slow host: clock is held
    assert (await t)[1] == data; assert (await c.rd(0x15))[0] == 0, "stray bytes"

@cocotb.test()
async def test_pretend_to_be_spi_device(dut):
    c = await boot(dut); k, o, i, s = 0, 1, 2, 3
    for mode in range(4):
        await c.wr(1, 0); c.drive(k, mode >> 1); c.drive(o, 0); c.drive(s, 1)
        await c.load(1, P.spi_target(mode, k, o, i), 100, 1 << i, jpin=s, trap=(s, None, 0)); await c.wr(1, 2)
        for _ in range(2):
            rep = [rnd.randrange(256) for _ in range(2)]; data = [rnd.randrange(256) for _ in range(2)]; await c.send(1, *rep); bits = []
            async def watch():
                old = c.bus(k); lead = 1 - (mode >> 1)
                while True:
                    await c.edge(k); v = c.bus(k)
                    if (v == lead) == (mode & 1 == 0): bits.append(int(dut.uio_out.value) >> i & 1); assert int(dut.uio_oe.value) >> i & 1
            w = cocotb.start_soon(watch()); await spi_talk(c, mode, k, o, s, data, 250); w.cancel()
            assert await c.recv(1, 2) == data, f"mode {mode}"
            assert bits == [b >> n & 1 for b in rep for n in range(7, -1, -1)], f"mode {mode}: {bits}"
            assert int(dut.uio_oe.value) == 0, "must let go of the wire when not selected"

@cocotb.test()
async def test_ps2_keyboard(dut):
    c = await boot(dut); k, d = 6, 1; c.drive(k, 1); c.drive(d, 1); await ns(500)
    data = [rnd.randrange(256) for _ in range(2)]; h = 40000
    async def keys():
        for b in data:
            for v in [0] + [b >> i & 1 for i in range(8)] + [1 - bin(b).count("1") % 2, 1]:
                c.drive(d, v); await ns(h / 2); c.drive(k, 0); await ns(h); c.drive(k, 1); await ns(h / 2)
            await ns(4 * h)
    g = guess(await c.listen(keys))[0]; dut._log.info(f"unknown wires -> {g}"); assert g["protocol"] == "ps2" and g["data"] == data
    await c.load(0, P.ps2_rx(g["pins"]["clk"], g["pins"]["data"]), 100, 0); await c.wr(1, 1); await keys()
    r = await c.recv(0, 4); assert r[::2] == data and [x >> 7 for x in r[1::2]] == [1 - bin(b).count("1") % 2 for b in data]

@cocotb.test()
async def test_jtag_reads_chip_id(dut):
    """A model of a real chip's JTAG port: reset it, walk to Shift-DR, read its 32-bit ID."""
    c = await boot(dut); tck, tms, tdi, tdo = 0, 1, 2, 3; ID = rnd.getrandbits(32) | 1
    nxt = {"TLR": ("RTI", "TLR"), "RTI": ("RTI", "SDS"), "SDS": ("CDR", "SIS"), "CDR": ("SDR", "E1D"), "SDR": ("SDR", "E1D"),
           "E1D": ("PDR", "UDR"), "PDR": ("PDR", "E2D"), "E2D": ("SDR", "UDR"), "UDR": ("RTI", "SDS"), "SIS": ("TLR", "TLR")}
    st = {"s": "RTI", "sr": 0, "path": []}
    async def tap():
        while True:
            await c.edge(tck); s = st["s"]
            if c.bus(tck):
                if s == "CDR": st["sr"] = ID
                if s == "SDR": st["sr"] = st["sr"] >> 1 | c.bus(tdi) << 31
                st["s"] = nxt[s][c.bus(tms)]; st["path"].append(st["s"])
            elif st["s"] == "SDR": c.drive(tdo, st["sr"] & 1)
    c.drive(tdo, 0); await c.load(0, P.jtag(tck, tms, tdi, tdo), 15, 7); await c.wr(1, 1); t = cocotb.start_soon(tap()); r = []; c.mark()
    # TMS 11111 0 1 0 (reset, idle, select), then one more 0 is needed to capture: send 1111 1010 then 0 via data
    for cmd, b in ((0, 0b01011111), (1, 0)): await c.send(0, cmd, b); r += await c.recv(0)
    assert "TLR" in st["path"] and st["s"] == "SDR", st
    out = []
    for n in range(5): await c.send(0, 2 if n == 4 else 1, 0xFF); out += await c.recv(0)
    v = sum(b << 8 * i for i, b in enumerate(r[1:] + out)); assert (v >> 1) & 0xFFFFFFFF == ID, f"{v>>1:x} vs {ID:x}"
    assert st["s"] == "E1D"; c.note("jtag", dict(tck=0, tms=1, tdi=2, tdo=3), ID); t.cancel()

@cocotb.test()
async def test_noise_filter_and_recording(dut):
    c = await boot(dut); c.drive(0, 1); await ns(500); T = 8680
    async def noisy():
        async def spikes():
            for _ in range(25):
                await ns(rnd.randrange(3000, 9000)); v = c.e & 1; c.drive(0, 1 - v); await ns(rnd.randrange(20, 90))
                if c.e & 1 == 1 - v: c.drive(0, v)
        t = cocotb.start_soon(spikes()); await uart_send(c, 0, b"noise", T); t.cancel()
    cap = await c.listen(noisy, filt=3)
    assert min(w for w, _ in cap.pulses(0)) * CLK_NS > .8 * T, "a spike got through the filter"   # before the guesser cleans up
    g = guess(cap)[0]; dut._log.info(f"noisy wire -> {g}")
    assert g["protocol"] == "uart" and bytes(g["data"]) == b"noise"

@cocotb.test()
async def test_recording_limits_and_unknown(dut):
    """Fill the recording completely with meaningless edges: exact times, exact stop, honest answer."""
    c = await boot(dut); await c.wr(0x20, 0x0F); c.drive(1, 0); c.drive(6, 0); await ns(500); truth = []
    async def junk():
        for _ in range(140): c.drive(1, 1 - (c.e >> 1 & 1)); truth.append(now()); await ns(rnd.randrange(100, 3000))
    cap = await c.listen(junk); assert cap.full and len(cap.edges[1]) == 128
    for (a, _), (b, _), x, y in zip(cap.edges[1], cap.edges[1][1:], truth, truth[1:]): assert abs((b - a) * CLK_NS - (y - x)) < 18
    e = await c.rd(0x42, 2); assert e[0] | e[1] << 8 == 140, "edge counter keeps going after the recording is full"
    assert guess(cap)[0]["protocol"] == "unknown"

@cocotb.test()
async def test_every_jump_condition(dut):
    """Each condition, once true and once false: pin 7 goes high only if the jump is taken."""
    c = await boot(dut)
    async def taken(setup, cond, pin=0, match=0, fifo=(), wait=2000):
        await c.wr(1, 0); c.drive(3, pin)
        await c.load(0, assemble(f"set 7 0\n{setup}\n jmp {cond} yes\n halt\nyes: set 7 1\n halt"), 100, 0x80, 3, match=match)
        await ns(200); await c.wr(1, 1)
        for b in fifo: await c.wr(0x13, b)
        await ns(wait); assert (await c.rd(2))[0] & 1, f"{cond}: did not finish"; return c.bus(7)
    for cond, yes, no in (("x--", ("ldi x 1",), ("ldi x 0",)), ("y--", ("ldi y 1",), ("ldi y 0",)), ("pin", ("", 1), ("", 0)), ("!pin", ("", 0), ("", 1)),
                          ("flag", ("flag",), ("",)), ("rxf", ("push\npush\npush\npush",), ("push\npush\npush",))):
        assert await taken(yes[0], cond, *yes[1:]) == 1, f"{cond} should jump"; assert await taken(no[0], cond, *no[1:]) == 0, f"{cond} should not jump"
    assert await taken("", "txe") == 1; assert await taken("ldi y 99\nz: @ jmp y-- z\npull", "txe", fifo=(1, 2), wait=200000) == 0
    for v, want in ((0x74, 1), (0x75, 1), (0x76, 0), (0xF4, 0)): assert await taken("pull\nmov rx tx", "match", match=0x74, fifo=(v,)) == want
    for v in (0, 1): assert await taken("pull\nmov rx tx", "rx0", fifo=(v,)) == v

@cocotb.test()
async def test_full_buffers_lose_nothing(dut):
    c = await boot(dut); data = [rnd.randrange(256) for _ in range(7)]
    await c.load(1, assemble("a: pull\n mov rx tx\n push\n jmp a"), 100, 0); await c.wr(1, 2)
    for b in data: await c.wr(0x1B, b); await ns(300)      # 4 fill the output, 3 wait their turn
    assert await c.rd(0x1D) == [0x24], "one byte is inside the engine, two are queued"
    for _ in range(3): await c.wr(0x1B, 0xEE)               # room for only two more
    assert await c.recv(1, 9) == data + [0xEE, 0xEE]; assert await c.rd(0x1D) == [0]

@cocotb.test()
async def test_watch_mask_and_quiet_start(dut):
    c = await boot(dut); c.drive(2, 1); c.drive(4, 0); await ns(500); await c.wr(0x20, 1 << 2, 4); await c.wr(1, 0x0C)   # quiet = 1024 clocks = 17 us
    for _ in range(12): c.drive(2, 1 - c.bus(2)); await ns(5000)      # already busy: must not start in the middle
    assert await c.rd(0x23) == [0]; await ns(20000)
    for _ in range(6): c.drive(2, 1 - c.bus(2)); await ns(1000); c.drive(4, 1 - c.bus(4)); await ns(1000)
    assert await c.rd(0x23) == [6], "must record only the watched wire"; assert (await c.rd(0x48))[0] == 6, "but still count the other"

@cocotb.test()
async def test_filter_settings(dut):
    """Each setting must block pulses just shorter than its limit and pass pulses just longer."""
    c = await boot(dut); c.drive(5, 0); await ns(500)
    for sel, n in enumerate((1, 2, 4, 8)):
        async def pulse(clocks):
            for _ in range(6): c.drive(5, 1); await ns(clocks * CLK_NS); c.drive(5, 0); await ns(700)
        async def short(): await pulse(n - 1.2)
        async def long(): await pulse(n + 1.2)
        if n > 1: assert not (await c.listen(short, filt=sel)).edges[5], f"setting {sel} let a short pulse through"
        assert len((await c.listen(long, filt=sel)).edges[5]) == 12, f"setting {sel} lost a real pulse"

# ---------------- protocols added after the layout was finished: programs only, same chip
@cocotb.test()
async def test_swd_reads_debug_port_id(dut):
    """A model of an ARM chip's debug port. It stays silent unless reset and request are exactly right."""
    c = await boot(dut); clk, dio = 5, 2; ID = rnd.getrandbits(32); log = []
    async def target():
        ones, awake, zeros, req = 0, False, 0, None
        while True:
            await c.edge(clk, 1); b = c.bus(dio)
            ones = ones + 1 if b else 0
            if ones >= 50: awake, zeros, req = True, 0, None; continue
            if not awake: continue
            if req is None:
                if b == 0: zeros += 1
                elif zeros >= 2: req = [1]
                continue
            req.append(b)
            if len(req) < 8: continue
            log.append(req)
            good = sum(req[1:5]) % 2 == req[5] and req[6:] == [0, 1] and req[1:5] == [0, 1, 0, 0]   # DP, read, address 0
            if good:
                for v in [1, 0, 0] + [ID >> i & 1 for i in range(32)] + [bin(ID).count("1") & 1]:
                    await c.edge(clk, 1); await ns(15); c.drive(dio, v)
                    assert not int(dut.uio_oe.value) >> dio & 1, "both sides are driving the data wire"
                await c.edge(clk, 1); await ns(15); c.drive(dio, None)
            else: awake = False                      # protocol error: no answer until the next line reset
            req, zeros, ones = None, 0, 0
    shape = {"half": 0}
    async def clock_shape():                         # data must be steady for most of a half clock before it is read
        while True:
            await c.edge(clk, 0); a = now(); await c.edge(clk, 1)
            assert now() - a > .8 * shape["half"] * CLK_NS, f"clock low for only {now() - a} ns"
    t = cocotb.start_soon(target()); u = cocotb.start_soon(clock_shape())
    async def ask(request):
        for b in [0xFF] * 7 + [0]: await c.send(0, 7, 0, b)
        await c.send(0, 7, 0, request)
        out = []
        for n in (4, 8, 8, 8, 8, 2): await c.send(0, n - 1, 1); out.append((await c.recv(0))[0] >> (8 - n))
        return out[0] >> 1, sum(b << 8 * i for i, b in enumerate(out[1:5])), out[5] & 1       # ack, data, parity
    for half in (30, 8):                              # 1 MHz and 3.75 MHz
        shape["half"] = half; await c.wr(1, 0); await c.load(0, P.swd(clk, dio), half, 1 << clk | 1 << dio); await c.wr(1, 1); await ns(300); c.mark()
        assert await ask(0xA5) == (1, ID, bin(ID).count("1") & 1), f"half {half}"
        c.note("swd", dict(swclk=clk, swdio=dio), ID)
        assert (await ask(0x85))[0] == 7, "wrong parity must be ignored"
        assert (await c.rd(2))[0] == 0, "late or halted"
    assert len(log) == 4; t.cancel(); u.cancel()

def crc8(data):
    r = 0
    for b in data:
        for i in range(8): m = (r ^ b >> i) & 1; r = r >> 1 ^ (0x8C if m else 0)
    return r

@cocotb.test()
async def test_onewire_sensor(dut):
    """A model of a 1-Wire chip that checks every pulse width and answers READ ROM with its serial number."""
    c = await boot(dut); d = 7; sn = [0x28] + [rnd.randrange(256) for _ in range(6)]; sn.append(crc8(sn)); st = {"cmd": [], "plug": True}
    async def sensor():
        rx, tx = [], None
        while True:
            await c.edge(d, 0); t = now()
            if tx: c.drive(d, 0 if tx.pop(0) == 0 else None); await ns(30000); c.drive(d, None)     # hold the answer for 30 us
            if not c.bus(d): await c.edge(d, 1)
            low = now() - t
            if low >= 480_000 - 100:
                rx, tx = [], None
                if st["plug"]: await ns(30000); c.drive(d, 0); await ns(100000); c.drive(d, None)
            elif tx is None and st["plug"]:
                assert 1000 <= low <= 15000 or 60000 <= low <= 120000, f"illegal pulse of {low} ns"
                rx.append(int(low <= 15000))
                if len(rx) == 8:
                    st["cmd"].append(sum(b << i for i, b in enumerate(rx))); rx = []
                    if st["cmd"][-1] == 0x33: tx = [b >> i & 1 for b in sn for i in range(8)]
    async def never_push(sig):                       # the wire is shared: the chip may pull low or let go, never drive high
        while True:
            await ValueChange(sig); await ns(1); assert not int(dut.uio_oe.value) & int(dut.uio_out.value) & 1 << d, "chip drives a shared wire high"
    t = cocotb.start_soon(sensor()); u = [cocotb.start_soon(never_push(x)) for x in (dut.uio_oe, dut.uio_out)]; await c.load(1, P.onewire(d), 360, 1 << d); await c.wr(1, 2)
    c.mark(); await c.send(1, 0); assert (await c.recv(1))[0] >> 7 == 0, "device not seen"
    await c.send(1, 1, 0x33); assert await c.recv(1) == [0x33]
    got = []
    for _ in range(8): await c.send(1, 1, 0xFF); got += await c.recv(1)
    assert got == sn and crc8(got) == 0, got
    assert st["cmd"] == [0x33] and (await c.rd(2))[0] == 0
    c.note("onewire", dict(owr=d), sn)
    st["plug"] = False; await c.send(1, 0); assert (await c.recv(1))[0] >> 7 == 1, "nobody is there"; t.cancel(); [x.cancel() for x in u]

@cocotb.test()
async def test_can_bus(dut):
    """Two CAN nodes on one bus, clocks 0.4% apart. The other node is written independently of can_frame.py."""
    import can_frame
    c = await boot(dut); c.half = 70; tx, rx = 2, 6; node = {"v": 1}; got = []
    async def transceiver():                          # bus is low if anyone pulls low
        while True: c.drive(rx, c.bus(tx) & node["v"]); await ValueChange(dut.uio_in)
    def crc(bits):                                    # long division, on purpose not the chip-side code
        b = bits + [0] * 15
        for i in range(len(bits)):
            if b[i]:
                for j, p in enumerate((1, 1, 0, 0, 0, 1, 0, 1, 1, 0, 0, 1, 1, 0, 0, 1)): b[i + j] ^= p
        return b[-15:]
    def level(v): node["v"] = v; c.drive(rx, c.bus(tx) & v)
    async def other_sends(ident, data, bit, spoil=None):
        f = [int(x) for x in f"0{ident:011b}000{len(data):04b}" + "".join(f"{b:08b}" for b in data)]; f += crc(f)
        s = "".join(map(str, f)); out, i = "", 0
        while i < len(s):
            out += s[i]; i += 1
            if len(out) >= 5 and out[-5:] in ("00000", "11111"): out += "10"[int(out[-1])]
        if spoil is not None: out = out[:spoil] + "10"[int(out[spoil])] + out[spoil + 1:]
        for v in out + "1" * 13: level(int(v)); await ns(bit)
        return len(out)
    async def other_listens(bit):
        while c.bus(rx): await c.edge(rx, 0)
        await ns(bit / 2); raw, run, last = [0], 1, 0
        while len(raw) < 34 + 8 * (int("".join(map(str, raw[15:19])), 2) if len(raw) >= 19 else 0) or run == 5:
            for _ in range(20):                       # follow edges, as real nodes do
                await ns(bit / 20)
                if c.bus(rx) != last and _ < 10: await ns(bit / 2); break
            v = c.bus(rx)
            if run == 5: assert v != last, "missing stuff bit"; last, run = v, 1; continue
            run = run + 1 if v == last else 1; last = v; raw.append(v)
        assert crc(raw[:-15]) == raw[-15:], "bad CRC on the wire"
        await ns(bit); assert c.bus(rx) == 1; await ns(bit / 2); level(0); await ns(bit); level(1)       # acknowledge
        got.append((int("".join(map(str, raw[1:12])), 2), [int("".join(map(str, raw[k:k + 8])), 2) for k in range(19, len(raw) - 15, 8)]))
    c.drive(rx, 1); wire = cocotb.start_soon(transceiver())
    async def hear(bit):
        raw = []
        async def drain():
            while True: raw.extend(await c.recv(1))
        await c.wr(1, 0); await c.wr(1, 3); await ns(4 * bit); return raw, cocotb.start_soon(drain())
    for khz in (125, 500):
        bit = 1e6 / khz; per = round(CLK_HZ / (khz * 1000))
        await c.wr(1, 0); await c.load(0, P.can_tx(tx), per, 1 << tx); await c.load(1, P.can_rx(rx), per, 0, trap=(rx, None, 0))
        for data in ([], [0] * 8, [0xFF] * 8, [rnd.randrange(256) for _ in range(5)]):
            ident = rnd.randrange(0x7F0)
            raw, d = await hear(bit); await other_sends(ident, data, bit * rnd.choice((.996, 1.004))); await ns(12 * bit); d.cancel(); await ns(3000)
            assert can_frame.decode(raw) == dict(id=ident, data=data, acked=False), f"{khz} kHz: {raw}"
        raw, d = await hear(bit); await other_sends(0x123, [1, 2, 3], bit, spoil=30); await ns(12 * bit); d.cancel(); await ns(3000)
        assert can_frame.decode(raw) is None, "damaged frame accepted"
        # now the chip sends, the other node checks and acknowledges, and engine 1 watches it happen
        await c.wr(1, 0); await c.wr(1, 3); await ns(4 * bit); w = cocotb.start_soon(other_listens(bit * 1.004)); data = [0, 0xFF, rnd.randrange(256)]; raw = []; c.mark()
        for b in can_frame.encode(0x2A5, data):
            await c.send(0, b)
            if (await c.rd(0x1D))[0] & 7: raw += await c.recv(1)
        for _ in range(60):
            if (await c.rd(0x1D))[0] & 7: raw += await c.recv(1)
            await ns(bit / 3)
        await w; assert got.pop() == (0x2A5, data); assert can_frame.decode(raw) == dict(id=0x2A5, data=data, acked=True), raw
        assert (await c.rd(2))[0] & 0x10 == 0, "sender missed a bit slot"
        c.note("can", dict(can_rx=rx), dict(id=0x2A5, data=data), nominal_bitrate=khz * 1000)
    wire.cancel()

@cocotb.test(skip=GATES)       # tests a program, not the chip, and the official run has little time left
async def test_can_acknowledge(dut):
    """A CAN node alone on its bus needs somebody to acknowledge its frames. The chip does, in the right bit and nowhere else.
    The node reads the wire back in every bit, as real ones do, and stops the test if anyone disturbs it."""
    import can_frame
    c = await boot(dut); c.half = 70; tx, rx = rnd.sample(range(8), 2); node = {"v": 1}; c.drive(rx, 1)
    async def transceiver():                          # the chip's low level reaches the wire, and its own ear, 150 ns later
        while True: await ValueChange(dut.uio_in); await ns(150); c.drive(rx, c.bus(tx) & node["v"])
    wire = cocotb.start_soon(transceiver())
    def level(v): node["v"] = v; c.drive(rx, c.bus(tx) & v)
    def frame(ident, data, long, fd=0, ask=0):              # ask = a remote frame: that many bytes wanted, none sent
        head = f"0{ident >> 18:011b}11{ident & 0x3FFFF:018b}{int(ask > 0)}{fd}0" if long else f"0{ident:011b}{int(ask > 0)}0{fd}"
        f = head + f"{ask or len(data):04b}" + "".join(f"{b:08b}" for b in data); r = int(f + "0" * 15, 2)
        for i in range(len(f) + 14, 14, -1):
            if r >> i & 1: r ^= 0b1100010110011001 << i - 15
        out = ""
        for x in f + f"{r:015b}":
            out += x
            if out[-5:] in ("00000", "11111"): out += "10"[int(x)]
        return out
    async def say(bits, bit, stop=None):
        """Send one frame with its delimiter, acknowledge bit and end. -> was it acknowledged?"""
        ack = len(bits) + 1; end = bits + "1" * 10
        if stop: end = bits[:stop] + "000000" + "1" * 8                       # something is wrong: six low bits tell everybody
        for i, v in enumerate(end + "111"):
            level(int(v)); await ns(bit * .8); seen = c.bus(rx); await ns(bit * .2)
            if i == ack and not stop: heard = not seen
            else: assert seen == int(v) and c.bus(tx), f"bit {i} of {len(end)} was disturbed"
        return not stop and heard
    def pick(): long = rnd.random() < .5; return rnd.choice((0, rnd.randrange(1 << 29))) if long else rnd.choice((0, 0x7EF, rnd.randrange(0x7F0))), [rnd.choice((0, 255, rnd.randrange(256))) for _ in range(rnd.randrange(9))], long
    for khz, count in ((125, 3), (500, 24)):
        bit = 1e6 / khz * rnd.choice((.996, 1.004)); per = round(CLK_HZ / (khz * 1000)); prog = P.can_ack(rx, tx)
        await c.wr(1, 0); await c.load(0, prog, per, 1 << tx, rx, (rx, tx, 1)); await c.load(1, P.can_rx(rx), per, 0, trap=(rx, None, 0))
        assert not await say(frame(0x123, [1, 2], 0), bit), "acknowledged with the program switched off"
        for k in range(count // 2):
            await c.wr(1, 0); first = cocotb.start_soon(say(frame(rnd.randrange(0x7F0), [rnd.randrange(256) for _ in range(8)], 0), bit)); await ns(bit * rnd.uniform(5, 40)); await c.wr(1, 1)
            assert not await first, "it joined in the middle of a frame"        # and disturbed nothing, or say() would have failed
        todo = [(0, [], False), (0x1FFFFFFF ^ 0x3F << 22, [255] * 8, True)] + [pick() for _ in range(count)]
        for ident, data, long in todo:
            f = frame(ident, data, long)
            if rnd.random() < .3: await say(f, bit, stop=rnd.randrange(14, len(f)))       # the frame breaks off and is sent again
            if ident == 0: await say(f, bit, stop=len(f))                                # low where the wire must be high: no frame
            assert await say(f, bit), f"not acknowledged: {ident:X} {data} at {khz} kbit/s"
        assert not await say(frame(0x155, [], rnd.random() < .5, ask=4), bit), "remote frames are not supported"
        # the other engine reads the frame meanwhile
        ident, data = rnd.randrange(0x7F0), [rnd.randrange(256) for _ in range(6)]; raw = []
        await c.wr(1, 3); await ns(12 * bit); await say(frame(1, [], 0), bit)            # engine 0 keeps running
        await c.wr(1, 1); await c.wr(1, 3); await ns(4 * bit); c.mark()
        async def drain():
            while True: raw.extend(await c.recv(1))
        d = cocotb.start_soon(drain()); assert await say(frame(ident, data, 0), bit); await ns(8 * bit); d.cancel(); c.pin(0, 0); c.pin(1, 1); await ns(3000)
        assert can_frame.decode(raw) == dict(id=ident, data=data, acked=True), raw
        c.note("can", dict(can_rx=rx), dict(id=ident, data=data, acked=True), nominal_bitrate=khz * 1000)
        assert (await c.rd(2))[0] == 0, "late, stopped or flagged"
        # CAN FD would confuse it: it must stop, say so and leave the wire alone
        for long in (0, 1):
            await c.wr(1, 0); await c.wr(1, 1); await ns(12 * bit); await say(frame(3, [], 0), bit)
            assert not await say(frame(0x155, [7] * 8, long, fd=1), bit) and (await c.rd(2))[0] == 0b101
    wire.cancel()

@cocotb.test()
async def test_listen_then_talk_can(dut):
    """Traffic on an unknown wire: name it, read it, then join the bus at the speed found."""
    import can_frame
    def frame(ident, data):
        f = [int(x) for x in f"0{ident:011b}000{len(data):04b}" + "".join(f"{b:08b}" for b in data)]; b = f + [0] * 15
        for i in range(len(f)):
            if b[i]: b[i:i + 16] = [x ^ int(y) for x, y in zip(b[i:i + 16], "1100010110011001")]
        out = ""
        for x in f + b[-15:]:
            out += str(x)
            if out[-5:] in ("00000", "11111"): out += "10"[x]
        return out + "101" + "1" * 10                       # delimiter, somebody acknowledges, end of frame
    for khz in (125, 250, 500):
        c = await boot(dut); c.half = 70; p = rnd.randrange(8); bit = 1e6 / khz * rnd.choice((.996, 1.004)); c.drive(p, 1); await ns(500)
        async def sends(ident, data):
            for v in frame(ident, data): c.drive(p, int(v)); await ns(bit)
        a, b = [(rnd.randrange(0x7F0), [rnd.randrange(256) for _ in range(rnd.randrange(1, 9))]) for _ in range(2)]
        g = guess(await c.listen(lambda: sends(*a)))[0]; dut._log.info(f"unknown wire -> {g}")
        assert g["protocol"] == "can" and g["pins"] == {"bus": p} and g["data"] == [dict(id=a[0], data=a[1], acked=True)]
        assert abs(g["period"] * CLK_NS / bit - 1) < .005
        await c.load(1, P.can_rx(p), g["period"], 0, trap=(p, None, 0)); await c.wr(1, 2); await ns(4 * bit); raw = []
        async def drain():
            while True: raw.extend(await c.recv(1))
        d = cocotb.start_soon(drain()); await sends(*b); await ns(12 * bit); d.cancel(); await ns(3000)
        assert can_frame.decode(raw) == dict(id=b[0], data=b[1], acked=True), raw; c.clock.cancel()

@cocotb.test()
async def test_listen_then_talk_onewire(dut):
    c = await boot(dut); p = rnd.randrange(8); await ns(500); data = [0xCC, 0x44, rnd.randrange(256)]
    async def low(us, then): c.drive(p, 0); await ns(us * 1000); c.drive(p, None); await ns(then * 1000)
    async def traffic():                                    # somebody else's controller and device
        await low(500, 30); await low(110, 370)
        for b in data:
            for i in range(8): await low(*((6, 64) if b >> i & 1 else (60, 10)))
    g = guess(await c.listen(traffic))[0]; dut._log.info(f"unknown wire -> {g}")
    assert g["protocol"] == "onewire" and g["pins"] == {"data": p} and g["data"] == [dict(command="skip serial", bytes=data)]
    lows = []
    async def device():
        while True:
            await c.edge(p, 0); t = now(); await c.edge(p, 1); w = now() - t; lows.append(w)
            if w > 400_000: await ns(30000); c.drive(p, 0); await ns(100000); c.drive(p, None); await ns(100)
    t = cocotb.start_soon(device()); await c.load(0, P.onewire(g["pins"]["data"]), 360, 1 << p); await c.wr(1, 1)
    await c.send(0, 0); assert (await c.recv(0))[0] >> 7 == 0, "device not seen"
    await c.send(0, 1, 0xCC); assert await c.recv(0) == [0xCC]
    assert [int(w < 15000) for w in lows[1:] if w < 200_000][-8:] == [0xCC >> i & 1 for i in range(8)]; t.cancel()

@cocotb.test()
async def test_listen_then_talk_swd(dut):
    """Watch somebody else's debug probe, work out the wires and speed, then send the same request."""
    c = await boot(dut); clk, dio = rnd.sample(range(8), 2); h = rnd.randrange(200, 900); ID = rnd.getrandbits(32); d = 0.2 * h
    c.drive(clk, 0); c.drive(dio, 0); await ns(500); par = bin(ID).count("1") & 1; answer = [1, 0, 0] + [ID >> i & 1 for i in range(32)] + [par]
    async def probe():
        async def tick(host=None, chip=None):
            c.drive(clk, 0); await ns(d)
            if host is not None: c.drive(dio, host)
            await ns(h - d); c.drive(clk, 1); await ns(d)
            if chip is not None: c.drive(dio, chip)
            await ns(h - d)
        for b in (0, 0, 1, 0, 1, 0, 0, 1, 0, 1): await tick(host=b)
        for b in answer: await tick(chip=b)
        await tick(chip=0); await tick(); c.drive(clk, 0); await ns(h)
    g = guess(await c.listen(probe))[0]; dut._log.info(f"unknown wires -> {g}")
    assert g["protocol"] == "swd" and g["pins"] == dict(clk=clk, dio=dio)
    assert g["data"] == [dict(port="DP", read=True, address=0, ack="ok", data=ID)] and abs(g["half_period"] * CLK_NS / h - 1) < .06
    c.drive(clk, None); c.drive(dio, None); got = []
    async def target():                                      # answers only the request it was asked before
        for _ in range(8): await c.edge(clk, 1); got.append(c.bus(dio))
        for b in answer: await c.edge(clk, 1); await ns(15); c.drive(dio, b)
        await c.edge(clk, 1); await ns(15); c.drive(dio, None)
    await c.load(0, P.swd(g["pins"]["clk"], g["pins"]["dio"]), g["half_period"], 1 << clk | 1 << dio); await c.wr(1, 1); await ns(4 * h)
    t = cocotb.start_soon(target()); await c.send(0, 7, 0, 0xA5); out = []
    for n in (4, 8, 8, 8, 8, 2): await c.send(0, n - 1, 1); out.append((await c.recv(0))[0] >> (8 - n))
    assert got == [0xA5 >> i & 1 for i in range(8)], got
    assert (out[0] >> 1, sum(b << 8 * i for i, b in enumerate(out[1:5])), out[5] & 1) == (1, ID, par); t.cancel()

class JtagPort:
    """A chip's debug port, written from the standard's state diagram: a 4-bit instruction register and a 32-bit ID.
    TDO is driven only while shifting. After that a weak pull-up needs more than a clock to bring it back high, as on one real board."""
    GO = {"TLR": ("RTI", "TLR"), "RTI": ("RTI", "SelDR"), "SelDR": ("CapDR", "SelIR"), "SelIR": ("CapIR", "TLR"),
          **{a + r: (b + r, d + r) for r in ("DR", "IR") for a, b, d in (("Cap", "Sh", "E1"), ("Sh", "Sh", "E1"), ("E1", "Pau", "Upd"), ("Pau", "Pau", "E2"), ("E2", "Sh", "Upd"))},
          "UpdDR": ("RTI", "SelDR"), "UpdIR": ("RTI", "SelDR")}
    def __init__(s, c, tck, tms, tdi, tdo, ID, lag):
        s.c, s.w, s.ID, s.lag, s.at, s.ir, s.sr, s.n = c, (tck, tms, tdi, tdo), ID, lag, "RTI", 0b1110, 0, 1; c.drive(tdo, 1); s.t = cocotb.start_soon(s.run())
    async def run(s):
        c = s.c; tck, tms, tdi, tdo = s.w
        while True:
            await c.edge(tck)
            if c.bus(tck):
                if s.at == "CapIR": s.sr, s.n = 0b0001, 4
                if s.at == "CapDR": s.sr, s.n = (s.ID, 32) if s.ir == 0b1110 else (0, 1)         # any other instruction: bypass
                if s.at in ("ShIR", "ShDR"): s.sr = s.sr >> 1 | c.bus(tdi) << s.n - 1
                s.at = s.GO[s.at][c.bus(tms)]
                if s.at == "UpdIR": s.ir = s.sr
                if s.at == "TLR": s.ir = 0b1110
            elif s.at in ("ShIR", "ShDR"): await ns(s.lag); c.drive(tdo, s.sr & 1)
            elif s.at in ("E1IR", "E1DR"): cocotb.start_soon(s.drift())
    async def drift(s):
        await ns(9 * s.lag)
        if s.at[:2] != "Sh": s.c.drive(s.w[3], 1)

@cocotb.test()
async def test_listen_then_talk_jtag(dut):
    """Watch somebody else's probe read a chip's ID, name all four wires, then read the ID with Parrot's own JTAG program."""
    c = await boot(dut); tck, tms, tdi, tdo = rnd.sample(range(8), 4); h = rnd.randrange(150, 600); ID = rnd.getrandbits(32) & ~0xFE | 0x77; chip = JtagPort(c, tck, tms, tdi, tdo, ID, .3 * h)
    async def clock(m, d=None):
        c.drive(tck, 0); await ns(.1 * h); c.drive(tms, m)
        if d is not None: c.drive(tdi, d)
        await ns(.9 * h); c.drive(tck, 1); await ns(h)
    async def scan(path, bits):
        for m in path: await clock(m)
        for k, b in enumerate(bits): await clock(int(k == len(bits) - 1), b)
        for m in (1, 0): await clock(m)
        c.drive(tck, 0); await ns(h)
    for p in (tck, tms, tdi): c.drive(p, 0)
    await ns(500); word = [rnd.randrange(2) for _ in range(14)] + [0, 1]
    first = await c.listen(lambda: scan([1] * 6 + [0, 1, 0, 0], [1] * 8 + [0] * 24))
    async def second():                                      # choose bypass, then push 16 bits through it, twice
        for _ in range(2): await scan([1, 1, 0, 0], [1] * 4); await scan([1, 0, 0], word)
    second = await c.listen(second); g = guess(first, second); dut._log.info(f"unknown wires -> {g}"); g = g[0]
    assert g["protocol"] == "jtag" and g["pins"] == dict(tck=tck, tms=tms, tdi=tdi, tdo=tdo) and abs(g["half_period"] * CLK_NS / h - 1) < .06
    assert guess(first)[0]["ids"] == [ID] and guess(first)[0]["data"] == [dict(register="DR", bits=32, tdo=ID, tdi=0xFF)]
    whole = sum(b << i for i, b in enumerate(word)); assert guess(second)[0]["data"][:2] == [dict(register="IR", bits=4, tdo=1, tdi=15), dict(register="DR", bits=16, tdo=whole << 1 & 65535, tdi=whole)]
    for p in (tck, tms, tdi): c.drive(p, None)               # the other probe is unplugged; Parrot takes its place
    w = g["pins"]; await c.load(0, P.jtag(w["tck"], w["tms"], w["tdi"], w["tdo"]), g["half_period"], 1 << tck | 1 << tms | 1 << tdi); await c.wr(1, 1); r = []
    for cmd, b in ((0, 0b01011111), (1, 0), (1, 0), (1, 0), (1, 0), (2, 0)): await c.send(0, cmd, b); r += await c.recv(0)
    assert sum(b << 8 * i for i, b in enumerate(r[1:])) >> 1 & 0xFFFFFFFF == ID, r; chip.t.cancel()
    # The closest lookalike: reading an SPI memory without seeing its select wire. These are the bits of a real one (sigrok project, Fidelix
    # FM25Q32), which the first version of the JTAG rules got wrong. The second read has a command that walks through whole scans.
    for ask, answer in ((0x03001000, "110100100000100000000000010001"), (0x0B26E000, "001001111100011001000000011111")):
        c.drive(tdo, None); c.drive(tms, None); c.drive(tdi, None); k, o, i = rnd.sample(range(8), 3); bits = f"{ask:032b}" + "0" * len(answer); back = "1" * 32 + answer
        c.drive(tck, None); c.drive(k, 0); c.drive(o, 0); c.drive(i, 1); await ns(500)
        async def read():
            for a, b in zip(bits, back): c.drive(o, int(a)); c.drive(i, int(b)); await ns(h); c.drive(k, 1); await ns(h); c.drive(k, 0)
        g = guess(await c.listen(read)); dut._log.info(f"SPI memory -> {g}"); assert [x["protocol"] for x in g] == ["spi"] and g[0]["pins"]["sck"] == k
        for p in (k, o, i): c.drive(p, None)

class Player:
    """Somebody else's music player: three I2S wires that never rest. The clock's low half carries every change."""
    def __init__(s, c, pins, h, sizes, sound):
        s.c, s.pins, s.h, s.sizes, s.sound, s.at, s.said = c, pins, h, sizes, sound, 0, []; s.t = cocotb.start_soon(s.run())
    async def run(s):
        c = s.c; sck, ws, sd = s.pins; carry = n = 0
        for p in s.pins: c.drive(p, 0)
        while True:
            side = n & 1; size = s.sizes[side]; v = s.sound(n); bits = [carry] + [v >> 15 - i & 1 if i < 16 else 0 for i in range(size)]      # one clock late, then padding
            for s.at, b in enumerate(bits[:size]):
                c.drive(sck, 0); await ns(.2 * s.h); c.drive(sd, b)
                if not s.at: c.drive(ws, side)
                await ns(.8 * s.h); c.drive(sck, 1); await ns(s.h)
            carry = bits[size]; n += 1; s.said.append(("right" if side else "left", v << size - 16))
    def stop(s):
        s.t.cancel(); [s.c.drive(p, None) for p in s.pins]

@cocotb.test()
async def test_listen_then_talk_i2s(dut):
    """Overhear a music player, name its three wires, then unplug it and play sound with Parrot."""
    c = await boot(dut); tone = [0x5555 ^ 1 << rnd.randrange(16) ^ 1 << rnd.randrange(16) for _ in range(64)]; pins = rnd.sample(range(8), 3); names = dict(zip(("sck", "ws", "sd"), pins)); h = 1e9 / 128 / rnd.choice([32000, 44100, 48000])
    # Words of 32 clocks: starting just after a swap, a full recording shows only one more. The host has to look again, with fewer wires.
    p = Player(c, pins, h, (32, 32), lambda n: tone[n % 64]); have, asked = {}, []
    class Ask(Exception): pass
    def record(mask, slow):
        if (mask, slow) not in have: raise Ask(mask, slow)
        return [Capture(*x) for x in have[mask, slow]]
    async def wait():
        if not asked:
            while p.at != 26: await ns(h)
            await c.wr(1, 0x0C)                              # start again: the write takes about ten sound clocks
        await ns(150 * h)
    while True:
        try: g = investigate(record); break
        except Ask as a:                                     # the guesser wants a recording: let the chip make it, then think again
            mask, slow = a.args; assert slow == 1; r = await c.listen(wait, wires=mask); have[mask, slow] = [(r.level0, r.log, CLK_HZ)]; asked.append(mask)
    dut._log.info(f"unknown wires -> {g} after recordings {asked}")
    first = Capture(*have[255, 1][0]); assert len(first.edges[pins[1]]) == 1 and guess(first)[0]["protocol"] == "spi", "this recording was meant to be too short"
    assert len(g) == 1 and g[0]["protocol"] == "i2s" and g[0]["pins"] == names and g[0]["word"] == 32 and abs(g[0]["rate"] * 128 * h / 1e9 - 1) < .005, g
    p.stop()
    # Words of 16 clocks: one recording is enough, and every whole sample in it must be read correctly.
    await ns(500); p = Player(c, pins, 2 * h, (16, 16), lambda n: tone[n % 64]); await ns(70 * h); r = await c.listen(lambda: ns(300 * h)); g = guess(r)[0]; p.stop()
    assert g["protocol"] == "i2s" and g["pins"] == names and g["word"] == 16 and len(g["data"]) >= 2, g
    assert any(p.said[i:i + len(g["data"])] == g["data"] for i in range(len(p.said))), (g["data"], p.said)
    # Sides of 16 and 20 clocks are no sound format, whatever else they are.
    await ns(500); p = Player(c, pins, h, (16, 20), lambda n: 1); await ns(70 * h); r = await c.listen(lambda: ns(300 * h)); p.stop(); assert "i2s" not in [x["protocol"] for x in guess(r)]
    # Parrot takes the player's place, on the wires and at the speed it worked out.
    w = g["pins"]; sound = [rnd.randrange(65536) for _ in range(6)]; todo = [b for v in sound for b in (v >> 8, v & 255)]; rises = []
    await c.wr(1, 0); await c.load(0, P.i2s(w["sck"], w["ws"], w["sd"]), g["half_period"], sum(1 << q for q in pins)); await c.wr(1, 1)
    async def ear():
        while True:
            await c.edge(pins[0])
            if c.bus(pins[0]): rises.append((c.bus(pins[1]), c.bus(pins[2])))
    t = cocotb.start_soon(ear()); await c.send(0, *todo); await ns(80 * 2 * 2 * h); t.cancel()
    swaps = [i for i in range(1, len(rises)) if rises[i][0] != rises[i - 1][0]]; assert [b - a for a, b in zip(swaps, swaps[1:])][:5] == [16] * 5, swaps
    heard = [sum(rises[i + 1 + j][1] << 15 - j for j in range(16)) for i in swaps if i + 17 <= len(rises)]; assert heard[:6] == sound or heard[:5] == sound[1:], (heard, sound)

@cocotb.test()
async def test_can_reader_rejects_any_flipped_bit(dut):
    """Host tool only: flip each bit of a frame in turn, stuff bits included. None may be accepted."""
    import can_frame
    for data in ([], [0] * 8, [0xFF] * 4, [rnd.randrange(256) for _ in range(5)]):
        good = can_frame.encode(0x123, data); wire = "".join(f"{b:08b}" for b in good)
        assert can_frame.decode(good) == dict(id=0x123, data=data, acked=False)
        for i in range(len(wire.rstrip("1"))):
            bad = wire[:i] + "10"[int(wire[i])] + wire[i + 1:]
            assert can_frame.decode([int(bad[k:k + 8], 2) for k in range(0, len(bad), 8)]) is None, f"flipped bit {i} accepted"

def can_bits(ident, data, long=False):
    """One frame as the standard has it, from the start bit to the checksum, stuff bits included. Written apart from tools/can_frame.py."""
    f = (f"0{ident >> 18:011b}11{ident & 0x3FFFF:018b}000" if long else f"0{ident:011b}000") + f"{len(data):04b}" + "".join(f"{b:08b}" for b in data)
    r, out = int(f + "0" * 15, 2), ""
    for i in range(len(f) + 14, 14, -1):
        if r >> i & 1: r ^= 0b1100010110011001 << i - 15
    for x in f + f"{r:015b}":
        out += x
        if out[-5:] in ("00000", "11111"): out += "10"[int(x)]
    return out

class CanWire:
    """Low if anyone pulls low. The chip sits behind a transceiver that needs some time in each direction."""
    def __init__(s, c, tx, rx, delay): s.c, s.tx, s.rx, s.delay, s.nodes, s.chip, s.level = c, tx, rx, delay, [], 1, 1; c.drive(rx, 1); s.t = cocotb.start_soon(s.ear())
    def update(s):
        new = int(s.chip and all(n.v for n in s.nodes))
        if new != s.level: s.level = new; cocotb.start_soon(s.later(new))
    async def later(s, v): await ns(s.delay); s.c.drive(s.rx, v)
    async def ear(s):
        while True: await s.c.edge(s.tx); cocotb.start_soon(s.hear(s.c.bus(s.tx)))
    async def hear(s, v): await ns(s.delay); s.chip = v; s.update()

class CanNode:
    """A whole CAN node that wants to send the frames in todo. Like a real controller it cuts each bit into 20 steps, follows the edges of
    others, waits for 11 quiet bits, gives way to a lower identifier and tries again, and checks and acknowledges what others send."""
    def __init__(s, wire, bit): s.w, s.step, s.todo, s.log, s.lost, s.v = wire, bit / 20, [], [], 0, 1; wire.nodes.append(s); s.t = cocotb.start_soon(s.run())
    async def one(s, v):
        s.v = v; s.w.update(); k, seen, old = 0, None, s.w.level
        while k < 20:
            await ns(s.step); k += 1; new = s.w.level
            if old and not new and v: k = max(0, k - 3) if k <= 15 else min(20, k + 3)
            if k >= 15 and seen is None: seen = new
            old = new
        return seen
    async def run(s):
        while True:
            quiet = 0
            while quiet < 11: quiet = quiet + 1 if await s.one(1) else 0
            while s.w.level and not s.todo: await ns(s.step)
            mine = can_bits(*s.todo[0]) if s.todo else None; raw, bits, run, need = "", "", 0, 19
            while len(bits) < need or run == 5:
                v = int(mine[len(raw)]) if mine else 1; x = await s.one(v); raw += str(x)
                if mine and x != v:
                    assert v and len(bits) <= (32 if bits[12:14] == "11" else 12), f"bit {len(raw)} of a frame was disturbed: {raw}"
                    mine = None; s.lost += 1                # a more important frame: only listen from here on
                if run == 5: assert raw[-1] != raw[-2], f"six equal bits: {raw}"; run = 1; continue
                run = run + 1 if raw[-1] == raw[-2:-1] else 1; bits += str(x)
                if len(bits) == 19 and bits[13] == "1": need = 39
                elif len(bits) == need and need < 40 and len(bits) in (19, 39) and not (need == 19 and bits[13] == "1"): need += 15 + 8 * int(bits[-4:], 2)
            r = int(bits, 2)
            for i in range(len(bits) - 1, 14, -1):
                if r >> i & 1: r ^= 0b1100010110011001 << i - 15
            assert r == 0 and await s.one(1), "damaged frame"
            assert not await s.one(1 if mine else 0), "nobody acknowledged"
            long = bits[13] == "1"; h = 39 if long else 19
            s.log.append((int(bits[1:12] + bits[14:32] if long else bits[1:12], 2), [int(bits[k:k + 8], 2) for k in range(h, len(bits) - 15, 8)], long))
            if mine: s.todo.pop(0)

@cocotb.test(skip=GATES)       # tests a program, not the chip, and the official run has little time left
async def test_can_shared_bus(dut):
    """Three nodes want the bus at once: the chip and two models. The most important frame must go first, unharmed, and the others try again."""
    import can_frame
    c = await boot(dut); c.half = 70
    for khz, count in ((125, 1), (500, 5), (1000, 5)):
        tx, rx = rnd.sample(range(8), 2); bit = 1e6 / khz; per = CLK_HZ // (5000 * khz); dut.ext_oe.value = c.oe = 0
        await c.wr(1, 0); await c.load(0, P.can_share(rx, tx), per, 1 << tx, rx); await c.load(1, P.can_rx(rx), 5 * per, 0, trap=(rx, None, 0))
        wire = CanWire(c, tx, rx, rnd.uniform(20, 100)); nodes = [CanNode(wire, bit * k) for k in rnd.sample((.996, 1, 1.004), 2)]
        family = rnd.randrange(0x10, 0x7E0) & 0x7F0; used = set()     # identifiers that differ late, short and long ones mixed
        def pick(top=None):
            while True:
                long = rnd.random() < .4; i = family + rnd.randrange(16) if top is None else top
                f = (i << 18 | rnd.choice((0, 0x3FFFF, rnd.randrange(1 << 18))) if long else i, [rnd.choice((0, 255, rnd.randrange(256))) for _ in range(rnd.randrange(9))], long)
                if f[::2] not in used: used.add(f[::2]); return f
        ours = [next(f for f in iter(pick, None) if len(f[1]) > 3 and not f[2])] + [pick() for _ in range(count - 1)] + [pick(1)]; theirs = [[pick(0)] + [pick() for _ in range(count)], [pick() for _ in range(count + 1)]]
        for f in ours:
            n, k, *b = can_frame.share(*f); b = "".join(f"{x:08b}" for x in b); assert b[:k + 1] + b[8:] == can_bits(*f) + "1" and n == len(b) // 8 - 1
        # what the standard says must happen: every time the wire is free, the lowest identifier of those waiting
        line = [list(theirs[0]), list(theirs[1]), list(ours)]; want, gave_way, first = [], 0, True
        while any(line):
            k = min((k for k in range(3) if line[k]), key=lambda k: can_bits(*line[k][0])); gave_way += k < 2 and bool(line[2]) and not first
            want.append(line[k].pop(0)); first = False
        for n, t in zip(nodes, theirs): n.todo += t
        raw, at, lost, done, heard, noted = [], 0, 0, 0, 0, khz > 500; todo = [can_frame.share(*f) for f in ours]; queue = lambda: [b for f in todo[done:] for b in f]
        await c.wr(1, 2)
        while wire.level: await ns(bit)
        await c.wr(1, 3)                                        # the first frame is already on its way
        while len(nodes[0].log) < len(want) or done < len(ours):
            if c.d.uo_out.value[2]:                             # halted: we gave way. Start again with the same frame
                assert (await c.rd(2))[0] & 0x35 == 0x05, "late, or stopped without the flag"
                lost += 1; at = 0; await c.wr(1, 2); await c.wr(1, 3)
            n = (await c.rd(0x15))[0]
            if n & 7: assert not (await c.rd(0x13))[0] & 1, "not acknowledged"; at -= len(todo[done]); done += 1
            if more := queue()[at:at + 4 - (n >> 4)]: await c.wr(0x13, *more); at += len(more)
            if n := (await c.rd(0x1D))[0] & 7: raw += await c.rd(0x1B, n)
            if len(nodes[0].log) > heard:
                f = want[heard]; heard += 1
                if f in ours and not f[2] and not noted: noted = True; await ns(3 * bit); c.note("can", dict(can_rx=rx), dict(id=f[0], data=f[1], acked=True), nominal_bitrate=khz * 1000)
                c.mark()
        for _ in range(8): raw += await c.recv(1)
        assert nodes[0].log == nodes[1].log == want, f"{khz} kbit/s, order on the wire: {nodes[0].log}, should be {want}"
        assert lost == gave_way, f"gave way {lost} times, should be {gave_way}"
        # the second engine heard all of it, our own frames too
        parts = [p for p in re.split("1{10,}", "".join(f"{b:08b}" for b in raw)) if p]; got = [can_frame.decode([int((p + "1" * 20)[k:k + 8], 2) for k in range(0, len(p) + 8, 8)]) for p in parts]
        assert got == [dict(id=i, data=d, acked=True) for i, d, _ in want], got
        dut._log.info(f"{khz} kbit/s: {len(want)} frames in the right order, the chip gave way {lost} times")
        for n in nodes: n.t.cancel()
        # alone on the wire: nobody acknowledges, and the chip says so
        wire.nodes.clear(); f = ours[0]; b = can_frame.share(*f); await c.wr(1, 0); await c.wr(1, 1); await c.send(0, *b[:2]); await ns(30 * bit)
        await c.send(0, *b[2:]); assert (await c.recv(0))[0] & 1, "who acknowledged?"
        assert (await c.rd(2))[0] == 0
        # the host falls silent in the middle of a frame: let go of the wire, never hold it low
        b = can_frame.share(0x555, [0] * 8); await c.send(0, *b[:6]); await ns(60 * bit); assert (await c.rd(2))[0] == 5 and c.bus(tx), "starved"
        # wire stuck low: wait for ever. Wire stuck high (no transceiver, say): stop within the first bit
        wire.t.cancel(); c.drive(rx, 0); await c.wr(1, 0); await c.wr(1, 1); await c.send(0, *b[:4]); w = cocotb.start_soon(c.edge(tx, 0)); await ns(40 * bit); assert not w.done(), "the wire was busy"
        c.drive(rx, 1); await w; t = now(); await c.edge(tx, 1); assert now() - t < bit, "should have stopped"; await ns(bit); assert (await c.rd(2))[0] == 5; c.drive(rx, None)
