// SPDX-License-Identifier: Apache-2.0
// Parrot's listener on an Arduino Uno or Mega (Elegoo boards are the same thing).
//
// It does the job of the chip's recorder, only slower: watch six wires, and for every change
// note the new levels and the time since the last change, up to 128 changes. It never drives a wire.
// The recording goes to the same guesser that the chip uses: see arduino/README.md.
//
// Wires: A0 to A5, plus GND to GND. 5 V at most. Serial Monitor: 115200 baud.

#if defined(__AVR_ATmega2560__)
#define WIRES PINF
#else
#define WIRES PINC
#endif
const uint8_t MASK = 0x3F, MAX = 128;
uint8_t levels[MAX];
uint16_t times[MAX];                    // in half microseconds; 65535 = that long or longer

void setup() {
  for (uint8_t p = 0; p < 6; p++) pinMode(A0 + p, INPUT_PULLUP);    // unconnected wires stay quiet
  Serial.begin(115200);
}

void loop() {
  Serial.println(F("# listening on A0-A5 ..."));
  Serial.flush();
  TCCR1A = 0; TCCR1B = 2;               // timer 1 counts half microseconds and never stops
  noInterrupts();                       // nothing may disturb the timing
  uint8_t start = WIRES & MASK, last = start, n = 0, idle = 0;
  uint16_t before = TCNT1;
  OCR1A = before - 1; TIFR1 = _BV(OCF1A);
  bool full = false;                    // did the timer go all the way round since the last change?
  while (n < MAX) {
    uint8_t v = WIRES & MASK;
    if (v != last) {
      uint16_t now = TCNT1;
      if (TIFR1 & _BV(OCF1A)) full = true;
      levels[n] = v; times[n++] = full ? 65535 : now - before;
      last = v; before = now; full = false; idle = 0;
      OCR1A = now - 1; TIFR1 = _BV(OCF1A);
    } else if (TIFR1 & _BV(OCF1A)) {
      TIFR1 = _BV(OCF1A); full = true;
      if (n && ++idle > 15) break;      // half a second of silence ends the recording
    }
  }
  interrupts();
  Serial.print('['); Serial.print(start);
  for (uint8_t i = 0; i < n; i++) {
    Serial.print(F(",(")); Serial.print(levels[i]); Serial.print(','); Serial.print(times[i]); Serial.print(')');
  }
  Serial.println(']');
}
