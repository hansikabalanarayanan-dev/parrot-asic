"""Copy a signal without knowing what it is.

When the guesser says "unknown", Parrot can still do what a parrot does: repeat what it heard. This turns one wire of a
recording into bytes for the 'replay' program (same wire, same levels) or 'replay_ir' (an infrared LED with its 38 kHz
carrier). It also measures the pulses, which is where working out a new code by hand begins.

    lengths = changes(cap, pin)                  # clocks between changes
    tick, data = wire(lengths)                   # load replay(pin) with this tick, then send data
    tick, data = infrared(lengths, cap.hz)       # load replay_ir(led)
"""
from statistics import median
MIN_TICK = 16                                               # clocks: the longest path between two timed instructions fits in this

def changes(cap, pin):
    """Clocks between changes on this wire. 65535 is where the recorder's timer stops, so a pause may have been longer."""
    t = [t for t, _ in cap.edges[pin]]; return [b - a for a, b in zip(t, t[1:])]

def _two(n): return [n >> 8, n & 255]

def wire(lengths, steps=32):
    """-> (tick, bytes). The shortest pulse becomes about 'steps' ticks. The first change comes 32 ticks after the start."""
    tick = max(MIN_TICK, min(lengths) // steps, max(lengths) // 65000 + 1); out, t, done = _two(31), 0, 0
    for n in lengths:                                       # round each moment, not each length, so that errors never add up
        t += n; k = max(1, round(t / tick) - done); done += k; out += _two(k - 1)
    return tick, out

def infrared(lengths, hz, carrier=38e3):
    """-> (tick, bytes) for lengths = light, dark, light ... Lengths become whole carrier flashes."""
    tick = round(hz / carrier / 2); out, t, done = [], 0, 0
    for n in lengths: t += n; k = max(1, round(t / tick / 2) - done); done += k; out += _two(k)
    return tick, out

def describe(cap, pin):
    """Which pulse lengths the signal is built from: [(level, microseconds, how many)], shortest first."""
    out = []
    for lv in (0, 1):
        group = []
        for x in sorted(x for x, v in cap.pulses(pin) if v == lv) + [None]:
            if group and (x is None or x > 1.25 * group[0] + 2): out.append((lv, round(median(group) / cap.hz * 1e6, 1), len(group))); group = []
            group.append(x)
    return sorted(out, key=lambda g: g[1])
