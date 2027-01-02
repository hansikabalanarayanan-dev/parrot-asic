## How it works

Parrot has two small programmable engines and a passive listener. A host loads programs over SPI. The listener records and measures unknown signals so that host software can guess the protocol, and an engine then runs a matching program.

**Host link:** SPI mode 0, clock at most 1/8 of the chip clock. The first byte is `{write, address[6:0]}`, followed by data. The address advances automatically except at the program and FIFO ports.

| Address | Meaning |
|---|---|
| 00 | ID, reads B2 |
| 01 | Control: bit 0 run engine 0, bit 1 run engine 1, bit 2 listen, bit 3 clear listener |
| 02 | Status: halted[1:0], flag[3:2], late[5:4] |
| 03 | Live pin levels |
| 04 / 05 | Program address (bit 6 = engine) / program data, high byte first |
| 10-12 | Engine 0: period low, period high, pin mask |
| 13 | Engine 0 FIFO: write to send, read to receive |
| 14 | Bits 2:0 jump pin, bit 7 trap on, bit 6 trap ignores the level pin, bit 5 trap level |
| 15 | Write: address to match. Read: FIFO counts (bits 6:4 to send, bits 2:0 received) |
| 16 / 17 | Trap address / trap pins (bits 2:0 changing pin, bits 5:3 level pin) |
| 18-1F | Engine 1: same layout |
| 20 | Wires to record (mask) |
| 21 | Start recording after this many x 256 clocks of silence |
| 22 | Noise filter: 0-3 = a level must hold for 1, 2, 4 or 8 clocks |
| 23 / 24 | Changes recorded (0-128) / wire levels before the first change |
| 25 / 26 | Write to rewind to the first byte of an entry / recording data |
| 40-4F / 50-5F | Edge count / shortest pulse per pin, 16 bits, low byte first |

**CAN:** run `can_tx` on one engine and `can_rx` on the other, through a CAN transceiver. `tools/can_frame.py` builds and checks the frames.

**Answering a CAN node that is alone on its bus:** load `can_ack` instead of `can_tx`, with the same period, the transmit pin in its pin mask, the receive pin as jump pin, and a trap on the receive pin that needs the transmit pin high (14 = A0 + receive pin, 16 = address of `edge`, 17 = receive pin + 8 x transmit pin). It pulls low in the acknowledge bit of every data frame it can follow. It does not check the checksum. If it meets a CAN FD frame it raises its flag and halts.

**Sending on a CAN bus with other senders:** load `can_share` instead of `can_tx`, with a period of a fifth of a bit (24 for 500 kbit/s), the transmit pin in its pin mask and the receive pin as jump pin. Queue the bytes of `can_frame.share()`. When the frame is over, read one byte: bit 0 is 0 if someone acknowledged it. If the engine halts with its flag up, a more important frame took the wire, or something is wrong with it: stop the engine, start it and queue the frame again.

**USB (low speed, host side):** load `usb_tx` on one engine and `usb_rx` on the other, both with a period of 40 at 60 MHz. `tools/usb_packet.py` builds and checks the packets; bytes from `usb_rx` go through `flip()` first. To send an ACK on time, queue 01, 80, D2 before the device's answer ends.

**I2S sound:** load `i2s` with a period of 60,000,000 / (64 x sample rate) and send 16-bit samples, high byte first, left then right. `docs/add-a-protocol.md` explains the program line by line.

**DALI lighting:** load `dali_tx` on one engine with a period of 25,000 (half a bit at 60 MHz), and `dali_rx` on the other with a period of 781, a 32nd of that. To send a command, queue 1, then the address and command bytes, both passed through `flip()` in `tools/usb_packet.py`. The listener also hears Parrot's own command, so expect those two bytes first, then the lamp's answer if there is one. Wait for the answer before sending again.

**Reading a recording:** stop listening, write 25, then read 384 bytes from 26. That is 128 entries of level, time high, time low, oldest first. Unused entries come first and read as 0. Reading uses the recording up.

**Copying a signal nobody can name:** take one wire of a recording, pass `changes()` to `wire()` in `tools/copycat.py`, load `replay` with the tick it returns, start the engine, then send the bytes and keep the queue filled. If the "late" flag rises, the host was too slow. `infrared()` and `replay_ir` do the same for an infrared LED. Restart the engine for each signal.

## Instruction set

Every instruction is 16 bits: `oooo t aaaaaaaaaaa`. Bits 15:12 choose the operation. Bit 11 (`t`, written `@`) makes it wait for the next tick. Each engine holds 64 instructions and runs one per clock unless it is waiting.

| Code | Written as | Low bits | What it does |
|---|---|---|---|
| 0 | `nop` | | Nothing |
| 1 | `set PIN 0/1/z/t` | 5:4 = low, high, release, toggle; 2:0 pin | Change a pin |
| 2 | `out PIN [msb] [od]` | 4 msb first; 3 open drain; 2:0 pin | Shift one bit out |
| 3 | `in PIN [msb]` | 4 msb first; 2:0 pin | Shift one bit in |
| 4 | `wait PIN 0/1 [sync/half]` | 5 half tick; 4 restart timer; 3 level; 2:0 pin | Wait for a level |
| 5 | `jmp [condition] LABEL` | 10:7 condition; 5:0 address | Jump, always or on a condition |
| 6 | `ldi x/y N` | 8 = y; 7:0 value | Load a constant |
| 7 | `pull` | | Take a byte from the host, or wait for one |
| 8 | `push` | | Give the received byte to the host, or wait for room |
| 9 | `sync [half]` | 0 half tick | Restart the tick timer |
| A | `halt` / `flag` | 0 = flag | Stop, or signal the host |
| B | `mov` | 1:0 = `x tx`, `y tx`, `tx rx`, `rx tx` | Copy between registers |

Jump conditions: `x--` and `y--` (not zero, then count down), `txe` (nothing to send), `rxf` (receive buffer full), `pin` and `!pin` (the chosen jump pin), `flag`, `match` (received byte equals the chosen address), `rx0` (last bit received).

**Assembler:** `tools/parrot_asm.py`. `assemble("top: pull\n jmp top")` returns the 16-bit words to load. The programs for every supported protocol are in `tools/protocols.py`.

**Loading a program:** any SPI host works, such as the demo board's microcontroller. Write the start address to 04, then the words to 05, high byte first. Set the period and pin mask, then set the engine's run bit in 01. Programs are lost when the chip is deselected or loses power, so load them again.

## How to test

Hold reset low, release it, then read address 00 and expect B2. Load a program from `tools/protocols.py`, set the period and pin mask, and start the engine.

## External hardware

| Protocol | Needed |
|---|---|
| I2C | Pull-up resistors on SDA and SCL |
| 1-Wire | Pull-up resistor on the data wire |
| CAN | A 3.3 V CAN transceiver |
| 5 V signals, such as many PS/2 keyboards | Level shifter. The pins are 3.3 V |
| TV remote | Infrared LED with a transistor to send, 3-pin 38 kHz receiver module to listen |
| USB low speed | 15 kOhm from D+ and D- to ground (host side), 3.3 V levels, series resistors |
| I2S sound | An I2S amplifier or audio converter that needs no separate master clock |
| DALI | A DALI interface circuit with separate send and receive pins. The bus carries about 16 V: never connect it directly |
| UART, SPI, JTAG, SWD at 3.3 V | Nothing |
