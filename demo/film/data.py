"""Every wave in the film comes from here: real recordings, and what the chip's Verilog did with them.   python3 data.py path/to/sigrok-dumps > data.js"""
import ast, json, random, sys
from pathlib import Path
R = Path(__file__).resolve().parents[2]; sys.path[:0] = [str(R / "test/exam"), str(R / "tools")]
import exam, ethernet_check as E, ethernet as N, copycat
from chip import Chip
from guesser import Capture, guess
from protocols import nec_tx, replay
from evaluate_real import Replay
c, D = Chip(), {}; wave = lambda e, hz: [[round(t / hz * 1e6, 3), v] for t, v in e]                  # microseconds
def edges(cap):
    t, out = 0, []
    for i, (v, d) in enumerate(cap.log):
        if i: t += d
        out.append((t, v & 1))
    return out
recs = [ast.literal_eval(x) for x in (R / "arduino/recordings/remote_buttons_1_to_5.txt").read_text().splitlines() if x[0] == "["]
caps = [Capture(r[0], r[1:], 2_000_000) for r in recs if len(r) > 8]; one = [guess(x)[0] for x in caps]; g = guess(*caps)[0]
D["heard"] = wave(edges(caps[0]), 2e6); D["buttons"] = [x["data"][0] for x in one]; D["bits"] = g["bits"]; D["name"] = g["protocol"]
a = g["data"][0]; n = 0x5A; hz = 4e6; tick = round(hz / 38e3 / 2); log, end, late = c.play(nec_tx(0), tick, 1, [a[0], a[1], n, 255 - n], 320000, patience=9); assert not late
up = [t for t, v in log if v & 1]; m = [[up[0], 0]]                                                    # what a receiver sees: light without its flicker
for p, q in zip(up, up[1:]):
    if q - p > 4 * tick: m[-1][1] = p + tick; m.append([q, 0])
m[-1][1] = up[-1] + tick; e = [(x - up[0], v) for s in m for x, v in zip(s, (0, 1))]; back = guess(Capture(1, [(v, 0 if not i else round(t - e[i - 1][0])) for i, (t, v) in enumerate(e)], hz))[0]
assert back["protocol"] == "nec" and back["data"][0][2] == n; D["pressed"] = wave(e, hz); D["press"] = n
r = Replay(Path(sys.argv[1]) / "am230x/am2302/am2302_1mhz.sr"); cap = r.record((1 << len(r.pins)) - 1, 10)[0]; bit = cap.active[0]
ev = [(t, v >> bit & 1) for t, v in [(sum(d for _, d in cap.log[1:i + 1]), v) for i, (v, _) in enumerate(cap.log)]]; ev = [x for i, x in enumerate(ev) if not i or x[1] != ev[i - 1][1]]
L = [round(b[0] - a[0]) for a, b in zip(ev, ev[1:])]; k = 60e6 / cap.hz; L = [round(x * k) for x in L]; tick, data = copycat.wire(L); log, end, late = c.play(replay(0, 1 - ev[0][1]), tick, 1, data, L[-1] + 40 * tick)
h = [(t, v & 1) for t, v in log]; h = [x for i, x in enumerate(h) if i and x[1] != h[i - 1][1]]; h = [(t - h[0][0], v) for t, v in h]; assert not late and len(h) == len(ev), (late, len(h), len(ev))
D["unknown"] = wave(ev, cap.hz); D["copy"] = wave(h, 60e6); D["worst"] = max(abs(x[0] - y[0]) for x, y in zip(D["unknown"], D["copy"])); D["call"] = guess(cap)[0]["protocol"]
D["exam"] = {}
for name in sorted(exam.E):
    q = exam.E[name](random.Random(f"{name} 0")); got = {}
    play = c.play
    def spy(*a, **k): got["log"] = play(*a, **k); return got["log"]
    c.play = spy; ok = exam.run(c, name, 0)[0]; c.play = play; assert ok, name
    log = got["log"][0]; act = [i for i in range(8) if len({v >> i & 1 for _, v in log[2:]}) > 1][:3]; w = []
    for i in act:
        x = [(t, v >> i & 1) for t, v in log]; w.append([y for j, y in enumerate(x) if not j or y[1] != x[j - 1][1]])
    busy = max(w, key=len); t0 = busy[1][0]; t1 = busy[min(len(busy) - 1, 26)][0]; D["exam"][name] = [[[round((t - t0) / (t1 - t0), 4), v] for t, v in x if t <= t1] for x in w]
f, mid, pad = N.frame([2, 0x50, 0x41, 0x52, 0x52, 0x4F], 0x88B5, b"Parrot!"); log, late = E.send(c, f, mid, pad); assert N.receive(log)[0] == f and not late; t = E.tshark([f]); assert t[0][2] in ("1", "Good")
D["eth"] = wave([(x - log[1][0], v) for x, v in log[1:]], 60e6); D["frame"] = f.hex(); print("const D=" + json.dumps(D, separators=(",", ":")) + ";"); print({k: (v if not isinstance(v, (list, dict)) or k == "buttons" else len(v)) for k, v in D.items()}, file=sys.stderr)
