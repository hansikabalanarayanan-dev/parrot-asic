# Can it speak protocols it was not designed for?

**The rule, published before any of the programs below were written.** The chip in `src/` has not changed since commit `26b9667`. The sigrok project's library on Ubuntu holds 60 decoders that read bare wires. Parrot has to send every one of those protocols, with new programs only, except:

- **13 that Parrot already speaks:** can, dali, i2c, i2s, ir_nec, jtag, onewire_link, ps2, rgb_led_ws281x, spi, swd, uart, usb_signalling.
- **8 that measure a signal instead of decoding a protocol:** counter, guess_bitrate, jitter, ook, parallel, pwm, signature, timing.
- **4 that need more than Parrot's eight wires:** gpib, ieee488, mcs48, z80.

**That leaves 35:** ac97, am230x, aud, avr_pdi, cec, dcf77, dmx512, dsi, em4100, em4305, flexray, graycode, iec, ir_rc5, ir_rc6, lpc, maple_bus, mdio, microwire, miller, morse, qi, rc_encode, sda2506, sdcard_sd, seven_segment, spdif, st7735, stepper_motor, swim, t55xx, tdm_audio, tlc5620, usb_power_delivery, wiegand.

A protocol passes if sigrok's decoder, which we did not write, reads exactly what was sent. The data is random. Every protocol stays on the list, passed or not.
