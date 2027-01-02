"""Does tools/timing.py count right? Runs each program on the engine's Verilog with random wires and data.
At the shortest tick it allows, no tick may ever be missed. One clock shorter, misses should turn up.      python3 test/timing_check.py [clocks]"""
import subprocess, sys, tempfile
from pathlib import Path
R = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R / "tools"))
import timing
N = int(sys.argv[1]) if len(sys.argv) > 1 else 1_600_000
with tempfile.TemporaryDirectory() as d:
    subprocess.run(["iverilog", "-g2012", "-o", f"{d}/tb", str(R / "test/timing_tb.v"), str(R / "src/engine.v")], check=True); tight = loose = 0
    def lates(tick, trap, clocks, echo=0): return int(subprocess.run(["vvp", f"{d}/tb", f"+f={d}/p", f"+tick={tick}", "+seed=7", f"+clocks={clocks}", f"+echo={echo}", f"+trap={-1 if trap is None else trap}"], capture_output=True, text=True, check=True).stdout.split("lates")[1].split()[0])
    for name, prog, trap, given, _, _ in timing.programs():
        r = timing.walk(prog, trap, given)
        if not r["ticks"] or given: continue                                     # (given: random data would break the host's promise)
        Path(f"{d}/p").write_text("\n".join(f"{w:04x}" for w in list(prog) + [0] * (64 - len(prog)))); k = timing.least(r)
        assert lates(k, trap, N) == 0, f"{name}: missed a tick of {k} clocks"
        echo = int(name == "can_share")                                          # it lets go of a wire that does not repeat its bits: random wires alone stop it too soon
        if echo: assert lates(k, trap, N, 1) == 0, f"{name}: missed a tick of {k} clocks"
        if k == 2: continue                                                      # the chip allows no shorter tick
        n = lates(k - 1, trap, N, echo); tight += n > 0; loose += n == 0; print(f"{name:21s} tick {k}: 0 missed    tick {k - 1}: {n} missed")
    print(f"no program missed a tick at its proven limit; one clock below it, {tight} of {tight + loose} did")
