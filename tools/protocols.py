"""Protocol programs. None of these protocols exists in the chip's hardware."""
from parrot_asm import assemble

def uart_tx(tx):                      # tick = 1 bit
    return assemble("""
        set tx 1
   top: pull
        set tx 0            ; start bit
        sync
        ldi y 7
   bit: @ out tx
        jmp y-- bit
        @ set tx 1          ; stop bit
        @ nop
        jmp top""", tx=tx)

def uart_rx(rx):                      # tick = 1 bit, jpin = rx
    return assemble("""
   top: wait rx 1
        wait rx 0 half      ; start edge: next tick is mid-bit
        @ jmp pin top       ; false start (glitch)
        ldi y 7
   bit: @ in rx
        jmp y-- bit
        @ jmp pin ok        ; stop bit must be high
        flag                ; framing error
        jmp top
    ok: push
        jmp top""", rx=rx)

def spi(mode, sck, mosi, miso, cs):   # tick = half a clock. FIFO: count-1, then bytes
    cpol, cpha = mode >> 1, mode & 1
    lead, idle = 1 - cpol, cpol
    p = dict(sck=sck, mosi=mosi, miso=miso, cs=cs)
    if cpha == 0:
        body = f"""
  byte: pull
        sync
        ldi y 7
        out mosi msb
        jmp go
   bit: @ set sck {idle}
        out mosi msb
    go: @ set sck {lead}
        in miso msb
        jmp y-- bit
        @ set sck {idle}
        push"""
    else:
        body = f"""
  byte: pull
        sync
        ldi y 7
   bit: @ set sck {lead}
        out mosi msb
        @ set sck {idle}
        in miso msb
        jmp y-- bit
        push"""
    return assemble(f"""
        set cs 1
        set sck {idle}
   top: pull
        mov x tx
        set cs 0{body}
        jmp x-- byte
        sync
        @ set cs 1
        @ nop
        jmp top""", **p)

def i2c(sda, scl):
    """Controller. tick = 1/5 bit. FIFO: count-1, then (data, ack) pairs, then 0 = STOP or
    1 = repeated START. Reads send FF as data; ack 00 = we acknowledge, FF = let the other
    side. Every byte returns (data, ack)."""
    return assemble("""
        set sda z
        set scl z
   top: pull
        mov x tx
        sync
        set sda 0           ; START
        @ nop
        @ set scl 0
  byte: pull
        ldi y 7
        sync
   bit: @ out sda msb od
        @ nop
        @ set scl z
        wait scl 1 sync     ; clock stretching
        @ in sda msb
        @ set scl 0
        jmp y-- bit
        push
        pull
        sync
        @ out sda msb od    ; ninth bit
        @ nop
        @ set scl z
        wait scl 1 sync
        @ in sda msb
        @ set scl 0
        push
        jmp x-- byte
        pull                ; stop or go again?
        mov x tx
        sync
        jmp x-- again
        @ set sda 0         ; STOP
        @ nop
        @ set scl z
        wait scl 1 sync
        @ nop
        @ set sda z
        @ nop
        @ nop
        jmp top
 again: @ set sda z         ; repeated START
        @ nop
        @ set scl z
        wait scl 1 sync
        @ nop
        jmp top""", sda=sda, scl=scl)

def i2c_target(sda, scl):
    """Pretend to be an I2C device. match = address*2, jpin = sda, trap = any SDA change
    while SCL is high (START or STOP) -> label 'edge'. Host gets every written byte and
    supplies every byte that is read; the clock is held low while the host is busy."""
    return assemble("""
  idle: jmp idle
  edge: set sda z
        set scl z
        jmp pin idle        ; rising SDA was a STOP
        wait scl 0
        ldi y 7
     a: wait scl 1
        in sda msb
        wait scl 0
        jmp y-- a
        jmp match mine
        jmp idle            ; not our address: stay silent
  mine: set sda 0           ; acknowledge
        wait scl 1
        wait scl 0
        jmp rx0 read
        set sda z
 write: ldi y 7
     w: wait scl 1
        in sda msb
        wait scl 0
        jmp y-- w
        set sda 0           ; acknowledge
        set scl 0           ; hold the clock until the host has room
        push
        set scl z
        wait scl 1
        wait scl 0
        set sda z
        jmp write
  read: set scl 0           ; hold the clock until the host supplies a byte
        pull
        ldi y 7
     r: out sda msb od
        nop
        nop
        nop
        nop                 ; data settles before the clock is released
        nop
        nop
        set scl z
        wait scl 1
        wait scl 0
        jmp y-- r
        set sda z
        wait scl 1
        in sda msb          ; did the controller acknowledge?
        wait scl 0
        jmp rx0 idle
        jmp read""", sda=sda, scl=scl)

def spi_target(mode, sck, mosi, miso):
    """Pretend to be an SPI device. jpin = CS, trap = any CS change -> label 'edge'.
    Queue the reply bytes before the controller starts."""
    cpol, cpha = mode >> 1, mode & 1
    lead, idle = 1 - cpol, cpol
    if cpha == 0:
        body = f"""
   bit: out miso msb
        wait sck {lead}
        in mosi msb
        wait sck {idle}"""
    else:
        body = f"""
   bit: wait sck {lead}
        out miso msb
        wait sck {idle}
        in mosi msb"""
    return assemble(f"""
  idle: jmp idle
  edge: set miso z
        jmp pin idle
  byte: ldi y 7
        pull{body}
        jmp y-- bit
        push
        jmp byte""", sck=sck, mosi=mosi, miso=miso)

def ps2_rx(clk, data):
    """PS/2 keyboard or mouse. The device supplies the clock. Returns (byte, parity)."""
    return assemble("""
   top: wait clk 1
        wait clk 0          ; start bit
        ldi y 7
   bit: wait clk 1
        wait clk 0
        in data
        jmp y-- bit
        push
        wait clk 1
        wait clk 0
        in data             ; parity ends up in bit 7
        push
        wait clk 1
        wait clk 0          ; stop bit
        jmp top""", clk=clk, data=data)

def jtag(tck, tms, tdi, tdo):
    """tick = half a clock. FIFO: (command, byte) pairs, 8 clocks each, bit 0 first.
    0 = byte drives TMS, 1 = byte drives TDI, 2 = same but TMS rises on the last bit.
    Every pair returns the 8 TDO bits."""
    return assemble("""
        set tck 0
        set tms 1
        set tdi 1
   top: pull
        mov x tx
        pull
        ldi y 7
        sync
        jmp x-- data
   tb:  @ out tms
        @ set tck 1
        in tdo
        @ set tck 0
        jmp y-- tb
   end: push
        jmp top
  data: ldi y 6
   db:  @ out tdi
        @ set tck 1
        in tdo
        @ set tck 0
        jmp y-- db
        @ out tdi
        jmp x-- last
   fin: @ set tck 1
        in tdo
        @ set tck 0
        jmp end
  last: set tms 1
        jmp fin""", tck=tck, tms=tms, tdi=tdi, tdo=tdo)

def ws2812(d):                        # LED strips. tick = 0.4 us
    return assemble("""
        set d 0
   top: pull
        sync                ; forget ticks that passed while idle
        ldi y 7
   bit: @ set d 1
        @ out d msb
        @ set d 0
        jmp y-- bit
        jmp top""", d=d)

def i2s(sck, ws, sd):
    """Digital sound to an I2S converter or amplifier, 16-bit stereo. tick = half a bit, so clock / (64 * sample rate).
    Send left high byte, left low byte, right high, right low, and so on. If the host is too slow, "late" rises."""
    return assemble("""
        set sck 1
        set ws 1            ; so that the first word begins with a change
        set sd 0
  idle: jmp txe idle        ; no clock until there is sound to send
        sync
        @ set sck 0
        set ws 0            ; low = left. It changes one bit ahead of the data
        @ set sck 1
  word: pull                ; high byte
        ldi y 7
    hi: @ set sck 0         ; wires change while the clock is low ...
        out sd msb
        @ set sck 1         ; ... and are read when it rises
        jmp y-- hi
        pull                ; low byte, all but its last bit
        ldi y 6
    lo: @ set sck 0
        out sd msb
        @ set sck 1
        jmp y-- lo
        @ set sck 0
        set ws t            ; last bit: already announce the other side
        out sd msb
        @ set sck 1
        jmp word""", sck=sck, ws=ws, sd=sd)

def swd(clk, dio):
    """ARM Serial Wire Debug. tick = half a clock. Host sends (bits-1, 0, byte) to write up to
    8 bits, or (bits-1, 1) to let go of the wire and read up to 8 bits. Bit 0 goes first.
    A read of n bits returns them in the top n bits of one byte."""
    return assemble("""
        set clk 1
        set dio 1
   top: pull
        mov y tx
        pull
        mov x tx
        jmp x-- read
        pull
        sync
    wr: @ set clk 0
        out dio
        @ set clk 1         ; the target samples here
        jmp y-- wr
        @ nop
        jmp top
  read: set dio z
        sync
    rd: @ set clk 0
        @ in dio            ; the target changed the wire after the last rising edge
        set clk 1
        jmp y-- rd
        push
        @ nop
        jmp top""", clk=clk, dio=dio)

def onewire(d):
    """1-Wire controller. tick = 6 us, needs a pull-up. Host sends 0 for a reset (returns the
    wire level in the presence window, bit 7 low = a device is there), or (1, byte) to
    exchange a byte. Send FF to read."""
    return assemble("""
        set d z
   top: pull
        mov x tx
        sync
        jmp x-- byte
        set d 0
        ldi y 79
     a: @ jmp y-- a         ; 480 us low
        set d z
        ldi y 11
     b: @ jmp y-- b
        in d                ; 72 us later: is anyone there?
        push
        ldi y 69
     c: @ jmp y-- c
        jmp top
  byte: pull
        ldi x 7
        sync
   bit: @ set d 0           ; every slot starts low
        @ out d od          ; 6 us: let go to send a 1 or to read
        @ in d              ; 12 us: sample
        ldi y 7
     e: @ jmp y-- e
        set d z
        @ nop
        jmp x-- bit
        push
        jmp top""", d=d)

def can_tx(tx):
    """CAN sender. tick = 1 bit. Bytes are raw wire bits, bit 7 first, made by
    can_frame.encode(). Keep the queue filled until the frame ends; the wire then stays high."""
    return assemble("""
        set tx 1
   top: pull
        sync
  byte: ldi y 7
   bit: @ out tx msb
        jmp y-- bit
        jmp txe end
        pull
        jmp byte
   end: @ set tx 1
        jmp top""", tx=tx)

def can_rx(rx):
    """CAN listener. tick = 1 bit, trap = any change of rx -> label 'edge'. Every edge restarts
    the bit timer, so clock differences never build up. Returns raw wire bits, bit 7 first."""
    return assemble("""
        ldi y 7
  idle: jmp idle            ; nothing happens until the first start bit
  edge: sync half           ; next tick lands in the middle of the bit
   bit: @ in rx msb
        jmp y-- bit
        push
        ldi y 7
        jmp bit""", rx=rx)

def can_ack(rx, tx):
    """CAN acknowledger, for a bus where nobody else answers. A CAN sender repeats its frame until some other node pulls the
    wire low for one bit near the end. This program follows each frame (11- or 29-bit identifier), skips the stuff bits,
    reads the length and pulls low in exactly that bit. tick = 1 bit, jpin = rx, trap = (rx, tx, 1) -> 'edge': every edge
    corrects the timer, except while the chip itself pulls low. It cannot check the checksum, so it also acknowledges a
    damaged frame if its stuff bits still fit. On a CAN FD frame it raises the flag and stops, because the rest would not
    make sense to it. Run can_rx on the other engine to read the frames.

    x = bits left in this part of the frame, y = equal bits still allowed. The tx register holds the part: 0 = up to the
    bit that tells the two identifier sizes apart, 2 = the rest of a long identifier, 1 = the length, more = after that."""
    return assemble("""
        set tx 1
        ldi x 255           ; may start in the middle of a frame: wait for a quiet wire first
        ldi y 4
        jmp more
  edge: sync half           ; every edge corrects the timer
        jmp y-- real
        ldi y 4             ; the bit after five equal ones is only stuffing
        @ nop
        jmp more
  real: ldi y 4
        @ nop
 count: in rx msb
        jmp x-- more
        mov x tx            ; this part is complete: which one was it?
        jmp x-- not0
        mov rx tx
        in tx msb           ; (the chip's own tx wire is high: a handy 1)
        mov tx rx           ; part 1 next: a spare bit and the length
        ldi x 4
        jmp !pin more
        out rx msb          ; no, part 2: a long identifier. ("out rx" only moves the
        ldi x 19            ; register: the host does not let this engine drive rx)
        jmp more
  not0: jmp x-- not1
        mov tx rx           ; length read
        in rx
        in rx
        in rx
        in rx
        jmp rx0 fd          ; the spare bit is 1 only in CAN FD
        mov rx tx
        in tx msb
        in tx msb
        in tx msb           ; 8 x length + 7: all the data and 8 bits of the checksum
        mov tx rx
        mov x tx
        jmp more
  not1: jmp x-- tail
        jmp pin fd
        out rx              ; back to part 1
        ldi x 4
        jmp more
  tail: mov rx tx
        jmp rx0 sum
        jmp !pin rest
        sync half           ; next tick: the acknowledge bit begins
        ldi x 255
        @ set tx 0
        @ set tx 1
        ldi y 4
        jmp more
   sum: out rx msb
        ldi x 7             ; the last 7 bits of the checksum and the bit after it
        jmp more
    fd: flag
        halt
  rest: ldi x 12            ; six equal bits: the frame is over, and the next edge starts a new one
        ldi y 0
        out rx msb          ; after a few quiet bits the part is 0 again
        out rx msb
  more: @ nop               ; no edge for a whole bit: the same level again
        jmp y-- count
        jmp rest""", rx=rx, tx=tx)

def can_share(rx, tx):
    """CAN sender for a bus with other senders on it. tick = 1/5 bit, jpin = rx. It waits for 11 quiet bits, as the standard asks,
    then sends and reads the wire back in every bit. If it says 1 and reads 0, another node has a more important frame: the chip
    lets go at once, raises its flag and halts, and the other frame is not harmed. Stop the engine, start it and send again.
    Queue the bytes of can_frame.share(). After a frame it returns one byte: bit 0 is the acknowledge bit, 0 = somebody has it.
    An empty queue in the middle of a frame, or a wire that stays high, also ends in flag and halt. The wire is never left low.

    x = bits left in this byte, y = bytes left. The bits end with the one before the acknowledge bit."""
    return assemble("""
        set tx 1
   top: pull
        mov y tx
        pull                ; stays in the register until the wire is free
  busy: wait rx 1 sync
        ldi x 53
  free: @ jmp !pin busy     ; quiet for 54 fifths of a bit ...
        jmp x-- free
        jmp txe busy        ; no bits to send yet
        mov x tx
        pull
   bit: @ out tx msb        ; ... and the 55th begins the frame
        @ nop
        @ nop
        @ in tx msb         ; 3/5 of the bit: what do we say, and what does the wire say?
        jmp rx0 one
        jmp pin lost
        jmp same
   one: jmp !pin lost
  same: @ nop
        jmp x-- bit
        jmp y-- more
        @ set tx 1          ; the acknowledge bit belongs to the others
        @ nop
        @ nop
        @ in rx msb
        push
        jmp top
  more: jmp txe lost
        pull
        ldi x 7
        jmp bit
  lost: set tx 1
        flag
        halt""", rx=rx, tx=tx)

def dali_tx(tx):
    """DALI, the two-wire bus for lights in buildings, sending side. tick = half a bit (416.7 us). Queue the number of bytes
    minus one, then the bytes through usb_packet.flip(). Manchester code: a 1 is low then high, a 0 is high then low."""
    return assemble("""
        set tx 1
   top: pull
        mov y tx
        pull
        sync
        @ set tx 0          ; the start bit is a 1
        @ set tx 1
  byte: mov rx tx
        ldi x 7
   bit: jmp rx0 one
        @ set tx 1          ; a 0 falls in the middle of the bit
        @ set tx 0
        jmp next
   one: @ set tx 0          ; a 1 rises there
        @ set tx 1
  next: in tx               ; move on to the next bit
        jmp x-- bit
        jmp y-- more
        @ set tx 1          ; two stop bits, then the pause every device may count on:
        ldi y 25            ; 26 half bits in all
  rest: @ jmp y-- rest
        jmp top
  more: pull
        jmp byte""", tx=tx)

def dali_rx(rx):
    """DALI listener. tick = 1/32 of half a bit, jpin = rx. Returns the bytes of every frame on the bus, first bit in bit 7:
    two for a command, one for a lamp's answer. The middle of each bit always has an edge, and the count restarts there,
    so clock differences never build up. The flag means a frame stopped inside a byte or the wire stayed low."""
    return assemble("""
   top: wait rx 1
        wait rx 0
        wait rx 1 sync      ; the middle of the start bit
  byte: ldi x 7
   bit: ldi y 47            ; one and a half half-bits later: the first half of the next bit
     a: @ jmp y-- a
        ldi y 31            ; its middle must follow within one half bit
        jmp pin high
   low: jmp pin mid
        @ jmp y-- low
        jmp bad
  high: jmp !pin mid
        @ jmp y-- high
        ldi y 6             ; no edge, wire at rest: the frame is over. Was the last byte complete?
   end: jmp x-- ok
        jmp bad
    ok: jmp y-- end
        jmp top
   mid: in rx msb           ; the second half is the bit itself
        jmp x-- bit
        push
        jmp byte
   bad: flag
        jmp top""", rx=rx)

def nec_tx(led):
    """TV remote (NEC infrared), driving an LED with its 38 kHz carrier. tick = half a carrier cycle,
    jpin = led. Queue the 4 bytes of a code; bit 0 goes first."""
    return assemble("""
        set led 0
   top: pull
        sync
        ldi y 255           ; 9 ms of light: 256 + 86 carrier cycles
    ha: @ set led 1
        @ set led 0
        jmp y-- ha
        ldi y 85
    hb: @ set led 1
        @ set led 0
        jmp y-- hb
        ldi y 170           ; 4.5 ms of dark
    hc: @ nop
        @ nop
        jmp y-- hc
  byte: ldi x 7
   bit: ldi y 19            ; every bit starts with 21 cycles of light
     m: @ set led 1
        @ set led 0
        jmp y-- m
        @ set led 1
        @ out led           ; the data bit stretches the last flash by a few clocks...
        nop
        nop
        nop
        nop
        nop
        ldi y 42
        jmp !pin gap        ; ...just long enough for the program to read it back
        ldi y 128           ; a 1 has a longer gap than a 0
   gap: set led 0
     g: @ nop
        jmp y-- g
        jmp x-- bit
        jmp txe end
        pull
        jmp byte
   end: ldi y 20            ; a last flash marks the end of the last gap
     z: @ set led 1
        @ set led 0
        jmp y-- z
        jmp top""", led=led)

def nec_rx(rx):
    """TV remote receiver, for a 3-pin infrared module (output low = light). tick = 844 us, 1.5 times
    the short gap; jpin = rx. Returns the 4 bytes of each code. Ignores glitches and 'key held' repeats."""
    return assemble("""
   top: wait rx 1
        wait rx 0 sync
        @ nop
        @ nop
        @ nop
        @ jmp pin top       ; 3.4 ms later: must still be the long start flash
        wait rx 1 sync
        @ nop
        @ nop
        @ jmp !pin top      ; 2.5 ms later: a short gap means 'key held'
        wait rx 0
        ldi x 3
  byte: ldi y 7
   bit: wait rx 1 sync
        @ in rx             ; still dark after 844 us: it is a 1
        wait rx 0
        jmp y-- bit
        push
        jmp x-- byte
        jmp top""", rx=rx)

def usb_tx(dp, dm):
    """Low-speed USB host, sending side. tick = 1 bit (1.5 Mbit/s), jpin = dp. Queue 0x80 (the SYNC pattern), then the
    packet's bytes. Line coding (NRZI), bit stuffing and end-of-packet are done here. A leading 0x01 means: first wait
    until the device has finished a packet, then send. That is how an ACK goes out on time, whatever the host is doing."""
    return assemble("""
   top: pull
        mov rx tx
        jmp rx0 reply
        jmp go
 reply: jmp pin reply       ; look for both wires low: the end of the device's packet
        in dm msb
        jmp rx0 reply
        sync half           ; still low half a bit later? then it was not just two edges crossing
        @ jmp pin reply
        in dm msb
        jmp rx0 reply
        wait dm 1 sync
        @ nop
        @ nop               ; let the device let go first
        pull
    go: set dm 1            ; rest state J, now driven
        set dp 0
        sync
        ldi y 5
  byte: mov rx tx
        ldi x 7
   bit: jmp rx0 one
 stuff: @ set dp t          ; a 0 swaps the two wires
        set dm t
        ldi y 5
        jmp next
   one: @ nop               ; a 1 leaves them alone
        jmp y-- next
        jmp stuff           ; six 1s in a row: add a 0 so the receiver can keep time
  next: in dp               ; move on to the next bit
        jmp x-- bit
        jmp txe end
        pull
        jmp byte
   end: @ set dp 0          ; both wires low for two bits = end of packet
        set dm 0
        @ nop
        @ set dm 1
        @ set dm z
        set dp z
        jmp top""", dp=dp, dm=dm)

def usb_rx(dp, dm):
    """Low-speed USB listener. tick = 1 bit, jpin = dm, trap = (dp, None, 0) to label 'edge'. Every change of D+ corrects
    the bit timer. Undoes NRZI and bit stuffing and knows the end of a packet (both wires low), even when the reply
    follows two bits later. To test each new bit it shifts from the other end: usb_packet.flip() puts bytes right."""
    return assemble("""
  rest: ldi x 7
        ldi y 6
  idle: jmp idle            ; the first change of the SYNC pattern starts everything
  edge: sync half           ; a change is a 0; the next tick lands in the middle of the bit
        jmp y-- zero
        @ nop               ; ...unless six 1s came before: then it was only stuffing
        ldi y 6
        jmp more
  zero: ldi y 6
        @ jmp pin zj
        in dm msb           ; whichever wire is low gives the 0
        jmp count
    zj: in dp msb
        jmp count
  more: @ jmp pin oj        ; no change for a whole bit is a 1
        in dp msb
        jmp rx0 ones
        jmp rest            ; both wires low: end of packet
    oj: in dm msb
  ones: jmp y-- count
        jmp rest            ; seven 1s: nobody is talking
 count: jmp x-- more
        push
        ldi x 7
        jmp more""", dp=dp, dm=dm)

def usb_reset(dp, dm):
    """Hold both USB wires low. The host stops the engine after at least 10 ms."""
    return assemble("""
        set dp 0
        set dm 0
        halt""", dp=dp, dm=dm)

def eth_tx(w, middle, pad):
    """10 Mbit Ethernet: one short broadcast frame, send only. tick = 3 clocks at 60 MHz (half a bit, Manchester code).
    The program makes the preamble, the broadcast address and 'pad' zero bytes. The host sends the 'middle' bytes (its own address,
    the type, the message), then the 4 check bytes, all inverted, low bit first. The host's link is slower than Ethernet, so the
    queue runs dry after 16 bytes in a row: middle <= 16. tools/ethernet.py makes the bytes."""
    data = lambda n, k: f"""
    b{k}: @ out w               ; first half: the bit upside down
        @ set w t             ; second half: the bit
        jmp x-- b{k}
        @ out w               ; the byte's last bit
        ldi x 6
        jmp y-- m{k}
        @ set w t"""
    more = lambda k: f"""
    m{k}: @ set w t
        pull
        jmp b{k}"""
    return assemble(f"""
        set w 0
        ldi y 30
        sync
     a: @ set w 0             ; preamble: 1 0 1 0 ...
        @ set w 1
        @ nop
        @ set w 0
        jmp y-- a
        @ set w 0             ; and 1 1: the frame starts
        @ set w 1
        @ set w 0
        ldi y 46
        @ set w 1
     f: @ set w 0             ; to everyone: 48 ones
        @ set w 1
        jmp y-- f
        @ set w 0
        ldi x 6
        ldi y {middle - 1}
        @ set w 1
        pull
        {data(middle, 1)}
        ldi y {4 * pad - 2}
     z: @ set w 1             ; zeros up to the shortest legal frame, two bits each time round
        @ set w 0
        @ set w 1
        @ set w 0
        jmp y-- z
        @ set w 1
        @ set w 0
        @ set w 1
        ldi y 3
        @ set w 0
        pull
        {data(4, 2)}
        ldi y 5               ; the end: 300 ns high, then rest
     e: @ set w 1
        jmp y-- e
        @ set w 0
     h: jmp h
        {more(1)}
        {more(2)}""", w=w)

def replay(w, idle=1):
    """Say again what the recorder heard on one wire, whatever it was: every change at its own moment. Bytes and tick come from
    tools/copycat.py: two per change, high first, for the number of ticks to wait minus one. 65,536 ticks at most.
    If the host is too slow to keep the queue filled, the chip's 'late' flag says so. Restart the engine for each signal."""
    return assemble(f"""
        set w {idle}
        pull
        mov x tx
        pull
        sync                ; the clock starts when the first number is complete
        jmp big
   top: pull
        mov x tx
        pull                ; the low byte waits in tx while the high one is used up
        jmp big
   all: ldi y 255
     a: @ nop
        jmp y-- a
   big: jmp x-- all         ; 256 ticks for each count of the high byte
        mov y tx
        jmp low
     b: @ nop
   low: jmp y-- b
        @ set w t           ; the change itself
        jmp top""", w=w)

def replay_ir(led):
    """The same for an infrared LED: light, dark, light ... with the 38 kHz carrier put back. tick = half a carrier cycle.
    Two bytes for each stretch, high first: its length in carrier cycles."""
    return assemble("""
        set led 0
        pull
        mov x tx
        pull
        sync
        jmp big
 light: pull
        mov x tx
        pull
        jmp big
   all: ldi y 255
     a: @ set led 1
        @ set led 0
        jmp y-- a
   big: jmp x-- all
        mov y tx
        jmp low
     b: @ set led 1
        @ set led 0
   low: jmp y-- b
        pull                ; dark
        mov x tx
        pull
        jmp gap
   sil: ldi y 255
     c: @ nop
        @ nop
        jmp y-- c
   gap: jmp x-- sil
        mov y tx
        jmp end
     d: @ nop
        @ nop
   end: jmp y-- d
        jmp light""", led=led)
