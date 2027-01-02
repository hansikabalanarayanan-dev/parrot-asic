# Parrot: the chip that listens first

*An entry for the Jane Street protocol emulator ASIC competition. Hansika Balanarayanan, December 2026. Code: [github.com/hansikabalanarayanan-dev/parrot-asic](https://github.com/hansikabalanarayanan-dev/parrot-asic)*

A protocol emulator can talk to almost anything, as long as you already know the protocol. In reverse engineering, that is usually the part you don't know.

Parrot starts one step earlier. Connect it to unknown wires and it records them without driving anything. Software on the host works out which protocol it heard, on which wires and at what speed. The host then loads a short program, and Parrot joins the conversation.

![Parrot records two unknown wires, identifies I2C, then loads a program to speak it](img/listen-identify-talk.png)

**Where it stands**

- **The official Tiny Tapeout layout and precheck pass** at 60 MHz on 8x4 tiles.
- **It speaks 13 protocols**, and none of them has its own block for these wires.
- **Seven of those were added after the first layout passed**, low-speed USB among them. They needed new programs and no change to the chip.
- **It has been examined on 508 recordings from real devices**, made by other people. On the half it had never seen, it named 63% correctly, up from 45% before it studied the other half.
- **It passed an exam it wasn't built for.** 35 more protocols, chosen by a published rule, with new programs and no change to the chip. This is sending only, in simulation.
- **Software we didn't write agrees with it.** The sigrok project's decoders read all 28 of the signals we gave them exactly as sent, in 12 protocols.
- **All 42 tests pass.** 39 of them also passed on the chip's final gates. One is too slow to simulate there, and the two newest check programs only. Formal proofs cover every possible program.
- **If it can't name a signal, it can copy it.** In simulation it repeated 55 of 78 real signals it had never been taught, and flagged the other 23 as too fast.
- **The listening half works on real wires.** An Elegoo Uno recorded a real remote, and the guesser read all five buttons. A second remote fooled it, and it has since learned that one. The chip design itself has not run on hardware yet; an FPGA version is built and passes in simulation.

[A 71-second film shows all of this](https://github.com/hansikabalanarayanan-dev/parrot-asic/blob/main/demo/film/parrot-film.mp4), drawn from real recordings and the simulated chip's own output.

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

### What came before

None of Parrot's parts is a new idea alone. What we set out to do was join them in one small open chip.

- **Programmable pins.** The Raspberry Pi Pico's PIO made this popular, and [others have rebuilt it in Verilog](https://github.com/lawrie/fpga_pio).
- **Protocol detection.** Texas Instruments has [a patent](https://patentsgazette.uspto.gov/week44/OG/html/1527-5/US12132810-20241029.html) on circuits that tell I2C from SPI, and [another patent](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/12524321) describes test equipment that detects the type of bus.
- **Finding unknown pins.** The [JTAGulator](https://github.com/grandideastudio/jtagulator) and the [Bus Pirate's pin finder](https://docs.buspirate.com/docs/devices/jtag-swd-pin-finder/) look for debug ports by sending test signals. Parrot sends nothing until it has a program to run.

- **Other entries in this competition.** Several also work with unknown signals, and some do it on the chip itself: [Sangam](https://github.com/Nukebyt/sangam) has a detector for UART, I2C and SPI, and [satviki-m's entry](https://github.com/satviki-m/protocol-emulator) can identify a signal and answer with no host. [Resolve Research](https://github.com/mrnathanhumphrey-droid/protocol-emulator-asic) names sealed random signals on an FPGA, 40 of 40 in its second blind round. [Polyglot](https://github.com/as5161/tt-polyglot) learned and repeated a public collection of 8,106 remote control recordings. Listening first is not unique to Parrot.

We tested our version on 508 recordings of real devices on many kinds of bus. 139 of them stayed hidden until the guesser was finished, and the misses are published along with the hits. It also has an answer for the signals it cannot name.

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
| **CAN** | 11 send, 8 receive, 63 acknowledge, 35 share | 125 and 500 kbit/s, damaged frames rejected, a lone node answered in the right bit, and giving way to other senders at up to 1 Mbit/s |
| **TV remote (NEC)** | 42 send, 20 receive | 38 kHz light, "key held" repeats, 27 button presses from four real remotes |
| **USB, low speed** | 41 send, 25 receive | Reads a device's descriptor and gives it an address; 77 real packets from a mouse and a device being set up |
| **I2S sound** | 25 send | 16-bit stereo at 8,000 and 44,100 samples per second; a gap in the sound raises the "late" flag |
| **DALI lighting** | 24 send, 24 receive | Dims a model lamp and reads its brightness back, with the lamp's clock 8% off |

The seven in bold are the real test of flexibility. They were written after the first official layout had passed, and no file in `src/` changed. [A short guide](add-a-protocol.md) uses I2S to show how to add your own.

DALI came last. It is the two-wire bus that dims the lights in offices and schools, and it uses a code the other programs don't: **Manchester**, where every bit has a change in its middle. The listener restarts its count at each of those changes, so it could follow a lamp whose clock was 8% fast or slow. Sending a command and reading the lamp's answer takes both engines, one to talk and one to listen.

The TV remote shows how far a program can stretch. Remotes flash their light 38,000 times a second and hide the data in the length of the pauses. One engine makes both the flashing and the pauses, on one pin. For the receiver, we played recordings of four real remotes into the simulated chip: a television's, a ceiling light's and two from our own bench. It read all 27 button presses.

### USB, without a USB block

Low-speed USB is one of the competition's stretch goals, and this write-up used to list it as unsupported. It turned out to need only programs. At 1.5 Mbit/s there are 40 clocks in each bit, and one instruction runs per clock.

![Parrot asks a device for data, the device answers with eight bytes, and the chip sends its ACK 3.2 bit times later](img/usb-ack.png)

*The two USB wires during one exchange, drawn from the simulation.*

- **The line coding runs on the chip.** In USB, a 0 is a change on the wires and a 1 is no change. After six 1s, an extra 0 is added so that the receiver can keep time. One engine does this while sending and the other undoes it while listening.
- **Clock recovery is the CAN trick again.** Every change on the wire traps to `sync half`.
- **The reply is on time.** A USB host has to answer within 7.5 bit times, or 5 microseconds. That is too tight for a computer on the far side of an SPI link. So the host queues the ACK in advance, and the engine holds it until it sees the device's packet end.

In the test, Parrot resets a model device whose clock is 1.2% off, reads its descriptor, gives it an address and exchanges data with it. The model checks every bit. The receiving engine was also given recordings of a real Logitech mouse and a real device being set up, at full speed. It heard the same 77 packets that sigrok's decoder found.

The host computer still calculates the checksums. The queued ACK goes out even if the device's data was damaged, so the host has to check it and ask again. Parrot plays the host here, not the device.

### Answering a lonely CAN node

A CAN node never just sends. Near the end of every frame it leaves one bit open, and some other node must pull the wire low there. If nobody does, it sends the same frame again, and again. So a car part alone on a workbench gets stuck on its first message, and a tool that only listens can't help it.

This write-up used to list that as something Parrot can't do. The host is too far away to answer in time, so the chip has to find the bit by itself. It must drop the stuffing bits, tell short identifiers from long ones, read the length and count to the end, while every edge corrects its clock. That takes 63 of the 64 instructions, and again no change to the chip.

- **In the test**, a model node sends short and long frames and checks that each is answered. It reads the wire back in every bit, and the test fails if the chip touches any other bit. The chip may be switched on in the middle of a frame, and some frames break off halfway.
- **On recorded traffic of a real board**, we took out the real node's answers and let the simulated chip answer instead. It answered all 442 frames in the right bit and touched nothing else. It began at most 0.10 of a bit after the real node had, or 0.20 when the traffic was played four times faster, as if at 500 kbit/s. All of it comes from one kind of board.
- **On CAN FD**, a newer format it can't follow, it raises a flag and stops. It did so on all eight recordings we have, played at half speed.

A second real recording, from a boat's network, has only two samples per bit. That is too coarse for the chip to follow: it answered 5 of 125 frames, all in the right bit, and then stopped. We don't count it.

The weak spot is damage. A real node checks the checksum before it answers, and this program has no room to. It also answers a damaged frame if the damage leaves a legal bit pattern, and then the sender won't repeat it. The host sees the bad checksum, but too late. That is fine for one device on a bench, and a poor idea on a bus that matters.

### Sharing a CAN bus

CAN has a neat answer to two nodes talking at once. Every frame begins with its identifier, and a 0 on the wire beats a 1. A node that says 1 but reads 0 knows that a more important frame is on its way. It lets go at once, and the other frame arrives unharmed.

Parrot's first CAN sender never looked. It talked over everybody, and this write-up listed that as a limit. A new program of 35 instructions does it properly. It waits for 11 quiet bits, sends, and reads the wire back in every bit. If it loses, it lets go and tells the host, which sends the frame again at the next gap. At the end it reports whether anyone acknowledged.

- **In the test**, two model nodes and the chip all want the wire, with short and long identifiers that differ only near the end. The test works out beforehand which frame must go first each time. All 42 frames came in exactly that order, at 125, 500 and 1,000 kbit/s, and the chip gave way 15 times. The models stop the test if anyone disturbs a frame.
- **When something is wrong**, it lets go too: if the host falls silent in the middle of a frame, or if the wire doesn't follow. It never holds the bus low.

It can't acknowledge other frames while it does this, so the bus needs at least two other nodes. It sends no error frames, which a full CAN controller would. All of this is in simulation, with our own models.

### Ethernet, three clocks at a time

We first wrote that 10 Mbit Ethernet was out of reach. It leaves three clocks for each half bit, and we thought that was too few. It turned out to be just enough to send.

Every half bit is one instruction that waits for the tick, which leaves room for two more. The program uses those gaps to count bits, count bytes and fetch the next one. The harder limit is the host. Its link delivers a byte every 64 clocks and Ethernet uses one every 48, so the queue runs dry after 16 bytes in a row. The program therefore makes everything it can by itself: the preamble, the broadcast address and the zeros that fill a short frame. The host only sends its own address, the type, up to 7 bytes of message and the check sum, with 0.4 microseconds of slack.

In simulation, 300 of 300 random frames arrived whole at a separate receiver, and Wireshark called every check sum good. It cannot receive Ethernet.

### 35 protocols nobody planned for

Any design looks flexible on the protocols its makers picked. So we wrote down a rule and published it before writing a single program: Parrot must send every protocol that the sigrok project can read on eight wires or fewer, apart from those it already spoke. That left 35, from HDMI remote control and stage lighting to car networks, radio tags and Morse code.

All 35 pass. sigrok's decoders read 3,500 random messages, 100 for each protocol, exactly as sent, and the chip did not change. It took corrections to get there: about half passed the first time. For 18 of them the chip makes the clock, bit code and framing itself. For the other 17 the host works out the levels and the chip supplies the exact timing. The exam covers sending in simulation, not receiving, and not real devices. [The rule, the list and the limits are here](https://github.com/hansikabalanarayanan-dev/parrot-asic/blob/main/docs/EXAM.md).

## Working out an unknown protocol

The guesser treats this as a question of evidence. Every protocol it knows is a hypothesis, tried on every sensible choice of wires, and each one has to *decode* the recording.

- **Rules that hold add evidence.** If random data would pass a check with probability *p*, passing it is worth log2(1/*p*) bits. A correct UART stop bit is worth 1 bit.
- **Broken rules cost 6 bits each.**
- **An answer needs at least 10 bits.** If the checks were independent, luck would get there less than once in 1,000 tries.
- **Below that, it says "unknown".** A wrong answer costs more time than no answer.

It runs on the host, so it can keep learning after the chip is made. CAN, 1-Wire and SWD were added that way, and later USB, TV remotes, JTAG, I2S sound and DALI lighting. It can now recognise every protocol that Parrot speaks.

USB is the clearest case. Given two unknown wires, the guesser finds which is D+, takes the packets apart and checks their checksums. It named all 13 usable recordings of real low-speed devices, and 8 of 10 real TV remotes. We had those recordings while writing it, so this is not a blind result. Full-speed USB is too fast for Parrot to time, and it stays "unknown".

### Finding a debug port

JTAG is the port engineers use to test and debug a chip. It has four wires that are rarely labelled, and until now the guesser called them SPI.

What gives JTAG away is a hidden state machine. One wire, TMS, steers every chip on the port through the same 16 states, and the chip's answer may only move in two of them. So the guesser walks through those states with each candidate wire and checks whether the others keep the rules. It then knows all four wires, and if the recording includes a reset, it can read the chip's ID.

We taught it with ten recordings of two devices, and it names all ten. Two other boards were kept unseen until it was finished, then run once:

- **Blind: 2 of 8 right.** The other six were given a wrong name, mostly SPI.
- **After one fix: 4 of 8**, which is no longer a blind result. The chip's answer wire drifts back to rest a little later than we had assumed.
- **The other four** show no scan that proves JTAG, or come from an analyzer so slow that clock pulses are missing. These files have one or two samples per pulse, too few for the main exam. Parrot takes far more.

On real recordings, every time it said JTAG, all four wires were right. A memory chip's read command is the closest lookalike: an early version called a real one JTAG, so the rules now ask for proof that SPI rarely gives by accident. In simulation, about one in a thousand still slips through.

In simulation, the chip listens to a stranger's debug probe on four random wires, the guesser names them, and Parrot takes the probe's place and reads the same ID.

### Overhearing music

I2S carries sound to small amplifiers. Parrot could already speak it, but the guesser called it SPI, because both have a clock and data.

The difference is rhythm. One I2S wire swaps between left and right after every 16, 24 or 32 clocks, and the clock never rests. That swap is so slow that a full recording may show it only once, and once proves nothing. So the host looks again, recording just the clock and one other wire. Without the data there is room for several swaps.

- **In simulation**, one noisy recording is enough 78.1% of the time. When the host may look again, it is right 98.5% of the time.
- **On a real device: 1 of 1, blind.** We wrote this from the standard and our simulator. The sigrok library has a single usable I2S recording, which we ran once, at the end. It named all three wires. That is encouraging, but it is one device.
- **Nothing else moved.** Every other answer on the library stayed the same.

In simulation, the chip overhears a stranger's music player, the guesser names its three wires and reads the samples, and Parrot takes over and plays its own.

### Hearing the lights

DALI was the last protocol Parrot could speak but not recognise. The guesser now checks three things: every bit changes in its middle, half a bit lasts 417 microseconds give or take a tenth, and a message is exactly 17 or 25 bits long, or 9 for a lamp's answer.

The hard part is what else looks like this. DSI, an older lighting bus, uses the same code at the same speed, but only ever sends 9 bits. So 9-bit messages alone stay "unknown". So does a message made almost entirely of equal pulses, because a turning knob can make one by chance.

- **In simulation**, one noisy recording is enough 99.7% of the time, with controller and lamps each up to 10% off speed. One rule was tightened after a look at that run, so we repeated it with two fresh seeds: 99.9% and 99.3%.
- **On a real device: 1 of 1, but not blind.** The sigrok library has one DALI recording, and part of it was in view while we wrote the rules.
- **Nothing else moved.** Every other answer on the library stayed the same.

In the chip's test, Parrot first overhears a stranger's controller and lamp, and the guesser reads every byte they say, even if the recording begins in the middle of a message.

### A quiet bus behind a busy one

Real boards often carry more than one bus. The sigrok library has three recordings of a USB thermometer stick, with its USB wires, the I2C bus to the sensor inside, and an LED. USB talks so much that it filled the recorder's 128 entries before the sensor said a word. The guesser named the busy bus and never mentioned the other.

Now, once the busy bus has a name, the host uses the chip's wire mask to ignore it and records the silent wires together. Three real details had to be handled:

- **The LED looked like an SPI select.** It switched while the sensor's bus was idle, so "SPI with a select" explained more wires than I2C. Two or more whole I2C messages now settle it: 9 clocks for every byte, every byte acknowledged, no rule broken.
- **The stick cuts a corner.** After the last byte it reads, it skips the acknowledge clock and stops at once. The guesser had counted that as a broken rule.
- **Real SPI must not suffer.** A first version of the LED rule turned real SPI devices into I2C, so we threw it out. The final one lost no right answer on the library.

The I2C bus is now found in all three recordings. In two of them the USB bus is named correctly as well; in the third the guesser still takes it for SPI. The learning half went from 348 to **351 of 369 right, with no wrong names left on buses it knows**, and the exam half from 93 to 94 of 139. The rules came from the learning half, but the exam half had been studied before, so this is not a blind result.

In the chip's test, a recorded mouse drowns out a model of that thermometer. The guesser asks for a second recording without the mouse's wires, names both buses and reads the temperature bytes.

### When it can't name a signal, it copies it

"Unknown" used to be the end. Now the chip can repeat what it heard, change by change, without knowing what it means. That needed one new program of 20 instructions, again with nothing changed in `src/`.

The real test was every one-wire recording in the sigrok library that Parrot had not been taught at that point and rightly called "unknown": 78 of them. They include humidity sensors, radio clocks, model trains, TVs talking over HDMI, weather stations and phone chargers. 29 are humidity sensors, so the count leans towards them. In simulation, the chip heard each one and said it again:

- **55 of 78 came out right**, every change within a quarter of a microsecond.
- **19 were too fast**, among them USB Power Delivery, digital audio and a car network.
- **4 radio clock recordings failed** because of short bursts of noise, which the sped-up simulation made too fast.
- **All 23 misses were reported by the chip's own "late" flag.** It never sent a bad copy silently.

The limit is the link to the host, which has to deliver two bytes for every change. About one change every 15 microseconds is comfortable, with faster bursts. Slow signals were played faster to save simulation time, which is the same as running the chip slower. Silences longer than the recorder's timer come out shortened.

A second program adds the 38 kHz flicker of infrared. The Fire TV remote described below can be copied this way without decoding it: in simulation, the copy goes out through an LED and reads back as the same button.

Copying is not understanding. Many devices check a counter or a password that changes each time, and an old recording won't satisfy them. Only copy signals you are allowed to.

### The exam we didn't write

In our own simulator the guesser looks excellent: nine of thirteen signal types score above 97%. But that simulator was built alongside the guesser, so the two can share blind spots.

So we gave it a harder exam. The [sigrok project](https://sigrok.org) keeps a public library of logic analyzer recordings: thermometers, memory chips, game controllers, stage lights, motor drivers. We replayed them exactly as Parrot would record them, with 60 MHz time stamps, 128 changes and the same timer limit.

The library was split in two by device. The guesser could be improved with one half only. The rules and the finished guesser were [published](https://github.com/hansikabalanarayanan-dev/parrot-asic/commit/2a08efb) before the other half was run, once.

![Exam results on real devices. Old guesser: 63 right, 56 unknown, 20 wrong. New guesser: 87, 37, 15. After fixing bugs: 94, 35, 10. Learning half: 351, 18, 0](img/real-devices.png)

*Recordings of buses the guesser has been taught. The third row came after we studied the exam's mistakes, so it is no longer a blind result.*

**63% is far below our simulator's score, and it is the number to trust.** Many of the misses have a clear cause. Eight recordings are CAN FD, a newer format it was never taught. Eight are stage lights sending one value over and over, which looks like a plain square wave. Eight were 1-Wire devices, and those were a real bug: the guesser only knew 1-Wire if the recording began at a reset pulse. It now gets 11 of 11.

Buses it was never taught are the other weak spot. In the blind run it correctly said "unknown" to 43 of 73 and gave the rest a wrong name. After the fixes, and with USB moved to the buses it knows, it was 40 of 60. It is now **44 of 60**.

The gain came from asking what a wrong name had really proved. An infrared receiver's output beside its own flicker fits the rules of SPI, but it moves at most once per burst of clocks, so no data was ever seen. A wire held low reads as I2C zeros, all acknowledged. A dozen pulses of exactly the same width are not random bytes. The first two now count as support, never as proof, and the third rules out UART. We wrote these rules from the learning half, where "unknown" went from 52 to 62 of 66 at the time, and from a simulated remote. The 44 was the same before and after the I2C rule was added. This half had been studied before, so it is not a blind result. No bus the guesser knows lost a right answer.

### On our own bench

Recordings from a library are still someone else's. So Hansika made our own. She put a small version of the chip's recorder on an Elegoo Uno, a common Arduino copy, wired it to an infrared receiver and pressed buttons 1 to 5 on the kit's remote.

![Hansika's bench setup: a remote, an infrared receiver held in her hand, and an Elegoo Uno connected by three wires](img/bench-setup.jpg)

*The setup on the bench.*

![Schematic: the receiver's VCC, OUT and GND pins go to 5V, A0 and GND on the Uno, which sends its recordings to a computer over USB](img/bench-schematic.png)

*The circuit. The Uno only listens; it never drives the signal wire.*

The guesser was not changed for this. It named every press as NEC infrared, and the numbers it read, 12, 24, 94, 8 and 28, are the published codes for those five buttons. The same recordings, played into the simulated chip, came out the same.

**Then a second remote fooled it.** Hansika recorded four presses of a Fire TV Stick remote. The guesser was confident, and wrong: it said UART. Decoding the pulses by hand showed Samsung's version of the NEC code, with a start flash half as long and the address sent twice. The four codes match [a public list](https://github.com/flipperdevices/flipperzero-firmware/blob/dev/applications/main/infrared/resources/infrared/assets/tv.ir) as volume down, volume up, mute and power, which are the buttons she pressed, in that order.

The guesser now knows this code too, and its answers on the whole sigrok library did not change. The chip needed nothing. Its remote program, exactly as it was, read all four presses in simulation.

Before the wiring was right, eight recordings came out as electrical noise. Two wires turned out to be swapped at the receiver. We didn't pin down whether that alone caused the noise. Two of the recordings were too short to use. The guesser called the other six "unknown", which is correct.

This tests the recorder's idea and the guesser on real wires, with two remotes and one receiver. It is not a test of the chip: the Uno samples about once per microsecond, and none of Parrot's Verilog runs on it.

### What real devices taught it

- **One recording is not enough.** Evidence from up to five recordings now adds up.
- **Look again, differently.** If something stays unexplained, the host records each wire alone, then runs the chip ten times slower so that slow buses fit the timer. The chip already allowed both, so nothing in the hardware changed.
- **Nine is a clue.** I2C sends 9 clocks per byte and SPI sends 8. The old guesser excused the ninth as noise, and called several real I2C devices SPI.

### Under controlled noise

![Accuracy in simulation: nine of thirteen signal types score above 97 percent, PWM 94.8 percent, SWD 88.3 percent, JTAG 82.8 percent, I2S lowest at 78.1 percent](img/guesser-accuracy.png)

*1,000 simulated recordings per signal type, using a random seed kept out of tuning, with 4% timing jitter, noise spikes and the chip's noise filter on. Black marks show 95% confidence intervals.*

I2S scores lowest because each test here gets a single recording. With a second look it reaches 98.5%.

The two debug ports are the other weak spots. One noise spike in a short recording can hide a clock pulse. For SWD the guesser then usually says "unknown"; for JTAG it may mix up the two data wires or say SPI. Without the spikes, JTAG scores 95.6%. Recording again is the fix.

### What earlier mistakes taught it

- **A clock looks innocent on its own.** Early versions kept calling an I2C clock wire "a square wave". The guesser now prefers an explanation that ties more wires together, if it has enough evidence by itself.
- **Real senders pause.** The first UART decoder assumed that gaps between bytes were whole bits. They aren't. Only pulses away from the idle level have to fit the grid.
- **Steadiness is evidence.** In real SPI, data follows the clock by a steady delay. Measuring that raised noisy SPI from 88.6% to 98.3% on the same recordings.

## Why you can believe it

A design and its tests can share the same mistake, so Parrot is checked in ways that fail differently.

| Check | What it catches | Result |
|---|---|---|
| 42 tests with separate device models | Wrong behavior at the pins | All pass |
| 40 of them on the final gates | Errors added by synthesis and layout | 39 pass, 1 skipped as too slow. The two newest, both about CAN, check programs and do not run there. A later part of one test, which checks only the host software, is left out there. Nine tests now run in a shorter form on gates, because GitHub stops a run after six hours |
| sigrok's decoders reading Parrot's output | Mistakes shared by the chip and its tests | 30 of 30 match |
| 35 surprise protocols, read by sigrok | A chip that only fits the protocols it was designed around | 35 of 35, 3,500 random messages |
| 508 recordings of real devices | Blind spots shared by the guesser and our simulator | See the exam above |
| Formal proofs of the engine | Programs nobody thought to test | All pass |
| Timing proof of every program | A rare path that is one clock too slow | All keep every tick at full speed |
| Planted bugs | Weak tests | 71 of 71 caught, after new tests |
| Official layout and precheck | Anything that can't be manufactured | Pass |

**The tests don't trust the chip.** The outside devices measure the timing themselves and share no code with the chip's programs. In the "listen, then talk" tests, wires and data are random, and the test must identify the bus from the recording before it may load a program.

**Outside software gets a vote.** The decoders from sigrok, a widely used logic analyzer project, share no code with Parrot. They read its UART, SPI, I2C, WS2812, JTAG, SWD, 1-Wire, CAN, TV remote, USB, I2S and DALI signals and must recover exactly what was sent. If a tenth of any signal is frozen, the comparison fails, as it should. PS/2 is not included because Parrot only listens to it.

**The proofs cover every program.** They assume only that the host keeps the tick length fixed at two or more clocks. Then an engine never reads an empty queue or overfills a full one, `@` never fires early, a missed tick is always reported and never falsely, and a stopped engine drives nothing.

### Proving that every program is on time

A test can only show that the timing was right on the paths it happened to take. A rare path, such as a stuffed bit at the end of a byte, could still be one clock too slow. So we proved it in two halves.

**The engine, for every possible program.** On the chip's own Verilog: an instruction that isn't waiting takes exactly one clock. If a program reaches its next `@` within one tick, that instruction acts exactly on the tick, however early it got there. Nothing except `set` and `out` moves a wire. We also planted ten timing faults in the engine, and the proof failed for all ten, as it should.

**Each program, on every path.** That leaves one question: how long is the longest way from one `@` to the next? A small tool follows every path, with every value the data could have, and counts.

| Program | Shortest tick it can keep | Tick at full speed (60 MHz) |
|---|---|---|
| Ethernet, 10 Mbit/s | 3 clocks | 3 clocks |
| SPI and JTAG, 5 MHz | 4 | 6 |
| CAN send, 1 Mbit/s | 6 | 60 |
| CAN acknowledge, 500 kbit/s | 20 | 120 |
| CAN on a shared bus, 1 Mbit/s | 7 | 12 |
| USB send, 1.5 Mbit/s | 12 | 40 |
| WS2812 lights | 2 | 24 |

The other programs, including those for the 35 surprise protocols, keep up as well. `python3 tools/timing.py` prints the main list.

**Is the count right?** The tool is our own code, so we raced it against the real Verilog with random data and wires. At the predicted limit, no program ever missed a tick. One clock below it, all 20 programs that have such a limit did. The prediction is exact, not just safe. (The new CAN sender gives up on a wire that doesn't repeat its bits, so for that one the wire answers as a bus would.)

The proof has conditions. The host must have the next byte ready, or the "late" flag goes up. Programs whose clock comes from the other side, such as an SPI target, have no ticks to keep. There the tool only reports how quickly they are ready for the next edge. It also counts whole clocks: whether the finished circuit can run at 60 MHz is for the official layout tools, which say it can.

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

**In a browser.** [demo/index.html](https://github.com/hansikabalanarayanan-dev/parrot-asic/blob/main/demo/index.html) runs the chip's real Verilog, translated to WebAssembly. The chip hears a recording of a real device, the guesser names it from what the chip recorded, and the chip answers: it copies the signal, or presses a remote button it never heard. Pick the clock chip to see the whole idea: once the guesser has found the I2C bus, the chip uses the wires, speed and address it heard to ask for the time. The clock that answers is a model in the page. We asked it 56 random times, on every pair of wires, and sigrok's clock decoder read the right time from the wires each time. An Arduino can give this chip real wires. In three random sessions of 500,000 clocks each, its outputs matched a standard Verilog simulator on every clock. The Arduino link has been tested with a simulated board, not a real one yet.

**On an FPGA.** The `fpga/` folder has the same design files built for a Sipeed Tang Nano 20K, controlled by a Raspberry Pi Pico. It uses 26% of the board's flip-flops and runs from its 27 MHz crystal. The guide covers wiring and two demos: Parrot talking to itself, and Parrot identifying a mystery signal from the Pico. Both pass in simulation. Neither has been tried on real boards.

## Where it could help

Parrot is for the moment you find a connector and no manual. These are uses the design is suited to, not jobs it has already done.

- **Repairing old equipment.** A machine's display or sensor fails and its maker is gone. Parrot could record the working signals, help identify them, and then stand in for the broken part.
- **Security research.** Researchers could check what a smart lock or camera sends between its own chips, on devices they are allowed to test.
- **Joining things that don't match.** Two engines can run two protocols at once, so an old device could talk to a newer one while the host passes the data across.
- **Testing a board early.** Parrot can act as an I2C or SPI device before the real part arrives. It could also send bad data on purpose, to see how the board copes.
- **Teaching.** Students could see what a remote, a mouse or a sensor is really saying. Our bench test is a small version of this.
- **Adding a missing port.** A microcontroller without 1-Wire or CAN could gain it by loading a program. CAN also needs a transceiver.

Every use needs a host to load the programs, and equipment at other voltages needs a level shifter. It is a prototype, so it doesn't belong in safety-critical systems.

## What it can't do

- On a real bus of a kind it was never taught, the guesser may still give a wrong name instead of "unknown".
- The guesser doesn't tell I2S from a close relative that starts the data one clock earlier, which would shift the samples by one bit. JTAG needs a clean recording that shows a chip's ID or an instruction. Full-speed USB is too fast to speak or identify.
- 10 Mbit Ethernet is send only: one short broadcast frame at a time, on one wire, so it needs an outside driver. It does not send the pulses that keep a real port awake.
- Listening can't tell which SPI data wire is MOSI and which is MISO. The user picks.
- A recording holds 128 changes, about three bytes of I2C or SPI.
- DALI needs an outside interface circuit, because its wires carry about 16 volts.
- CAN needs an outside transceiver. Parrot acknowledges other nodes' frames without checking their checksum, and not while it sends itself. On a shared bus it gives way to other senders, but it sends no error frames.
- Programs are lost at power-off, so the host loads them again.

## Who did what

**Hansika Balanarayanan** leads the project. She chose the contest and set the goal, owns and set up the repository, and directed the AI sessions that built each part. She built the Elegoo bench test, tracked down its wiring faults and made the recordings. She asked for the chip to be something a person could see and build, which led to the FPGA prototype. She also asked for the design to be measured against the other public entries. That review is what led to the exam on real devices and the outside decoders.

**Claude**, an AI model made by Anthropic, wrote the chip design, assembler, protocol programs, guesser, tests, proofs and this write-up, and ran the simulations.

One AI wrote both the design and its tests, which is exactly the situation where shared mistakes hide. That is why the outside checks matter so much here: recordings and decoders made by other people, planted bugs, and proofs that don't depend on the tests. The chip design running on real hardware is the check still missing.

## Run it yourself

| To do this | Run |
|---|---|
| All tests | `cd test && make` (add `SEED=7` for other random data) |
| Proofs | `pip install yowasp-yosys z3-solver`, then `cd formal && yowasp-sby --yosys yowasp-yosys --smtbmc yowasp-yosys-smtbmc -f engine.sby` |
| Timing proof | `python3 formal/timing.py`, then `python3 tools/timing.py` |
| Planted bugs | `python3 tools/mutate.py` |
| Guesser, simulated | `cd tools && python3 evaluate.py 1000 9091` |
| 35 surprise protocols | `pip install wasmtime numpy`, then `python3 test/exam/exam.py 20` |
| Guesser, real devices | `git clone https://github.com/sigrokproject/sigrok-dumps`, then `python3 tools/evaluate_real.py sigrok-dumps exam` |

The tests need Icarus Verilog 12 (version 13 refuses to compile `src/project.v`, which uses one wire a few lines before declaring it) and `test/requirements.txt`. The sigrok check is explained in `test/sigrok_check.py`, the FPGA in `fpga/README.md`, registers and instructions in `docs/info.md`, and adding a protocol in `docs/add-a-protocol.md`.
