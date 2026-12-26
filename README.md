# Parrot: a protocol emulator that listens, then talks back

Entry in progress for the Jane Street protocol emulator ASIC competition (Tiny Tapeout, IHP CMOS5L, 8x4 tiles, 60 MHz).

Connect Parrot to unknown wires. It records them without driving anything, and software on the host works out the protocol by trying to decode the recording in every way it knows. The host then loads a small program and Parrot speaks that protocol.

## How it works
| Part | File | Job |
|---|---|---|
| Two engines | `src/engine.v` | Tiny processors, 64 instructions each. Any instruction can wait for a precise time slot (`@`). |
| Listener | `src/listener.v` | Records 128 signal changes with exact times, counts edges, filters noise. |
| Top level | `src/project.v` | Host SPI link, program memory, pin permissions. |
| Assembler | `tools/parrot_asm.py` | Turns text programs into chip instructions. |
| Programs | `tools/protocols.py` | UART, SPI (controller and device), I2C (controller and device), PS/2, JTAG, WS2812 LEDs. Added after the layout was finished: SWD, 1-Wire, CAN (send and listen). |
| CAN frames | `tools/can_frame.py` | Host side of CAN: bit stuffing, checksum, frame checks. |
| Guesser | `tools/guesser.py` | Scores every protocol idea by the evidence for it, or answers "unknown". |

There is no UART, SPI or I2C block for the protocol pins. (The host link is a fixed SPI port.)

## Example: a complete UART transmitter
```
     set tx 1        ; line idles high
top: pull            ; wait for a byte from the host
     set tx 0        ; start bit
     sync            ; restart the timer: one tick = one bit
     ldi y 7
bit: @ out tx        ; at each tick, send one bit
     jmp y-- bit
     @ set tx 1      ; stop bit
     @ nop
     jmp top
```

## New protocols without new hardware
The chip layout was finished first. SWD, 1-Wire and CAN were written afterwards as programs only: no file in `src/` changed.

| Protocol | Words of 64 | What the test's outside device checks |
|---|---|---|
| SWD (ARM debug) | 24 | Line reset, request parity, turnaround; returns a random 32-bit ID, at 1 and 3.75 MHz |
| 1-Wire | 29 | Every pulse width, presence, 8-byte serial number with its CRC |
| CAN send | 11 | Bit stuffing and checksum at 125 and 500 kbit/s, then acknowledges |
| CAN listen | 8 | Frames from a node whose clock is 0.4% off; a damaged frame is rejected |

The CAN listener shows what traps are for: every edge jumps to one `sync half` instruction, so the bit timer is corrected on every edge.

## Design choices
- **Exact timing:** `@` makes an instruction wait for the next tick, so program length does not change bit timing. If a program is too slow, the chip sets a "late" flag.
- **Traps:** a pin change can jump an engine to a chosen address. This is how one program notices an I2C START or an SPI select at any moment.
- **Recorder as a conveyor belt:** the first version read its 128 entries through a large multiplexer and the layout became congested. Entries now only move to their neighbour, and global routing has no overflow.

## Verification
| Check | How to run | Result |
|---|---|---|
| Tests with independent device models | `cd test && make` (`SEED=7` for other data) | 24 of 24 pass |
| The first 21 tests on the final chip gates | GitHub `gds` action, `gl_test` job | 21 of 21 pass |
| Official layout and precheck | GitHub `gds` action | pass, no setup or hold violations at 60 MHz |
| Proofs for every possible program | `cd formal && sby -f engine.sby` | pass |
| Planted bugs | `python3 tools/mutate.py` | 22 of 22 caught |
| Planted bugs in the SWD, 1-Wire and CAN code | done by hand | 8 of 8 caught |
| Guesser accuracy, with decoys | `cd tools && python3 evaluate.py 1000` | see below |

Guesser, 1,000 new recordings per signal type, 4% jitter, noise spikes, filter on: UART 99.8%, I2C 99.6%, SPI 91.0%, SPI without select 93.5%, PS/2 and WS2812 100%, PWM 95.8%. Signals it was never taught were called "unknown" 98.5-99.8% of the time. The simulator that made these signals was written with the guesser, so real devices may score lower.

The first bug-planting round found gaps in the tests (jump conditions, full buffers, one pin guard, the noise filter). New tests now cover them.

## Known limits
- Tested in simulation only, never on hardware.
- Listening cannot tell which SPI data wire is MOSI and which is MISO.
- SPI above about 3 MHz is hard to identify when the wires are noisy.
- USB and Ethernet are not supported.
- CAN needs an outside transceiver chip. Parrot does not acknowledge other nodes' frames or back off when two nodes start together, and at 500 kbit/s the host link must run near its top speed to keep the queue filled.
- The guesser does not recognise SWD, 1-Wire or CAN.

## AI use
The first version of the design, tools, tests and documentation was written with Claude (Anthropic), which also ran the simulations. Keep this section up to date as the project changes.

## To the Jane Street hardware team
Hi! If you made it this far down the README, could you slide me some swag? Please speed I need this

Hansika
