# SPDX-License-Identifier: Apache-2.0
"""Does P.can_ack answer real CAN traffic in the right bit? Plays the sigrok project's recordings of a Microchip CAN demo board
into the chip (src/*.v as WebAssembly, see demo/chip) with the real acknowledge bits taken out, and compares what the chip does
with what the real node did. sigrok's decoder says where the acknowledge bits are.

    sudo apt install sigrok-cli; pip install wasmtime numpy
    git clone https://github.com/sigrokproject/sigrok-dumps
    python3 test/can_ack_real.py sigrok-dumps [4 = play four times faster, as if the bus ran at 500 kbit/s]
"""
import re, struct, subprocess, sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]; sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "test/exam")]
import protocols as P
from chip import Chip
from evaluate_real import load
RX, TX, HZ = 6, 2, 60_000_000

def replay(path, wire, baud, fast=1):
    """-> samples per bit, real acknowledge bits [(fall, rise)], what the chip pulled low [(fall, rise)], status register"""
    rate, names, at, val, first = load(path); b = next(k for k, v in names.items() if v == wire); bit = rate / baud
    r = subprocess.run(["sigrok-cli", "-i", str(path), "-P", f"can:can_rx={wire}:nominal_bitrate={baud}", "-A", "can", "--protocol-decoder-samplenum"], capture_output=True, text=True).stdout
    slots = [int(a) for a in re.findall(r"^(\d+)-\d+ can-1: ACK slot: ACK", r, re.M)]
    level = [first >> b & 1] + [int(v) >> b & 1 for v in val]; ev = [(0, level[0])] + [(int(t), v) for t, v, o in zip(at, level[1:], level) if v != o]
    real, left, k = [], [ev[0]], 0
    for a, z in zip(ev[1:], ev[2:] + [(ev[-1][0] + bit, 1)]):            # take out each low pulse that begins at an acknowledge bit
        while k < len(slots) and slots[k] < a[0] - bit / 2: k += 1
        if k < len(slots) and a[1] == 0 and abs(slots[k] - a[0]) < bit / 2: real.append((a[0], z[0]))
        elif not (real and a[0] == real[-1][1]): left.append(a)
    play, skip, last = [], 0, 0                                         # long silences are cut to 60 bits
    for t, v in left: skip += max(0, t - last - 60 * bit); play.append((t - skip, v, skip)); last = t
    c = Chip(); prog = P.can_ack(RX, TX); tick = round(HZ / baud / fast); k = HZ / rate / fast; c("drive", 1 << RX, 1 << RX)
    c.wr(4, 0); c.wr(5, *[x for w in prog for x in (w >> 8, w & 255)]); c.wr(0x10, tick & 255, tick >> 8, 1 << TX)
    c.wr(0x14, RX | 0x80 | 0x20, 0, prog.labels["edge"], RX | TX << 3); c.wr(1, 1); c("run", 20); c("log_clear"); t0 = c("now"); said, old = [], 1
    for i in range(0, len(play), 20000):
        part = play[i:i + 20000]; p = c("play_buf"); c.mem.write(c.st, b"".join(struct.pack("<dII", t0 + t * k, v << RX, 1 << RX) for t, v, _ in part), p)
        c("set_play", len(part)); c("run", int(t0 + part[-1][0] * k - c("now")) + (1 if i + 20000 < len(play) else 30 * tick))
        n, p = c("log_len"), c("log_buf")
        for t, v, _ in struct.iter_unpack("<dII", c.mem.read(c.st, p, p + 16 * n)):
            if v >> TX & 1 != old: said.append((t - t0) / k); old ^= 1
        c("log_clear")
    begin, skips = np.array([t for t, *_ in play]), [s for *_, s in play]
    said = [t + skips[int(np.searchsorted(begin, t, "right")) - 1] for t in said]
    return bit, real, list(zip(said[::2], said[1::2])), c.rd(2)[0]

if __name__ == "__main__":
    fast = float(sys.argv[2]) if len(sys.argv) > 2 else 1; right = total = extra = 0; off = []; root = Path(sys.argv[1]) / "can"
    for f in sorted((root / "microchip_mcp2515dm-bm").glob("*.sr")):
        bit, real, said, status = replay(f, "CAN_RX", 125_000, fast); d = [[(s[0] - r[0]) / bit for s in said if abs(s[0] - r[0]) < bit / 2] for r in real]
        n = sum(len(x) == 1 for x in d); more = len(said) - sum(map(len, d)); off += sum(d, []); right += n; total += len(real); extra += more
        assert status == 0; print(f"{f.name}: {n} of {len(real)} frames acknowledged in the right bit, {more} other pulses")
    print(f"total: {right} of {total}, other pulses: {extra}; the chip begins {min(off):.2f} to {max(off):.2f} bits after the real node did")
    fd = sorted((root / "can_fd").rglob("*.sr")); quiet = 0
    for f in fd: _, _, said, status = replay(f, "CAN_L", 1_000_000, .5); quiet += not said and status == 0b101
    print(f"CAN FD: stopped with the flag up and touched nothing in {quiet} of {len(fd)}"); sys.exit(right != total or extra > 0 or quiet != len(fd))
