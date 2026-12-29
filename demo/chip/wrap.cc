// SPDX-License-Identifier: Apache-2.0
// The world around the chip: a clock, the host's SPI wires, pull-ups, outside devices and a log of the eight wires.
// chip.cc is src/*.v, translated by Yosys (write_cxxrtl). Nothing about the chip is written here.
#include "chip.cc"
#define API extern "C" __attribute__((visibility("default"), used))
static cxxrtl_design::p_tt__um__parrot chip;
struct Ev { double t; uint32_t v; uint32_t oe; };
static Ev play[70000]; static struct { double t; uint32_t v, drv; } wlog[70000]; static uint8_t buf[4096];
static uint32_t np, ip, nl, ui = 2, ext, eoe, last = 0x100; static double T;
static uint32_t tr[1000000], nt, tracing;      // for check.js: inputs and outputs of every clock
API Ev *play_buf() { return play; } API void *log_buf() { return wlog; } API uint8_t *spi_buf() { return buf; }
API uint32_t log_len() { return nl; } API void log_clear() { nl = 0; last = 0x100; } API void trace(uint32_t on) { tracing = on; nt = 0; } API uint32_t trace_len() { return nt; } API uint32_t *trace_buf() { return tr; }
API double now() { return T; }
API void set_play(uint32_t n) { np = n; ip = 0; }
API void drive(uint32_t v, uint32_t oe) { ext = v; eoe = oe; }
static inline uint32_t bus(uint32_t &drv) {
  uint32_t o = chip.p_uio__out.get<uint32_t>(), e = chip.p_uio__oe.get<uint32_t>(); drv = e;
  return (o & e) | (ext & eoe & ~e) | (~e & ~eoe & 0xff);
}
API void run(uint32_t n) {
  while (n--) {
    while (ip < np && play[ip].t <= T) { ext = play[ip].v; eoe = play[ip].oe; ip++; }
    uint32_t drv, b = bus(drv);
    if (b != last) { if (nl < 70000) { wlog[nl].t = T; wlog[nl].v = b; wlog[nl++].drv = drv; } last = b; }
    chip.p_uio__in.set<uint8_t>(b); chip.p_ui__in.set<uint8_t>(ui);
    chip.p_clk.set<bool>(false); chip.step(); chip.p_clk.set<bool>(true); chip.step(); T++;
    if (tracing && nt < 500000) { tr[2 * nt] = ui << 24 | b << 16; tr[2 * nt++ + 1] = chip.p_uo__out.get<uint32_t>() << 16 | chip.p_uio__out.get<uint32_t>() << 8 | chip.p_uio__oe.get<uint32_t>(); }
  }
}
API void reset() { ui = 2; np = ip = nl = 0; ext = eoe = 0; T = 0; last = 0x100;
  chip.p_ena.set<bool>(true); chip.p_rst__n.set<bool>(false); run(5); chip.p_rst__n.set<bool>(true); run(5); nl = 0; last = 0x100; }
API void spi(uint32_t n) {                      // n bytes of buf out, answers back into buf; half a bit is 6 clocks
  ui = 0; run(6);
  for (uint32_t k = 0; k < n; k++) { uint32_t r = 0;
    for (int i = 7; i >= 0; i--) { ui = (buf[k] >> i & 1) << 2; run(6); r = r << 1 | (chip.p_uo__out.get<uint32_t>() & 1); ui |= 1; run(6); ui &= ~1u; }
    buf[k] = r; }
  run(6); ui = 2; run(12);
}
API void select(uint32_t on) { if (on) { ui = 0; run(6); } else { run(6); ui = 2; run(12); } }     // the two ends of a long write, and
API void shift(uint32_t n) {                                                                     // bytes in between, at the fastest clock (chip / 8)
  for (uint32_t k = 0; k < n; k++) for (int i = 7; i >= 0; i--) { ui = (buf[k] >> i & 1) << 2; run(4); ui |= 1; run(4); ui &= ~1u; }
}
API void stream(uint32_t n, uint32_t every) {   // one long write at the fastest clock (chip / 8), then one byte every so many clocks
  ui = 0; run(6);
  for (uint32_t k = 0; k < n; k++) {
    for (int i = 7; i >= 0; i--) { ui = (buf[k] >> i & 1) << 2; run(4); ui |= 1; run(4); ui &= ~1u; }
    if (k > 3 && every > 64) run(every - 64); }
  run(6); ui = 2; run(12);
}
