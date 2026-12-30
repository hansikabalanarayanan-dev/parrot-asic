"""How often is the guesser right? Simulated recordings with random speeds, wires, data,
edge jitter and glitches, plus decoys it was never taught (it should answer "unknown").
Usage: python3 evaluate.py [trials per protocol] [seed]"""
import random, sys
from collections import Counter, defaultdict
from math import pi, sin, sqrt
from guesser import Capture, guess, investigate
HZ = 60_000_000

class Wave:
    def __init__(s, r, idle): s.r, s.lv, s.ev, s.t = r, dict(idle), [], 50e-6; s.idle = dict(idle)
    def set(s, p, v, jit=0.):
        if s.lv.get(p) != v: s.lv[p] = v; s.ev.append((s.t + s.r.gauss(0, 1) * jit, p, v))
    def capture(s, glitch, filt):
        """Same rules as the hardware: sample at 60 MHz, filter, log changes, stop at 128."""
        ev = []
        for t, p, v in s.ev: ev.append((max(1, round(t * HZ)), p, v))
        pins = list(s.idle); last = max(e[0] for e in ev)
        per = defaultdict(list)
        for e in sorted(ev, key=lambda e: e[0]): per[e[1]].append((e[0], e[2]))
        changes = defaultdict(int)
        for p in pins:
            e = per[p]
            for _ in range(sum(s.r.random() < glitch for _ in e)):       # spikes of 1-4 clocks
                g = s.r.randrange(1, last); w = s.r.randrange(1, 5)
                if all(abs(x[0] - g) > 12 for x in e):
                    lv = s.idle[p]
                    for x, v in e:
                        if x <= g: lv = v
                    e += [(g, 1 - lv), (g + w, lv)]; e.sort()
            lv, out = s.idle[p], []
            for i, (x, v) in enumerate(e):                                # hold-time filter
                nxt = e[i + 1][0] if i + 1 < len(e) else 1 << 60
                if v != lv and nxt - x >= filt: out.append(x + filt); lv = v
            for x in out: changes[x] ^= 1 << p
        lv = l0 = sum(v << p for p, v in s.idle.items()); log, prev = [], 0
        for x in sorted(changes):
            if not changes[x]: continue
            lv ^= changes[x]; log.append((lv, min(65535, x - prev))); prev = x
            if len(log) == 128: break
        return Capture(l0, log, HZ)

def pins(r, n): return r.sample(range(8), n)
def rb(r, n): return [r.randrange(256) for _ in range(n)]
def uart(r, j):
    p, = pins(r, 1); b = r.choice([9600, 19200, 57600, 115200, 230400, 921600, r.randrange(5000, 1_500_000)]); T = 1 / b * r.uniform(.985, 1.015)
    w = Wave(r, {p: 1}); par = r.choice([None, None, 0, 1])
    for d in rb(r, r.randrange(5, 20)):
        bits = [0] + [d >> i & 1 for i in range(8)] + ([bin(d).count("1") + par & 1] if par is not None else []) + [1]
        for v in bits: w.set(p, v, j * T); w.t += T
        w.t += T * r.choice([0, r.uniform(0, 1), r.uniform(0, 20)])      # real senders pause for any time
    return w, dict(rx=p)
def i2c(r, j):
    d, k = pins(r, 2); w = Wave(r, {d: 1, k: 1}); q = 1 / r.choice([100e3, 400e3, r.uniform(20e3, 1e6)]) / 4; jj = j * q
    for _ in range(r.randrange(1, 4)):
        w.set(d, 0, jj); w.t += q
        for b in rb(r, r.randrange(2, 5)):
            for v in [b >> i & 1 for i in range(7, -1, -1)] + [r.random() < .1]:
                w.set(k, 0, jj); w.t += q * .5; w.set(d, int(v), jj); w.t += 1.5 * q; w.set(k, 1, jj); w.t += 2 * q
        w.set(k, 0, jj); w.t += q
        if r.random() < .3: w.set(d, 1, jj); w.t += q; w.set(k, 1, jj); w.t += q; continue
        w.set(d, 0, jj); w.t += q; w.set(k, 1, jj); w.t += q; w.set(d, 1, jj); w.t += 8 * q
    if w.lv[d] == 1 and w.ev[-1][1] == k: w.set(d, 0); w.t += q; [ (w.set(k, 0), setattr(w, 't', w.t + q), w.set(k, 1), setattr(w, 't', w.t + q)) for _ in range(9)]; w.set(k,0); w.t+=q; w.set(k,1); w.t+=q; w.set(d,1)
    return w, dict(scl=k, sda=d)
def spi(r, j, cs=True):
    k, s, a, b = pins(r, 4); mode = r.randrange(4); pol, pha = mode >> 1, mode & 1; h = 1 / r.uniform(50e3, 5e6) / 2; jj = min(j * h, 1.5e-8)
    use = [a, b] if r.random() < .6 else [a]; w = Wave(r, {k: pol, s: 1, **{x: r.randrange(2) for x in use}}); delay = h * r.uniform(0.02, .3)
    if not cs: del w.idle[s], w.lv[s]
    for _ in range(r.randrange(1, 4)):
        if cs: w.set(s, 0)
        w.t += h
        for _ in range(r.randrange(2, 6)):
            by = {x: r.randrange(256) for x in use}
            for i in range(7, -1, -1):
                if not pha: [w.set(x, by[x] >> i & 1, jj) for x in use]
                w.t += h - (0 if pha else delay); w.set(k, 1 - pol, jj)
                if pha: w.t += delay; [w.set(x, by[x] >> i & 1, jj) for x in use]; w.t += h - delay
                else: w.t += h
                w.set(k, pol, jj); w.t += delay if not pha else 0
        w.t += 2 * h
        if cs: w.set(s, 1)
        w.t += 12 * h
    return w, dict(sck=k, data=sorted(use), mode=mode, **({"cs": s} if cs else {}))
def ws(r, j):
    p, = pins(r, 1); w = Wave(r, {p: 0})
    for d in rb(r, r.randrange(3, 12)):
        for i in range(7, -1, -1):
            v = d >> i & 1; w.set(p, 1, j * 4e-7); w.t += 8e-7 if v else 4e-7; w.set(p, 0, j * 4e-7); w.t += 4.5e-7 if v else 8.5e-7
    return w, dict(data=p)
def ps2(r, j):
    k, d = pins(r, 2); w = Wave(r, {k: 1, d: 1}); h = 1 / r.uniform(10e3, 16.7e3) / 2
    for b in rb(r, r.randrange(2, 5)):
        for v in [0] + [b >> i & 1 for i in range(8)] + [1 - bin(b).count("1") % 2, 1]:
            w.t += h * .5; w.set(d, v, j * h); w.t += h * .5; w.set(k, 0, j * h); w.t += h; w.set(k, 1, j * h)
        w.t += h * 10
    return w, dict(clk=k, data=d)
def pwm(r, j):
    p, = pins(r, 1); w = Wave(r, {p: 0}); T = 1 / r.uniform(2e3, 1e6); u = r.uniform(.1, .9)
    for _ in range(r.randrange(12, 60)): w.set(p, 1, j * T * .1); w.t += T * u; w.set(p, 0, j * T * .1); w.t += T * (1 - u)
    return w, dict(signal=p)
def can(r, j):
    """Same waveform as the damaged-CAN decoy below, but with a true checksum (long division) and sometimes an acknowledge."""
    p, = pins(r, 1); w = Wave(r, {p: 1}); T = 1 / r.choice([100e3, 125e3, 250e3, 500e3, 1e6]) * r.uniform(.995, 1.005)
    for _ in range(r.randrange(1, 4)):
        n = r.randrange(9); raw = [int(x) for x in f"0{r.randrange(0x7F0):011b}000{n:04b}" + "".join(f"{b:08b}" for b in rb(r, n))]
        rem = raw + [0] * 15
        for i in range(len(raw)):
            if rem[i]: rem[i:i + 16] = [a ^ int(b) for a, b in zip(rem[i:i + 16], "1100010110011001")]
        run, last = 0, None
        for v in raw + rem[-15:]:
            w.set(p, v, j * T); w.t += T; run = run + 1 if v == last else 1; last = v
            if run == 5: v = 1 - v; w.set(p, v, j * T); w.t += T; run, last = 1, v
        w.set(p, 1, j * T); w.t += T
        if r.random() < .8: w.set(p, 0, j * T)
        w.t += T; w.set(p, 1, j * T); w.t += T * r.uniform(11, 40)
    return w, dict(bus=p)
def onewire(r, j):
    """Pulse widths drawn from the ranges the bus allows; the device answers with its own, separate timing."""
    p, = pins(r, 1); w = Wave(r, {p: 1}); u = 1e-6; one, zero, hold, slot = r.uniform(1.5, 14), r.uniform(60, 110), r.uniform(18, 58), r.uniform(5, 30)
    def pulse(low, high): w.set(p, 0); w.t += low * u * (1 + r.gauss(0, j)); w.set(p, 1); w.t += high * u * (1 + r.gauss(0, j))
    for _ in range(r.randrange(1, 3)):
        pulse(r.uniform(485, 700), r.uniform(16, 59)); pulse(r.uniform(65, 235), r.uniform(250, 500))
        cmd = r.choice([0x33, 0x55, 0xCC, 0xCC, 0xF0]); n = r.randrange(1, 9)
        for k, b in enumerate([cmd] + rb(r, n)):
            for i in range(8):
                low = one if b >> i & 1 else (hold if cmd == 0x33 and k else zero)
                pulse(low, max(62 - low, 0) + slot)
        w.t += r.uniform(100, 900) * u
    return w, dict(data=p)
def swd(r, j):
    """Debug probe and ARM chip: requests, acknowledges and data, each side driving after its own clock edge."""
    k, d = pins(r, 2); h = 1 / r.uniform(100e3, 5e6) / 2; w = Wave(r, {k: r.randrange(2), d: r.randrange(2)}); jj = min(j * h, 1.5e-8); a, b = [h * r.uniform(.03, .35) for _ in range(2)]
    def clock(v=None, chip=None):                            # one cycle: low half (host moves data), then high half (chip moves data)
        w.set(k, 0, jj); w.t += a
        if v is not None: w.set(d, v, jj)
        w.t += h - a; w.set(k, 1, jj); w.t += b
        if chip is not None: w.set(d, chip, jj)
        w.t += h - b
    for _ in range(r.randrange(2)):
        for _ in range(4): clock(0)
    for _ in range(r.randrange(1, 4)):
        ap, rd, a2, a3 = [r.randrange(2) for _ in range(4)]; ack = r.choice([(1, 0, 0)] * 9 + [(0, 1, 0)]); x = r.getrandbits(32); bits = [x >> i & 1 for i in range(32)] + [bin(x).count("1") & 1]
        for v in (1, ap, rd, a2, a3, ap ^ rd ^ a2 ^ a3, 0, 1): clock(v)
        sent = [*ack] + (bits if rd and ack[0] else [])      # the chip answers one turnaround cycle later
        for v in sent: clock(chip=v)
        clock(chip=1); clock()
        if not rd and ack[0]:
            for v in bits: clock(v)
        for _ in range(r.randrange(2, 12)): clock(0)
        w.t += h * r.uniform(0, 30)
    return w, dict(clk=k, dio=d)
def jtag(r, j):
    """Debug probe and a chain of 1-3 chips: resets, instruction and data scans, idling, pauses. Every wire moves after the falling clock edge."""
    k, m, i, o = pins(r, 4); h = 1 / r.uniform(50e3, 5e6) / 2; jj = min(j * h, 1.5e-8); a, b = [h * r.uniform(.03, .4) for _ in range(2)]; rest = r.randrange(2)
    w = Wave(r, {k: 0, m: r.randrange(2), i: r.randrange(2), o: rest}); chips = [(r.randrange(4, 9), r.getrandbits(32) | 1) for _ in range(r.randrange(1, 4))]
    def clock(tms, tdi=None, tdo=None):
        w.set(k, 0, jj); w.t += min(a, b); first = [(m, tms), (i, tdi)] if a < b else [(o, tdo)]; second = [(o, tdo)] if a < b else [(m, tms), (i, tdi)]
        for p, v in first:
            if v is not None: w.set(p, v, jj)
        w.t += abs(a - b)
        for p, v in second:
            if v is not None: w.set(p, v, jj)
        w.t += h - max(a, b); w.set(k, 1, jj); w.t += h
    def scan(ir, out, back):
        for v in (1, 1, 0, 0) if ir else (1, 0, 0): clock(v, None, rest)
        stop = r.randrange(1, len(out)) if r.random() < .15 else 0
        for n, (x, y) in enumerate(zip(out, back), 1):
            clock(int(n in (stop, len(out))), x, y)
            if n == stop: [clock(v, None, rest) for v in [0] * r.randrange(1, 4) + [1, 0]]
        clock(1, None, rest); [clock(0) for _ in range(r.randrange(1, 6))]
    if r.random() < .5: [clock(1) for _ in range(r.randrange(5, 9))]; [clock(0) for _ in range(r.randrange(1, 4))]; ids = True
    else: clock(0); ids = False
    for n in range(r.randrange(3, 6)):
        if n % 2 == ids:
            bits = sum(x for x, _ in chips); scan(True, [r.randrange(2) for _ in range(bits)], [v for x, _ in chips for v in [1, 0] + [r.randrange(2) for _ in range(x - 2)]])
        elif ids and not n: scan(False, [r.randrange(2)] * 32 * len(chips), [x >> v & 1 for _, x in chips for v in range(32)])
        else: q = r.choice([8, 32, 32, 35]); scan(False, [r.randrange(2) for _ in range(q)], [r.randrange(2) for _ in range(q)])
        w.t += h * r.choice([0, 0, r.uniform(0, 40)])
    return w, dict(tck=k, tms=m, tdi=i, tdo=o)
def i2s(r, j, sides=8):
    """Sound already playing when the recording starts: a tone plus noise, loud or quiet, 16 to 24 bits deep, padded with zeros."""
    k, s, d = pins(r, 3); size = r.choice([16, 24, 32, 32]); fs = r.choice([8000, 11025, 16000, 22050, 32000, 44100, 48000, 96000] if size < 32 else [8000, 16000, 32000, 44100, 48000])
    h = 1 / (fs * r.uniform(.99, 1.01)) / size / 4; jj = min(j * h, 1.5e-8); deep = r.choice([x for x in (16, 20, 24) if x <= size]); lag = h * r.uniform(.03, .4)
    w = Wave(r, {k: 0, s: r.randrange(2), d: 0}); loud = 2 ** (deep - 1) * 10 ** r.uniform(-3, -.05); f = r.uniform(50, 3000) / fs; skip = r.randrange(size); side = w.lv[s]; last = 0
    for n in range(sides):
        v = round(loud * (.8 * sin(2 * pi * f * (n // 2) + side) + .2 * r.uniform(-1, 1))) & (1 << deep) - 1; word = v << size - deep
        for i in range(size):                                # clock 0 still carries the last bit of the word before; the swap comes with it
            b = last if i == 0 else word >> size - i & 1
            if n or i >= skip:
                w.set(k, 0, jj); w.t += lag; w.set(d, b, jj)
                if i == 0: w.set(s, side, jj)
                w.t += h - lag; w.set(k, 1, jj); w.t += h
        last = word & 1; side = 1 - side
    return w, dict(sck=k, ws=s, sd=d)
def dali(r, j):
    """Lamps being dimmed and questioned. Controller and lamps each have their own clock, up to 10% off, and a slow optocoupler that stretches
    one level at the other's expense. Commands of 16 or 24 bits; some get an answer of 8."""
    p, = pins(r, 1); up = r.random() < .75; w = Wave(r, {p: int(up)}); own, lamp = [416.67e-6 * r.uniform(.9, 1.1) for _ in range(2)]; lean = r.uniform(-.08, .08)
    def frame(h, by):
        for b in [1] + [x >> i & 1 for x in by for i in range(7, -1, -1)]:
            for v in (1 - b, b): w.set(p, v ^ (not up), j * h); w.t += h * (1 + lean * (1 if v else -1))
        w.set(p, int(up), j * h)
    for _ in range(r.randrange(1, 5)):
        frame(own, rb(r, 2 if r.random() < .8 else 3))
        if r.random() < .4: w.t += r.uniform(7, 22) * own; frame(lamp, rb(r, 1))
        w.t += r.uniform(24, 100) * own
    return w, dict(data=p)
# --- decoys: never taught
def d_encoder(r, j):
    """Turning knob (quadrature): two wires in step, like a clock and data."""
    a, b = pins(r, 2); w = Wave(r, {a: 0, b: 0}); q = r.uniform(2e-6, 3e-4)
    s = [(0, 0), (1, 0), (1, 1), (0, 1)]; i = 0; way = 1
    for _ in range(r.randrange(40, 150)):
        if r.random() < .05: way = -way
        i += way; w.t += q * max(.2, r.gauss(1, .15 + j)); w.set(a, s[i % 4][0]); w.set(b, s[i % 4][1])
    return w, {}
def d_infrared(r, j):
    """TV remote (NEC): also one wire, idle high, short and long pulses after a long start pulse."""
    p, = pins(r, 1); w = Wave(r, {p: 1}); u = 562e-6 * r.uniform(.9, 1.1)
    w.set(p, 0); w.t += 16 * u; w.set(p, 1); w.t += 8 * u
    for b in rb(r, 4):
        for i in range(8): w.set(p, 0, j * u); w.t += u; w.set(p, 1, j * u); w.t += u * (3 if b >> i & 1 else 1)
    w.set(p, 0); w.t += u; w.set(p, 1)
    return w, {}
def d_noise(r, j):
    ps = pins(r, r.randrange(1, 4)); w = Wave(r, {p: r.randrange(2) for p in ps}); m = 1 / r.uniform(1e4, 1e6)
    for _ in range(r.randrange(30, 150)): w.t += r.expovariate(1 / m) + 2e-7; p = r.choice(ps); w.set(p, 1 - w.lv[p])
    return w, {}
def d_manchester(r, j):
    p, = pins(r, 1); w = Wave(r, {p: r.randrange(2)}); h = 1 / r.uniform(1e4, 2e6) / 2
    for b in rb(r, r.randrange(4, 14)):
        for i in range(8): v = b >> i & 1; w.set(p, 1 - v, j * h); w.t += h; w.set(p, v, j * h); w.t += h
    return w, {}
def d_can(r, j):
    p, = pins(r, 1); w = Wave(r, {p: 1}); T = 1 / r.choice([125e3, 250e3, 500e3, 1e6])
    for _ in range(r.randrange(1, 4)):
        raw = [0] + [r.randrange(2) for _ in range(11)] + [0, 0, 0] + [r.randrange(2) for _ in range(4 + 8 * r.randrange(1, 8) + 15)]; run, last = 0, None
        for v in raw:
            w.set(p, v, j * T); w.t += T; run = run + 1 if v == last else 1; last = v
            if run == 5: v = 1 - v; w.set(p, v, j * T); w.t += T; run, last = 1, v
        w.set(p, 1); w.t += T; w.set(p, 0); w.t += T; w.set(p, 1); w.t += 12 * T
    return w, {}
KINDS = dict(uart=uart, i2c=i2c, spi=spi, spi_no_cs=lambda r, j: spi(r, j, False), ws2812=ws, ps2=ps2, pwm=pwm, can=can, onewire=onewire, swd=swd, jtag=jtag, i2s=i2s, dali=dali,
             **{"decoy: random edges": d_noise, "decoy: Manchester": d_manchester, "decoy: damaged CAN": d_can, "decoy: TV remote": d_infrared, "decoy: turning knob": d_encoder})

def wilson(k, n, z=1.96):
    p = k / n; d = 1 + z * z / n; m = p + z * z / 2 / n; s = z * sqrt(p * (1 - p) / n + z * z / 4 / n / n); return (m - s) / d, (m + s) / d
def run(n, seed, jit, glitch, filt):
    table = {}
    for name, f in KINDS.items():
        r = random.Random(f"{seed}{name}"); ok, seen = 0, Counter()
        for _ in range(n):
            w, truth = f(r, jit); c = w.capture(glitch, filt); g = guess(c); top = g[0]; want = "unknown" if "decoy" in name else name.split("_")[0]
            right = top["protocol"] == want
            if right and truth:
                got = {**top["pins"], **({"mode": top["mode"]} if "mode" in truth else {})}
                if isinstance(got.get("data"), list): got["data"] = sorted(got["data"])
                if name == "jtag" and "tdi" not in got and truth["tdi"] not in c.active: del truth["tdi"]      # TDI never moved: nobody could name it
                right = got == truth
            ok += right; seen["correct" if right else top["protocol"] + ("*" if top["protocol"] == want else "")] += 1
        table[name] = (ok, n, seen)
    return table
def listen_again(n, seed, jit, glitch, filt):
    """I2S on a live bus: the host may record as often as it likes, starting at any moment, with any choice of wires. -> how often is it right?"""
    r = random.Random(f"{seed}again"); ok = 0
    for _ in range(n):
        w, truth = i2s(r, jit, 60); ev = sorted(w.ev)
        def record(mask, slow):
            a = r.uniform(0, .6 * ev[-1][0]); part = Wave(r, {p: v for p, v in w.idle.items() if mask >> p & 1})
            for t, p, v in ev:
                if p in part.idle and t < a: part.idle[p] = v
                elif p in part.idle and len(part.ev) < 400: part.ev.append((t - a + 1e-6, p, v))
            if len(part.ev) < 16: return []                  # a quiet wire
            c = part.capture(glitch, filt); c.hz = HZ // slow; return [c]
        g = investigate(record); ok += g[0]["protocol"] == "i2s" and g[0]["pins"] == truth
    return ok
if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300; seed = sys.argv[2] if len(sys.argv) > 2 else "1"
    for title, a in (("clean", (0, 0, 1)), ("jitter 4%", (.04, 0, 1)), ("jitter 4% + glitches, filter off", (.04, .05, 1)), ("jitter 4% + glitches, filter 4", (.04, .05, 4))):
        print(f"\n{title}  (n={n} each; * = right protocol, wrong wires or mode)")
        for k, (ok, m, seen) in run(n, seed, *a).items():
            lo, hi = wilson(ok, m); print(f"  {k:22s} {100*ok/m:5.1f}%  95% CI {100*lo:.0f}-{100*hi:.0f}%   " + ", ".join(f"{x} {c}" for x, c in seen.most_common() if x != "correct"))
        print(f"  i2s, when the host may listen again: {100 * listen_again(n, seed, *a) / n:.1f}%")
