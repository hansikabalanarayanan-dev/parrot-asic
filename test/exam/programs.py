"""New programs for the surprise-protocol exam (docs/EXAM.md). Nothing here needed a change to the chip."""
import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from parrot_asm import assemble

def manchester(w, idle):
    """Two halves per bit, most significant bit first: the bit, then its opposite. tick = half a bit.
    First byte: number of bits minus one. For the other polarity the host sends inverted bits."""
    return assemble(f"""
        set w {idle}
   top: pull
        mov x tx
        pull
        ldi y 7
        sync
     b: @ out w msb
        @ set w t
        jmp x-- more
        @ set w {idle}
        jmp top
  more: jmp y-- b
        pull
        ldi y 7
        jmp b""", w=w)

def biphase_mark(w):
    """A change at every bit edge, and one more in the middle of a 1. Least significant bit first. tick = half a bit."""
    return assemble("""
        set w 0
        pull
        mov rx tx
        sync
   top: ldi y 7
     b: @ set w t
        jmp rx0 one
        @ nop
        jmp n
   one: @ set w t
     n: in w                ; only to move on to the next bit
        jmp y-- b
        jmp txe end
        pull
        mov rx tx
        jmp top
   end: @ set w t           ; the edge that ends the last bit
     h: jmp h""", w=w)

def cells(w, idle):
    """Eight equal steps of the wire per byte, least significant first. tick = one step. The host does the line code."""
    return assemble(f"""
        set w {idle}
        pull
        sync
   top: ldi x 7
     b: @ out w
        jmp x-- b
        jmp txe end
        pull
        jmp top
   end: @ set w {idle}
     h: jmp h""", w=w)

def frame(clk, d, cs, on, dc=None, edge=1):
    """The chip makes the clock and the frame signal. First byte: number of bits minus one, then the bits, high bit first.
    The wire changes just after one clock
    edge and is read at the other: edge=1 for reading at the rising one. tick = half a clock. With dc, one more byte comes first; its lowest bit goes to the dc wire."""
    first = "pull\n out dc\n" if dc is not None else ""
    return assemble(f"""
        set clk 0
        set cs {1 - on}
   top: {first}
        pull
        mov x tx
        pull
        ldi y 7
        sync
        @ set cs {on}
     b: @ set clk {1 - edge}
        out d msb
        @ set clk {edge}
        jmp x-- more
        @ set clk 0
        @ set cs {1 - on}
        @ nop
        jmp top
  more: jmp y-- b
        pull
        ldi y 7
        jmp b""", clk=clk, d=d, cs=cs, dc=dc if dc is not None else 0)

def clocked(clk, d, idle=1):
    """Clock and data only, high bit first; the clock stops low when the queue is empty. tick = half a clock."""
    return assemble(f"""
        set clk 0
        set d {idle}
        pull
        sync
   top: ldi y 7
     b: @ set clk 0
        out d msb
        @ set clk 1
        jmp y-- b
        jmp txe end
        pull
        jmp top
   end: @ set clk 0
     h: jmp h""", clk=clk, d=d)

def pairs(clk, a, b):
    """Two data wires under one clock: a byte holds four pairs, a first, high bits first. tick = half a clock."""
    return assemble("""
        set clk 0
        set a 0
        set b 0
        pull
        sync
   top: ldi y 3
     n: @ set clk 0
        out a msb
        out b msb
        @ set clk 1
        jmp y-- n
        jmp txe end
        pull
        jmp top
   end: @ set clk 0
     h: jmp h""", clk=clk, a=a, b=b)

def nibbles(clk, s, d):
    """Four data wires and a frame signal under one clock, one byte per clock: data in bits 0 to 3, frame in bit 4."""
    return assemble(f"""
        set clk 0
        set s 1
        pull
        sync
   top: @ set clk 0
        out d0
        out d1
        out d2
        out d3
        out s
        @ set clk 1
        jmp txe end
        pull
        jmp top
   end: @ set clk 0
     h: jmp h""", clk=clk, s=s, d0=d[0], d1=d[1], d2=d[2], d3=d[3])

def port(pins, idle):
    """One byte per step, bit k on wire pins[k]. The wires change one clock apart, 17 ns at 60 MHz. tick = one step."""
    names = {f"p{k}": p for k, p in enumerate(pins)}
    return assemble("\n".join([f"set p{k} {idle >> k & 1}" for k in range(len(pins))] + ["pull", "sync", "top: @ out p0"] +
        [f"out p{k}" for k in range(1, len(pins))] + ["jmp txe end", "pull", "jmp top", "end: @ nop"] +
        [f"set p{k} {idle >> k & 1}" for k in range(len(pins))] + ["h: jmp h"]), **names)

def flexray(w):
    """Start: low for 8 bits, then high. Every byte: 1, 0, eight bits, high bit first. End: 0, 1. tick = one bit."""
    return assemble("""
        set w 1
        pull
        sync
        ldi x 7
        @ set w 0
     t: @ nop
        jmp x-- t
        set w 1             ; frame start, one bit
   top: @ set w 1
        @ set w 0
        ldi x 7
     b: @ out w msb
        jmp x-- b
        jmp txe end
        pull
        jmp top
   end: @ set w 0
        @ set w 1
     h: jmp h""", w=w)

def dmx(w):
    """Break of 100 us, mark of 16 us, then bytes of one start bit, eight bits, two stop bits and one more bit of rest. tick = 4 us."""
    return assemble("""
        set w 1
        pull
        sync
        ldi x 24
        @ set w 0
     k: @ nop
        jmp x-- k
        set w 1
        @ nop
        @ nop
        @ nop
   top: @ set w 0
        ldi x 7
     b: @ out w
        jmp x-- b
        @ set w 1
        @ nop
        @ nop
        jmp txe end
        pull
        jmp top
   end: jmp end""", w=w)
