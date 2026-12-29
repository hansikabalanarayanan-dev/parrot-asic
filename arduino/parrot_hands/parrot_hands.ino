// SPDX-License-Identifier: Apache-2.0
// Parrot's hands: lets the chip in the browser page (demo/index.html) touch real wires through an Arduino Uno or Mega.
//
// Listening: wires A0 to A5, exactly like parrot_listener. It never drives them.
// Playing:   pin 8 repeats what the chip said (5 V output: connect it only to an input), and
//            pin 3 (Uno) or 9 (Mega) flashes an infrared LED with a 38 kHz carrier. LED + 220 ohm resistor to GND.
// 115200 baud. Commands, each on its own line:
//   L                      listen once, then print one recording: [start,(levels,time),...]
//   W start t1 t2 ... .    play on pin 8: begin at level start, change after each time
//   I 1 t1 t2 ... .        the same as light: level 0 is light on, as a receiver module would report it
// Times are in half microseconds, 65535 at most, and 20 at least when playing.

#if defined(__AVR_ATmega2560__)
#define WIRES PINF
const uint8_t LED = 9;
#else
#define WIRES PINC
const uint8_t LED = 3;
#endif
const uint8_t OUT = 8, MASK = 0x3F, MAX = 128;
uint8_t levels[MAX];
uint16_t times[MAX];

void setup() {
  for (uint8_t p = 0; p < 6; p++) pinMode(A0 + p, INPUT_PULLUP);
  digitalWrite(LED, LOW); pinMode(LED, OUTPUT);
  TCCR2A = _BV(WGM21) | _BV(WGM20); TCCR2B = _BV(WGM22) | _BV(CS21);   // timer 2: 38 kHz, a third of the time on
  OCR2A = 52; OCR2B = 17;
  TCCR1A = 0; TCCR1B = 2;                                             // timer 1 counts half microseconds
  Serial.begin(115200);
  Serial.println(F("# parrot hands 1"));
}

void listenOnce() {
  Serial.println(F("# listening")); Serial.flush();
  noInterrupts();
  uint8_t start = WIRES & MASK, last = start, n = 0, idle = 0;
  uint16_t before = TCNT1;
  OCR1A = before - 1; TIFR1 = _BV(OCF1A);
  bool full = false;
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
      if (n && ++idle > 15) break;              // half a second of silence ends the recording
      if (!n && (UCSR0A & _BV(RXC0))) break;    // a new command while nothing has happened yet
    }
  }
  interrupts();
  Serial.print('['); Serial.print(start);
  for (uint8_t i = 0; i < n; i++) {
    Serial.print(F(",(")); Serial.print(levels[i]); Serial.print(','); Serial.print(times[i]); Serial.print(')');
  }
  Serial.println(']');
}

int nextChar() {                                // waits up to a second
  for (uint32_t t = millis(); millis() - t < 1000;) if (Serial.available()) return Serial.read();
  return -1;
}

long number() {                                 // -1 at the '.' that ends a list, -2 for anything unexpected
  int c = nextChar();
  while (c == ' ') c = nextChar();
  if (c == '.') return -1;
  if (c < '0' || c > '9') return -2;
  long v = 0;
  for (; c >= '0' && c <= '9'; c = nextChar()) v = v > 65535 ? v : v * 10 + c - '0';
  return c == ' ' && v <= 65535 ? v : -2;
}

void play(bool light) {
  long start = number(), t; uint8_t n = 0;
  if (start != 0 && start != 1) { Serial.println(F("# bad start")); return; }
  while ((t = number()) >= 0 && n < MAX) times[n++] = t < 20 ? 20 : t;
  if (t != -1 || !n) { Serial.println(F("# bad list")); return; }
  volatile uint8_t *port = portOutputRegister(digitalPinToPort(OUT)); const uint8_t bit = digitalPinToBitMask(OUT);
  uint8_t v = start;
  if (!light) { digitalWrite(OUT, v); pinMode(OUT, OUTPUT); delay(5); }
  noInterrupts();
  uint16_t at = TCNT1 + 100;
  for (uint8_t i = 0; i <= n; i++) {            // the first change comes 50 us from now, then one after each time
    OCR1A = at; TIFR1 = _BV(OCF1A);
    while (!(TIFR1 & _BV(OCF1A))) {}
    v ^= 1;
    if (light) { if (v) TCCR2A &= ~_BV(COM2B1); else TCCR2A |= _BV(COM2B1); }
    else if (v) *port |= bit; else *port &= ~bit;
    if (i < n) at += times[i];
  }
  TCCR2A &= ~_BV(COM2B1);                       // never leave the LED on
  interrupts();
  if (!light) { delay(5); pinMode(OUT, INPUT); }
  Serial.println(F("# played"));
}

void loop() {
  if (!Serial.available()) return;
  switch (Serial.read()) {
    case 'L': listenOnce(); break;
    case 'W': play(false); break;
    case 'I': play(true); break;
    default: break;                             // line ends and noise
  }
}
