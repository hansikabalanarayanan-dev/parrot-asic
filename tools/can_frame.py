"""Turn CAN frames into wire bits and back. The host does this; the chip only times bits."""

def crc15(bits):
    r = 0
    for b in bits:
        top = r >> 14 & 1
        r = r << 1 & 0x7FFF
        if top ^ b: r ^= 0x4599
    return r

def _bits(v, n): return [v >> i & 1 for i in range(n - 1, -1, -1)]

def _stuff(bits):
    out, run, last = [], 0, None
    for b in bits:
        out.append(b)
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            last, run = 1 - b, 1
            out.append(last)
    return out

def encode(ident, data):
    """Bytes for protocols.can_tx: a standard data frame, with the acknowledge slot left high."""
    if not 0 <= ident < 0x800 or len(data) > 8: raise ValueError("11-bit identifier, at most 8 bytes")
    body = [0] + _bits(ident, 11) + [0, 0, 0] + _bits(len(data), 4) + [b for d in data for b in _bits(d, 8)]
    wire = _stuff(body + _bits(crc15(body), 15)) + [1, 1, 1] + [1] * 7      # delimiter, ACK, delimiter, end
    wire += [1] * (-len(wire) % 8)
    return [int("".join(map(str, wire[i:i + 8])), 2) for i in range(0, len(wire), 8)]

def share(ident, data, long=False):
    """Bytes for protocols.can_share: whole bytes after the first piece, bits in the first piece minus one, then the bits, highest first.
    They stop before the acknowledge bit. long = a 29-bit identifier. On the wire, the lower identifier goes first."""
    if not 0 <= ident < (1 << 29 if long else 0x800) or len(data) > 8: raise ValueError("11- or 29-bit identifier, at most 8 bytes")
    head = _bits(ident >> 18, 11) + [1, 1] + _bits(ident & 0x3FFFF, 18) + [0, 0, 0] if long else _bits(ident, 11) + [0, 0, 0]
    body = [0] + head + _bits(len(data), 4) + [b for d in data for b in _bits(d, 8)]
    wire = _stuff(body + _bits(crc15(body), 15)) + [1]; first = (len(wire) - 1) % 8 + 1
    wire = wire[:first] + [1] * (8 - first) + wire[first:]
    return [len(wire) // 8 - 1, first - 1] + [int("".join(map(str, wire[i:i + 8])), 2) for i in range(0, len(wire), 8)]

def decode(raw):
    """Bytes from protocols.can_rx -> dict(id, data, acked), or None if the frame is damaged."""
    wire = [b for d in raw for b in _bits(d, 8)]
    if 0 not in wire: return None
    bits, run, last, need, head, i = [], 0, None, 14, 0, wire.index(0)
    while len(bits) < need or run == 5:
        if i >= len(wire): return None
        b = wire[i]; i += 1
        if run == 5:                                    # stuff bit: must differ, is thrown away
            if b == last: return None
            last, run = b, 1
            continue
        run = run + 1 if b == last else 1
        last = b
        bits.append(b)
        if len(bits) == 14: head = 39 if bits[13] else 19   # the extended format has 18 more identifier bits
        if len(bits) == 14: need = head
        if len(bits) == head and need == head:
            if bits[32 if head == 39 else 12]: return None  # remote frames carry no data: not supported
            need = head + 8 * min(8, int("".join(map(str, bits[head - 4:head])), 2)) + 15
    val = lambda x: int("".join(map(str, x)), 2)
    if crc15(bits[:-15]) != val(bits[-15:]) or len(wire) < i + 3 or not (wire[i] and wire[i + 2]): return None
    body = bits[head:-15]
    ident = val(bits[1:12] + bits[14:32]) if head == 39 else val(bits[1:12])
    return dict(id=ident, data=[val(body[k:k + 8]) for k in range(0, len(body), 8)], acked=not wire[i + 1])
