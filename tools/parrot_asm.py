"""Parrot assembler. One instruction per line; '@' in front = wait for the next tick.

  set PIN 0|1|z|t      drive low / high / release / toggle
  out PIN [msb] [od]   shift one bit out (od = open drain)
  in PIN [msb]         shift one bit in
  wait PIN 0|1 [sync|half]   wait for a level, optionally restart the tick timer
  jmp [x--|y--|txe|rxf|pin|!pin|flag|match|rx0] LABEL
                       (match: byte in rx equals our address; rx0: last bit received)
  ldi x|y N ; pull ; push ; sync [half] ; mov x|y|tx|rx tx|rx ; flag ; halt ; nop
"""
CONDS = {"x--": 1, "y--": 2, "txe": 3, "rxf": 4, "pin": 5, "!pin": 6, "flag": 7,
         "match": 0, "rx0": 1}
MOVS = {("x", "tx"): 0, ("y", "tx"): 1, ("tx", "rx"): 2, ("rx", "tx"): 3}

class Program(list):
    """List of 16-bit words plus the addresses of its labels."""
    labels = {}

def assemble(text, **pins):
    lines, labels = [], {}
    for n, raw in enumerate(text.splitlines(), 1):
        s = raw.split(";")[0].strip()
        while ":" in s:
            lab, s = (t.strip() for t in s.split(":", 1))
            if lab in labels: raise SyntaxError(f"line {n}: duplicate label {lab}")
            labels[lab] = len(lines)
        if s: lines.append((n, s))
    if len(lines) > 64: raise SyntaxError(f"program is {len(lines)} words, max 64")
    def pin(t):
        v = pins[t] if t in pins else int(t)
        if not 0 <= v <= 7: raise ValueError("pin must be 0-7")
        return v
    def opts(a, allowed):
        bad = set(a) - set(allowed)
        if bad: raise ValueError(f"unknown option {bad}")
        return a
    def one(s):
        at = s.startswith("@"); op, *a = s.lstrip("@ ").split()
        w = 0x800 if at else 0
        if op == "nop": pass
        elif op == "set": w |= 0x1000 | "01zt".index(a[1]) << 4 | pin(a[0])
        elif op in ("out", "in"):
            o = opts(a[1:], ("msb", "od") if op == "out" else ("msb",))
            w |= (0x2000 if op == "out" else 0x3000) | ("msb" in o) << 4 | ("od" in o) << 3 | pin(a[0])
        elif op == "wait":
            o = opts(a[2:], ("sync", "half"))
            w |= 0x4000 | bool(o) << 4 | ("half" in o) << 5 | int(a[1]) << 3 | pin(a[0])
        elif op == "jmp": w |= 0x5000 | (CONDS[a[0]] if len(a) == 2 else 0) << 8 | (a[0] in ("match", "rx0")) << 7 | labels[a[-1]]
        elif op == "ldi":
            v = int(a[1], 0)
            if not 0 <= v <= 255: raise ValueError("constant must be 0-255")
            w |= 0x6000 | {"x": 0, "y": 1}[a[0]] << 8 | v
        elif op == "pull": w |= 0x7000
        elif op == "push": w |= 0x8000
        elif op == "sync": w |= 0x9000 | ("half" in opts(a, ("half",)))
        elif op == "halt": w |= 0xA000
        elif op == "flag": w |= 0xA001
        elif op == "mov": w |= 0xB000 | MOVS[tuple(a)]
        else: raise ValueError("unknown instruction")
        return w
    out = Program(); out.labels = labels
    for n, s in lines:
        try: out.append(one(s))
        except (KeyError, ValueError, IndexError) as e: raise SyntaxError(f"line {n}: '{s}': {e}") from None
    return out
