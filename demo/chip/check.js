// Does the WebAssembly chip behave exactly like the Verilog? Runs both on the same random session and compares every output on every clock.
//     node demo/chip/check.js [seed]        needs demo/chip/build.sh first, and Icarus Verilog
const fs = require('fs'), { execSync } = require('child_process'), os = require('os'), path = require('path');
const m = new WebAssembly.Module(fs.readFileSync(path.join(__dirname, 'chip.wasm'))), imp = {};
for (const i of WebAssembly.Module.imports(m)) (imp[i.module] ??= {})[i.name] = () => 0;
const x = new WebAssembly.Instance(m, imp).exports; x._initialize(); x.reset();
let s = +(process.argv[2] || 1); const rnd = n => (s = (s * 1103515245 + 12345) & 0x7fffffff, (s >> 8) % n);
x.trace(1); const xf = d => { new Uint8Array(x.memory.buffer).set(d, x.spi_buf()); x.spi(d.length) };
const N = 200;
for (let k = 0; k < N; k++) {                            // random programs, settings, reads and outside levels
  const r = rnd(8);
  if (r < 2) { xf([0x84, rnd(256)]); xf([0x85, ...Array.from({ length: 128 }, () => rnd(256))]) }
  else if (r < 5) xf([0x80 | [1, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x1a, 0x1b, 0x1c, 0x20, 0x21, 0x22][rnd(16)], rnd(256), rnd(256)]);
  else xf([[0, 2, 0x13, 0x15, 0x1b, 0x23, 0x26][rnd(7)], 0, 0, 0]);
  for (let j = rnd(40); j--;) { x.drive(rnd(256), rnd(256)); x.run(rnd(30)) }
  if (!(k % 5)) xf([0x81, 7 | 8 * rnd(2)]);
}
const n = x.trace_len(), t = new Uint32Array(x.memory.buffer, x.trace_buf(), 2 * n), d = fs.mkdtempSync(path.join(os.tmpdir(), 'p'));
let o = ''; for (let i = 0; i < n; i++) o += t[2 * i].toString(16).padStart(8, '0') + t[2 * i + 1].toString(16).padStart(8, '0') + '\n';
fs.writeFileSync(d + '/t.hex', o);
fs.writeFileSync(d + '/tb.v', `module tb; reg [63:0] m [0:${n - 1}]; reg clk=0, rst=0; reg [7:0] ui=2, pin=8'hff; wire [7:0] uo, out, oe; integer i, bad=0, busy=0;
 tt_um_parrot dut(.ui_in(ui),.uo_out(uo),.uio_in(pin),.uio_out(out),.uio_oe(oe),.ena(1'b1),.clk(clk),.rst_n(rst));
 integer q; initial for (q=0;q<64;q=q+1) begin dut.imem0[q]=0; dut.imem1[q]=0; end     // memories have no reset: start both sides from zero
 initial dut.lis.belt = 0;
 initial begin $readmemh("${d}/t.hex", m); #1; repeat (5) begin clk=1; #1 clk=0; #1; end rst=1; repeat (5) begin clk=1; #1 clk=0; #1; end
 for (i=0;i<${n};i=i+1) begin {ui,pin}=m[i][63:48]; #1; clk=1; #1; clk=0; #1; if ({uo,out,oe}!==m[i][23:0]) begin if (!bad) $display("first difference at clock %0d: %h, page says %h", i, {uo,out,oe}, m[i][23:0]); bad=bad+1; end if (oe) busy=busy+1; end
 $display("%0d clocks, %0d of them driving wires, %0d differences", ${n}, busy, bad); end endmodule`);
const src = ['project', 'engine', 'listener'].map(f => path.join(__dirname, '../../src', f + '.v')).join(' ');
const out = execSync(`iverilog -g2012 -o ${d}/a ${d}/tb.v ${src} && vvp -n ${d}/a`).toString(); process.stdout.write(out); fs.rmSync(d, { recursive: true });
process.exit(/ 0 differences/.test(out) ? 0 : 1);
