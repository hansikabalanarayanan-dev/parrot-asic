"""Work out which protocol is on unknown wires, from Parrot's recording.

Method: every hypothesis (protocol + which wire does what) tries to DECODE the recording.
Each check it passes that would pass by luck with probability p is worth log2(1/p) bits of
evidence; each broken rule costs PENALTY bits. The best hypothesis wins if it has at least
MIN_BITS, i.e. luck alone would do this less than 1 time in 2**MIN_BITS. Otherwise the
answer is "unknown": a wrong answer is worse than none.
"""
from bisect import bisect
from itertools import permutations
from math import log2
from statistics import median
import can_frame, usb_packet

BAUDS = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600]
MIN_BITS, PENALTY, GAP = 10, 6, 0xFFFF

class Capture:
    """level0: byte of wire levels at the start; log: [(levels, clocks since last change)]"""
    def __init__(s, level0, log, clk_hz, full=128):
        s.level0, s.hz, s.full, s.log = level0, clk_hz, len(log) >= full, log
        t, lv = 0, level0; s.edges = {p: [] for p in range(8)}
        for i, (v, dt) in enumerate(log):
            t = t + dt if i else 0
            for p in range(8):
                if (v ^ lv) >> p & 1: s.edges[p].append((t, v >> p & 1))
            lv = v
        s.end, s.final = t, lv
        s.active = [p for p in range(8) if len(s.edges[p]) >= 2]; s.raw = {p: list(e) for p, e in s.edges.items()}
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

def _clocklike(c, p):
    """Nearly all pulses equal: a clock with pauses. As a UART it would have to send the letter U over and over."""
    w = sorted(x for x, _ in c.pulses(p)); m = w[len(w) // 2] if w else 0
    return len(w) >= 16 and sum(abs(x - m) <= max(2, .25 * m) for x in w) > .85 * len(w)

def try_uart(c, p):
    if any(try_pwm(c, p)): return                           # perfectly regular: not data
    if _clocklike(c, p): return
    for lv in (0, 1):                                       # bytes make runs of 0s and of 1s in many lengths; codes that
        w = [x for x, v in c.pulses(p) if v == lv]; m = median(w or [0])      # keep one side constant are not UART
        if len(w) >= 12 and sum(abs(x - m) <= max(2, .15 * m) for x in w) >= .95 * len(w): return      # 12 alike: 1 in 4,096 for random bytes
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
            breaks = sum(x > 10.4 * T for x in act)         # no byte can hold the wire this long
            for bits, par in ((8, None), (8, "even"), (8, "odd")):
                r = _uart_frames(c, p, T, idle, par)
                if not r: continue
                data, bad, short = r; n = len(data)
                if n < 2 or bad > .1 * n or PENALTY * bad > max(.4 * n, PENALTY) or len({m for _, m in fit}) < (3 if len(w) >= 40 else 2): continue
                # all pulses equal = square wave; only two lengths in a long recording = a pulse-width or FM code, not bytes
                if n >= 12 and len(act) <= 1.15 * n: continue   # one pulse per byte, every time: the bits are in the pulse widths
                # stop bit right: 1 bit each; parity right: 1 bit each; pulse on the grid: 0.7 each
                ev = n + (n if par else 0) + .7 * max(0, sum(grid) - 1) - PENALTY * (bad + breaks) - 2 * (k > 1) - 4 * (idle == 0)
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
    """Clock level while each data change happens (a change just before an edge, by 1 or 2 chip clocks, counts as after it)."""
    slack = min(2, int(median([w for w, _ in c.pulses(clk)] or [99]) // 4))
    return [(t, v, c.level(clk, t + slack)) for t, v in c.edges[d]]

def _steady(c, clk, times):
    """Bits of evidence per data change. Data moves soon after a clock edge, at nearly the same delay every time:
    the narrower that window compared with a clock cycle, the less likely it is to be luck."""
    if not times: return 1
    ce, off, i = c.edges[clk], [], 0
    for t in sorted(times):
        while i + 1 < len(ce) and ce[i + 1][0] <= t + 2: i += 1
        off.append(t - ce[i][0])
    off.sort(); cut = len(off) // 10; width = off[-1 - cut] - off[cut] + 2
    return min(2.5, max(1, log2(2 * median(w for w, _ in c.pulses(clk)) / width)))

def _ticks(c, clk):
    """Most cycles of a real clock last about equally long, whatever its duty cycle; pauses are rare."""
    e = [t for t, v in c.edges[clk] if v]; w = [b - a for a, b in zip(e, e[1:])]
    if len(w) < 6: return True
    m = median(w); return sum(abs(x - m) <= .35 * m for x in w) >= .6 * len(w)

def try_i2c(c, scl, sda):
    if not _ticks(c, scl): return
    late = not (c.start(scl) and c.start(sda))              # caught in the middle: ignore everything up to the first START
    ev, bad, whole, starts, by, bits, on = 0., 0, 0, 0, [], [], False
    if len(c.edges[scl]) < 2: return
    low = [t for t, _, hi in _phase(c, scl, sda) if not hi]; m = 6 * median(x for x, _ in c.pulses(scl)); ce = [t for t, _ in c.edges[scl]]
    brisk = [t for t in low if (i := bisect(ce, t + 2)) and t - ce[i - 1] < m and (i == len(ce) or ce[i] - ce[i - 1] < m)]
    worth = max(_steady(c, scl, low), _steady(c, scl, brisk) if len(brisk) >= .7 * len(low) else 1)   # a device may hold the clock low while it thinks
    items = sorted([(t + .5, "k", v) for t, v in c.edges[scl]] + [(t, "s" if hi else "d", v) for t, v, hi in _phase(c, scl, sda)])
    def close():
        nonlocal ev, bad, whole
        if len(bits) > 1:
            if len(bits) % 9 == 1:                          # frames are 9 bits long
                ev += log2(9); whole += not any(bits[8:-2:9])       # a reader leaves its last byte unacknowledged ...
            elif len(bits) % 9 == 0 and len(bits) > 9 and bits[7]:   # ... and some skip that clock and stop at once
                ev += log2(9) - 1; whole += not any(bits[8:-1:9])
            else: bad += 1
            by.extend(sum(b << (7 - i) for i, b in enumerate(bits[k:k + 8])) for k in range(0, len(bits) - 8, 9))
    for t, kind, v in items:
        if kind == "k" and v and on:
            bits.append(c.level(sda, t))
            if len(bits) % 9 == 0: ev += 1 - bits[-1]     # acknowledged
        elif kind == "d": ev += worth if on else 0        # data moved while the clock was low
        elif kind == "s":
            if on: close()
            elif v: bad += not late
            late = False; bits = []; on = v == 0; starts += on; ev += 1
    if on:
        if c.full: by.extend(sum(b << (7 - i) for i, b in enumerate(bits[k:k + 8])) for k in range(0, len(bits) - 8, 9))
        else: bad += 1
    if not starts and late:                                 # never saw a START: only the data timing counts
        ph = _phase(c, scl, sda); low = sum(not hi for *_, hi in ph); by = []
        if low < 4 or low < len(ph): return
        ev, bad = worth * low - 2, 0
    elif not starts or not by or bad > 1 + .2 * (starts + len(by)): return
    still = not any(by)                                     # a wire held low through every message reads as zeros, all acknowledged: no proof
    rise = [t for t, v in c.edges[scl] if v]; per = median([b - a for a, b in zip(rise, rise[1:])] or [GAP])
    yield _result("i2c", ev - PENALTY * bad, dict(scl=scl, sda=sda), khz=round(c.hz / per / 1000), data=[] if still else by, address=by[0] >> 1 if by else None, partial=still, whole=whole, broken=bad)

def try_spi(c, sck, data, cs=None):
    if cs is None and not _ticks(c, sck): return
    ce = c.edges[sck]; idle = c.start(sck)
    if median(x for x, _ in c.pulses(sck)) >= GAP: return   # slower than the recorder can time: a control line, not a clock
    if any(len(c.edges[d]) >= 12 and any(try_pwm(c, d)) for d in data): return     # a counter's outputs are not a clock and data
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
    nclk = 0; whole_n = [sum(a <= t <= b for t, _ in ce) for a, b, w in wins if w]
    odd = sum(k % 16 in (2, 14) for k in whole_n); rare = odd <= 1 or odd < .3 * len(whole_n)
    for a, b, whole in wins:
        k = sum(a <= t <= b for t, _ in ce); nclk += k // 2
        if whole:
            if k and k % 16 == 0: ev += 4 + (2 if cs is not None else 0)   # whole bytes inside the select window
            elif k: bad += .5 if k % 16 in (2, 14) and rare else 1   # noise can hide or add a single clock, but not every time
    if nclk < 8: return
    if cs is not None and c.end:                            # select only moves while the clock rests: worth more if rests are rare
        rest = c.end - sum(min(b, max(t for t, _ in ce)) - a for a, b, _ in wins if any(a <= t <= b for t, _ in ce))
        ev += len(c.edges[cs]) * min(3, log2(c.end / max(rest, c.end / 8)))
    ph = {d: [x for x in _phase(c, sck, d) if ce[0][0] - 1 <= x[0] <= ce[-1][0] and any(a <= x[0] <= b for a, b, _ in wins)] for d in data}
    allp = [hi for d in data for _, _, hi in ph[d]]
    if not allp or any(not ph[d] for d in data): return
    hi = sum(allp) * 2 > len(allp); right = sum(x == hi for x in allp); wrong = len(allp) - right
    if wrong > .08 * len(allp): return
    ev += right * _steady(c, sck, [t for d in data for t, _, x in ph[d] if x == hi]) - 3 - 2 * wrong
    sample_rise = not hi; cpha = int(sample_rise == bool(idle)); mode = idle << 1 | cpha
    dec = {}
    for d in data:
        v = [c.level(d, t - .5) for t, lv in ce if lv == sample_rise and any(a <= t <= b for a, b, _ in wins)]
        dec[d] = [sum(b << (7 - i) for i, b in enumerate(v[k:k + 8])) for k in range(0, len(v) - 7, 8)]
    # Moving at most once per burst of clocks is what an infrared receiver's output does beside its own flicker. It fits SPI, but proves nothing.
    quiet = all(len(ph[d]) <= len(wins) for d in data)
    yield _result("spi", ev - PENALTY * bad, dict(sck=sck, data=list(data), **({} if cs is None else {"cs": cs})),
                  mode=mode, half_period=round(median(w for w, _ in c.pulses(sck))), data={} if quiet else dec, partial=quiet)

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
    ph = _phase(c, clk, d); worth = _steady(c, clk, [t for t, _, hi in ph if hi]); ph = [hi for *_, hi in ph]; ev += worth * sum(ph) - 2 * (len(ph) - sum(ph))
    if out: yield _result("ps2", ev + 2 - PENALTY * bad, dict(clk=clk, data=d), data=out)

ROM_COMMANDS = {0x33: "read serial", 0x55: "match serial", 0xF0: "search", 0xCC: "skip serial", 0xEC: "alarm search"}

def try_can(c, p):
    """Standard CAN data frames. The 15-bit checksum does nearly all the work: luck passes it 1 time in 32,768."""
    if not c.start(p): return
    pl = c.pulses(p); w = sorted(x for x, _ in pl if x < GAP)
    if len(w) < 8: return
    for k in (1, 2):                                        # shortest pulse seen is 1 or 2 bits
        T = median(w[:max(1, len(w) // 6)]) / k
        for _ in range(4):
            fit = [(x, round(x / T)) for x in w if x < 5.4 * T and round(x / T) and abs(x / T - round(x / T)) < .3]
            if not fit: break
            T = sum(x * n for x, n in fit) / sum(n * n for _, n in fit)
        if not fit or T < 4: continue
        frames, cur = [], []                                # a frame ends when the wire stays high for 7 bits
        for x, v in pl:
            n = round(x / T)
            if v and n >= 7:
                if cur: frames.append(cur)
                cur = []
            else: cur += [v] * n
        whole = not c.full and c.final >> p & 1             # otherwise the recording may stop inside the last frame
        if cur and whole: frames.append(cur)
        got = []
        for f in frames:
            f = f + [1] * (16 + -len(f) % 8)
            got.append(can_frame.decode([sum(b << (7 - i) for i, b in enumerate(f[j:j + 8])) for j in range(0, len(f), 8)]))
        good = [g for g in got if g]
        grid = sum(abs(x / T - round(x / T)) < .3 for x in w)
        if good and grid >= .9 * len(w):                    # pulses on the grid count the same as for UART
            yield _result("can", 15 * len(good) + .7 * (grid - 1) - (k > 1) - PENALTY * (len(got) - len(good)), dict(bus=p), period=round(T),
                          bitrate=round(c.hz / T), data=good)

def try_onewire(c, p):
    """Maxim 1-Wire at standard speed: long reset pulse, answer from the device, then one short or long low pulse per bit."""
    us = c.hz / 1e6; e = []                                 # a 1 is so much shorter than a 0 that deglitched() may drop it:
    for x in c.raw[p]:                                      # start from the raw recording and drop only what is too short for 1-Wire
        if e and x[0] - e[-1][0] < .5 * us: e.pop()
        else: e.append(x)
    pl = [((b[0] - a[0]) / us, a[1]) for a, b in zip(e, e[1:])]; ev, bad, out, i = 0., 0, [], 0
    while i < len(pl) and (pl[i][1] or not 430 <= pl[i][0] <= 1000): i += 1        # caught in the middle: wait for a reset
    if i + 2 >= len(pl):                                    # none in view: only the shape of the bits counts
        low = [(a[0], a[0] + b[0]) for a, b in zip(pl, pl[1:]) if not a[1]]
        if len(low) >= 16 and all(.7 <= a <= 130 and t >= 55 for a, t in low) and .1 < sum(a < 15.5 for a, _ in low) / len(low):
            yield _result("onewire", .7 * len(low), dict(data=p), data=[], partial=True)
        return
    while i < len(pl):
        if not 430 <= pl[i][0] <= 1000: bad += 1; i += 2; continue      # everything starts with a reset
        if i + 2 >= len(pl): break
        if not (10 <= pl[i + 1][0] <= 75 and 50 <= pl[i + 2][0] <= 260): bad += 1; i += 2; continue
        ev += 6; i += 4; bits = []                          # two pulses inside narrow windows: about 3 bits each
        while i < len(pl) and pl[i][0] < 430:
            low = pl[i][0]; slot = low + (pl[i + 1][0] if i + 1 < len(pl) else 999)
            if .7 <= low <= 130 and slot >= 55: bits.append(int(low < 15.5)); ev += .7
            else: bad += 1
            i += 2
        by = [sum(b << k for k, b in enumerate(bits[j:j + 8])) for j in range(0, len(bits) - 7, 8)]
        if by:
            if by[0] in ROM_COMMANDS: ev += log2(256 / len(ROM_COMMANDS))
            else: bad += 1
            out.append(dict(command=ROM_COMMANDS.get(by[0], "?"), bytes=by))
    if any(x["command"] != "?" for x in out): yield _result("onewire", ev - PENALTY * bad, dict(data=p), data=out)

def _mended(c, clk):
    """Noise can split a clock pulse or swallow one. In an even clock both leave a mark: a pulse far too short, or one 3 times too long."""
    e = list(c.edges[clk]); m = median(b[0] - a[0] for a, b in zip(e, e[1:])); out, fixes = [], 0
    for x in e:
        if out and x[0] - out[-1][0] < .5 * m: out.pop(); fixes += 1; continue
        if out and 2.5 * m < x[0] - out[-1][0] < 3.5 * m:
            t, v = out[-1]; w = (x[0] - t) / 3; out += [(t + w, 1 - v), (t + 2 * w, v)]; fixes += 1
        out.append(x)
    return out, fixes

def try_swd(c, clk, dio):
    yield from _swd(c, clk, dio)
    e, fixes = _mended(c, clk)
    if 0 < fixes <= 3 and len(e) >= 24:                     # try again with the damage repaired; every repair costs evidence
        keep = c.edges[clk]; c.edges[clk] = e
        for r in _swd(c, clk, dio): r["bits"] = round(r["bits"] - 3 * fixes, 1); yield r
        c.edges[clk] = keep

def _swd(c, clk, dio):
    """ARM debug port. Host and chip take turns on one data wire, so data moves after different clock edges in each half."""
    rise = [t for t, v in c.edges[clk] if v]; b = [c.level(dio, t - .5) for t in rise]; ev, bad, out, i, turns = 0., 0, [], 0, []
    if len(b) < 12: return
    w = [y - x for x, y in zip(rise, rise[1:])]; m = median(w)
    if sum(abs(x - m) <= max(1.5, .3 * m) for x in w) < .75 * len(w): return      # a clock ticks evenly; a hand-turned knob does not
    while i < len(b):
        if not b[i]: i += 1; continue                       # idle
        ones = next((k for k in range(i, len(b)) if not b[k]), len(b)) - i
        if ones >= 50: i += ones; continue                  # line reset
        r = b[i:i + 8]
        if len(r) < 8 or len(b) < i + 12: break
        if sum(r[1:5]) % 2 != r[5] or r[6:] != [0, 1]: bad += 1; i += max(8, ones); continue
        ack = {(1, 0, 0): "ok", (0, 1, 0): "wait", (0, 0, 1): "fault"}.get(tuple(b[i + 9:i + 12]))
        read = r[2]; start = i + 12 + (not read); d = b[start:start + 33]
        if not ack: bad += 1; i += 8; continue
        ev += 3 + log2(8 / 3); t = dict(port="AP" if r[1] else "DP", read=bool(read), address=r[3] << 2 | r[4] << 3, ack=ack)
        if ack != "ok": i += 13; turns.append((i - 5, i)); out.append(t); continue
        turns.append((i + 8, i + 12 + 34 * read))
        if len(d) < 33: out.append(t); break
        if sum(d[:32]) % 2 == d[32]: ev += 1; t["data"] = sum(x << k for k, x in enumerate(d[:32]))
        else: bad += 1
        out.append(t); i += 46
    if not out: return
    ph = _phase(c, clk, dio); ours = lambda t: any(rise[a] - 2 <= t < rise[min(b, len(rise) - 1)] for a, b in turns)
    host = [(t, hi) for t, _, hi in ph if not ours(t)]; chip = [(t, hi) for t, _, hi in ph if ours(t)]
    for side, edge in ((host, 0), (chip, 1)):               # host: usually after the falling edge; chip: after the rising edge
        ok = [t for t, hi in side if hi == edge]; ev += _steady(c, clk, ok) * len(ok) - 2 * (len(side) - len(ok))
    yield _result("swd", ev - PENALTY * bad - 2, dict(clk=clk, dio=dio), half_period=round(median(w for w, _ in c.pulses(clk))), data=out)

# JTAG's state machine: state -> (next state if TMS is 0, next if TMS is 1, how likely a host is to send TMS = 1 there)
TAP = {"reset": ("idle", "reset", .85), "idle": ("idle", "DR?", .3), "DR?": ("DR load", "IR?", .5), "IR?": ("IR load", "reset", .02)}
for _r in ("DR", "IR"):
    TAP |= {f"{_r} load": (f"{_r} shift", f"{_r} exit", .03), f"{_r} shift": (f"{_r} shift", f"{_r} exit", .03), f"{_r} exit": (f"{_r} pause", f"{_r} update", .9),
            f"{_r} pause": (f"{_r} pause", f"{_r} exit2", .3), f"{_r} exit2": (f"{_r} shift", f"{_r} update", .5), f"{_r} update": ("idle", "DR?", .4)}

def try_jtag(c, tck, tms, rest):
    """Debug and test port. TMS steers a state machine, and the chip's answer (TDO) may only move while that machine is shifting."""
    if not _ticks(c, tck): return
    rise = [t for t, v in c.edges[tck] if v]; m = [c.level(tms, t - .5) for t in rise]; n = len(m)
    flips = sum(a != b for a, b in zip(m, m[1:])); r = (flips + 1) / (n + 1)
    moves = {d: _phase(c, tck, d) for d in (tms, *rest)}; wrong = {d: sum(hi for *_, hi in x) for d, x in moves.items()}
    if n < 12 or flips < 3 or wrong[tms] > max(1, .1 * len(moves[tms])): return     # wires move while the clock is low
    ce = [t for t, _ in c.edges[tck]]; half = median(b - a for a, b in zip(ce, ce[1:])); cut = [i for i in range(1, len(ce)) if ce[i] - ce[i - 1] > 4 * half]
    runs = [b - a for a, b in zip([0] + cut, cut + ([] if c.full else [len(ce)]))]; spi = sum(3 if k % 16 == 0 else -2 for k in runs)     # bursts of whole bytes: more like SPI
    resting = {d: sum(0 < (i := bisect(ce, t + 2)) < len(ce) and ce[i] - ce[i - 1] > 2.5 * half for t, *_ in x) for d, x in moves.items()}       # an SPI select moves between bursts
    walks = []
    for start in TAP:                                       # the machine's first state is unknown: try them all. Clocks usually rest in "idle"
        s, path, luck = start, [], (-1 if start == "idle" else -5) - max(-4, spi)
        for i, b in enumerate(m):                           # does TMS walk like a host, or change at random as often as this wire does?
            path.append(s); q = TAP[s][2]
            luck += log2(q if b else 1 - q) - (log2(r if b != m[i - 1] else 1 - r) if i else -1); s = TAP[s][b]
        walks.append((luck, path))
    val = {d: [c.level(d, t - .5) for t in rise] for d in rest}
    for luck, path in walks:
        if luck > max(0, max(walks)[0] - 6): yield from _jtag(c, tck, tms, [d for d in rest if 2 * resting[d] <= len(moves[d])], luck, path, val, moves, wrong)

def _jtag(c, tck, tms, rest, luck, path, val, moves, wrong):
    n = len(path); shift = [s.endswith("shift") for s in path]
    if sum(shift) < 4 or all(shift): return
    may = [a or b for a, b in zip(shift, [False] + shift)]  # leaving the shift state may still move the data wires
    def obeys(d):
        """Evidence that a wire moves only while the machine is shifting. After a scan the chip lets go of TDO, and a weak
        pull-up may take a few clocks to bring it back to rest: one such move between two scans is fine."""
        busy, calm, bad, free = [], 0, 0, False
        for a, b, k in zip(val[d], val[d][1:], may[1:]):
            if k: busy.append(a != b); free = True
            elif a == b: calm += 1
            elif free: free = False
            else: bad += 1
        if not sum(busy) or not calm: return -99
        return calm * -log2(1 - (sum(busy) + 1) / (len(busy) + 2)) - PENALTY * bad
    def timing(d):
        ok = [t for t, _, hi in moves[d] if not hi]; return _steady(c, tck, ok) * len(ok) - 2 * wrong[d]
    ce = [t for t, _ in c.edges[tck]]; delay = {d: median(t - ce[max(0, bisect(ce, t + 2) - 1)] for t, *_ in x) for d, x in moves.items() if x}
    scans = [i for i in range(n) if shift[i] and i and path[i - 1].endswith("load")]
    def bits(v, i):
        k = i
        while k < n and shift[k]: k += 1
        return k - i, sum(b << j for j, b in enumerate(v[i:k]))
    for tdo in rest:
        ev, v = obeys(tdo), val[tdo]
        for i in scans:                                     # the standard makes every instruction scan answer 1, then 0
            if path[i] == "IR shift" and i + 1 < n and shift[i + 1]: ev += 2 if v[i:i + 2] == [1, 0] else -PENALTY
        fresh = bool(scans) and path[scans[0]] == "DR shift" and path[:scans[0]].count("reset") > 4      # reset by at least five 1s: every chip now offers its ID
        if fresh: ev += 1 if v[scans[0]] else -PENALTY / 2                                           # ... and an ID starts with a 1
        proof = luck + ev
        # An SPI memory's command, address and answer can walk through data scans by accident. So proof also takes an instruction scan
        # with the right answer, or an ID after a reset.
        sure = proof >= MIN_BITS and (fresh and v[scans[0]] or any(path[i] == "IR shift" and v[i:i + 2] == [1, 0] and not all(shift[i:]) for i in scans))
        if ev <= 0 or proof <= 0: continue
        # the host may move TDI at other times too, so all it has to show is good timing, and some use while shifting
        for tdi in [None] + [d for d in rest if d != tdo and len(moves[d]) > 1 and wrong[d] <= .1 * len(moves[d]) and any(a != b and k for a, b, k in zip(val[d][1:], val[d], may[1:]))]:
            out = []
            for i in scans:
                k, x = bits(v, i); out.append(dict(register=path[i][:2], bits=k, tdo=x, **({} if tdi is None else {"tdi": bits(val[tdi], i)[1]})))
            ids = []                                        # after a reset, the first data scan reads the ID of every chip in the chain
            if fresh:
                x, k = out[0]["tdo"], out[0]["bits"]
                while k >= 32 and x & 1 and x & 0xFFFFFFFF != 0xFFFFFFFF: ids.append(x & 0xFFFFFFFF); x >>= 32; k -= 32
            yield _result("jtag", proof + sum(timing(d) for d in (tms, tdo, tdi) if d is not None)
                          - (tdi is not None and abs(delay[tdi] - delay[tms]) > abs(delay[tdo] - delay[tms])),     # one host moves TMS and TDI together
                          dict(tck=tck, tms=tms, tdo=tdo, **({} if tdi is None else {"tdi": tdi})), half_period=round(median(w for w, _ in c.pulses(tck))),
                          data=out if sure else [], ids=ids, partial=not sure)

def try_i2s(c, sck, ws, rest):
    """As recorded, or with a few noise marks on the clock and the word select repaired. Every repair costs evidence."""
    if len(c.edges[sck]) < 32: return
    keep = c.edges[sck], c.edges[ws]; e, fixes = _mended(c, sck)
    if len(e) < 32: return
    T = 2 * median(b[0] - a[0] for a, b in zip(e, e[1:])); w = []
    for x in keep[1]:
        if w and x[0] - w[-1][0] < 4 * T: w.pop(); fixes += 1           # no side of a sound sample is this short
        else: w.append(x)
    if fixes <= 6:
        c.edges[sck], c.edges[ws] = e, w
        for r in _i2s(c, sck, ws, rest): r["bits"] = round(r["bits"] - fixes, 1); yield r
        c.edges[sck], c.edges[ws] = keep

def _i2s(c, sck, ws, rest):
    """Digital sound. The clock never rests, and the word-select wire swaps sides every 16, 24 or 32 clocks, for as long as
    anyone listens. The data starts one clock after each swap."""
    rise = [t for t, v in c.edges[sck] if v]; w = [b - a for a, b in zip(rise, rise[1:])]; at = [t for t, _ in c.edges[ws]]
    if len(w) < 16 or not at: return
    m = median(w)
    if sum(abs(x - m) <= .35 * m for x in w) < .9 * len(w): return
    T = (rise[-1] - rise[0]) / sum(max(1, round(x / m)) for x in w); n = (c.end - rise[0]) / T; f = len(at)
    turns = [(b - a) / T for a, b in zip(at, at[1:])]; ends = (at[0] - rise[0]) / T, (c.end - at[-1]) / T
    size = next((k for k in (16, 24, 32) if all(abs(x - k) < .5 for x in turns) and max(ends) < k + 1), None)
    if size is None: return
    luck = 0
    if turns:                                               # against a data wire that changes at random, as often as this one does
        r = (f + 1) / (n + 2); luck = -f * log2(r) - (n - f) * log2(1 - r) - log2(3 * 2 * size)       # 3 sizes, and any starting point
        luck += n / 16                                      # SPI hosts often rest after a byte or two
        rate = c.hz / T / size / 2; luck += 2 * any(abs(rate / x - 1) < .02 for k in (8000, 11025, 12000) for x in (k, 2 * k, 4 * k, 8 * k, 16 * k))
    move = {d: _phase(c, sck, d) for d in (ws, *rest)}; bad = {d: sum(hi for *_, hi in x) for d, x in move.items()}
    fine = [d for d in rest if len(move[d]) > 1 and bad[d] <= .08 * len(move[d])]
    if bad[ws] > .08 * f: return                            # everything moves while the clock is low
    def timing(d):
        ok = [t for t, _, hi in move[d] if not hi]; return _steady(c, sck, ok) * len(ok) - 2 * bad[d]
    def words(d):
        out = []
        for t, side in c.edges[ws]:
            i = bisect(rise, t); x = rise[i + 1:i + 1 + size]           # the first clock after the swap still belongs to the old word
            if len(x) == size and abs((x[-1] - x[0]) / T - size + 1) < .5: out.append(("right" if side else "left", sum(c.level(d, q - .5) << size - 1 - j for j, q in enumerate(x))))
        return out
    for sd in [[d] for d in fine] + [[a, b] for a in fine for b in fine if a < b] if rest else [[]]:         # two data wires: sound in and sound out
        yield _result("i2s", luck + sum(timing(d) for d in (ws, *sd)) - 2, dict(sck=sck, ws=ws, **({"sd": sd[0] if len(sd) == 1 else sd} if sd else {})), word=size, half_period=round(T / 2),
                      rate=round(c.hz / T / size / 2), data=words(sd[0]) if len(sd) == 1 else {d: words(d) for d in sd}, partial=luck < MIN_BITS)

def try_usb(c, dp, dm):
    """Low-speed USB: two wires that swap together, both low at the end of a packet. SYNC pattern, packet type and
    checksums do the work. (Full speed is 5 clocks per bit at 60 MHz: too fast to time this way.)"""
    T = c.hz / 1.5e6
    if T < 20 or min(len(c.edges[dp]), len(c.edges[dm])) < 12: return
    ev, runs = sorted([(t, 1, v) for t, v in c.edges[dp]] + [(t, 0, v) for t, v in c.edges[dm]]), []
    now = [c.start(dm), c.start(dp)]; t0 = 0
    for t, w, v in ev:                                      # -> (D+ and D-, how long); the two never switch at quite the same time
        if t - t0 > .3 * T: runs.append((now[1], now[0], t - t0)); t0 = t
        now[w] = v
    good, bad, bits, packets, busy = 0, 0, [], [], False
    for (p, m, w), before in zip(runs, [(0, 1, 0)] + runs):
        n = round(w / T)
        if (p, m) == (0, 0):                                # end of packet
            if busy:
                out, ones = [], 0
                for b in bits:                              # drop the 0 that follows six 1s
                    if ones == 6: ones = 0; continue
                    out.append(b); ones = ones + 1 if b else 0
                r = usb_packet.parse([sum(b << k for k, b in enumerate(out[i:i + 8])) for i in range(0, len(out) - 7, 8)]) if len(out) % 8 == 0 else None
                if r: packets.append(r); good += 12 + (5 if r[0] in ("IN", "OUT", "SETUP") else 16 if r[0].startswith("DATA") else 0)
                else: bad += 1
            busy, bits = False, []
        elif p == m: bad += 1; busy = False                 # both high never happens
        elif not busy: busy, bits = (p, m) == (1, 0) and before[:2] == (0, 1), [0] + [1] * (n - 1)      # leaves the rest state
        elif n > 7: busy = False                            # caught in the middle, or not USB
        else: bits += [0] + [1] * (n - 1)
    if packets: yield _result("usb", good - PENALTY * bad, dict(dp=dp, dm=dm), speed="low", period=round(T), data=packets)

def try_nec(c, p):
    """TV remote (NEC, or Samsung's version of it), as a 3-pin infrared receiver delivers it. NEC's long start flash only
    fits the timer with a slower clock. Samsung's is half as long, and its address byte is sent twice."""
    if not c.start(p): return
    u = c.hz * 562.5e-6; pl = c.pulses(p); near = lambda x, n, tol=.3: abs(x / u - n) < max(tol, .12 * n); ev, bad, codes, i, kind = 0., 0, [], 0, None
    if 16 * u >= GAP: return
    while i + 2 < len(pl):
        if pl[i][1] or not (near(pl[i][0], 16) or near(pl[i][0], 8)): bad += not pl[i][1]; i += 1; continue
        this = "nec" if near(pl[i][0], 16) else "samsung"
        if this == "nec" and near(pl[i + 1][0], 4): ev += 6; i += 3; continue                     # key held
        if not near(pl[i + 1][0], 8): bad += 1; i += 2; continue
        body = pl[i + 2:i + 2 + 64]; ok = len(body) == 64 and all(near(x, 1) for x, v in body if not v) and all(near(x, 1) or near(x, 3) for x, v in body if v)
        if len(body) < 64 and c.full: break
        by = [sum(int(near(x, 3)) << k for k, (x, _) in enumerate(body[2 * j * 8 + 1:2 * j * 8 + 17:2])) for j in range(4)] if ok else None
        if ok and by[2] ^ by[3] == 255 and (this == "nec" or by[0] == by[1]) and kind in (None, this): kind = this; ev += 6 + 8 + .7 * 64; codes.append(by)
        else: bad += 1
        i += 67
    if codes: yield _result(kind, ev - PENALTY * bad, dict(ir=p), data=codes)

def try_dali(c, p):
    """DALI, the lighting bus. Manchester code at one fixed speed: every bit has an edge in its middle, half a bit lasts 416.7 us,
    give or take a tenth. A single pulse may be further off, because slow parts stretch one level at the other's expense, but the average
    of a frame may not. A command is a start bit and 16 bits (24 from newer controllers), a lamp's answer a start bit and 8. Some
    interface circuits turn the signal upside down."""
    us = c.hz / 1e6; pl = [(w / us, v) for w, v in c.pulses(p)]; ev, bad, out, cur, long, proof = 0., 0, [], [], 0, False
    if 1080 * us >= GAP: return
    idle = next((v for w, v in pl if w >= 1080), c.start(p))     # the level the wire rests at, also when the recording began inside a frame
    def close():
        nonlocal ev, bad, proof
        h = cur + [idle] * (len(cur) % 2); bits = [int(b == idle) for b in h[1::2]]; two = sum(cur[k] == cur[k - 1] for k in range(1, len(cur)))
        if len(bits) in (9, 17, 25) and bits[0] and 370 < long / len(cur) < 464 and all(a != b for a, b in zip(h[::2], h[1::2])):
            ev += 4 + .7 * len(cur) + two                    # length, pulse widths, and every double pulse in a place where one is allowed
            proof |= len(bits) > 9 and two > 2               # other lighting buses also send 9 bits, and equal pulses are only a square wave
            out.append([sum(b << 7 - k for k, b in enumerate(bits[j:j + 8])) for j in range(1, len(bits), 8)])
        else: bad += 1
    for w, v in pl + ([] if c.full else [(9999, c.final >> p & 1)]):
        n = 1 if 270 < w < 560 else 2 if 610 < w < 1080 else 9          # 9: no such pulse, so this frame is not DALI
        if v == idle and w >= 1080:                          # the wire rests: the frame is over
            if cur: close()
            cur, long = [], 0
        else: cur += [v] * n; long += w
    if len(out) > bad: yield _result("dali", ev - PENALTY * bad, dict(data=p), inverted=not idle, data=out, partial=not proof)

def hypotheses(c, pins):
    for p in pins:
        for f in (try_uart, try_ws2812, try_pwm, try_can, try_onewire, try_nec, try_dali): yield from f(c, p)
    for a, b in permutations(pins, 2):
        yield from try_i2c(c, a, b); yield from try_ps2(c, a, b); yield from try_usb(c, a, b)
        if len(c.edges[a]) >= 24:
            yield from try_swd(c, a, b)
            if len(pins) > 2 and len(c.edges[a]) > 2 * len(c.edges[b]):
                rest = [p for p in pins if p not in (a, b)]; yield from try_jtag(c, a, b, rest); yield from try_i2s(c, a, b, rest)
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

def _key(r): return r["protocol"], str(sorted(r["pins"].items()))

def guess(*caps):
    """One or more recordings of the same wires -> list of explanations, best first, covering as many wires as possible.
    Evidence from separate recordings adds up; a recording that an explanation should fit but doesn't counts against it."""
    for c in caps: c.deglitched()
    # "pwm" only says that a wire ticks steadily, so any real protocol with enough evidence goes first
    left, out = sorted({p for c in caps for p in c.active}), []
    while left:
        total, best, seen, whole = {}, {}, {}, {}
        for c in caps:
            here = {}
            for r in hypotheses(c, [p for p in left if p in c.active]):
                k = _key(r)
                if k not in here or r["bits"] > here[k]["bits"]: here[k] = r
            for k, r in here.items():
                total[k] = total.get(k, 0) + r["bits"]; seen[k] = seen.get(k, 0) + 1
                if r["protocol"] == "i2c": whole[k] = whole.get(k, 0) + r["whole"] - 99 * r["broken"]
                if k not in best or (bool(r.get("data")), r["bits"]) > (bool(best[k].get("data")), best[k]["bits"]): best[k] = r
        best = {k: r for k, r in best.items() if not r.get("partial")}      # such recordings support, but never prove
        for k, r in best.items():
            pins = [q for v in r["pins"].values() for q in (v if isinstance(v, list) else [v])]
            able = sum(all(len(c.edges[p]) >= 8 for p in pins) for c in caps)
            best[k] = r = {**r, "bits": round(total[k] - PENALTY * max(0, able - seen[k]), 1)}
        # Plain clock + data is the loosest rule of all. If the same two wires also keep the much stricter I2C rules
        # (STARTs, 9-bit frames) in every recording, they are I2C.
        for k, r in best.items():
            if r["protocol"] == "i2c" and r["bits"] >= MIN_BITS:
                q = best.get(("spi", str(sorted(dict(sck=r["pins"]["scl"], data=[r["pins"]["sda"]]).items()))))
                if q and q["bits"] >= r["bits"]: r["bits"] = round(q["bits"] + 1, 1)
        # A third wire that hardly moves, like an LED, can pass for an SPI select or a second data wire. Whole I2C messages settle it:
        # two or more from START to STOP, 9 clocks for every byte, every byte acknowledged, and no broken rule in any recording.
        sure = {(r["pins"]["scl"], r["pins"]["sda"]) for k, r in best.items() if r["protocol"] == "i2c" and r["bits"] >= MIN_BITS and whole.get(k, 0) >= 2}
        best = {k: r for k, r in best.items() if r["protocol"] != "spi" or not any((r["pins"]["sck"], d) in sure for d in r["pins"]["data"])}
        # A lone clock wire also looks like a square wave, so an explanation that ties
        # more wires together wins, as long as it has enough evidence of its own.
        h = sorted((r for r in best.values() if r["bits"] >= MIN_BITS), key=lambda r: (-_wires(r), r["protocol"] == "pwm", -r["bits"]))
        if not h: break
        out.append(h[0])
        used = [q for v in h[0]["pins"].values() for q in (v if isinstance(v, list) else [v])]
        left = [p for p in left if p not in used]
    if left or not out: out.append(dict(protocol="unknown", bits=0, pins=dict(wires=left)))
    return out

def _sound(record, r, first, wires):
    """I2S swaps sides so rarely that a full recording may show it once, and then it looks like SPI. Record the clock with one other
    wire at a time: without the data there is room for several swaps."""
    sck, data = r["pins"]["sck"], r["pins"]["data"]
    for p in wires:
        if p == sck or data == [p]: continue
        for c in record(1 << sck | 1 << p, 1):
            proof = max((q for q in try_i2s(c.deglitched(), sck, p, []) if not q["partial"]), key=lambda q: q["bits"], default=None)
            if not proof: continue
            sd = [d for d in data if d != p]; seen = [q for c in first for q in try_i2s(c, sck, p, sd) if q["pins"].get("sd") in (sd, sd[0])]
            return {**proof, "pins": dict(sck=sck, ws=p, sd=sd[0] if len(sd) == 1 else sd), "data": max((q["data"] for q in seen), key=len, default=[])}
    return r

def _claimed(out): return {q for r in out if r["protocol"] != "unknown" for v in r["pins"].values() for q in (v if isinstance(v, list) else [v])}

def _behind(record, out, first, wires):
    """A busy bus can fill the recorder before a quieter one beside it says a word. Once the busy one has a name, stop watching it
    and record the wires that stayed silent, together. (Single wires are looked at one by one later.)"""
    rest = [p for p in range(8) if wires >> p & 1 and p not in _claimed(out) and not any(p in c.active for c in first)]
    if not _claimed(out) or len(rest) < 2: return []
    caps = record(sum(1 << p for p in rest), 1)
    return [r for r in guess(*caps) if _wires(r) > 1 and r["protocol"] != "unknown" and r.get("whole", 1)] if caps else []

def investigate(record, wires=0xFF, slow=10):
    """What a host does with a live bus. record(mask, slowdown) returns a few recordings of the wires in mask, made with
    Parrot's clock divided by slowdown. Look at everything first; look again at whatever is still unexplained:
    each wire alone (a busy neighbour can fill the recorder), and with a slower clock if the pauses overflow the timer."""
    first = record(wires, 1); out = guess(*first)
    for i, r in enumerate(out):
        if r["protocol"] == "spi" and "cs" not in r["pins"]:
            named = _claimed(x for x in out if x is not r)
            out[i] = r = _sound(record, r, first, [p for p in range(8) if wires >> p & 1 and p not in named])
            for x in out:
                if x["protocol"] == "unknown" and r["protocol"] == "i2s": x["pins"]["wires"] = [p for p in x["pins"]["wires"] if p != r["pins"]["ws"]]
    out = [r for r in out if r["protocol"] != "unknown" or r["pins"]["wires"]] + _behind(record, out, first, wires); taken = _claimed(out)
    for div in (1, slow):
        todo = [p for r in out if r["protocol"] == "unknown" for p in r["pins"]["wires"]]
        if not todo: break
        known = [r for r in out if r["protocol"] != "unknown"]; quiet = [p for p in range(8) if wires >> p & 1 and p not in taken and not any(p in c.active for c in first)]
        if div > 1:                                         # all the unexplained wires together, slower
            caps = record(sum(1 << p for p in todo), div)
            if any(dt >= GAP for c in first for _, dt in c.log) and caps: out = known + guess(*caps)
        elif len(todo) + len(known) + len(quiet) > 1:
            found = []
            for p in todo + quiet:
                caps = record(1 << p, div); g = guess(*caps) if caps else []
                found += [r for r in g if r["protocol"] not in ("unknown", "pwm")]
            got = [q for r in found for v in r["pins"].values() for q in [v]]
            rest = [p for p in todo if p not in got]; out = known + found + ([dict(protocol="unknown", bits=0, pins=dict(wires=rest))] if rest else [])
    return out or [dict(protocol="unknown", bits=0, pins=dict(wires=[]))]
