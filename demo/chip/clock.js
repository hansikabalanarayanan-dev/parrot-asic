// The browser page's clock demo: a model of a DS1307 clock chip, and the host's side of asking it for the time.
// The chip sends every bit itself, with the I2C program from tools/protocols.py. Checked by clock_check.js.
const bcd = n => Math.floor(n / 10) * 16 + n % 10, unbcd = b => (b >> 4) * 10 + (b & 15);
const clockRegs = d => [d.getSeconds(), d.getMinutes(), d.getHours(), d.getDay() + 1, d.getDate(), d.getMonth() + 1, d.getFullYear() % 100].map(bcd);

// The model only ever pulls SDA low. It follows the two wires change by change, from the log of the simulated world.
function clockModel(x, sda, scl, regs) {
  let seen = 0, k = 1, d = 1, state = 'idle', n = 0, sh = 0, first = false, addressed = false, reading = false, ptr = 0, cur = 0;
  const pull = on => x.drive(0, on ? 1 << sda : 0), next = () => { cur = regs[ptr]; ptr = (ptr + 1) % regs.length };
  return () => {
    const D = new DataView(x.memory.buffer, x.log_buf(), x.log_len() * 16);
    for (; seen < x.log_len(); seen++) {
      const v = D.getUint32(seen * 16 + 8, true), k2 = v >> scl & 1, d2 = v >> sda & 1;
      if (k && k2 && d !== d2) { state = d2 ? 'idle' : 'hear'; n = sh = 0; addressed = false; first = true; pull(false) }        // STOP or START
      else if (!k && k2 && state !== 'idle') { if (n < 8) sh = sh << 1 | d2; else if (state === 'say' && d2) state = 'idle'; n++ }   // not acknowledged: stop talking
      else if (k && !k2 && state !== 'idle') {
        if (n === 8 && state === 'hear') {
          if (!addressed) { if (sh >> 1 !== 0x68) state = 'idle'; else { addressed = true; reading = sh & 1 } }
          else if (first) { ptr = sh % regs.length; first = false }
          else { regs[ptr] = sh; ptr = (ptr + 1) % regs.length }
          pull(state !== 'idle');
        } else if (n === 8) pull(false);                                                                            // the controller's turn to acknowledge
        else if (n === 9) { n = sh = 0; if (reading) { state = 'say'; next(); pull(!(cur >> 7)) } else pull(false) }
        else if (state === 'say') pull(!(cur >> (7 - n) & 1));
      }
      k = k2; d = d2;
    }
  };
}

// heard: what the guesser said about the recording. Wires, speed, address and register all come from there, nothing is assumed.
function askClock(c, prog, heard, regs) {
  const x = c.x, { sda, scl } = heard.pins, [w, reg, r] = heard.data, tick = Math.round(60e6 / (heard.khz * 5000));
  x.reset(); x.drive(0, 0); c.wr(4, 0); c.wr(5, ...prog.flatMap(i => [i >> 8, i & 255])); c.wr(0x10, tick & 255, tick >> 8, 1 << sda | 1 << scl); c.wr(0x14, 0, 0, 0, 0); c.wr(1, 1);
  x.run(50); x.log_clear(); const device = clockModel(x, sda, scl, regs), end = x.now() + 2e6;
  const send = [1, w, 255, reg, 255, 1, 7, r, 255, ...Array(6).fill([255, 0]).flat(), 255, 255, 0], got = [];          // write the register number, START again, read 7 bytes, STOP
  while (got.length < 20 && x.now() < end) {
    device(); const level = c.rd(0x15)[0]; device();
    if (send.length && (level >> 4 & 7) < 4) c.wr(0x13, send.shift()); else if (level & 7) got.push(c.rd(0x13)[0]); else x.run(40);
  }
  for (let i = 0; i < 100; i++) { device(); x.run(40) }
  const D = new DataView(x.memory.buffer, x.log_buf(), x.log_len() * 16), log = [];
  for (let i = 0; i < x.log_len(); i++) log.push([D.getFloat64(i * 16, true), D.getUint32(i * 16 + 8, true)]);
  const acks = got.filter((_, i) => i % 2).map(a => a & 1), data = got.filter((_, i) => !(i % 2));
  return { ok: got.length === 20 && !acks[0] && !acks[1] && !acks[2] && !(c.rd(2)[0] & 0x15), regs: data.slice(3), log };
}
const clockText = r => `${unbcd(r[2] & 63)}:${[r[1], r[0] & 127].map(v => String(unbcd(v)).padStart(2, '0')).join(':')} on 20${String(unbcd(r[6])).padStart(2, '0')}-${[r[5], r[4]].map(v => String(unbcd(v)).padStart(2, '0')).join('-')}`;
if (typeof module !== 'undefined') module.exports = { clockRegs, clockModel, askClock, clockText };
