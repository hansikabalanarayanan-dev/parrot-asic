"""The hardware half of the timing proof (the other half is tools/timing.py). For every possible program, input and tick length:
  step   an instruction that is not waiting takes one clock, and pc, x and y become what the rules in tools/timing.py say;
  tick   if the next "@" is reached within one tick of the last one (or of a sync; half a tick after "sync half"), it acts exactly on the tick,
         however early it was, and "late" stays low;
  wires  nothing but SET and OUT moves a wire while the engine runs.
Needs yowasp-yosys and z3-solver, or SymbiYosys with z3.      python3 formal/timing.py [--faults]
The properties are added to a copy of src/engine.v. The file itself is not touched."""
import re, shutil, subprocess, sys, tempfile
from pathlib import Path
here = Path(__file__).resolve().parent; src = (here.parent / "src/engine.v").read_text()

PROPS = r"""
  reg past=0; reg [15:0] p_per; initial assume(!rst_n);
  always @(posedge clk) begin past<=1; p_per<=period; assume(period >= 2); if (past) assume(period==p_per); end
  // what each instruction should do, written again from the manual, apart from the design above
  reg [5:0] w_pc; reg [7:0] w_x, w_y; reg cond;
  always @* begin
    w_pc = pc + 6'd1; w_x = x; w_y = y; cond = 0;
    if (ir[15:12]==4'd5) begin
      if (ir[7])                 cond = ir[8] ? rxsr[0] : rxsr[7:1]==match[7:1];
      else if (ir[10:8]==3'd0)   cond = 1;
      else if (ir[10:8]==3'd1) begin cond = x!=0; if (cond) w_x = x - 8'd1; end
      else if (ir[10:8]==3'd2) begin cond = y!=0; if (cond) w_y = y - 8'd1; end
      else if (ir[10:8]==3'd3)   cond = tx_empty;
      else if (ir[10:8]==3'd4)   cond = rx_full;
      else if (ir[10:8]==3'd5)   cond = pins[jpin];
      else if (ir[10:8]==3'd6)   cond = !pins[jpin];
      else                       cond = flag;
      if (cond) w_pc = ir[5:0];
    end
    if (ir[15:12]==4'd6) begin if (ir[8]) w_y = ir[7:0]; else w_x = ir[7:0]; end
    if (ir[15:12]==4'd11 && ir[1:0]==2'd0) w_x = txsr;
    if (ir[15:12]==4'd11 && ir[1:0]==2'd1) w_y = txsr;
  end
  wire outside = (ir[15:12]==4'd4 && pins[ir[2:0]]!=ir[3]) || (ir[15:12]==4'd7 && tx_empty) || (ir[15:12]==4'd8 && rx_full);  // the only things that can hold it up
  wire live = run && !halted && !trap;
  // the count tools/timing.py makes: clocks since the last tick that was used, or since a sync
  reg sure; reg [15:0] lim, since;
  wire acts = live && !outside && (!ir[11] || tick || pend);
  wire anew = acts && (ir[15:12]==4'd9 || (ir[15:12]==4'd4 && ir[4]));
  wire anew_half = ir[15:12]==4'd9 ? ir[0] : ir[5];
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin sure<=0; lim<=0; since<=0; end
    else if (!run) begin sure<=1; lim<=period; since<=0; end
    else if (anew) begin sure<=1; lim<=anew_half ? period>>1 : period; since<=0; end
    else if (acts && ir[11]) begin sure<=sure && since<lim; lim<=period; since<=0; end
    else if (since!=16'hffff) since<=since+16'd1;
  wire intime = sure && since<lim;
  always @(posedge clk) if (rst_n) begin
    if (intime) T_count: assert(tmr==lim-16'd1-since && !pend && lim!=0);
    if (intime && acts && ir[11]) T_exact: assert(since==lim-16'd1);
    if (intime && live && !outside && ir[11] && since==lim-16'd1) T_acts: assert(acts);
    if (past && $past(rst_n) && $past(run)) begin
      if ($past(acts)) S_step: assert(pc==$past(w_pc) && x==$past(w_x) && y==$past(w_y));
      if ($past(!acts && !trap)) S_hold: assert(pc==$past(pc) && x==$past(x) && y==$past(y));
      if ($past(trap)) S_trap: assert(pc==$past(trap_vec) && x==$past(x) && y==$past(y));
      if (!$past(acts && (ir[15:12]==4'd1 || ir[15:12]==4'd2))) S_wires: assert(out==$past(out) && oe==$past(oe));
      if ($past(acts && ir[11] && intime) && !$past(late)) T_notlate: assert(!late);
    end
    C_exact: cover(past && intime && acts && ir[11] && since==16'd5 && !late);
    C_half:  cover(past && sure && lim==period>>1 && acts && ir[11] && period==16'd9);
  end
`endif
endmodule
"""
def prove(engine, props=PROPS, quiet=False):
    a, b = engine.split("`ifdef FORMAL", 1); rest = b.split("`endif\nendmodule\n", 1)[1]
    with tempfile.TemporaryDirectory() as d:
        d = Path(d); (d / "engine.v").write_text(a + "`ifdef FORMAL" + props + rest)
        (d / "t.sby").write_text("[tasks]\nprove\ncover\n[options]\nprove: mode prove\nprove: depth 4\ncover: mode cover\ncover: depth 25\n[engines]\nsmtbmc z3\n[script]\nread -formal engine.v\nprep -top parrot_engine\n[files]\nengine.v\n")
        cmd = ["sby"] if shutil.which("sby") else ["yowasp-sby", "--yosys", "yowasp-yosys", "--smtbmc", "yowasp-yosys-smtbmc"]
        r = subprocess.run(cmd + ["-f", "t.sby"], cwd=d, capture_output=True, text=True); log = r.stdout + r.stderr
        if not quiet: print("\n".join(re.sub(r"^SBY [\d: ]+", "", l) for l in log.splitlines() if "DONE" in l or "failed" in l.lower() or "ERROR" in l))
        return r.returncode == 0

FAULTS = [("tmr  <= tick ? period-16'd1", "tmr  <= tick ? period"),                                    # every tick one clock long
          ("pend<=0; end\n      else begin", "end\n      else begin"),                                 # a sync keeps an old tick
          ("{1'b0,period[15:1]} : period) - 16'd1", "{1'b0,period[15:1]} : period)"),                # a sync one clock late
          ("wire       tick_ok = ~at | tick | pend;", "wire       tick_ok = ~at | pend;"),           # "@" one clock late
          ("wire       go = active & tick_ok & ~blocked & ~trap;", "wire       go = active & tick_ok & ~blocked & ~trap & ~(op==MOV & tick);"),   # a hidden extra clock
          ("if (go & at)   pend <= pend & tick;", "if (go & at)   pend <= tick;"),                   # a used tick counts twice
          ("x<=x-8'd1;", "x<=x-8'd2;"), ("3'd2: taken = (y != 0);", "3'd2: taken = (y[6:0] != 0);"), # loops of the wrong length
          ("SIG:  if (ir[0]) flag<=1'b1;", "SIG:  if (ir[0]) begin flag<=1'b1; out[0]<=1'b1; end"),  # an instruction that should not touch a wire does
          ("if (go & at & pend) late <= 1'b1;", "if (go & at) late <= 1'b1;")]                       # a false alarm

if __name__ == "__main__":
    if "--faults" in sys.argv:
        for a, b in FAULTS:
            assert src.count(a) == 1, a
            if prove(src.replace(a, b), quiet=True): sys.exit("NOT CAUGHT: " + b)
        print(f"{len(FAULTS)} of {len(FAULTS)} planted timing faults caught"); sys.exit(0)
    ok = prove(src); print("timing of the engine: " + ("proven for every program" if ok else "NOT PROVEN")); sys.exit(not ok)
