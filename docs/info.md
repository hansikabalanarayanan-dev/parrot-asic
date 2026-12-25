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

**Reading a recording:** stop listening, write 25, then read 384 bytes from 26. That is 128 entries of level, time high, time low, oldest first. Unused entries come first and read as 0. Reading uses the recording up.

The instruction set is documented at the top of `tools/parrot_asm.py`.

## How to test

Hold reset low, release it, then read address 00 and expect B2. Load a program from `tools/protocols.py`, set the period and pin mask, and start the engine.

## External hardware

I2C needs pull-up resistors on SDA and SCL.
