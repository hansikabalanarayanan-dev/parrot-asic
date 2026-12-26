# Try Parrot on an FPGA before the chip exists

The same `src/` files as the chip, running on a Sipeed Tang Nano 20K and controlled by a Raspberry Pi Pico.
It uses 26% of the board's flip-flops. The build meets timing at the board's 27 MHz.

**Not yet tried on real hardware.** The Pico driver and both demos pass in simulation against `parrot_fpga.v`.

## Wire it up (3.3 V signals only, 5 V can damage the board)
| Pico | Tang Nano 20K, printed pin number | Signal |
|---|---|---|
| GP18 | 73 | clock |
| GP17 | 74 | select |
| GP19 | 85 | data to Parrot |
| GP16 | 77 | data from Parrot |
| GND | GND | ground |

Protocol wires P0 to P7 are pins 27, 28, 25, 26, 29, 30, 31, 41. Power each board from its own USB cable; join only GND.

## Run it
1. Load the design: `openFPGALoader -b tangnano20k parrot.fs`. LED 0 blinks. This is lost at power-off; add `-f` to keep it.
2. Copy `host/parrot_host.py`, `tools/parrot_asm.py` and `tools/protocols.py` to the Pico (MicroPython, for example with Thonny).
3. On the Pico: `from parrot_host import *`
4. Jumper P0 to P1 (27 to 28), run `demo_loopback()`. Expect `Hi from Parrot` back.
5. Jumper Pico GP0 to P2 (25), run `demo_mystery()`. Paste the printed line into `python3 tools/guess_recording.py`.

`build.sh` rebuilds `parrot.fs`.
