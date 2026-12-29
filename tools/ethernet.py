"""Short Ethernet frames for the eth_tx program in tools/protocols.py, and a receiver to check them."""
import zlib

HOST_BYTES = 15                                                 # 16 is the most the host can send in a row. 15 forgives it 0.4 us of bad timing

def frame(source, kind, message):
    """-> (the whole frame with its check, how many middle bytes, how many zero bytes). Broadcast, padded to the shortest legal frame."""
    middle = bytes(source) + kind.to_bytes(2, "big") + bytes(message); assert len(source) == 6 and len(middle) <= HOST_BYTES
    pad = 54 - len(middle); body = b"\xff" * 6 + middle + bytes(pad)
    return body + zlib.crc32(body).to_bytes(4, "little"), len(middle), pad

def host_bytes(f, middle): return [b ^ 255 for b in f[6:6 + middle] + f[-4:]]

def due(middle, pad):
    """The clock at which the engine takes each host byte, counted from the start of the preamble. The queue holds four."""
    return [(14 + i + (pad if i >= middle else 0)) * 48 for i in range(middle + 4)]

def receive(edges, clock=60e6):
    """A receiver that knows nothing about the sender: lock on to the preamble, then use the change in the middle of each bit.
    edges = [(clock, level)] -> (bytes, largest error of a middle change in ns)"""
    bit = clock / 10e6; e = [(t, v) for (t, v), (_, u) in zip(edges[1:], edges) if u != v]; e = e[e[0][1] == 0:]; mid = e[0][0]; bits = [e[0][1]]; worst = 0
    for t, v in e[1:]:
        d = t - mid
        if d < .75 * bit: continue                              # a change between two bits
        if d > 1.25 * bit: break                                # no change where one was due: the end
        worst = max(worst, abs(d - bit)); mid = t; bits.append(v)
    s = "".join(map(str, bits)); i = s.find("11")
    assert i > 40 and set(s[:i]) == {"0", "1"}, "no preamble"
    b = s[i + 2:]; return bytes(int(b[k:k + 8][::-1], 2) for k in range(0, len(b) - 7, 8)), worst / clock * 1e9
