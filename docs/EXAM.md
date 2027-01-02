# Can it speak protocols it was not designed for?

**The rule, published before any of the programs below were written.** The chip in `src/` has not changed since commit `26b9667`. The sigrok project's library on Ubuntu holds 60 decoders that read bare wires. Parrot has to send every one of those protocols, with new programs only, except:

- **13 that Parrot already speaks:** can, dali, i2c, i2s, ir_nec, jtag, onewire_link, ps2, rgb_led_ws281x, spi, swd, uart, usb_signalling.
- **8 that measure a signal instead of decoding a protocol:** counter, guess_bitrate, jitter, ook, parallel, pwm, signature, timing.
- **4 that need more than Parrot's eight wires:** gpib, ieee488, mcs48, z80.

**That leaves 35:** ac97, am230x, aud, avr_pdi, cec, dcf77, dmx512, dsi, em4100, em4305, flexray, graycode, iec, ir_rc5, ir_rc6, lpc, maple_bus, mdio, microwire, miller, morse, qi, rc_encode, sda2506, sdcard_sd, seven_segment, spdif, st7735, stepper_motor, swim, t55xx, tdm_audio, tlc5620, usb_power_delivery, wiegand.

A protocol passes if sigrok's decoder, which we did not write, reads exactly what was sent. The data is random. Every protocol stays on the list, passed or not.

## Result

**All 35 pass, with 100 random messages each (3,500 in all), and nothing in `src/` changed.** This runs in simulation: the chip is the same Verilog compiled to WebAssembly, which is compared with a standard Verilog simulator clock by clock on every push.

```
pip install wasmtime numpy                        # and: sudo apt install sigrok-cli
python3 test/exam/exam.py 20                      # everything, about 3 minutes
python3 test/exam/exam.py 1 -v cec spdif          # just two of them
python3 test/exam/exam.py 10 --spoil              # damage one spot in each message
```

**This was not passed at the first attempt.** On the first run about half did. The others needed corrections: most were in the test itself (a simulated host that was too slow, a wrong label or polarity, a recording that started too early), some were in the new programs. The protocol list never changed.

**How much of the work the chip does varies.**

| The program | Protocols |
|---|---|
| Written for that kind of signal: the chip makes the clock, the bit code and the framing (18) | ac97, aud, avr_pdi, dmx512, dsi, em4100, flexray, ir_rc5, lpc, mdio, microwire, qi, sda2506, sdcard_sd, st7735, tdm_audio, tlc5620, usb_power_delivery |
| General playback: the host works out the levels, the chip puts them on the wires at exact times (17) | am230x, cec, dcf77, em4305, graycode, iec, ir_rc6, maple_bus, miller, morse, rc_encode, seven_segment, spdif, stepper_motor, swim, t55xx, wiegand |

The host always prepares the message and its check sums.

Every program in the exam is also proven to keep its ticks on all paths at the real chip's 60 MHz ([tools/timing.py](../tools/timing.py)). The exam fails if one can't.

**What it does not show**
- It is sending only. Parrot does not receive these 35 or answer in them, and the guesser does not name them.
- It shows that the signal is right, not that a real device accepts it. Several of these need other voltages or an outside driver. USB Power Delivery is the clearest case.
- Slow protocols ran on a slower simulated clock to save time. The test checks that the 60 MHz chip can tick that slowly too.
- S/PDIF and SWIM need a steady byte every 120 clocks, so the host has to stream without pausing.
- em4305 messages with nine or more ones in a row are left out: sigrok takes such a stretch for the end of the message. The first long run missed 2 of 100 for this reason.
- sigrok's own SWIM decoder stops with an error before it reads anything, because it asks for the sample rate too early. The test uses a copy in which it asks a moment later. No other decoder was touched.

**Does the exam notice mistakes?** `--spoil` damages one random spot in each message. No protocol passed all ten damaged messages, and most damage was noticed. The rest includes places where a decoder accepts any value or a longer pause.
