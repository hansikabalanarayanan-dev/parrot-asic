# Add your own protocol

Parrot's chip was finished before most of its protocols were written. This page shows how one was added, step by step, using a real example: **I2S**, the three wires that carry digital sound to small amplifiers and audio converters. Copy the steps for your own.

You need Python, Icarus Verilog 12 (not 13) and `pip install -r test/requirements.txt`. No chip or FPGA is needed.

## 1. Write down what the wires do

Three questions are enough for most protocols: which wires are there, when do they change, and when are they read?

| I2S wire | What it does |
|---|---|
| `sck` | Clock. The other wires change while it is low and are read when it rises |
| `ws` | Low for the left speaker, high for the right. It changes **one bit early** |
| `sd` | The sound: 16 bits per side, highest bit first |

## 2. Choose what one tick means

`@` makes an instruction wait for the next tick, so pick the shortest time the protocol needs. Here it is half a clock. One sample is 2 sides x 16 bits x 2 halves = 64 ticks:

`period = 60,000,000 / (64 x sample rate)`, rounded to a whole number

At 8,000 samples per second that is 117. At 44,100 it is 21, and rounding makes the pitch 1.2% high.

## 3. Write the program

This is `i2s` in [`tools/protocols.py`](../tools/protocols.py), 25 instructions of the 64 that fit:

```
        set sck 1
        set ws 1            ; so that the first word begins with a change
        set sd 0
  idle: jmp txe idle        ; no clock until there is sound to send
        sync
        @ set sck 0
        set ws 0            ; low = left. It changes one bit ahead of the data
        @ set sck 1
  word: pull                ; high byte
        ldi y 7
    hi: @ set sck 0         ; wires change while the clock is low ...
        out sd msb
        @ set sck 1         ; ... and are read when it rises
        jmp y-- hi
        pull                ; low byte, all but its last bit
        ldi y 6
    lo: @ set sck 0
        out sd msb
        @ set sck 1
        jmp y-- lo
        @ set sck 0
        set ws t            ; last bit: already announce the other side
        out sd msb
        @ set sck 1
        jmp word
```

Habits that help:

- **Put `@` on the instructions that must be on time**, and nothing else. The rest run in the gaps.
- **Count the gaps.** One instruction takes one clock, so everything between two `@` lines must fit in one tick. The longest gap here is `jmp`, `pull`, `ldi`.
- **`ldi y 7` loops 8 times.** The jump checks for zero before it counts down.
- **Use `sync` after waiting for the host**, so old ticks are forgotten. This program leaves it out between words on purpose: if the sound has a gap, the chip's "late" flag rises.

All instructions are listed in [info.md](info.md#instruction-set).

## 4. Test it with something that doesn't trust it

Write the *other* device, from the protocol's rules and not from your program. `test_i2s_audio` in [`test/test.py`](../test/test.py) is a small audio converter. It finds the words from `ws` alone and fails if a wire moves while the clock is high, if the clock is uneven, or if one sample is wrong.

The pattern is always the same:

```python
c = await boot(dut)
await c.load(0, P.i2s(sck, ws, sd), tick, 1 << sck | 1 << ws | 1 << sd)  # engine, program, period, pins it may drive
await c.wr(1, 1)                                                      # start engine 0
await c.send(0, high, low)                                            # bytes for the program's "pull"
```

Run only your test with `cd test && make COCOTB_TEST_FILTER=i2s`. It takes seconds.

## 5. Break it on purpose

Change one line of the program and run the test again. If it still passes, the test is too weak. Six changes were tried on I2S, such as sending the low byte backwards or starting on the wrong side, and the test failed every time. Two are now kept in [`tools/mutate.py`](../tools/mutate.py).

## 6. Ask someone else's software

If the [sigrok](https://sigrok.org/wiki/Protocol_decoders) project has a decoder for your protocol, let it read your signal. Call `c.note(...)` in the test, add a few lines to [`test/sigrok_check.py`](../test/sigrok_check.py), and compare. sigrok read every I2S sample exactly as sent.

## What fits, and what doesn't

- **Speed:** a tick needs at least 2 clocks, and in practice as many as the longest gap in your program.
- **Size:** 64 instructions per engine. Two engines can share a job, as USB does.
- **Data:** each engine has a 4-byte queue in each direction. The host must keep up: 44,100 stereo samples per second is 176,400 bytes per second.
- **Not yet:** speaking a protocol doesn't teach the guesser to recognise it. That is a separate step in [`tools/guesser.py`](../tools/guesser.py). For I2S it came a day later, as `try_i2s`: until then the guesser took it for SPI, a close relative.

I2S has been tested in simulation, at 8,000 and 44,100 samples per second. It has not played through a real speaker.
