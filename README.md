# Parrot: a protocol emulator that listens, then talks back

Entry for the Jane Street protocol emulator ASIC competition (Tiny Tapeout, IHP CMOS5L, 8x4 tiles, 60 MHz).

Connect Parrot to unknown wires. It records them without driving anything, and software on the host works out the protocol by trying to decode the recording in every way it knows. The host then loads a small program and Parrot speaks that protocol.

**[Read the full write-up](docs/WRITEUP.md)**

![Parrot records two unknown wires, identifies I2C, then loads a program to speak it](docs/img/listen-identify-talk.png)

## How it works
| Part | File | Job |
|---|---|---|
| Two engines | `src/engine.v` | Tiny processors, 64 instructions each. Any instruction can wait for a precise time slot (`@`). |
| Listener | `src/listener.v` | Records 128 signal changes with exact times, counts edges, filters noise. |
| Top level | `src/project.v` | Host SPI link, program memory, pin permissions. |
| Assembler | `tools/parrot_asm.py` | Turns text programs into chip instructions. |
| Programs | `tools/protocols.py` | UART, SPI (controller and device), I2C (controller and device), PS/2, JTAG, WS2812 LEDs. Added after the layout was finished: SWD, 1-Wire, CAN (send and listen), NEC TV remotes (send and receive). |
| CAN frames | `tools/can_frame.py` | Host side of CAN: bit stuffing, checksum, frame checks. |
| Guesser | `tools/guesser.py` | Scores every protocol idea by the evidence for it, or answers "unknown". |
| FPGA prototype | `fpga/`, `host/` | The same chip files on a Tang Nano 20K, driven by a Raspberry Pi Pico. Not yet tried on real hardware. |

There is no UART, SPI or I2C block for the protocol pins. (The host link is a fixed SPI port.)

## Against the competition brief
| Asked for | In Parrot |
|---|---|
| UART, SPI and I2C | All three, at common UART speeds, SPI modes 0-3, and I2C at 100 and 400 kHz |
| New protocols after fabrication | SWD, 1-Wire, CAN and TV remotes were added as programs after the layout was finished |
| Other suggested protocols | JTAG, SWD, PS/2 and CAN |
| Stretch goals: low-speed USB, 10 Mbit Ethernet | Not supported |
| Something new | It identifies an unknown bus, then speaks it |
| Both roles, or two protocols at once | Controller and device for SPI and I2C; two engines run different protocols together |
| 8x4 tiles on CMOS5L, official flow and precheck | Pass. 34,619 cells fill 57% of the placement area |
| Architecture and instruction set | This file and `docs/info.md` |
| Assembler and example programs | `tools/parrot_asm.py`, `tools/protocols.py` |
| Verification and AI use | Sections below |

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
The chip layout was finished first. SWD, 1-Wire, CAN and TV remotes were written afterwards as programs only: no file in `src/` changed.

| Protocol | Words of 64 | What the test's outside device checks |
|---|---|---|
| SWD (ARM debug) | 24 | Line reset, request parity, turnaround; returns a random 32-bit ID, at 1 and 3.75 MHz |
| 1-Wire | 29 | Every pulse width, presence, 8-byte serial number with its CRC |
| CAN send | 11 | Bit stuffing and checksum at 125 and 500 kbit/s, then acknowledges |
| CAN listen | 8 | Frames from a node whose clock is 0.4% off; a damaged frame is rejected |
| TV remote (NEC) | 42 send, 20 receive | 38 kHz carrier within 1%, every light and dark time, "key held" repeats; 18 button presses recorded from two real remotes |

The CAN listener shows what traps are for: every edge jumps to one `sync half` instruction, so the bit timer is corrected on every edge.

## Design choices
- **Exact timing:** `@` makes an instruction wait for the next tick, so program length does not change bit timing. If a program is too slow, the chip sets a "late" flag.
- **Traps:** a pin change can jump an engine to a chosen address. This is how one program notices an I2C START or an SPI select at any moment.
- **Recorder as a conveyor belt:** the first version read its 128 entries through a large multiplexer and the layout became congested. Entries now only move to their neighbour, and global routing has no overflow.

## Verification
| Check | How to run | Result |
|---|---|---|
| Tests with independent device models | `cd test && make` (`SEED=7` for other data) | 30 of 30 pass |
| The 27 of these that use the chip, on its final gates | GitHub `gds` action, `gl_test` job, December 26, 2026 | 27 of 27 pass |
| Official layout and precheck | GitHub `gds` action | pass, no setup or hold violations at 60 MHz |
| Proofs for every possible program | `pip install yowasp-yosys z3-solver`, then `cd formal && yowasp-sby --yosys yowasp-yosys --smtbmc yowasp-yosys-smtbmc -f engine.sby` (or plain `sby -f engine.sby` if SymbiYosys is installed) | pass |
| Planted bugs | `python3 tools/mutate.py` (needs the proof tools above) | 32 of 32 caught: 22 in the chip, 10 in the SWD, 1-Wire, CAN and TV remote code |
| Outside decoders (sigrok) read what the chip sends | see the top of `test/sigrok_check.py`; also runs on every push | 22 of 22 match, 9 protocols |
| Guesser on recordings of real devices | `python3 tools/evaluate_real.py sigrok-dumps exam` after cloning [sigrok-dumps](https://github.com/sigrokproject/sigrok-dumps) | see below |
| Guesser on simulated signals, with decoys | `cd tools && python3 evaluate.py 1000 9091` | see below |

**Real devices.** The sigrok project's public recordings were split in half by device. Rules and guesser were committed (2a08efb) before the exam half was run once. On buses it had been taught, the guesser named 87 of 139 correctly (63%), said "unknown" to 37 and was wrong on 15. The guesser from before this study got 63 right (45%). On buses it was never taught, it correctly said "unknown" to 43 of 73. After fixing the bugs the exam found, which means it is no longer a blind test, the numbers are 93 of 139 and 50 of 73. On the half used for learning it gets 348 of 369.

**Simulated signals**, 1,000 per type (a seed not used while tuning), 4% jitter, noise spikes, filter on: UART, I2C, WS2812, PS/2, CAN and 1-Wire 100%, SPI without select 99.3%, SPI 97.8%, PWM 94.8%, SWD 88.3%. Signals it was never taught were called "unknown" 98.2-100% of the time. This simulator was written with the guesser, which is why it scores so much higher than real devices do.

Bug planting found gaps in the tests (jump conditions, full buffers, one pin guard, the noise filter, illegal CAN bit patterns). New tests now cover them.

## Known limits
- On a real bus of a kind it was never taught, the guesser may give a wrong name instead of "unknown" (23 of 73 recordings).
- Tested in simulation only, never on hardware.
- Listening cannot tell which SPI data wire is MOSI and which is MISO.
- Noisy SPI is less reliable at high speed: 97% right above 3 MHz, 99% below (3,000 simulated recordings).
- USB and Ethernet are not supported.
- CAN needs an outside transceiver chip. Parrot does not acknowledge other nodes' frames or back off when two nodes start together, and at 500 kbit/s the host link must run near its top speed to keep the queue filled.
- One noise spike in a short SWD recording can hide a clock pulse, so noisy SWD is often called "unknown". Record it again.
- The guesser does not recognise JTAG, TV remotes, remote CAN frames, or 1-Wire at overdrive speed.

## Who did what, and AI use
Hansika Balanarayanan leads the project: she chose the contest and set the goal, owns and set up the repository, and directed the AI sessions that built each part. She asked for the FPGA prototype and for the comparison with other entries that led to the real-device exam. Claude (Anthropic) wrote the design, tools, programs, tests, proofs and documentation, and ran the simulations. Keep this section up to date as the project changes.

