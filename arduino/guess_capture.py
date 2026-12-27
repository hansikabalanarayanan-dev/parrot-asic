"""What is on the wires? Reads recordings made by parrot_listener.ino and asks Parrot's guesser.

    python3 arduino/guess_capture.py recording.txt

The file holds whatever the Serial Monitor printed; every line that starts with [ is one recording."""
import ast, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from guesser import Capture, guess
HZ = 2_000_000                                              # the sketch counts half microseconds

def read(text):
    rec = [ast.literal_eval(x.strip()) for x in text.splitlines() if x.strip().startswith("[") and x.strip().endswith("]")]
    return [Capture(r[0], r[1:], HZ) for r in rec if len(r) > 8]                    # a few stray changes are not a recording

def report(text):
    caps = read(text)
    if not caps: return print("No usable recording found. A recording is a line that starts with [ and ends with ].") or []
    out = guess(*caps); print(f"{len(caps)} recording(s)")
    for g in out:
        wires = {k: [f"A{p}" for p in v] if isinstance(v, list) else f"A{v}" for k, v in g["pins"].items()}
        print(f"  {g['protocol'].upper():8s} {wires}" + (f"   evidence: {g['bits']} bits (needs 10)" if g["protocol"] != "unknown" else ""))
        for k, v in g.items():
            if k not in ("protocol", "pins", "bits"): print(f"           {k}: {v}")
    return out

if __name__ == "__main__":
    if len(sys.argv) != 2: sys.exit(__doc__)
    report(Path(sys.argv[1]).read_text(errors="replace"))
