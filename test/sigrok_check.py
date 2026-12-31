# SPDX-License-Identifier: Apache-2.0
"""A second opinion on what Parrot says: the sigrok project's decoders, which share no code with this one.

    sudo apt install sigrok-cli
    rm -f bus.log; make BUS_LOG=$PWD/bus.log
    python3 sigrok_check.py bus.log
"""
import json, re, subprocess, sys, tempfile
from collections import Counter

def sigrok(rec, hz, dec, ann):
    """Sample the pins like a logic analyzer at hz, then run a decoder and return its annotations."""
    w, out, k = rec["wave"], bytearray(), 0; t0, step = w[0][0], 1e9 / hz
    level = lambda s: int(re.sub("[^01]", "1", s), 2)                               # an undriven wire has a pull-up
    for i in range(int((rec["end"] - t0) / step)):
        while k + 1 < len(w) and w[k + 1][0] <= t0 + i * step: k += 1
        out.append(level(w[k][1]))
    with tempfile.NamedTemporaryFile(suffix=".bin") as f:
        f.write(out); f.flush()
        r = subprocess.run(["sigrok-cli", "-I", f"binary:numchannels=8:samplerate={hz}", "-i", f.name, "-P", dec, "-A", ann], capture_output=True, text=True)
    return [x.split(": ", 1)[1] for x in r.stdout.splitlines() if ": " in x]

def opts(rec): return "".join(f":{k}={v}" for k, v in {**rec["pins"], **rec["opt"]}.items())
hexes = lambda a: [int(x, 16) for x in a if re.fullmatch(r"[0-9A-Fa-f]{1,2}", x)]

def check(r):
    k, said, o = r["kind"], r["said"], opts(r)
    if k == "uart": got = hexes(sigrok(r, 20_000_000, "uart" + o, "uart=tx-data")); return got == said, got
    if k == "spi":
        got = {w: hexes(sigrok(r, 60_000_000, "spi" + o, f"spi={w}-data")) for w in ("mosi", "miso")}; return got == said, got
    if k == "i2c":
        got = []
        for x in sigrok(r, 20_000_000, "i2c" + o, "i2c=start:repeat-start:stop:ack:nack:address-read:address-write:data-read:data-write"):
            if m := re.match(r"Address (read|write): (\w+)", x): got.append(("R" if m[1] == "read" else "W") + m[2])
            elif m := re.match(r"Data \w+: (\w+)", x): got.append(int(m[1], 16))
            elif x in ("Start", "Start repeat", "Stop", "ACK", "NACK"): got.append({"Start": "START", "Start repeat": "RESTART", "Stop": "STOP"}.get(x, x))
        return got == said, got
    if k == "ws2812":                                                               # the strip expects green, red, blue
        got = [x for x in sigrok(r, 50_000_000, "rgb_led_ws281x" + o, "rgb_led_ws281x") if x.startswith("#")]
        return got == ["#%02x%02x%02x" % (said[1], said[0], said[2])], got
    if k == "jtag":                                                                 # the chip under test shifts its ID out, lowest bit first
        got = "".join(sigrok(r, 60_000_000, "jtag" + o, "jtag=bit-tdo")); return f"{said:032b}"[::-1] in got, got
    if k == "i2s":
        got = sigrok(r, 60_000_000, "i2s" + o, "i2s"); return got == [f"{side} channel: {v:08x}" for f in said for side, v in zip(("Left", "Right"), f)], got
    if k == "dali":                                                                 # address, command, and the lamp's answer
        got = [int(x.split()[-1], 16) for x in sigrok(r, 1_000_000, "dali" + o, "dali=raw") if x.startswith(("Raw data", "Reply"))]; return got == said, got
    if k == "nec":                                                                  # sigrok removes the 38 kHz carrier itself
        got = sigrok(r, 1_000_000, "ir_nec" + o + ":polarity=active-high:cd_freq=38000", "ir_nec=addr:cmd:addr-inv:cmd-inv:warnings")
        t = " ".join(got); return all(re.search(rf"\b{n}: 0x{v:02X}\b", t, re.I) for n, v in (("Address", said[0]), ("Command", said[2]))), got
    if k == "usb":
        o = f":dp={r['pins']['dp']}:dm={r['pins']['dm']}:signalling=low-speed"
        got = sigrok(r, 30_000_000, f"usb_signalling{o},usb_packet:signalling=low-speed", "usb_packet")
        full = [x for x in got if re.match(r"(SETUP|IN|OUT) ADDR|DATA[01] \[|(ACK|NAK)$", x)]
        return full == said and not any("ERR" in x.upper() or "INVALID" in x.upper() for x in got), full
    if k == "swd": got = sigrok(r, 60_000_000, "swd" + o, "swd"); return any(f"{said:08x}" in x.lower() for x in got) and "OK" in " ".join(got), got
    if k == "onewire":
        got = sigrok(r, 4_000_000, "onewire_link" + o + ",onewire_network", "onewire_network")
        return any("0x%016x" % int.from_bytes(bytes(said), "little") in x.lower() for x in got) and any("Read ROM" in x for x in got), got
    if k == "can":
        got = sigrok(r, 20_000_000, "can" + o, "can"); t = " | ".join(got)
        data = [int(m, 16) for m in re.findall(r"Data byte \d+: 0x(\w+)", t)]
        ident = re.search(r"Identifier: \d+ \(0x(\w+)\)", t); return bool(ident) and int(ident[1], 16) == said["id"] and data == said["data"] and "error" not in t.lower() and ("ACK slot: ACK" in t or not said.get("acked")), got

if __name__ == "__main__":
    good, all_, spoiled = Counter(), Counter(), 0
    for line in open(sys.argv[1]):
        r = json.loads(line); ok, got = check(r); all_[r["kind"]] += 1; good[r["kind"]] += ok
        w = r["wave"]; m = len(w) // 2; bad = dict(r); bad["wave"] = [(t, v if t < w[m][0] or t > w[m][0] + (r["end"] - w[0][0]) * .1 else w[m - 1][1]) for t, v in w]
        spoiled += not check(bad)[0]                                                # freeze the wires for a tenth of the time: must be noticed
        if not ok: print("DIFFERENT", r["kind"], r["opt"], "said", r["said"], "sigrok read", got)
    for k in all_: print(f"{k:8s} {good[k]} of {all_[k]} read by sigrok exactly as sent")
    n = sum(all_.values()); print(f"total    {sum(good.values())} of {n}; with a tenth of the signal frozen, {n - spoiled} of {n} still match (should be 0)")
    sys.exit(good != all_ or spoiled != n)
