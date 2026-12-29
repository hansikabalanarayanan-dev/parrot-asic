"""The chip for the exam: src/*.v in WebAssembly (demo/chip), which CI compares with a Verilog simulator clock by clock."""
import os, re, shutil, struct, subprocess, tempfile
from pathlib import Path
import wasmtime
import numpy as np
ROOT = Path(__file__).resolve().parents[2]

class Chip:
    def __init__(self):
        self.st = wasmtime.Store(); m = wasmtime.Module.from_file(self.st.engine, str(ROOT / "demo/chip/chip.wasm"))
        self.x = wasmtime.Instance(self.st, m, [wasmtime.Func(self.st, i.type, lambda *a: 0) for i in m.imports]).exports(self.st)
        self.mem = self.x["memory"]; self("_initialize"); self("reset"); assert self.rd(0)[0] == 0xB2
    def __call__(self, f, *a): return self.x[f](self.st, *a)
    def xf(self, d):
        p = self("spi_buf"); self.mem.write(self.st, bytes(d), p); self("spi", len(d)); return list(self.mem.read(self.st, p, p + len(d)))
    def wr(self, a, *v): self.xf([128 | a, *v])
    def rd(self, a, n=1): return self.xf([a] + [0] * n)[1:]
    def play(self, prog, tick, mask, data, after, every=0, patience=1):
        """Run one program, feed it like a microcontroller would. -> [(clock, level of the eight wires)], end, late flag"""
        self("reset"); self("drive", 0, 0); self.wr(4, 0); self.wr(5, *[b for w in prog for b in (w >> 8, w & 255)])
        self.wr(0x10, tick & 255, tick >> 8, mask); self.wr(1, 1); self("run", 20); self("log_clear"); t0 = self("now"); self("run", 100); i = 0      # the analyzer starts once the wires are idle
        if every:                                              # a fast steady stream: the host sends one byte each time the chip needs one
            p = self("spi_buf"); self.mem.write(self.st, bytes([0x93] + data), p); self("stream", len(data) + 1, every); i = len(data)
        limit = self("now") + (tick * 300 + 2000) * (len(data) + 4) * patience
        def stuck():
            if self("now") > limit: raise RuntimeError(f"the program stopped taking bytes after {i} of {len(data)}")
        while i < len(data):
            stuck()
            n = min(4 - (self.rd(0x15)[0] >> 4 & 7), len(data) - i)
            if n: self.wr(0x13, *data[i:i + n]); i += n
            else: self("run", min(tick, 2000))
        while self.rd(0x15)[0] >> 4 & 7: stuck(); self("run", tick)
        self("run", after); late = bool(self.rd(2)[0] & 0x10); n = self("log_len"); p = self("log_buf"); b = self.mem.read(self.st, p, p + 16 * n)
        return [(t - t0, v) for t, v, _ in struct.iter_unpack("<dII", b)], int(self("now") - t0), late

FIXED = tempfile.mkdtemp()                                                                      # sigrok's own SWIM decoder asks for the sample rate before
for n in ("swim",):                                                                           # sigrok has told it, and stops. This copy asks a moment later.
    shutil.copytree(f"/usr/share/libsigrokdecode/decoders/{n}", f"{FIXED}/{n}"); p = f"{FIXED}/{n}/pd.py"; s = open(p).read()
    a, b = "        if not self.samplerate:\n            raise SamplerateError('Cannot decode without samplerate.')\n", "            self.samplerate = value\n"
    assert s.count(a) == s.count(b) == 1; open(p, "w").write(s.replace(a, "\n    def begin(self):\n").replace(b, b + "            self.begin()\n"))

def sigrok(log, end, clock, hz, dec, ann):
    """Sample the wires at hz like a logic analyzer and let one of sigrok's decoders read them."""
    t = np.array([a for a, _ in log]); v = np.array([b for _, b in log], np.uint8)
    at = np.arange(0, end, clock / hz); s = v[np.clip(np.searchsorted(t, at, "right") - 1, 0, None)]
    with tempfile.NamedTemporaryFile(suffix=".bin") as f:
        s.tofile(f.name)
        r = subprocess.run(["sigrok-cli", "-I", f"binary:numchannels=8:samplerate={round(hz)}", "-i", f.name, "-P", dec, *(["-A", ann] if ann else [])], capture_output=True, text=True, env=dict(os.environ, SIGROKDECODE_DIR=FIXED))
    return [x.split(": ", 1)[1] for x in r.stdout.splitlines() if ": " in x] + (["STDERR " + r.stderr.strip()[-300:]] if r.stderr.strip() else [])
