"""Plant one bug at a time in a copy of the chip and check that the proofs or tests notice.
Usage: python3 tools/mutate.py   (needs yowasp-yosys, z3 and everything the tests need)"""
import re, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
BUGS = [  # file, original text, broken text
    ("engine.v", "(half ? {1'b0,period[15:1]} : period) - 16'd1; pend", "(half ? {1'b0,period[15:1]} : period); pend"),
    ("engine.v", "tmr  <= tick ? period-16'd1", "tmr  <= tick ? period"),
    ("engine.v", "(op==PULL & tx_empty) |", ""),
    ("engine.v", "| (op==PUSH & rx_full)", ""),
    ("engine.v", "oe[pin]  <= ~(ir[3] & bit_out);", "oe[pin]  <= 1'b1;"),
    ("engine.v", "if (go & at & pend) late <= 1'b1;", ""),
    ("engine.v", "3'd6: taken = ~pins[jpin];", "3'd6: taken = pins[jpin];"),
    ("engine.v", "(rxsr[7:1] == match[7:1])", "(rxsr[7:2] == match[7:2])"),
    ("engine.v", "pins[trap_lpin] == trap_lvl & prev", "1'b1 | prev"),
    ("engine.v", "wire bit_out = ir[4] ? txsr[7] : txsr[0];", "wire bit_out = txsr[0];"),
    ("engine.v", "pend<=0; tmr<=period-16'd1; oe<=0;", "pend<=0; tmr<=period-16'd1;"),
    ("engine.v", "assign full=count[2];", "assign full=1'b0;"),
    ("project.v", "d1=ee[15:8]&mask[1]", "d1=ee[15:8]"),
    ("project.v", "d0=ee[7:0]&mask[0]", "d0=ee[7:0]"),
    ("project.v", ".pop(rd_start&fsel)", ".pop(we&fsel)"),
    ("project.v", "cpop & cbyte==2", "cpop & cbyte==1"),
    ("listener.v", "dt <= hit ? 16'd1", "dt <= hit ? 16'd0"),
    ("listener.v", "armed & hit & count!=FULL", "armed & hit"),
    ("listener.v", "if (~&edges[i]) edges[i]<=edges[i]+16'd1;", "if (armed && count!=FULL) edges[i]<=edges[i]+16'd1;"),
    ("listener.v", "(sel==2) ? 3'd3 : 3'd7", "3'd0"),
    ("listener.v", "dt >= {quiet,8'd0}", "1'b1"),
    ("listener.v", "|(chg & watch)", "|chg"),
    # bugs in programs and host tools, written as "tools/<file>"
    ("tools/protocols.py", "        @ in dio            ;", "        @ in dio msb        ;"),
    ("tools/protocols.py", "  read: set dio z\n", "  read: nop\n"),
    ("tools/protocols.py", "        ldi y 79\n", "        ldi y 74\n"),
    ("tools/protocols.py", "        @ out d od ", "        @ out d "),
    ("tools/protocols.py", "  edge: sync half           ; next tick lands", "  edge: nop                 ; next tick lands"),
    ("tools/protocols.py", "        jmp txe end\n        pull\n        jmp byte\n   end: ldi y 20 ", "        jmp end\n        pull\n        jmp byte\n   end: ldi y 20 "),
    ("tools/protocols.py", "        ldi y 128           ;", "        ldi y 100           ;"),
    ("tools/protocols.py", "        @ jmp !pin top      ;", "        @ nop               ;"),
    ("tools/protocols.py", "        jmp stuff           ;", "        jmp next            ;"),
    ("tools/protocols.py", "        @ nop\n        @ set dm 1\n        @ set dm z", "        @ set dm 1\n        @ set dm z"),
    ("tools/protocols.py", "        jmp rest            ; both wires low: end of packet", "        jmp ones            ;"),
    ("tools/protocols.py", "   big: jmp x-- all         ;", "   big: jmp low             ;"),
    ("tools/protocols.py", "        jmp low\n     b: @ set led 1\n        @ set led 0\n", "        jmp low\n     b: @ set led 1\n        @ nop\n"),
    ("tools/protocols.py", "        set ws t            ;", "        nop                 ;"),
    ("tools/protocols.py", "  idle: jmp txe idle ", "  idle: nop          "),
    ("tools/protocols.py", "        ldi y 25            ;", "        ldi y 19            ;"),
    ("tools/protocols.py", "   bit: ldi y 47 ", "   bit: ldi y 20 "),
    ("tools/protocols.py", "        ldi y 6             ; no edge", "        ldi y 2             ; no edge"),
    ("tools/protocols.py", "        jmp rx0 fd          ;", "        nop                 ;"),
    ("tools/protocols.py", "        jmp !pin rest\n        sync half ", "        nop\n        sync half "),
    ("tools/protocols.py", "        ldi x 255           ; may start", "        ldi x 40            ; may start"),
    ("tools/protocols.py", "        ldi y 4             ; the bit after five", "        ldi y 3             ; the bit after five"),
    ("tools/protocols.py", "   one: jmp !pin lost\n", "   one: nop\n"),
    ("tools/protocols.py", "        jmp rx0 one\n        jmp pin lost\n", "        jmp rx0 one\n        nop\n"),
    ("tools/protocols.py", "        ldi x 53\n", "        ldi x 33\n"),
    ("tools/protocols.py", "        jmp txe busy        ;", "        nop                 ;"),
    ("tools/protocols.py", "  more: jmp txe lost\n", "  more: nop\n"),
    ("tools/can_frame.py", "+ [1, 1] + _bits(ident & 0x3FFFF, 18)", "+ [0, 1] + _bits(ident & 0x3FFFF, 18)"),
    ("tools/copycat.py", "k = max(1, round(t / tick) - done)", "k = max(1, round(n / tick) - 1)"),
    ("tools/guesser.py", "== [1, 0] else -PENALTY", "== [0, 1] else -PENALTY"),
    ("tools/guesser.py", '.count("reset") > 4 ', '.count("reset") > 40 '),
    ("tools/guesser.py", "elif free: free = False", "elif free: bad += 1"),
    ("tools/guesser.py", "sure = proof >= MIN_BITS and (", "sure = proof >= MIN_BITS and (True or "),
    ("tools/guesser.py", "x = rise[i + 1:i + 1 + size] ", "x = rise[i:i + size] "),
    ("tools/guesser.py", "all(abs(x - k) < .5 for x in turns)", "any(abs(x - k) < .5 for x in turns)"),
    ("tools/guesser.py", "out[i] = r = _sound(record, r, first, [", "out[i] = r = (lambda *_: r)(record, r, first, ["),
    ("tools/guesser.py", "data={} if quiet else dec, partial=quiet)", "data=dec)"),
    ("tools/guesser.py", "if len(w) >= 12 and sum(abs(x - m) <= max(2, .15 * m)", "if len(w) >= 24 and sum(abs(x - m) <= max(2, .15 * m)"),
    ("tools/guesser.py", "still = not any(by)", "still = not by"),
    ("tools/guesser.py", "proof |= len(bits) > 9 and two > 2", "proof |= two > 2"),
    ("tools/guesser.py", "370 < long / len(cur) < 464", "True"),
    ("tools/guesser.py", "h = cur + [idle] * (len(cur) % 2)", "h = cur + [1 - idle] * (len(cur) % 2)"),
    ("tools/guesser.py", "idle = next((v for w, v in pl if w >= 1080), c.start(p))", "idle = c.start(p)"),
    ("tools/guesser.py", '+ _behind(record, out, first, wires); taken', '; taken'),
    ("tools/guesser.py", "whole.get(k, 0) >= 2}", "False}"),
    ("tools/guesser.py", "whole.get(k, 0) >= 2}", "True}"),
    ("tools/guesser.py", "elif len(bits) % 9 == 0 and len(bits) > 9 and bits[7]:", "elif False:"),
    ("tools/can_frame.py", "r ^= 0x4599", "r ^= 0x4598"),
    ("tools/can_frame.py", "if b == last: return None", "if False: return None"),
]
sh = lambda cmd, cwd: subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True)
where = lambda f: f if "/" in f else "src/" + f
def trial(bug):
    f, old, new = bug
    with tempfile.TemporaryDirectory() as t:
        d = Path(t) / "p"; shutil.copytree(ROOT, d, ignore=shutil.ignore_patterns("sim_build", "engine_*", ".git", "*.fst"))
        s = (d / where(f)).read_text();
        (d / where(f)).write_text(s.replace(old, new)); caught = []
        if f == "engine.v":
            r = sh('yowasp-sby --yosys "$(which yowasp-yosys)" --smtbmc "$(which yowasp-yosys-smtbmc)" -f engine.sby prove', d / "formal")
            if "DONE (FAIL" in r.stdout or ("DONE (UNKNOWN" in r.stdout and "Assert failed" in r.stdout): caught.append("proof")
            elif "DONE (PASS" not in r.stdout: raise RuntimeError("proof tool broke, result means nothing:\n" + r.stdout[-800:])
        r = sh("timeout 900 make FAST=yes", d / "test")
        bad = re.findall(r"\*\* test\.test_(\w+)\s+FAIL", r.stdout)
        if bad: caught.append("tests: " + ", ".join(bad[:3]) + (" ..." if len(bad) > 3 else ""))
        elif "FAIL=0" not in r.stdout: caught.append("tests hang or crash")
        return bug, caught
if __name__ == "__main__":
    n = 0
    for f, old, _ in BUGS: assert (ROOT / where(f)).read_text().count(old) == 1, f"text not unique: {old}"     # before the long run
    with ThreadPoolExecutor(2) as ex:
        for (f, old, new), c in ex.map(trial, BUGS):
            n += bool(c); print(("CAUGHT   " if c else "SURVIVED "), f"{f}: {old[:48]!r} -> {new[:30]!r}  {'; '.join(c)}", flush=True)
    print(f"{n}/{len(BUGS)} bugs caught"); sys.exit(n != len(BUGS))
