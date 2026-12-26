# Parrot: the chip that listens first

*An entry for the Jane Street protocol emulator ASIC competition. Hansika Balanarayanan, December 2026. Code: [github.com/hansikabalanarayanan-dev/parrot-asic](https://github.com/hansikabalanarayanan-dev/parrot-asic)*

A protocol emulator can talk to almost anything, as long as you already know the protocol. In reverse engineering, that is usually the part you don't know.

Parrot starts one step earlier. Connect it to unknown wires and it records them without driving anything. Software on the host works out which protocol it heard, on which wires and at what speed. The host then loads a short program, and Parrot joins the conversation.

![Parrot records two unknown wires, identifies I2C, then loads a program to speak it](img/listen-identify-talk.png)

**Where it stands**

- **The official Tiny Tapeout layout and precheck pass** at 60 MHz on 8x4 tiles.
- **It speaks 9 protocols**, and none of them has its own block for these wires.
- **Three of those were added after the first layout passed.** SWD, 1-Wire and CAN needed new programs and no change to the chip.
- **All 28 tests pass.** The 27 that exercise the chip also pass on its final gates, and formal proofs cover every possible program.
- **It has not run on real hardware yet.** An FPGA version is built and passes in simulation.

## How it works

![Block diagram: a listener and two engines share eight protocol wires](img/architecture.png)

Two small engines talk, one listener records, and all three share the same eight wires. Three ideas shape the design.

### 1. Time belongs to the wire, not to the program

Each engine has a tick timer. Putting `@` before an instruction makes it wait for the next tick. Bits stay evenly spaced however many instructions sit between them, so nobody has to count cycles.

If a program is too slow and misses a tick, the chip sets a "late" flag. The host learns that the timing was wrong, not just that the data looks odd.

### 2. Some events don't wait their turn

An I2C START or an SPI select can arrive in the middle of anything. A *trap* sends an engine to a chosen instruction the moment a chosen wire changes. It can also require a second wire to be high or low.

One trap covers both I2C START and STOP: "SDA changed while SCL was high". That is what lets Parrot pretend to be an I2C device, and not only control one.

### 3. A memory that moves

The recorder holds 128 changes, each with the level of all eight wires and the time since the last change. The first version read them through one large multiplexer, and a trial layout jammed with long wires.

The recorder is now a conveyor belt. Each entry only ever moves to its neighbor, and the oldest leaves first. The congestion disappeared. The price is that reading a recording uses it up, which suits a host that reads it once.

### Compared with the RP2040's PIO

| | RP2040 PIO | Parrot |
|---|---|---|
| Even bit timing | Add delay cycles to instructions | `@` waits for the next tick |
| A missed deadline | Not reported | Sets a flag |
| A sudden event on a wire | The program must be watching for it | A trap interrupts from anywhere |
| Program space | 32 instructions shared by four state machines | 64 for each of two engines |
| An unknown bus | You need to know the protocol | Records it and helps identify it |

PIO is still the better choice for raw speed. It runs at a faster clock and can change extra pins in the same instruction that moves data.

## Programs, not protocol blocks

This is the complete UART transmitter:

```
     set tx 1        ; line idles high
top: pull            ; wait for a byte from the host
     set tx 0        ; start bit
     sync            ; restart the timer: one tick = one bit
     ldi y 7         ; eight bits to send
bit: @ out tx        ; at each tick, send one bit
     jmp y-- bit
     @ set tx 1      ; stop bit
     @ nop           ; hold it for a full bit
     jmp top
```

The baud rate appears nowhere. The host sets the tick length, so the same ten instructions work at 9,600 baud and at 1,000,000.

This is a CAN listener, in eight:

```
      ldi y 7
idle: jmp idle       ; nothing happens until the first start bit
edge: sync half      ; next tick lands in the middle of the bit
 bit: @ in rx msb
      jmp y-- bit
      push
      ldi y 7
      jmp bit
```

Two CAN nodes never have exactly the same clock. Here the trap is set to fire on every edge and jump to `edge`, so each edge corrects the bit timer. In the test, the other node's clock is 0.4% off and every frame still arrives intact.

| Protocol | Instructions (of 64) | What the tests cover |
|---|---|---|
| UART | 10 send, 11 receive | 9,600 to 1,000,000 baud, 2% speed error, false starts, bad stop bits |
| SPI controller | 22 | Modes 0-3, up to 5 MHz |
| SPI device | 12 | Modes 0-3, at 2 MHz |
| I2C controller | 48 | 100 and 400 kHz, clock stretching, repeated START |
| I2C device | 50 | Answers its own address, ignores others, holds the clock when the host is slow |
| PS/2 | 15 | Keyboard bytes with parity |
| JTAG | 30 | Resets a test port and reads its 32-bit ID |
| WS2812 LEDs | 9 | Pulse widths within 40 ns |
| **SWD** | 24 | Reads an ARM debug port's ID at 1 and 3.75 MHz |
| **1-Wire** | 29 | Finds a device and reads its serial number, checksum included |
| **CAN** | 11 send, 8 receive | 125 and 500 kbit/s, damaged frames rejected |

The three in bold are the real test of flexibility. They were written after the first official layout had passed, and no file in `src/` changed.

## Working out an unknown protocol

The guesser treats this as a question of evidence. Every protocol it knows is a hypothesis, tried on every sensible choice of wires, and each one has to *decode* the recording.

- **Rules that hold add evidence.** If random data would pass a check with probability *p*, passing it is worth log2(1/*p*) bits. A correct UART stop bit is worth 1 bit.
- **Broken rules cost 6 bits each.**
- **An answer needs at least 10 bits.** If the checks were independent, luck would get there less than once in 1,000 tries.
- **Below that, it says "unknown".** A wrong answer costs more time than no answer.

It runs on the host, so it can keep learning after the chip is made. CAN, 1-Wire and SWD were added that way.

![Accuracy by signal type: most are above 98 percent, SWD is lowest at 87.2 percent](img/guesser-accuracy.png)

*1,000 simulated recordings per signal type, using a random seed kept out of tuning, with 4% timing jitter, noise spikes and the chip's noise filter on. Black marks show 95% confidence intervals.*

SWD is the weak spot. One noise spike in a short recording can hide a clock pulse, and the guesser then usually says "unknown". Recording again is the fix.

These signals came from a simulator built alongside the guesser, so the two may share blind spots. Real devices may score lower.

### What the wrong answers taught

- **A clock looks innocent on its own.** Early versions kept calling an I2C clock wire "a square wave". The guesser now prefers an explanation that ties more wires together, if it has enough evidence by itself.
- **Real senders pause.** The first UART decoder assumed that gaps between bytes were whole bits. They aren't. Only pulses away from the idle level have to fit the grid.
- **Steadiness is evidence.** In real SPI, data follows the clock by a steady delay. Measuring that raised noisy SPI from 88.6% to 98.3% on the same recordings.

## Why you can believe it

A design and its tests can share the same mistake, so Parrot is checked in ways that fail differently.

| Check | What it catches | Result |
|---|---|---|
| 28 tests with separate device models | Wrong behavior at the pins | All pass |
| The 27 chip tests on the final gates | Errors added by synthesis and layout | All pass |
| Formal proofs of the engine | Programs nobody thought to test | All pass |
| Planted bugs | Weak tests | 30 of 30 caught, after new tests |
| Official layout and precheck | Anything that can't be manufactured | Pass |

**The tests don't trust the chip.** The outside devices measure the timing themselves and share no code with the chip's programs. In the "listen, then talk" tests, wires and data are random, and the test must identify the bus from the recording before it may load a program.

**The proofs cover every program.** They assume only that the host keeps the tick length fixed at two or more clocks. Then an engine never reads an empty queue or overfills a full one, `@` never fires early, a missed tick is always reported and never falsely, and a stopped engine drives nothing.

**The planted bugs test the tests.** A script breaks the project in one place at a time and checks that something notices. Five bugs got through at first. The most useful was a broken noise filter: the noise test still passed, because the guesser was quietly cleaning up the noise before the test looked. Another let the CAN reader accept a frame with an illegal bit pattern. New tests now catch all five.

The FPGA rehearsal found one more. Running the real Raspberry Pi Pico driver against the simulated board showed that the first demo sent 14 bytes before reading any back, which overflowed a 4-byte queue. The demo now reads as it sends.

## In silicon

![Parrot's layout, with the recorder filling the right half](img/chip.png)

*Drawn from cell positions in a trial layout, about 1.72 by 0.71 mm. The official layout uses the same design, with cells in slightly different places. Color marks the memory cells of each part; grey is logic.*

| Official flow | Result |
|---|---|
| Size | 8x4 tiles, 34,619 cells, 57% of the placement area |
| Clock | 60 MHz target; 77.8 MHz possible in the slowest corner |
| Setup and hold violations | None |
| Precheck | Pass |

The spare speed was a choice. 60 MHz is the clock confirmed for the demo board, and the extra margin is there for real silicon.

## Try it before the chip exists

The `fpga/` folder has the same design files built for a Sipeed Tang Nano 20K, controlled by a Raspberry Pi Pico. It uses 26% of the board's flip-flops and runs from its 27 MHz crystal. The guide covers wiring and two demos: Parrot talking to itself, and Parrot identifying a mystery signal from the Pico. Both pass in simulation. Neither has been tried on real boards.

## What it can't do

- Low-speed USB and 10 Mbit Ethernet are not supported.
- Listening can't tell which SPI data wire is MOSI and which is MISO. The user picks.
- A recording holds 128 changes, about three bytes of I2C or SPI.
- CAN needs an outside transceiver. Parrot doesn't acknowledge other nodes' frames or give way when two nodes start together.
- Programs are lost at power-off, so the host loads them again.

## How AI was used

Hansika Balanarayanan leads this project and directed the work. Claude, an AI model made by Anthropic, wrote the chip design, assembler, protocol programs, guesser, tests, proofs and this write-up, and ran the simulations.

One AI wrote both the design and its tests, which is exactly the situation where shared mistakes hide. That is why the planted bugs and the proofs matter so much here. The first shows whether the tests notice real faults, and the second doesn't depend on the tests at all. Real hardware is the check still missing.

## Run it yourself

| To do this | Run |
|---|---|
| All tests | `cd test && make` (add `SEED=7` for other random data) |
| Proofs | `pip install yowasp-yosys z3-solver`, then `cd formal && yowasp-sby --yosys yowasp-yosys --smtbmc yowasp-yosys-smtbmc -f engine.sby` |
| Planted bugs | `python3 tools/mutate.py` |
| Guesser accuracy | `cd tools && python3 evaluate.py 1000 4077` |
| FPGA prototype | See `fpga/README.md` |

The tests need Icarus Verilog and the packages in `test/requirements.txt`. The register map, instruction encodings and external parts are in `docs/info.md`.
