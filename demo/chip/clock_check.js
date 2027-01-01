// The page's clock demo, without the page: the chip asks the model clock for the time, at random times and on every pair of wires.
// sigrok's I2C and DS1307 decoders, which share no code with this project, then read the wires and must find the same time.
//     node demo/chip/clock_check.js [seed]        needs python3 and sigrok-cli
const fs = require('fs'), os = require('os'), path = require('path'), { execFileSync } = require('child_process'), { clockRegs, askClock, clockText } = require('./clock.js');
const m = new WebAssembly.Module(fs.readFileSync(path.join(__dirname, 'chip.wasm'))), imp = {};
for (const i of WebAssembly.Module.imports(m)) (imp[i.module] ??= {})[i.name] = () => 0;
const x = new WebAssembly.Instance(m, imp).exports; x._initialize(); x.reset();
const U = () => new Uint8Array(x.memory.buffer), xf = d => { U().set(d, x.spi_buf()); x.spi(d.length); return [...U().subarray(x.spi_buf(), x.spi_buf() + d.length)] };
const c = { x, wr: (a, ...v) => void xf([128 | a, ...v]), rd: (a, n = 1) => xf([a, ...Array(n).fill(0)]).slice(1) };
let s = +(process.argv[2] || 1); const rnd = n => (s = (s * 1103515245 + 12345) & 0x7fffffff, (s >> 8) % n);
const progs = JSON.parse(execFileSync('python3', ['-c', 'import sys, json; sys.path.insert(0, sys.argv[1]); import protocols as P; print(json.dumps({f"{a}{b}": list(P.i2c(a, b)) for a in range(8) for b in range(8) if a != b}))', path.join(__dirname, '../../tools')]));
const bin = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'c')), 'w.bin'), sigrok = (scl, sda) => execFileSync('sigrok-cli', ['-I', 'binary:numchannels=8:samplerate=4000000', '-i', bin, '-P', `i2c:scl=${scl}:sda=${sda},ds1307`, '-A', 'ds1307=read-datetime']).toString();
let bad = 0, runs = 0;
for (let sda = 0; sda < 8; sda++) for (let scl = 0; scl < 8; scl++) if (sda !== scl) {
  const t = new Date(2000 + rnd(100), rnd(12), 1 + rnd(28), rnd(24), rnd(60), rnd(60)), want = clockRegs(t), heard = { pins: { sda, scl }, data: [0xD0, 0, 0xD1], khz: 100 };
  const a = askClock(c, progs[`${sda}${scl}`], heard, want.slice()), out = []; let i = 0;
  for (let u = a.log[0][0] - 600; u < a.log.at(-1)[0] + 3000; u += 15) { while (i + 1 < a.log.length && a.log[i + 1][0] <= u) i++; out.push(u < a.log[0][0] ? 255 : a.log[i][1]) }
  fs.writeFileSync(bin, Buffer.from(out)); const said = sigrok(scl, sda), p = v => String(v).padStart(2, '0');
  const expect = `${p(t.getDate())}.${p(t.getMonth() + 1)}.${t.getFullYear()} ${p(t.getHours())}:${p(t.getMinutes())}:${p(t.getSeconds())}`;
  runs++; if (!a.ok || String(a.regs) !== String(want) || !said.includes(expect)) { bad++; if (bad < 4) console.log(`SDA ${sda} SCL ${scl}: wanted ${expect}; page ${a.ok} ${clockText(a.regs)}; sigrok ${said.trim()}`) }
}
const none = askClock(c, progs['10'], { pins: { sda: 1, scl: 0 }, data: [0xA0, 0, 0xA1], khz: 100 }, clockRegs(new Date()));
if (none.ok) { bad++; console.log('a device with another address must not answer') }
console.log(`${runs} times asked, ${bad} wrong`); fs.rmSync(path.dirname(bin), { recursive: true }); process.exit(bad ? 1 : 0);
