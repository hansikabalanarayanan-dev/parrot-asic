"""Build and check USB packets on the host: PIDs and the two CRCs. The wire coding is done by the chip."""
PID = dict(OUT=1, IN=9, SETUP=13, DATA0=3, DATA1=11, ACK=2, NAK=10, STALL=14)
NAME = {v: k for k, v in PID.items()}

def _crc(bits, poly, width):
    r = (1 << width) - 1                                    # bits in wire order; result in wire order too
    for b in bits: r = (r >> 1) ^ (poly if (r ^ b) & 1 else 0)
    return r ^ ((1 << width) - 1)
def _bits(v, n): return [v >> i & 1 for i in range(n)]
def crc5(v11): return _crc(_bits(v11, 11), 0x14, 5)
def crc16(data): return _crc([b for x in data for b in _bits(x, 8)], 0xA001, 16)
def _pid(name): return PID[name] | (~PID[name] & 15) << 4

def token(name, addr, ep):
    v = addr | ep << 7; v |= crc5(v) << 11; return [0x80, _pid(name), v & 255, v >> 8]
def data(name, payload): c = crc16(payload); return [0x80, _pid(name), *payload, c & 255, c >> 8]
def handshake(name): return [0x80, _pid(name)]

def flip(b): return [int(f"{x:08b}"[::-1], 2) for x in b]    # bytes as usb_rx delivers them -> normal bit order

def parse(b):
    """Bytes of one packet, SYNC first -> (name, contents), or None if anything is wrong with it."""
    if len(b) < 2 or b[0] != 0x80 or (b[1] ^ b[1] >> 4) & 15 != 15 or b[1] & 15 not in NAME: return None
    n, p = NAME[b[1] & 15], b[2:]
    if n in ("ACK", "NAK", "STALL"): return (n, []) if not p else None
    if n in ("IN", "OUT", "SETUP"):
        v = p[0] | p[1] << 8 if len(p) == 2 else -1
        return (n, [v & 127, v >> 7 & 15]) if v >= 0 and crc5(v & 2047) == v >> 11 else None
    return (n, p[:-2]) if len(p) >= 2 and crc16(p[:-2]) == p[-2] | p[-1] << 8 else None

def split(b):
    """A stream of bytes from usb_rx -> list of packets. The type gives the length; a data packet ends where its
    CRC fits and another packet (or nothing) follows."""
    out = []
    while b:
        size = {2: 2, 10: 2, 14: 2, 1: 4, 9: 4, 13: 4}.get(b[1] & 15) if len(b) > 1 else len(b)
        begins = lambda r: not r or (r[0] == 0x80 and (len(r) < 2 or (r[1] ^ r[1] >> 4) & 15 == 15))
        n = size or next((k for k in range(4, 13) if parse(b[:k]) and begins(b[k:])), len(b))
        out.append(b[:n]); b = b[n:]
    return out
