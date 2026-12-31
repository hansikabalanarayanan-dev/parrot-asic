"""Score the guesser on recordings of REAL devices, made by other people for the sigrok project.

    git clone https://github.com/sigrokproject/sigrok-dumps
    python3 evaluate_real.py sigrok-dumps [learn|exam|all] [-v]

Rules (committed before the exam half was ever run):
- Files are split by device folder. The learning half may be studied; the exam half may not.
- Each file is replayed the way Parrot would record it: 60 MHz time stamps, 128 changes, a timer that
  stops at 65535, starting after a silence, up to 5 recordings spread over the file. The host may also
  record fewer wires (the chip's wire mask) or run the chip 10 times slower, as in guesser.investigate().
- The right answer comes from the folder's name and README (LABELS below), never from the guesser.
- "right": the folder's protocol is among the explanations. "unknown": nothing was named.
  "wrong": something else was named. "pwm" only says that a wire carries a steady square wave.
- Skipped: more than 8 active wires, under 16 changes, or an analyzer that sampled too slowly to show
  the order of events (the shorter pulses under 3 samples). Parrot itself samples every wire at 60 MHz.
- JTAG was taught later, from one STM32 board and one EJTAG recording (learning half). Its two exam boards were run once,
  after the guesser was finished. Nearly all these files have only 1 or 2 samples per clock pulse, so the rule above is
  lifted for JTAG alone. "wires" counts the answers that also put the right name on every wire.
- I2S was taught later still, from the standard and evaluate.py only. The library has one usable I2S recording, in the exam half.
  It was run once, after the guesser was finished: right.
- Rules against wrong names (equal pulses, wires that never carry data) came next, from the learning half and a simulated remote in
  test.py. The exam half went from 40 to 44 of 60 "unknown" on untaught buses. It had been studied before, so this is not blind.
- DALI was taught after that. The library has one DALI recording (learning half): "unknown" before, right now. Part of it was in view.
- Looking behind a busy bus came last, from three recordings of one USB stick (learning half): 348 to 351 of 369. The exam half
  went from 93 to 94 of 139, not blind.
"""
import configparser, hashlib, re, sys, zipfile
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
from guesser import Capture, investigate
HZ = 60_000_000
TAUGHT = ("uart", "i2c", "spi", "ps2", "can", "onewire", "swd", "pwm", "ws2812")
LATER = ("usb", "nec", "jtag", "i2s", "dali")                       # taught after the exam: scored apart. For usb, nec and dali these recordings were in view, so never a blind result
# folder prefix -> what is on the wires; the longest match counts
LABELS = {**{k: k for k in TAUGHT}, "avr_isp": "spi", "dmx512": "uart", "arm_trace": "uart", "lens_mounts": "uart", "usb/hid/serial": "uart",
          "rfid/em4100/rdm630": "uart", "rfid/em4102/rdm630": "uart", "rfid/fk4100/rdm630": "uart", "led/ws281": "ws2812", "led/ws2801": "spi",
          "led/5050rgbset_led_strip": "relative", "display/ssd1306/ssd1306-i2c": "i2c", "display/ssd1306/ssd1306-spi": "spi", "display/st7735": "spi", "sdcard/spi_mode": "spi", "nfc/st25r39xx": "spi",
          "ir/nec": "nec", "jtag": "jtag", "jtag/cjtag": "relative", "i2s": "i2s", "dali": "dali", "usb/hid/mouse/logitech_rx250": "usb", "usb/hid/keyboard_mouse_combo": "usb", "usb/setup/usb_reset_and_setup_lowspeed": "usb",
          "misc/1mhz_clock": "pwm", "misc/square_wave": "pwm"}
# clock + data buses that are close relatives of SPI or I2C: calling them that is neither clearly right nor clearly wrong
for k in ("mdio microwire dac mouse_sensors caliper sle44xx avr_pdi tdm_audio aud vfd led/hub75 display xy2-100 signature sht7x "
          "nonstandard_eeproms ac97 jtag lpc").split(): LABELS.setdefault(k, "relative")

def label(rel):
    m = [k for k in LABELS if rel.startswith(k)]; return LABELS[max(m, key=len)] if m else "stranger"

def load(path):
    """-> (sample rate, wire names, change times in samples, wire levels after each change, first level)"""
    z = zipfile.ZipFile(path); cp = configparser.ConfigParser(strict=False); cp.read_string(z.read("metadata").decode(errors="replace"))
    s = cp["device 1"]; unit = int(s.get("unitsize", "1")); m = re.match(r"([\d.]+)\s*(\w*)", s["samplerate"])
    rate = float(m[1]) * {"": 1, "hz": 1, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}[m[2].lower()]
    names = {int(k[5:]) - 1: v for k, v in s.items() if re.fullmatch(r"probe\d+", k)}; cap = s.get("capturefile", "logic-1")
    parts = [n for n in z.namelist() if n == cap or re.fullmatch(re.escape(cap) + r"-\d+", n)]; parts.sort(key=lambda n: int(n[len(cap) + 1:] or 0))
    at, val, base, last, first = [], [], 0, None, 0
    for n in parts:                                 # a piece at a time: some files are gigabytes unpacked
        with z.open(n) as f:
            while chunk := f.read(unit << 22):
                raw = np.frombuffer(chunk, np.uint8); raw = raw[:len(raw) // unit * unit].reshape(-1, unit)[:, :4]
                if not len(raw): continue
                v = np.zeros(len(raw), np.uint32)
                for i in range(raw.shape[1]): v |= raw[:, i].astype(np.uint32) << (8 * i)
                if last is None: first = last = int(v[0])
                w = np.concatenate([np.array([last], np.uint32), v]); k = np.flatnonzero(w[1:] != w[:-1])
                at.append(k + base); val.append(v[k]); base += len(v); last = int(v[-1])
        if sum(map(len, at)) > 2_000_000: break     # plenty for five recordings
    if not at: return rate, names, np.array([], int), np.array([], np.uint32), 0
    return rate, names, np.concatenate(at), np.concatenate(val), first

class Replay:
    def __init__(s, path, sharp=3):
        s.rate, s.names, s.at, s.val, first = load(path); s.ok = False
        if len(s.at) < 16: return
        s.before = np.concatenate([[first], s.val[:-1]]).astype(np.uint32); flips = s.val ^ s.before
        s.pins = [b for b in range(32) if int(((flips >> b) & 1).sum()) >= 2]
        if not 1 <= len(s.pins) <= 8: return
        one = [np.diff(s.at[np.flatnonzero((flips >> b) & 1)]) for b in s.pins]
        s.ok = min(np.percentile(d, 20) for d in one) >= sharp
    def record(s, mask, slow, tries=5):
        use = [b for i, b in enumerate(s.pins) if mask >> i & 1]; m = np.uint32(sum(1 << b for b in use))
        k = np.flatnonzero((s.val ^ s.before) & m); at, val, before = s.at[k], s.val[k], s.before[k]
        if len(at) < 16: return []
        gap = np.diff(at); long = np.flatnonzero(gap > 8 * np.median(gap)) + 1
        starts = sorted({0, *(int(long[i * len(long) // tries]) for i in range(tries) if len(long))})[:tries]
        pack = lambda x: sum((int(x) >> b & 1) << i for i, b in enumerate(s.pins) if mask >> i & 1); out = []
        for a in starts:
            t = np.round(at[a:a + 128] * (HZ / slow / s.rate)).astype(np.int64); d = np.minimum(np.diff(t, prepend=t[0]), 65535)
            if len(d) >= 16: out.append(Capture(pack(before[a]), [(pack(v), max(1, int(x))) for v, x in zip(val[a:a + 128], d)], HZ // slow))
        return out

def half(path, root):
    rel = path.relative_to(root); key = "/".join(rel.parts[:2]) if len(rel.parts) > 2 else str(rel)
    return "exam" if hashlib.sha256(key.encode()).digest()[0] & 1 else "learn"

def run(root, which, verbose=False):
    root = Path(root); table = defaultdict(Counter)
    for p in sorted(root.rglob("*.sr")):
        rel = str(p.relative_to(root)); want = label(rel)
        if which != "all" and half(p, root) != which: continue
        try: r = Replay(p, 1 if want == "jtag" else 3)
        except (KeyError, ValueError, zipfile.BadZipFile): table[want]["skipped"] += 1; continue    # no logic data inside
        if not r.ok: table[want]["skipped"] += 1; continue
        g = investigate(r.record, (1 << len(r.pins)) - 1); said = {x["protocol"] for x in g}; named = said - {"unknown", "pwm"}
        if want in TAUGHT + LATER: res = "right" if want in said else "wrong" if named else "unknown"
        else: res = "wrong" if named else "unknown"
        table[want][res] += 1
        for x in g:                                             # RTCK is the chip's own copy of TCK
            if x["protocol"] == want == "jtag": table[want]["wires"] += all(r.names.get(r.pins[q], "").upper().replace("RTCK", "TCK") == w.upper() for w, q in x["pins"].items())
        if verbose: print(res, want, rel, [(x["protocol"], x["bits"], x["pins"]) for x in g], [r.names.get(b, "?") for b in r.pins], f"{r.rate/1e6:g} MHz")
    return table

if __name__ == "__main__":
    which = next((a for a in sys.argv[2:] if a in ("learn", "exam", "all")), "all")
    t = run(sys.argv[1], which, "-v" in sys.argv); tot = Counter()
    print(f"{which} half" if which != "all" else "all files")
    for k in TAUGHT:
        c = t[k]; n = c["right"] + c["wrong"] + c["unknown"]; tot += c
        if n: print(f"  {k:9s} right {c['right']:3d} of {n:<3d}  unknown {c['unknown']:3d}  wrong {c['wrong']:3d}")
    n = tot["right"] + tot["wrong"] + tot["unknown"]
    print(f"buses it knows: right {tot['right']} of {n} ({100*tot['right']/n:.1f}%), unknown {tot['unknown']}, wrong {tot['wrong']}")
    for k in LATER:
        c = t[k]; n = c["right"] + c["wrong"] + c["unknown"]
        if n: print(f"taught later, {k}: right {c['right']} of {n}, unknown {c['unknown']}, wrong {c['wrong']}" + (f", wires {c['wires']}" if k == "jtag" else ""))
    c = t["stranger"]; n = c["wrong"] + c["unknown"]
    print(f"buses it was never taught: correctly 'unknown' {c['unknown']} of {n} ({100*c['unknown']/n:.1f}%)")
    c = t["relative"]; print(f"relatives of SPI and I2C (not scored): {c['wrong']} given a name, {c['unknown']} unknown"); print("skipped:", sum(c["skipped"] for c in t.values()))
