"""Paste a recording from the Pico (host/parrot_host.py) and see what the guesser makes of it."""
import ast, sys
from guesser import Capture, guess

def explain(text, clk_hz=27_000_000):
    level0, *log = ast.literal_eval(text.strip())
    out = guess(Capture(level0, [tuple(x) for x in log], clk_hz))
    for g in out:
        print(g["protocol"].upper(), {k: v for k, v in g.items() if k not in ("protocol", "data")})
        if g["protocol"] == "uart": print("   text:", bytes(g["data"]))
        elif "data" in g: print("   data:", g["data"])
    return out

if __name__ == "__main__":
    explain(sys.stdin.readline() if not sys.stdin.isatty() else input("Recording: "), int(sys.argv[1]) if len(sys.argv) > 1 else 27_000_000)
