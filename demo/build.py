"""Build demo/index.html: page.html + the chip (demo/chip/build.sh) + the real host software + a few real recordings.

    python3 demo/build.py path/to/sigrok-dumps
    python3 demo/build.py                         keeps the recordings that are already in index.html"""
import ast, base64, json, sys
from pathlib import Path
here = Path(__file__).resolve().parent; root = here.parent; sys.path.insert(0, str(root / "tools"))
import copycat
from evaluate_real import Replay
from guesser import Capture, guess

def own(name, file, note):
    recs = [ast.literal_eval(x) for x in (root / "arduino/recordings" / file).read_text().splitlines() if x.startswith("[")]
    return dict(name=name, hz=2_000_000, recs=[[r[0], r[1:]] for r in recs if len(r) > 8], note=note, names={0: "A0"})

def lib(name, path, note, slow=1):
    r = Replay(Path(sys.argv[1]) / path); caps = r.record((1 << len(r.pins)) - 1, slow)[:2]
    return dict(name=name, hz=caps[0].hz, recs=[[c.level0, c.log] for c in caps], note=note + " Recorded by the sigrok project: " + path, names={i: (r.names.get(b) or f"wire {i}").split("\n")[0][:7] for i, b in enumerate(r.pins)})

out = []
if len(sys.argv) < 2:
    page = (here / "index.html").read_text(); out = json.JSONDecoder().raw_decode(page, page.index("const S=") + 8)[0]
else:
    for s in [own("TV stick remote", "fire_tv_remote.txt", "Four buttons on a Fire TV Stick remote, recorded on an Elegoo Uno by Hansika Balanarayanan. This one fooled an earlier version."),
              own("Kit remote", "remote_buttons_1_to_5.txt", "Buttons 1 to 5 on an Elegoo kit remote, recorded on an Elegoo Uno by Hansika Balanarayanan."),
              lib("USB mouse", "usb/hid/mouse/logitech_rx250/logitech_rx250_wiggle.sr", "A Logitech mouse being moved."),
              lib("Clock chip", "i2c/rtc_dallas_ds1307/rtc_ds1307_200khz.sr", "A DS1307 clock chip."),
              lib("Humidity sensor", "am230x/am2302/am2302_1mhz.sr", "An AM2302 humidity sensor, which the guesser was never taught.", 10),
              lib("Model train", "dcc/easycontrol/decoder_120_121.sr", "Commands to a model train, which the guesser was never taught."),
              own("Wiring fault", "wiring_fault.txt", "Noise from before two swapped wires were found: no usable signal.")]:
        caps = [Capture(a, [tuple(x) for x in b], s["hz"]) for a, b in s["recs"]]; raw = Capture(s["recs"][0][0], [tuple(x) for x in s["recs"][0][1]], s["hz"])
        names = s.pop("names"); s |= dict(level0=raw.level0, log=raw.log, wires=[dict(bit=p, name=names.get(p, f"wire {p}")) for p in raw.active],
            guess=guess(*caps), pulses=copycat.describe(raw, raw.active[0]) if len(raw.active) == 1 else None); out.append(s); print(s["name"], [(g["protocol"], g["bits"]) for g in s["guess"]])
py = {f: (root / "tools" / f).read_text() for f in ("guesser.py", "can_frame.py", "usb_packet.py", "copycat.py", "protocols.py", "parrot_asm.py")}
safe = lambda x: json.dumps(x, separators=(",", ":")).replace("</", "<\\/")
(here / "index.html").write_text((here / "page.html").read_text().replace("/*SAMPLES*/[]", safe(out)).replace("/*PY*/{}", safe(py)).replace("/*CLOCK*/", (here / "chip/clock.js").read_text()).replace("/*WASM*/", base64.b64encode((here / "chip/chip.wasm").read_bytes()).decode()))
