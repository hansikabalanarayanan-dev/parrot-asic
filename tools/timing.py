"""Is every program always on time? Walks every path through a program, for all data, and finds the shortest tick it can keep.

    python3 tools/timing.py            # the table, and exit code 1 if any program can miss its tick

Why this is enough: formal/timing.py proves, on the chip's own Verilog and for every possible program, that
  1. an instruction that is not waiting takes exactly one clock, and goes where walk() below says it goes;
  2. if the next "@" is reached within one tick of the last one (half a tick after "sync half"), it acts exactly on the tick.
So the only question left is the longest way from one "@" to the next. Here it is counted, not measured: x and y are followed through
their loops as numbers, or as "anything" when they come from outside, and every other condition may go either way at any time.

What it does not promise: a PULL counts as one clock, so the host must have the byte ready (the chip's "late" flag tells when not).
A program where "sync" always follows PULL has no such need. A plain WAIT depends on the outside, so no "@" may follow it without a sync."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import protocols as P

NOP, SET, OUT, IN, WAIT, JMP, LDI, PULL, PUSH, SYNC, SIG, MOV = range(12)
ANY, LONG = None, 999                                            # ANY: a number from outside. LONG: more clocks than we care to count

class Late(Exception): pass

def walk(prog, trap=None, given=None):
    """-> dict(full, half: most clocks from a tick (or 'sync half') to the next '@'; waits: most clocks from one outside event to the next
    WAIT; moves: {clocks after the tick at which a wire may change}; steady: needs the host to keep the queue filled).
    given(where, jump taken?, clocks since the last tick) = False marks something the host promises not to ask for."""
    out = dict(full=0, half=0, waits=0, moves=set(), steady=False, states=0, ticks=False)
    # state: where, x, y, clocks since the last tick, from a 'half' sync?, was there a PULL since?, clocks since the last WAIT (or LONG), outside?
    first = (0, 0, 0, 0, False, False, LONG, False); seen, todo = {first}, [first]
    if trap is not None: s = (trap, ANY, ANY, LONG, False, False, 0, True); seen.add(s); todo.append(s)            # it can strike at any moment
    while todo:
        pc, x, y, n, half, pulled, w, outside = todo.pop(); ir = prog[pc] if pc < len(prog) else 0; op, at = ir >> 12, ir >> 11 & 1
        n = min(n + 1, LONG); w = min(w + 1, LONG); nxt = [(pc + 1) % 64]
        if at:
            out["ticks"] = True
            if n >= LONG or outside: raise Late(f"instruction {pc}: '@' without a sync after something from outside, or after an endless wait")
            out["half" if half else "full"] = max(out["half" if half else "full"], n); out["steady"] |= pulled
            n, half, pulled = 0, False, False
        if op in (SET, OUT): out["moves"].add(n if n < LONG and not outside else ANY)
        if op == WAIT:
            if w < LONG: out["waits"] = max(out["waits"], w)
            w = 0; outside = not ir >> 4 & 1
            if not outside: n, half, pulled = 0, bool(ir >> 5 & 1), False
        elif op == SYNC: n, half, pulled, outside = 0, bool(ir & 1), False, False
        elif op == PULL: pulled = True
        elif op == LDI: x, y = (x, ir & 255) if ir >> 8 & 1 else (ir & 255, y)
        elif op == MOV and ir & 3 < 2: x, y = (x, ANY) if ir & 1 else (ANY, y)
        elif op == SIG and not ir & 1: nxt = []                                                                     # halt
        elif op == JMP:
            go, cond = ir & 63, 8 if ir >> 7 & 1 else ir >> 8 & 7; c = {1: x, 2: y}.get(cond, ANY)
            ways = [True] if cond == 0 else [False, True] if c is ANY else [c != 0]; old = (x, y)
            for taken in ways:
                if given and not given(pc, taken, n): continue                                                       # the host promised this never happens
                x, y = old
                if cond == 1: x = (x if x is ANY else x - 1) if taken else 0
                if cond == 2: y = (y if y is ANY else y - 1) if taken else 0
                s = (go if taken else nxt[0], x, y, n, half, pulled, w, outside)
                if s not in seen: seen.add(s); todo.append(s)
            continue
        for p in nxt:
            s = (p, x, y, n, half, pulled, w, outside)
            if s not in seen: seen.add(s); todo.append(s)
    out["states"] = len(seen); return out

def least(r): return max(2, r["full"], 2 * r["half"])            # the shortest tick, in clocks, that can never be missed

CLOCK = 60e6
def programs():
    """-> [(name, program, where a trap leads, what the host promises, clocks in one tick at the fastest speed we claim, what that speed is)]"""
    o = []; add = lambda name, prog, tick, speed, trap=None, given=None: o.append((name, prog, prog.labels[trap] if trap else None, given, tick, speed))
    add("uart_tx", P.uart_tx(0), 20, "3 Mbaud"); add("uart_rx", P.uart_rx(0), 20, "3 Mbaud")
    for m in range(4): add(f"spi, mode {m}", P.spi(m, 0, 1, 2, 3), 6, "5 MHz"); add(f"spi_target, mode {m}", P.spi_target(m, 0, 1, 2), None, "", "edge")
    add("i2c", P.i2c(0, 1), 12, "1 MHz"); add("i2c_target", P.i2c_target(0, 1), None, "", "edge"); add("ps2_rx", P.ps2_rx(0, 1), None, "")
    add("jtag", P.jtag(0, 1, 2, 3), 6, "5 MHz"); add("swd", P.swd(0, 1), 6, "5 MHz"); add("ws2812", P.ws2812(0), 24, "800 kbit/s")
    add("i2s", P.i2s(0, 1, 2), 10, "96 kHz stereo"); add("onewire", P.onewire(0), 360, "standard speed")
    add("can_tx", P.can_tx(0), 60, "1 Mbit/s"); add("can_rx", P.can_rx(0), 60, "1 Mbit/s", "edge"); add("can_ack", P.can_ack(0, 1), 120, "500 kbit/s", "edge")
    add("can_share", P.can_share(0, 1), 12, "1 Mbit/s")
    add("dali_tx", P.dali_tx(0), 25000, "1200 bit/s"); add("dali_rx", P.dali_rx(0), 781, "1200 bit/s")
    add("nec_tx", P.nec_tx(0), 789, "38 kHz carrier"); add("nec_rx", P.nec_rx(0), 50640, "standard speed")
    add("usb_tx", P.usb_tx(0, 1), 40, "1.5 Mbit/s"); add("usb_rx", P.usb_rx(0, 1), 40, "1.5 Mbit/s", "edge"); add("usb_reset", P.usb_reset(0, 1), None, "")
    for n in (1, 15): add(f"eth_tx, {n} bytes", P.eth_tx(0, n, 54 - n), 3, "10 Mbit/s")
    add("replay", P.replay(0), 32, "0.5 us steps"); ir = P.replay_ir(0); ends = {ir.labels["low"], ir.labels["end"]}
    # no stretch of light or dark has length zero (tools/copycat.py never makes one). Coming to the end of a stretch without a tick in it
    # takes 9 clocks or more; after its last tick it takes 5 or fewer. So more than 7 means: that stretch was empty.
    add("replay_ir", ir, 789, "38 kHz carrier", given=lambda pc, taken, n: taken or pc not in ends or n <= 7)
    return o

if __name__ == "__main__":
    bad = 0; print(f"{'program':21s}{'needs':>6s}{'has':>8s}   at 60 MHz, for          wires change         queue")
    for name, prog, trap, given, tick, speed in programs():
        try: r = walk(prog, trap, given)
        except Late as e: print(f"{name:21s} NOT PROVEN: {e}"); bad += 1; continue
        if not r["ticks"]: print(f"{name:21s}   the other side sets the pace: ready again within {r['waits']} clocks of an edge" if r["waits"] else f"{name:21s}   no timing"); continue
        m = sorted(x for x in r["moves"] if x is not ANY and x < LONG); ok = least(r) <= tick; bad += not ok
        print(f"{name:21s}{least(r):6d}{tick:8d}   {speed:22s} {'0' if m == [0] else '0 to ' + str(m[-1]) if m else 'none':>7s} after tick   {'host must keep up' if r['steady'] else 'host may be slow'}{'' if ok else '   <-- TOO SLOW'}")
    print("every program keeps every tick" if not bad else f"{bad} not proven"); sys.exit(bool(bad))
