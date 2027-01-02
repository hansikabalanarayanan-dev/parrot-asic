# Parrot: a protocol emulator that listens, then talks back

[![gds](https://github.com/hansikabalanarayanan-dev/parrot-asic/actions/workflows/gds.yaml/badge.svg)](https://github.com/hansikabalanarayanan-dev/parrot-asic/actions/workflows/gds.yaml) [![test](https://github.com/hansikabalanarayanan-dev/parrot-asic/actions/workflows/test.yaml/badge.svg)](https://github.com/hansikabalanarayanan-dev/parrot-asic/actions/workflows/test.yaml) [![docs](https://github.com/hansikabalanarayanan-dev/parrot-asic/actions/workflows/docs.yaml/badge.svg)](https://github.com/hansikabalanarayanan-dev/parrot-asic/actions/workflows/docs.yaml)

Parrot is my entry for the Jane Street protocol emulator ASIC competition (Tiny Tapeout, IHP CMOS5L, 8x4 tiles, 60 MHz).

Chips talk to each other over wires, and every kind of conversation has its own rules, called a protocol. Most tools can only join in if you already know which protocol it is. Parrot starts by listening:

1. **Listen.** Connect it to unknown wires. The chip records every change and sends nothing.
2. **Identify.** Software on the connected computer tries every protocol it knows on the recording, and names the one with the best evidence, or says "unknown".
3. **Talk.** The computer loads a small program into the chip, and Parrot speaks that protocol.

It speaks 13 protocols. Each one is a program, so new ones can be added after the chip is made.

**[Read my full write-up](docs/WRITEUP.md)** · **[Watch the 71-second film](demo/film/parrot-film.mp4)**

![Parrot records two unknown wires, identifies I2C, then loads a program to speak it](docs/img/listen-identify-talk.png)

## In short
- **It identifies a bus before talking to it.** The answer comes with its evidence, or is "unknown". On recordings of real devices it had never seen, it got 63% right. Later it learned USB: it names all 13 usable recordings of real low-speed devices, and finds D+ and D-. Now it also finds JTAG debug ports and tells the four wires apart, though on two unseen boards it managed only 2 of 8 ([why](docs/WRITEUP.md#finding-a-debug-port)). It learned I2S sound too: it named all three wires of the one real recording available, which played no part in teaching it. It also names DALI lighting now, so it can recognise every protocol it speaks.
- **It hears a quiet bus behind a busy one.** In real recordings of a USB thermometer stick, replayed as the chip would record them, USB filled the recorder and the sensor inside was missed. Now the computer tells the chip to ignore the busy wires and listen again, and finds the sensor's I2C bus ([how](docs/WRITEUP.md#a-quiet-bus-behind-a-busy-one)).
- **If it can't name a signal, it can copy it.** In simulation it heard 78 real signals it had not been taught, from humidity sensors to model trains, and repeated 55 of them, every change within a quarter of a microsecond. The other 23 were too fast, and the chip flagged every one.
- **It learned seven protocols after its layout was finished**: SWD, 1-Wire, CAN, TV remotes, low-speed USB, I2S sound and DALI lighting. `git diff 26b9667 -- src` prints nothing.
- **It passed an exam it wasn't built for.** I published the rule first: every protocol sigrok can read on eight wires or fewer, except those Parrot already spoke. That left 35. With new programs and no change to the chip, sigrok reads all 35 exactly as sent, in simulation, sending only ([rule, result and limits](docs/EXAM.md)).
- **Every program is proven to be on time.** One proof covers the chip's engine for any program. A second check follows every possible path through each of mine and finds the shortest tick it can keep. All keep up at full speed, including Ethernet, which has no clock to spare ([how](docs/WRITEUP.md#proving-that-every-program-is-on-time)).
- **Other people's work checks it.** sigrok's decoders read everything it sends, and it reads real recordings of a USB mouse and four infrared remotes.
- **I tried its listening half on real wires.** I recorded a remote with my Elegoo Uno doing the recorder's job. The guesser named it NEC infrared and read all five buttons correctly. My second remote, with a code it had never been taught, fooled it. It knows that one now ([details](arduino/README.md)).
- **I haven't run the chip design itself on real hardware yet.** Its results come from simulation, formal proof and the layout tools.

## For judges
| To see | Open |
|---|---|
| The whole story | [docs/WRITEUP.md](docs/WRITEUP.md) |
| Instruction set, registers, loading a program | [docs/info.md](docs/info.md) |
| Every protocol program, with comments | [tools/protocols.py](tools/protocols.py) |
| Add your own protocol, step by step | [docs/add-a-protocol.md](docs/add-a-protocol.md) |
| The 35-protocol exam | [docs/EXAM.md](docs/EXAM.md) |
| The tests | [test/test.py](test/test.py), then `cd test && make` |
| The 71-second film, no sound | [demo/film/parrot-film.mp4](demo/film/parrot-film.mp4) |
| **Run the real chip in a browser**: it hears a recording, or your own remote through an Arduino, and answers. Pick "Clock chip" to see the whole idea: it finds the I2C bus, then asks a model clock for the time | [demo/index.html](demo/index.html): download it and open it |
| Try the listening half on an Arduino | [arduino/README.md](arduino/README.md) |
| Known limits | [below](#known-limits) |
| Who did what, and AI use | [below](#who-did-what-and-ai-use) |

**Try a change without touching the chip:** in `uart_tx` in `tools/protocols.py`, add `@ nop` before the last `jmp top`. The transmitter now sends two stop bits. Run `cd test && make COCOTB_TEST_FILTER=uart_tx`: it assembles the program, loads it over SPI and checks the wire.

## How it works
| Part | File | Job |
|---|---|---|
| Two engines | `src/engine.v` | Tiny processors, 64 instructions each. Any instruction can wait for a precise time slot (`@`). |
| Listener | `src/listener.v` | Records 128 signal changes with exact times, counts edges, filters noise. |
| Top level | `src/project.v` | Host SPI link, program memory, pin permissions. |
| Assembler | `tools/parrot_asm.py` | Turns text programs into chip instructions. |
| Programs | `tools/protocols.py` | UART, SPI (controller and device), I2C (controller and device), PS/2, JTAG, WS2812 LEDs. Added after the layout was finished: SWD, 1-Wire, CAN (send, listen, acknowledge and share a busy bus), NEC TV remotes (send and receive), low-speed USB (host side and listening), I2S sound (send), DALI lighting (send and listen). |
| CAN frames | `tools/can_frame.py` | Host side of CAN: bit stuffing, checksum, frame checks. |
| USB packets | `tools/usb_packet.py` | Host side of USB: checksums and packet checks. |
| Ethernet frames | `tools/ethernet.py` | Host side of Ethernet: address, padding, check sum. |
| Copycat | `tools/copycat.py` | Turns one wire of a recording into bytes the chip can repeat, for signals nobody can name. |
| Guesser | `tools/guesser.py` | Scores every protocol idea by the evidence for it, or answers "unknown". |
| FPGA prototype | `fpga/`, `host/` | The same chip files on a Tang Nano 20K, driven by a Raspberry Pi Pico. Not yet tried on real hardware. |

There is no UART, SPI or I2C block for the protocol pins. (The host link is a fixed SPI port.)

## Against the competition brief
| Asked for | In Parrot |
|---|---|
| UART, SPI and I2C | All three, at common UART speeds, SPI modes 0-3, and I2C at 100 and 400 kHz |
| New protocols after fabrication | SWD, 1-Wire, CAN, TV remotes, low-speed USB, I2S and DALI were added as programs after the layout was finished |
| Other suggested protocols | JTAG, SWD, PS/2 and CAN |
| Stretch goal: low-speed USB | Yes, as the host. Line coding, bit stuffing, clock recovery, end of packet and the timed ACK run on the chip; checksums on the host computer |
| Stretch goal: 10 Mbit Ethernet | Send only: one short broadcast frame at a time (up to 7 bytes of message, zero padding, check sum), in simulation. The host link is slower than Ethernet, which sets the limit. It does not receive |
| Something new | It listens to an unknown bus, helps identify it, then speaks it. [What came before](docs/WRITEUP.md#what-came-before) |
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
The chip layout was finished first. SWD, 1-Wire, CAN, TV remotes, USB, I2S and DALI were written afterwards as programs only: no file in `src/` changed. [This guide](docs/add-a-protocol.md) shows how, with I2S as the example.

| Protocol | Words of 64 | What the test's outside device checks |
|---|---|---|
| SWD (ARM debug) | 24 | Line reset, request parity, turnaround; returns a random 32-bit ID, at 1 and 3.75 MHz |
| 1-Wire | 29 | Every pulse width, presence, 8-byte serial number with its CRC |
| CAN send | 11 | Bit stuffing and checksum at 125 and 500 kbit/s, then acknowledges |
| CAN listen | 8 | Frames from a node whose clock is 0.4% off; a damaged frame is rejected |
| CAN acknowledge | 63 | A model node, alone on its bus, checks that its frames are answered and that no other bit is touched, with short and long identifiers. 442 frames recorded from a real CAN board: the chip answers in the same bit as the real node ([how](docs/WRITEUP.md#answering-a-lonely-can-node)) |
| CAN on a shared bus | 35 | Two model nodes want the wire at the same moment as the chip, at 125, 500 and 1,000 kbit/s. The most important frame goes first, unharmed; the others, the chip included, give way and try again ([how](docs/WRITEUP.md#sharing-a-can-bus)) |
| TV remote (NEC) | 42 send, 20 receive | 38 kHz carrier within 1%, every light and dark time, "key held" repeats; 27 button presses recorded from four real remotes |
| USB, low speed | 41 send, 25 receive | A device model with a clock 1.2% off checks every bit through reset, descriptor, address and data; ACK 3.2 bit times after the device. 77 packets recorded from real devices |
| I2S sound | 25 send | A model audio converter reads 16-bit stereo at 8,000 and 44,100 samples per second, checks when every wire moves, and a gap in the sound raises "late" |
| DALI lighting | 24 send, 24 receive | A model lamp measures every pulse, dims, and reports its brightness with a clock 8% fast or slow; a broken answer raises the flag. One exchange runs at real speed, the rest 40 times faster |

The CAN listener shows what traps are for: every edge jumps to one `sync half` instruction, so the bit timer is corrected on every edge.

## Design choices
- **Exact timing:** `@` makes an instruction wait for the next tick, so program length does not change bit timing. If a program is too slow, the chip sets a "late" flag.
- **Traps:** a pin change can jump an engine to a chosen address. This is how one program notices an I2C START or an SPI select at any moment.
- **Recorder as a conveyor belt:** the first version read its 128 entries through a large multiplexer and the layout became congested. Entries now only move to their neighbour, and global routing has no overflow.

## Verification
| Check | How to run | Result |
|---|---|---|
| Tests with independent device models | `cd test && make` (`SEED=7` for other data) | 42 of 42 pass |
| 40 of these tests on the chip's final gates | GitHub `gds` action, [`gl_test` job, December 29, 2026](https://github.com/hansikabalanarayanan-dev/parrot-asic/actions/runs/52598032314) | 39 pass, 1 skipped because it is too slow to simulate there (the infrared copy). Five others ran in a shorter form; since December 31 it is nine, because a run on a slow machine hit GitHub's six-hour limit. A later addition to one test (two buses at once, which checks the host software) is left out. The two newest tests (CAN acknowledge, CAN on a shared bus) check programs and do not run there |
| Official layout and precheck | GitHub `gds` action | pass, no setup or hold violations at 60 MHz |
| Proofs for every possible program | `pip install yowasp-yosys z3-solver`, then `cd formal && yowasp-sby --yosys yowasp-yosys --smtbmc yowasp-yosys-smtbmc -f engine.sby` (or plain `sby -f engine.sby` if SymbiYosys is installed) | pass |
| Every program keeps every tick | `python3 formal/timing.py`, `python3 tools/timing.py`, `python3 test/timing_check.py` | all proven; the limit is exact in 20 of 20 programs |
| Planted bugs | `python3 tools/mutate.py` (needs the proof tools above) | 71 of 71 caught: 22 in the chip, 49 in the programs and host tools |
| Outside decoders (sigrok) read what the chip sends | see the top of `test/sigrok_check.py`; also runs on every push | 30 of 30 match, 12 protocols |
| CAN acknowledge against recorded traffic of a real board | `python3 test/can_ack_real.py sigrok-dumps` | 442 of 442 in the right bit, no other bit touched, in simulation |
| 35 protocols it was not designed for | `python3 test/exam/exam.py 100` ([how](docs/EXAM.md)) | 35 of 35, 3,500 messages |
| 10 Mbit Ethernet frames, read by an independent receiver and by Wireshark | `python3 test/exam/ethernet_check.py 300` | 300 of 300 |
| Guesser on recordings of real devices | `python3 tools/evaluate_real.py sigrok-dumps exam` after cloning [sigrok-dumps](https://github.com/sigrokproject/sigrok-dumps) | see below |
| Guesser on simulated signals, with decoys | `cd tools && python3 evaluate.py 1000 9091` | see below |

**Real devices.** The guesser's exam uses the sigrok project's public recordings, split in half by device. Rules and guesser were committed (2a08efb) before the exam half was run once. On buses it had been taught, the guesser named 87 of 139 correctly (63%), said "unknown" to 37 and was wrong on 15. The guesser from before this study got 63 right (45%). On buses it was never taught, it correctly said "unknown" to 43 of 73. After fixing the bugs the exam found, which means it is no longer a blind test, the numbers are 93 of 139 and 40 of 60. Later rules against false names, written from the learning half and a simulated remote, raised the 40 to 44 of 60 (also not blind) and cost no right answer. Looking behind a busy bus came after that, again from the learning half: 94 of 139 (not blind). Low-speed USB (13 of 13) and TV remotes (8 of 10) were taught later, with these recordings in view, and are scored apart. On the half used for learning it gets 351 of 369 on buses it knows, says "unknown" to 18 and names none wrongly.

**JTAG** came last, and got its own small exam. The guesser learned it from ten recordings of two devices and names all ten. Two other boards were kept unseen and run once: 2 of 8 right, 6 wrong. After one fix it is 4 of 8, no longer blind. These files have only one or two samples per clock pulse, too few for the main exam's rules. Every JTAG answer on these real recordings named each wire correctly.

**I2S sound** was taught from the standard and simulation only. The library has one usable I2S recording, from one device. It played no part in the teaching and was run once, after the guesser was finished: right, all three wires. One recording is a good sign, not a score. No other answer in the library changed.

**DALI lighting** was taught last. The library has one DALI recording. The guesser used to call it "unknown" and now names it. Part of it was in view while the rules were written, so this is not a blind result. No other answer in the library changed.

**Simulated signals**, 1,000 per type (a seed not used while tuning), 4% jitter, noise spikes, filter on: UART, I2C, WS2812, PS/2, CAN and 1-Wire 100%, DALI 99.7%, SPI without select 99.3%, SPI 97.8%, PWM 94.8%, SWD 88.3%, JTAG 82.8% (95.6% without the noise spikes), I2S 78.1%. One DALI rule was tightened after a look at this run; two fresh seeds gave 99.9% and 99.3%. I2S often needs a second recording, and the host tool asks for one by itself: then it is 98.5%. Signals it was never taught were called "unknown" 98.2-100% of the time. This simulator was written with the guesser, which is why it scores so much higher than real devices do.

Bug planting found gaps in the tests (jump conditions, full buffers, one pin guard, the noise filter, illegal CAN bit patterns). New tests now cover them.

## Known limits
- Copying an unnamed signal works on one wire, for up to 128 changes, at about one change every 15 microseconds. Longer silences are shortened.
- On a real bus of a kind it was never taught, the guesser may give a wrong name instead of "unknown" (16 of 60 recordings).
- The chip design has only been tested in simulation. My Elegoo test covers the listening idea and the guesser, not the chip.
- Listening cannot tell which SPI data wire is MOSI and which is MISO.
- Noisy SPI is less reliable at high speed: 97% right above 3 MHz, 99% below (3,000 simulated recordings).
- 10 Mbit Ethernet is send only and one short frame at a time: the host link is slower than Ethernet and the queue holds four bytes. It uses one wire, so it needs an outside driver, and it does not send the link pulses that keep a real port awake. USB is low speed only, as the host; checksums are calculated on the host computer.
- DALI needs an outside interface circuit, because its wires carry about 16 volts.
- CAN needs an outside transceiver chip. Parrot can acknowledge other nodes' frames, but not while it sends, and without checking the checksum: a damaged frame whose bit pattern is still legal is acknowledged too. It ignores remote frames that ask for data and stops on CAN FD. When it shares a bus it gives way correctly, but it cannot acknowledge at the same time, so at least two other nodes are needed, and it sends no error frames. Also, from 500 kbit/s up the host link must run near its top speed to keep the queue filled.
- One noise spike in a short SWD recording can hide a clock pulse, so noisy SWD is often called "unknown". Record it again.
- JTAG needs a clean recording that shows a chip's ID or an instruction. Without one, the guesser usually says "SPI". If TDI and TDO start alike, it can swap them.
- I2S has close relatives that start the data one clock earlier or carry more than two channels. The guesser does not tell the first kind apart, so its samples would be off by one bit, and it was not taught the second.
- The guesser does not recognise two-wire cJTAG, full-speed USB, remote CAN frames, or 1-Wire at overdrive speed. For DALI it needs one command with some variety in its bits: "all lamps off" alone looks too much like a square wave.

## Who did what, and AI use
**Me (Hansika Balanarayanan).** I lead the project. I chose the contest, set the goal, set up this repository and directed the AI sessions that built each part. I wired up the Elegoo listener, tracked down its wiring faults and made the recordings in `arduino/recordings/`. I also asked for something people could see and build, which led to the FPGA prototype, and for a comparison with other entries, which led to the real-device exam.

**Claude (Anthropic).** Claude wrote the design, tools, programs, tests, proofs and documentation, including this README, and ran the simulations.

One AI wrote both the design and its tests, so they could share the same mistake. That's why I put so much weight on outside checks: other people's recordings and decoders, planted bugs, proofs, and my own bench test.

