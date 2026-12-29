"""10 Mbit Ethernet on the chip: random short frames, checked by our own receiver, by zlib's CRC and by Wireshark's tshark if installed.
python3 test/exam/ethernet_check.py [frames]"""
import random, shutil, struct, subprocess, sys, tempfile
from chip import Chip
import programs                                                 # puts tools/ on the path
from protocols import eth_tx
import ethernet as N

def send(c, f, middle, pad, shift=6):
    """The host: start the engine, fill its queue during the preamble, then send every byte as soon as the queue has room for it."""
    data, due = N.host_bytes(f, middle), N.due(middle, pad)
    c("reset"); c.wr(4, 0); c.wr(5, *[b for w in eth_tx(0, middle, pad) for b in (w >> 8, w & 255)]); c.wr(0x10, 3, 0, 1); c("log_clear")
    c.wr(1, 1); t0 = c("now") - 12; c("select", 1); p = c("spi_buf"); c.mem.write(c.st, b"\x93", p); c("shift", 1)
    for k in range(len(data)):
        wait = -1 if k < 4 else t0 + due[k - 4] + shift - 56 - c("now")                          # done just after the engine took a byte
        if wait > 0: c("run", int(wait))
        c.mem.write(c.st, bytes([data[k]]), p); c("shift", 1)
    c("select", 0); c("run", 4000); n = c("log_len"); p = c("log_buf")
    return [(t, v & 1) for t, v, _ in struct.iter_unpack("<dII", c.mem.read(c.st, p, p + 16 * n))], bool(c.rd(2)[0] & 0x10)

def tshark(frames):
    """Wireshark's own check of the sums, which knows nothing about Parrot."""
    with tempfile.NamedTemporaryFile(suffix=".pcap") as h:
        h.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1) + b"".join(struct.pack("<IIII", i, 0, len(f), len(f)) + f for i, f in enumerate(frames))); h.flush()
        r = subprocess.run(["tshark", "-r", h.name, "-o", "eth.fcs:Always", "-o", "eth.check_fcs:TRUE", "-T", "fields", "-e", "eth.src", "-e", "eth.type", "-e", "eth.fcs.status"], capture_output=True, text=True)
    return [x.split("\t") for x in r.stdout.splitlines()]

if __name__ == "__main__":
    c, r, got = Chip(), random.Random(10), []; count = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    for i in range(count):
        src = [r.randrange(256) & 0xFC | 2] + [r.randrange(256) for _ in range(5)]; f, m, pad = N.frame(src, 0x88B5, b"Parrot!" if i == 0 else bytes(r.randrange(256) for _ in range(r.randrange(1, 8))))
        log, late = send(c, f, m, pad, r.choice([-4, 6, 16])); g, err = N.receive(log); assert g == f and not late, (i, late, g.hex(), f.hex()); assert err < 1, err; got.append(g)
    print(f"{count} of {count} frames received whole, check sum right, every bit within {err:.1f} ns")
    if shutil.which("tshark"):
        t = tshark(got); assert len(t) == count and all(x[2] in ("1", "Good") and x[1] == "0x88b5" for x in t), t[:3]
        bad = tshark([got[0][:20] + bytes([got[0][20] ^ 1]) + got[0][21:]]); assert bad[0][2] in ("0", "Bad"), bad
        print(f"Wireshark: {count} of {count} good, and it calls a frame with one wrong bit bad")
