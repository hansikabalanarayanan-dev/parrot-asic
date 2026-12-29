# Parrot's listener on an Arduino or Elegoo board

This is a real-hardware test of Parrot's first half: record unknown wires, then work out what they are. The Arduino does the job of the chip's recorder. The guesser that reads the recording is the same one the chip uses.

It is not the chip. It samples about once per microsecond instead of 60 times, it can't talk back, and none of the chip's Verilog runs on it.

## Results on a real board
Elegoo Uno R3, December 27, 2026, recorded by Hansika Balanarayanan. The answers are from the guesser as it was before these recordings were made (commit 3350772).

| Recording | What was on the wire | Guesser's answer |
|---|---|---|
| [remote_buttons_1_to_5.txt](recordings/remote_buttons_1_to_5.txt) | Kit remote, buttons 1 to 5 | NEC infrared, 5 of 5. Codes 12, 24, 94, 8 and 28: the published codes for those buttons |
| [fire_tv_remote.txt](recordings/fire_tv_remote.txt) | Fire TV Stick remote, four presses | **Wrong: UART.** It is Samsung's version of NEC, which the guesser had never been taught. It has now, and reads 4 of 4: volume down, volume up, mute, power, as pressed |
| [wiring_fault.txt](recordings/wiring_fault.txt) | Noise, from before two swapped wires were found | "unknown", 6 of 6. Two more recordings were too short to use |

Try it: `python3 arduino/guess_capture.py arduino/recordings/remote_buttons_1_to_5.txt`

The sketch also compiles for the Mega, and in a simulated Uno it recorded serial text and I2C correctly. Those two have not been tried on a real board.

## You need
- An Uno R3, Nano or Mega (Arduino, Elegoo or another copy)
- For the first test: the infrared remote and the 3-pin infrared receiver from the kit
- The Arduino IDE, and Python 3 on the same computer

## First test: the remote
![Schematic of the circuit](../docs/img/bench-schematic.png)

![The finished setup](../docs/img/bench-setup.jpg)

1. With the board unplugged, wire the receiver: **G** to GND, **R** to 5V, **Y** (signal) to **A0**. Letters differ between kits, so go by the kit's own infrared lesson. Swapping power and ground can destroy the receiver.
2. Open `parrot_listener/parrot_listener.ino` in the Arduino IDE, choose your board and port, and press Upload.
3. Open the Serial Monitor and set it to **115200 baud**. It says `# listening on A0-A5 ...`.
4. Point the remote at the receiver and press one button briefly. After half a second a line starting with `[` appears. That is one recording.
5. Do this for five different buttons. Copy everything from the Serial Monitor into a file named `remote.txt` in the main folder of this repository.
6. Run `python3 arduino/guess_capture.py remote.txt` (on Windows: `py arduino\guess_capture.py remote.txt`).

## Other things to listen to
Connect GND to GND, then the signal wires to A0 to A5. Unused wires can stay empty.

| Source | Wires | Speed limit |
|---|---|---|
| Serial output (TX) of another Arduino | TX to A0 | about 57,600 baud |
| I2C between another board and a sensor or clock module | SCL and SDA to any two | about 50 kHz; the normal 100 kHz is too fast |
| Knobs, buttons, motors | any | the right answer is "unknown" |

Never connect anything above 5 V, or anything wired to mains power.

## Keeping it a fair test
Save every recording, including the ones it gets wrong, and write down what the wires really carried **before** running the guesser. Don't change the guesser between recording and result. Then the score is a true blind result.

## Let the chip answer, with parrot_hands
`parrot_hands` listens like the sketch above and can also play. With it, the chip's real Verilog, running in a browser page, gets hands on real wires: it hears your remote through the Arduino, then answers through the Arduino.

1. Load [parrot_hands/parrot_hands.ino](parrot_hands/parrot_hands.ino) onto the Uno or Mega. Keep the receiver wired as before. Close the Serial Monitor.
2. Download [demo/index.html](../demo/index.html) and open it in Chrome or Edge on a computer. It needs internet the first time, to load Python.
3. Click **Connect the Arduino** and pick its port. Click **Listen**, then press a button on the remote.
4. The chip records it and the guesser names it. Click **Copy what it heard**. For an NEC remote you can also send a button it never heard.
5. **Flash it as infrared** sends it from an infrared LED. This LED may not be in your kit. Long leg to pin 3 (pin 9 on a Mega), short leg through a 220 ohm resistor to GND, a few centimetres from the device. **Play it on pin 8** sends the same signal on a wire.

Pin 8 is a 5 V output. Connect it only to an input that takes 5 V, never to a wire that something else drives. Only copy signals you are allowed to.

Status: tested with the real sketch in a simulated Uno (simavr), where every change on pin 8 landed within 0.4 us and the infrared bursts within two carrier cycles. Not yet tried on a real board.
