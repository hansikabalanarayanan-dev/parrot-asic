"""Work out which protocol is on unknown wires, from Parrot's recording.

Method: every hypothesis (protocol + which wire does what) tries to DECODE the recording.
Each check it passes that would pass by luck with probability p is worth log2(1/p) bits of
evidence; each broken rule costs PENALTY bits. The best hypothesis wins if it has at least
MIN_BITS, i.e. luck alone would do this less than 1 time in 2**MIN_BITS. Otherwise the
answer is "unknown": a wrong answer is worse than none.
"""
from itertools import permutations
from math import log2
from statistics import median

BAUDS = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600]
MIN_BITS, PENALTY, GAP = 10, 6, 0xFFFF

class Capture:
    """level0: byte of wire levels at the start; log: [(levels, clocks since last change)]"""
    def __init__(s, level0, log, clk_hz, full=128):
        s.level0, s.hz, s.full = level0, clk_hz, len(log) >= full
        t, lv = 0, level0; s.edges = {p: [] for p in range(8)}
        for i, (v, dt) in enumerate(log):
            t = t + dt if i else 0
            for p in range(8):
                if (v ^ lv) >> p & 1: s.edges[p].append((t, v >> p & 1))
            lv = v
        s.end, s.final = t, lv
        s.active = [p for p in range(8) if len(s.edges[p]) >= 2]
    def start(s, p): return s.level0 >> p & 1
    def pulses(s, p):
        e = s.edges[p]; return [(b[0] - a[0], a[1]) for a, b in zip(e, e[1:])]
    def level(s, p, t):
        v = s.start(p)
        for x, lv in s.edges[p]:
            if x > t: break
            v = lv
        return v
    def deglitched(s):
        """Drop pulses far shorter than normal for that wire."""
        third = lambda p: sorted(x for x, _ in s.pulses(p))[(len(s.edges[p]) - 1) // 3]
        busy = max(s.active, key=lambda p: len(s.edges[p]), default=None)
        for p in s.active:
            lim = .34 * min(third(q) for q in {p, busy}) if len(s.edges[busy]) > 12 else 0
            e, out = s.edges[p], []
            for x in e:
                if out and x[0] - out[-1][0] <= lim: out.pop()
                else: out.append(x)
            s.edges[p] = out
        s.active = [p for p in s.active if len(s.edges[p]) >= 2]; return s

def _result(name, bits, pins, **k): return dict(protocol=name, bits=round(bits, 1), pins=pins, **k)

def try_uart(c, p):
    if any(try_pwm(c, p)): return                           # perfectly regular: not data
    for idle in (1, 0):
        if c.start(p) != idle or (not c.full and c.edges[p][-1][1] != idle): continue
        # pauses between bytes can have any length, so only pulses away from idle must fit the grid
        act = [x for x, v in c.pulses(p) if v != idle and x < GAP]
        w = sorted(x for x, _ in c.pulses(p) if x < GAP)
        if len(w) < 4 or len(act) < 2: continue
        for k in (1, 2, 3):
            T = median(w[:max(1, len(w) // 6)]) / k
            if T < 4: continue
            for _ in range(4):                              # least-squares fit of the bit time
                fit = [(x, round(x / T)) for x in w if x < 10.4 * T and round(x / T) and abs(x / T - round(x / T)) < .3]
                if not fit: break
                T = sum(x * n for x, n in fit) / sum(n * n for _, n in fit)
            if not fit or T < 4: continue
            grid = [abs(x / T - round(x / T)) < .3 and .5 < x / T < 10.4 for x in act]
            if sum(grid) < .9 * len(grid): continue
            for bits, par in ((8, None), (8, "even"), (8, "odd")):
                r = _uart_frames(c, p, T, idle, par)
                if not r: continue
                data, bad, short = r; n = len(data)
                if n < 2 or bad > .1 * n or len({m for _, m in fit}) < 2: continue   # all pulses equal = square wave
                # stop bit right: 1 bit each; parity right: 1 bit each; pulse on the grid: 0.7 each
                ev = n + (n if par else 0) + .7 * max(0, sum(grid) - 1) - PENALTY * bad - 2 * (k > 1) - 4 * (idle == 0)
                yield _result("uart", ev, dict(rx=p), period=round(T), baud=_snap(c.hz / T), parity=par or "none",
                              inverted=not idle, data=data)

def _snap(b):
    s = min(BAUDS, key=lambda x: abs(x - b) / x); return s if abs(s - b) / s < .025 else round(b)

def _uart_frames(c, p, T, idle, par):
    data, bad, t, nb = [], 0, -1, 8 + bool(par)
    ed = c.edges[p]; i = 0; lv = c.start(p)
    def level(t):
        nonlocal i, lv
        while i < len(ed) and ed[i][0] <= t: lv = ed[i][1]; i += 1
        return lv
    j = 0
    while j < len(ed):
        t0, v = ed[j]
        if v == idle or t0 < t: j += 1; continue
        if c.full and t0 + (nb + 2) * T > c.end: break
        i, lv = j, idle
        b = [level(t0 + (k + .5) * T) ^ (not idle) for k in range(nb + 2)]
        ok = b[0] == 0 and b[-1] == 1
        if par: ok &= (sum(b[1:nb + 1]) & 1) == (par == "odd")
        bad += not ok; data.append(sum(x << k for k, x in enumerate(b[1:9]))); t = t0 + (nb + 1.5) * T; j += 1
    return data, bad, 0

def try_ws2812(c, p):
    if c.start(p): return
    us = c.hz / 1e6; pl = c.pulses(p); hi = [w / us for w, v in pl if v]; lo = [w / us for w, v in pl if not v and w / us < 6]
    if len(hi) < 16: return
    good = sum(.2 <= h <= .55 or .58 <= h <= 1.0 for h in hi); bad = len(hi) - good + sum(l > 1.3 or l < .2 for l in lo)
    if len({h > .565 for h in hi}) < 2: return
    v = [int(h > .565) for h in hi]
    # both pulse widths and their sum must match the LED timing: about 2.6 bits per LED bit
    pair = [(h, l) for (h, a), (l, _) in zip([(w / us, x) for w, x in pl], [(w / us, x) for w, x in pl[1:]]) if a and l < 6]
    if sum(abs(h + l - 1.22) < .3 for h, l in pair) < .9 * len(pair): return
    by = [sum(b << (7 - i) for i, b in enumerate(v[k:k + 8])) for k in range(0, len(v) - 7, 8)]
    yield _result("ws2812", 2.6 * good - PENALTY * bad, dict(data=p), data=by)

def try_pwm(c, p):
    e = [t for t, v in c.edges[p] if v]; per = [b - a for a, b in zip(e, e[1:])]
    if len(per) < 5: return
    m = median(per)
    if m >= GAP or m < 6: return
    near = sum(abs(x - m) <= max(2, .03 * m) for x in per)
    if near < .95 * len(per): return
    hi = [w for w, v in c.pulses(p) if v]
    if max(hi) - min(hi) > max(4, .12 * m): return
    yield _result("pwm", 2.5 * near, dict(signal=p), freq_hz=round(c.hz / m), duty=round(sum(hi) / len(hi) / m, 2))

def _phase(c, clk, d):
    """Clock level while each data change happens (a change within 2 clocks of an edge counts as after it)."""
    slack = 2 if min((w for w, _ in c.pulses(clk)), default=99) > 8 else 0
    return [(t, v, c.level(clk, t + slack)) for t, v in c.edges[d]]

def try_i2c(c, scl, sda):
    if not (c.start(scl) and c.start(sda)): return
    ev, bad, n, starts, by, bits, on = 0., 0, 0, 0, [], [], False
    items = sorted([(t + .5, "k", v) for t, v in c.edges[scl]] + [(t, "s" if hi else "d", v) for t, v, hi in _phase(c, scl, sda)])
    def close():
        nonlocal ev, bad
        if len(bits) > 1:
            if len(bits) % 9 == 1: ev += log2(9)          # frames are 9 bits long
            else: bad += 1
            by.extend(sum(b << (7 - i) for i, b in enumerate(bits[k:k + 8])) for k in range(0, len(bits) - 8, 9))
    for t, kind, v in items:
        if kind == "k" and v and on:
            bits.append(c.level(sda, t))
            if len(bits) % 9 == 0: ev += 1 - bits[-1]     # acknowledged
        elif kind == "d": ev += 1 if on else 0            # data moved while the clock was low
        elif kind == "s":
            if on: close()
            elif v: bad += 1
            bits = []; on = v == 0; starts += on; ev += 1
    if on:
        if c.full: by.extend(sum(b << (7 - i) for i, b in enumerate(bits[k:k + 8])) for k in range(0, len(bits) - 8, 9))
        else: bad += 1
    if not starts or not by: return
    rise = [t for t, v in c.edges[scl] if v]; per = median([b - a for a, b in zip(rise, rise[1:])] or [GAP])
    yield _result("i2c", ev - PENALTY * bad, dict(scl=scl, sda=sda), khz=round(c.hz / per / 1000), data=by, address=by[0] >> 1)

def try_spi(c, sck, data, cs=None):
    ce = c.edges[sck]; idle = c.start(sck)
    if cs is not None:
        if not c.start(cs): return
        wins, a = [], None
        for t, v in c.edges[cs]:
            if v == 0: a = t
            elif a is not None: wins.append((a, t, True)); a = None
        if a is not None: wins.append((a, c.end + 1, False))
    else:
        w = median(x for x, _ in c.pulses(sck)); wins, a, last = [], None, None
        for t, _ in ce:
            if a is None: a = t
            elif t - last > 6 * w: wins.append((a - 1, last + w, True)); a = t
            last = t
        wins.append((a - 1, last + w, not c.full))
    ev, bad = 0., 0
    if cs is not None: bad += sum(not any(a <= t <= b for a, b, _ in wins) for t, _ in ce)
    nclk = 0
    for a, b, whole in wins:
        k = sum(a <= t <= b for t, _ in ce); nclk += k // 2
        if whole:
            if k and k % 16 == 0: ev += 4 + (2 if cs is not None else 0)   # whole bytes inside the select window
            elif k: bad += 1
    if nclk < 8: return
    ph = {d: [x for x in _phase(c, sck, d) if ce[0][0] - 1 <= x[0] <= ce[-1][0] and any(a <= x[0] <= b for a, b, _ in wins)] for d in data}
    allp = [hi for d in data for _, _, hi in ph[d]]
    if not allp or any(not ph[d] for d in data): return
    hi = sum(allp) * 2 > len(allp); right = sum(x == hi for x in allp); wrong = len(allp) - right
    if wrong > .08 * len(allp): return
    ev += right - 1 - 2 * wrong
    sample_rise = not hi; cpha = int(sample_rise == bool(idle)); mode = idle << 1 | cpha
    dec = {}
    for d in data:
        v = [c.level(d, t - .5) for t, lv in ce if lv == sample_rise and any(a <= t <= b for a, b, _ in wins)]
        dec[d] = [sum(b << (7 - i) for i, b in enumerate(v[k:k + 8])) for k in range(0, len(v) - 7, 8)]
    yield _result("spi", ev - PENALTY * bad, dict(sck=sck, data=list(data), **({} if cs is None else {"cs": cs})),
                  mode=mode, half_period=round(median(w for w, _ in c.pulses(sck))), data=dec)

def try_ps2(c, clk, d):
    if not (c.start(clk) and c.start(d)): return
    fall = [t for t, v in c.edges[clk] if v == 0]
    per = median([b - a for a, b in zip(fall, fall[1:])] or [0]) / c.hz
    if not 5.5e-5 < per < 1.1e-4: return
    b = [c.level(d, t - .5) for t in fall]; ev, bad, out = 0., 0, []
    for i in range(0, len(b) - 10, 11):
        f = b[i:i + 11]
        if f[0] == 0 and f[10] == 1 and sum(f[1:10]) % 2 == 1: ev += 3; out.append(sum(x << k for k, x in enumerate(f[1:9])))
        else: bad += 1
    if len(b) % 11 and not c.full: bad += 1
    ph = [hi for *_, hi in _phase(c, clk, d)]; ev += sum(ph) - 2 * (len(ph) - sum(ph))
    if out: yield _result("ps2", ev + 2 - PENALTY * bad, dict(clk=clk, data=d), data=out)

def hypotheses(c, pins):
    for p in pins:
        for f in (try_uart, try_ws2812, try_pwm): yield from f(c, p)
    for a, b in permutations(pins, 2):
        yield from try_i2c(c, a, b); yield from try_ps2(c, a, b)
        if len(c.edges[a]) >= 16:
            yield from try_spi(c, a, [b])
            for d in pins:
                if d > b and d != a: yield from try_spi(c, a, [b, d])
        if len(c.edges[a]) >= 16 and len(c.edges[a]) > len(c.edges[b]):
            rest = [p for p in pins if p not in (a, b)]
            for d in rest: yield from try_spi(c, a, [d], b)
            for i, d in enumerate(rest):
                for e in rest[i + 1:]: yield from try_spi(c, a, [d, e], b)

def _wires(r): return sum(len(v) if isinstance(v, list) else 1 for v in r["pins"].values())

def guess(c):
    """Returns a list of explanations, best first, covering as many active wires as possible."""
    c.deglitched(); left, out = list(c.active), []
    while left:
        # A lone clock wire also looks like a square wave, so an explanation that ties
        # more wires together wins, as long as it has enough evidence of its own.
        h = sorted((r for r in hypotheses(c, left) if r["bits"] >= MIN_BITS), key=lambda r: (-_wires(r), -r["bits"]))
        if not h: break
        best = h[0]; out.append(best)
        used = [q for v in best["pins"].values() for q in (v if isinstance(v, list) else [v])]
        left = [p for p in left if p not in used]
    if left or not out: out.append(dict(protocol="unknown", bits=0, pins=dict(wires=left)))
    return out
