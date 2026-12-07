/*
  Sensing Breadboard - MUX BUILD - firmware v0.3 for Arduino Mega 2560
  --------------------------------------------------------------------
  One tester core with three test points (TP1-TP3), routed to 16 breadboard strips by three
  CD74HC4067 16:1 muxes. Rails P+ / P- are switched by a 2-channel relay module.

    TPk node -- A(k-1)              read voltage, or drive directly        (A0, A1, A2)
             -- 680R  -- D(22+2k')  strong test current, ~7 mA            (D22, D24, D26)
             -- 470k  -- D(23+2k')  weak test current, ~10 uA            (D23, D25, D27)
             -- SIG of mux k
    strip n -- 330R -- node M[n] -- C[n] of mux 1, mux 2 and mux 3
    LM4040 reference on A3 calibrates Vcc (default: the 4.096 V output of an LM4040 breakout board).

  Measuring a pair: mux 1 puts TP1 on strip a, mux 2 puts TP2 on strip b. On the 680R range mux 3 then
  reads node a and node b with no current in its path (Kelvin sensing), so the muxes' own resistance
  (60-160 ohm, voltage dependent) drops out. Only the fixed 330R protection resistors are subtracted.

  Serial: 115200 baud, one command per line, one JSON object per reply line. Same protocol as the
  direct-wired build, plus CAPTURE taking three strips and SELFTEST checking the mux wiring.

  STATUS: run on a PC against a simulated front end (firmware/sim/sim_mux.cpp). Not yet run on hardware.
*/
#include <Arduino.h>
#include <Wire.h>

// ------------------------------------------------------------------ configuration
#define FW_VERSION "0.3-mux"
// Relays: two 1-channel opto-isolated 5 V modules (e.g. AEDIKO), K1 on D2 (+ rail) and K2 on D3 (- rail).
// Put each module's trigger jumper on LOW: the relay is on while IN is pulled low and off while IN floats,
// so both rails stay cut while the Mega boots or resets.  With the jumper on HIGH, set this to 0.
#define RELAY_ACTIVE_LOW 1
// Channel order. With the module plugged in as drawn (C pins in column d, control pins in column h),
// C15 lands in row 1 and C0 in row 16, so strip n (row n+1) is channel 15-n: leave this at 1.
// Set 0 only if you wire C0 to strip 1L, C1 to 2L, and so on.
#ifndef MUX_REVERSED
#define MUX_REVERSED 1
#endif

const float R_PROT  = 330.0;        // strip -> mux node protection resistor (use 1 %)
const float R_ON    = 70.0;         // typical mux on-resistance; used only where Kelvin sensing is not used
const float R_LO    = 680.0;
const float R_HI    = 470000.0;
const float R_RAIL  = 220.0;
const float R_PIN_L = 20.0;
const float R_PIN_H = 22.0;
// Reference on A3. Default: LM4040 breakout (GODIYMODULES / Adafruit 2200 style, 750 ohm bias resistors on the
// board): VIN to 5 V, GND to GND, its 4.096 V pin to A3, 2.048 V pin unused. Bare LM4040-2.5 with a 2.2k: 2500.
#ifndef REF_MV_SET
#define REF_MV_SET 4096.0
#endif
const float REF_MV  = REF_MV_SET;

const uint8_t N_STRIP = 16;
const uint8_t TP_RAILP = 16, TP_RAILN = 17, N_TP = 18;
const uint8_t TPA[3] = {A0, A1, A2};
const uint8_t TPL[3] = {22, 24, 26};
const uint8_t TPH[3] = {23, 25, 27};
const uint8_t MUX_S0[3] = {30, 34, 38};   // S0..S3 on four consecutive pins
const uint8_t MUX_EN[3] = {42, 43, 44};   // active LOW
const uint8_t PIN_REF = A3;
const uint8_t PIN_RELAY_P = 2, PIN_RELAY_N = 3;
const uint8_t PIN_DUT_RST = 4;
const uint8_t PIN_RAILP_T = 5;            // 220R to + rail (via K1 NC). Also AIN1, the comparator input
const uint8_t PIN_RAILN_T = 6;            // 220R to - rail (via K2 NC)
const uint8_t PIN_BTN = 7;
const uint8_t PIN_LED_G = 14, PIN_LED_R = 15;
const uint8_t PIN_RAILP_WEAK = 16;        // 1k to the + rail test node (rail-short check)
const uint8_t INA_ADDR = 0x40;

const float LO_MIN_UA = 40.0;
const float HI_MIN_UA = 0.10;

// ------------------------------------------------------------------ state
enum Mode : uint8_t { MODE_EDIT, MODE_LIVE };
enum Drive : uint8_t { HIZ, DIR_LO, DIR_HI, LO_680, HI_680, LO_470K, HI_470K };

Mode mode = MODE_EDIT;
bool tripped = false, dutHeld = false, autoHoldDut = true, btnLocal = true, inaOk = false, refOk = false;
uint16_t limit_mA = 300;
float vcc = 5000.0;
int8_t bound[3] = {-1, -1, -1};
char line[64];
uint8_t lineLen = 0;

struct Meas { float i_uA; float v_mV; bool chg; bool ok; };

// ------------------------------------------------------------------ pins
static void outPin(uint8_t pin, uint8_t level) { digitalWrite(pin, level); pinMode(pin, OUTPUT); digitalWrite(pin, level); }
static void hiZ(uint8_t pin) { pinMode(pin, INPUT); }

static void relayWrite(uint8_t pin, bool on) {
#if RELAY_ACTIVE_LOW
  outPin(pin, on ? LOW : HIGH);
#else
  outPin(pin, on ? HIGH : LOW);
#endif
}

void muxOff(uint8_t m) { digitalWrite(MUX_EN[m], HIGH); bound[m] = -1; }
void muxAllOff() { for (uint8_t m = 0; m < 3; m++) muxOff(m); }
void muxTo(uint8_t m, uint8_t s) {
  if (bound[m] == (int8_t)s) return;
  digitalWrite(MUX_EN[m], HIGH);                          // break before make
  uint8_t ch = MUX_REVERSED ? 15 - s : s;
  for (uint8_t b = 0; b < 4; b++) digitalWrite(MUX_S0[m] + b, (ch >> b) & 1);
  digitalWrite(MUX_EN[m], LOW);
  bound[m] = s;
}

void tpDrive(uint8_t k, Drive d) {
  hiZ(TPA[k]); hiZ(TPL[k]); hiZ(TPH[k]);
  switch (d) {
    case DIR_LO:  outPin(TPA[k], LOW);  break;
    case DIR_HI:  outPin(TPA[k], HIGH); break;
    case LO_680:  outPin(TPL[k], LOW);  break;
    case HI_680:  outPin(TPL[k], HIGH); break;
    case LO_470K: outPin(TPH[k], LOW);  break;
    case HI_470K: outPin(TPH[k], HIGH); break;
    default: break;
  }
}
void railDrive(uint8_t tp, Drive d) {                     // rails have one path, through 220R
  uint8_t p = (tp == TP_RAILP) ? PIN_RAILP_T : PIN_RAILN_T;
  hiZ(p);
  if (d == DIR_LO || d == LO_680 || d == LO_470K) outPin(p, LOW);
  else if (d == DIR_HI || d == HI_680 || d == HI_470K) outPin(p, HIGH);
}
void drivesOff() {
  for (uint8_t k = 0; k < 3; k++) tpDrive(k, HIZ);
  railDrive(TP_RAILP, HIZ); railDrive(TP_RAILN, HIZ);
  hiZ(PIN_RAILP_WEAK);
}
void allHiZ() { drivesOff(); muxAllOff(); }

#ifdef __AVR__
long hwReadVccMv() {                                      // fallback: AVcc against the 1.1 V bandgap (+-10 %)
  ADCSRB &= ~_BV(MUX5);
  ADMUX = _BV(REFS0) | _BV(MUX4) | _BV(MUX3) | _BV(MUX2) | _BV(MUX1);
  delay(3);
  for (uint8_t k = 0; k < 2; k++) { ADCSRA |= _BV(ADSC); while (bit_is_set(ADCSRA, ADSC)) {} }
  uint16_t r = ADC;
  return r ? 1125300L / r : 5000;
}
bool hwRailBelow1V1() { return (ACSR & _BV(ACO)) != 0; }
void hwComparator(bool on) {
  if (on) { ADCSRB &= ~_BV(ACME); ACSR = _BV(ACBG); delay(2); }
  else    { ACSR = _BV(ACD); }
}
uint8_t hwLogicSample() { return PINF & 0x07; }           // A0..A2 = PF0..PF2 = TP1..TP3
#else
long hwReadVccMv();
bool hwRailBelow1V1();
void hwComparator(bool on);
uint8_t hwLogicSample();
#endif

uint16_t adcAvg(uint8_t pin, uint8_t n) {
  analogRead(pin); analogRead(pin);
  uint16_t s = 0;
  for (uint8_t k = 0; k < n; k++) s += analogRead(pin);
  return (s + n / 2) / n;
}
float tpMv(uint8_t k, uint8_t n = 4) { return adcAvg(TPA[k], n) * vcc / 1023.0; }

long readVcc() {
  uint16_t c = adcAvg(PIN_REF, 8);
  const uint16_t lo = REF_MV * 1023.0 / 5800.0, hi = REF_MV * 1023.0 / 4150.0;   // plausible Vcc 4.15-5.8 V
  if (c > lo && c < hi) { refOk = true; return (long)(REF_MV * 1023.0 / c + 0.5); }
  refOk = false;
  return hwReadVccMv();
}

// ------------------------------------------------------------------ INA219
static bool inaWrite16(uint8_t reg, uint16_t v) {
  Wire.beginTransmission(INA_ADDR); Wire.write(reg); Wire.write((uint8_t)(v >> 8)); Wire.write((uint8_t)v);
  return Wire.endTransmission() == 0;
}
static bool inaRead16(uint8_t reg, int16_t &v) {
  Wire.beginTransmission(INA_ADDR); Wire.write(reg);
  if (Wire.endTransmission() != 0) return false;
  if (Wire.requestFrom((int)INA_ADDR, 2) != 2) return false;
  uint16_t hi = Wire.read(), lo = Wire.read();
  v = (int16_t)((hi << 8) | lo);
  return true;
}
void inaBegin() { inaOk = inaWrite16(0x00, 0x399F); }
float inaCurrent_mA() { int16_t r; if (!inaOk || !inaRead16(0x01, r)) return -1; return r * 0.1; }
float inaBus_mV() { int16_t r; if (!inaOk || !inaRead16(0x02, r)) return -1; return (float)((uint16_t)r >> 3) * 4.0; }

// ------------------------------------------------------------------ names
void printTp(uint8_t tp) {
  Serial.print('"');
  if (tp < 8) { Serial.print(tp + 1); Serial.print('L'); }
  else if (tp < 16) { Serial.print(tp - 7); Serial.print('R'); }
  else Serial.print(tp == TP_RAILP ? F("P+") : F("P-"));
  Serial.print('"');
}
int8_t parseTp(const char *s) {
  if (!s || !*s) return -1;
  if ((s[0] == 'P' || s[0] == 'p') && s[1] == '+') return TP_RAILP;
  if ((s[0] == 'P' || s[0] == 'p') && s[1] == '-') return TP_RAILN;
  if (s[0] >= '1' && s[0] <= '8' && (s[1] == 'L' || s[1] == 'l') && !s[2]) return s[0] - '1';
  if (s[0] >= '1' && s[0] <= '8' && (s[1] == 'R' || s[1] == 'r') && !s[2]) return 8 + s[0] - '1';
  return -1;
}
void err(const __FlashStringHelper *msg) { Serial.print(F("{\"error\":\"")); Serial.print(msg); Serial.println(F("\"}")); }

// ------------------------------------------------------------------ routing helpers
// "Source" end of a test: strips go on TP1 (mux 1), rails drive through 220R.
// "Sink" end: strips go on TP2 (mux 2).
void sinkLow(uint8_t b) { if (b < N_STRIP) { muxTo(1, b); tpDrive(1, DIR_LO); } else railDrive(b, DIR_LO); }

void discharge(uint8_t a, uint8_t b, uint16_t ms) {
  if (a < N_STRIP) { muxTo(0, a); tpDrive(0, DIR_LO); } else railDrive(a, DIR_LO);
  if (b < N_STRIP) { muxTo(1, b); tpDrive(1, DIR_LO); } else railDrive(b, DIR_LO);
  delay(ms);
  drivesOff();
}

float kelvin(uint8_t s) {                                // node voltage of strip s through mux 3, no current
  muxTo(2, s);
  delayMicroseconds(200);
  float v = tpMv(2);
  muxOff(2);
  return v;
}

// ------------------------------------------------------------------ measurement (EDIT mode only)
Meas measure(uint8_t a, uint8_t b, bool hi) {
  Meas m = {0, 0, false, false};
  bool aS = a < N_STRIP, bS = b < N_STRIP;
  if (!aS && !bS) return m;
  const float lsb3 = 3.0 * vcc / 1023.0;
  float i_mA, v;
  if (aS) {
    muxTo(0, a);
    sinkLow(b);
    uint8_t pa = TPA[0];
    analogRead(pa);
    tpDrive(0, hi ? HI_470K : HI_680);
    analogRead(pa);
    float early = analogRead(pa) * vcc / 1023.0;
    delay(hi ? 3 : 1);
    float va1 = tpMv(0);
    delay(hi ? 4 : 6);
    float va = tpMv(0);
    m.chg = (va - va1) > lsb3 || (hi && (va - early) > 0.3 * vcc);
    float rsrc = hi ? R_HI : (R_LO + R_PIN_H);
    i_mA = (vcc - va) / rsrc;
    float nb_rail = i_mA * (R_RAIL + R_PIN_L);           // a rail sink sits this far above 0 V
    if (!hi) {
      float na = kelvin(a);
      float nb = bS ? kelvin(b) : nb_rail;
      v = (na - nb) - i_mA * (bS ? 2 : 1) * R_PROT;
    } else {
      float vb = bS ? tpMv(1) : nb_rail;
      v = (va - vb) - i_mA * (bS ? 2 : 1) * (R_PROT + R_ON);
    }
  } else {                                               // a = rail driven high, b = strip pulled low on TP1
    muxTo(0, b);
    uint8_t pb = TPA[0];
    tpDrive(0, hi ? LO_470K : LO_680);
    analogRead(pb);
    railDrive(a, DIR_HI);
    analogRead(pb);
    float early = analogRead(pb) * vcc / 1023.0;
    delay(hi ? 3 : 1);
    float vb1 = tpMv(0);
    delay(hi ? 4 : 6);
    float vb = tpMv(0);
    m.chg = (vb1 - vb) > lsb3 || (hi && (early - vb) > 0.3 * vcc);
    float rsnk = hi ? R_HI : (R_LO + R_PIN_L);
    i_mA = vb / rsnk;
    float nb = hi ? vb + i_mA * R_ON : kelvin(b);
    v = (vcc - i_mA * (R_RAIL + R_PIN_H)) - nb - i_mA * R_PROT;
  }
  drivesOff();
  if (i_mA < 0) i_mA = 0;
  m.i_uA = i_mA * 1000.0; m.v_mV = v; m.ok = true;
  return m;
}

// Time a capacitor charging to 63 %. nF, 0 if too small to resolve, -1 if not a capacitor.
float capMeasure(uint8_t a, uint8_t b, bool hi) {
  if (a >= N_STRIP) { uint8_t t = a; a = b; b = t; }
  if (a >= N_STRIP) return -1;
  bool bS = b < N_STRIP;
  discharge(a, b, hi ? 40 : 400);
  float rsrc = hi ? R_HI : (R_LO + R_PIN_H);
  float rser = bS ? (2 * (R_PROT + R_ON) + R_PIN_L) : (R_PROT + R_ON + R_RAIL + R_PIN_L);
  uint32_t timeout = hi ? 600000UL : 2500000UL;
  muxTo(0, a);
  sinkLow(b);
  uint8_t pa = TPA[0];
  analogRead(pa);
  uint32_t t0 = micros(), t = 0;
  tpDrive(0, hi ? HI_470K : HI_680);
  bool hit = false;
  while ((t = micros() - t0) < timeout) {
    float va = analogRead(pa) * vcc / 1023.0;
    float i_mA = (vcc - va) / rsrc;
    if (va - i_mA * rser >= 0.632 * vcc) { hit = true; break; }
  }
  t = micros() - t0;
  drivesOff();
  uint32_t dis = 20 + t / 250; if (dis > 2000) dis = 2000;
  discharge(a, b, (uint16_t)dis);
  if (!hit) return -1;
  if (t < (hi ? 400UL : 600UL)) return 0;
  return (float)t / (rsrc + rser) * 1000.0;
}

char biasOf(uint8_t s) {
  muxTo(0, s);
  tpDrive(0, HI_470K); delay(5); float vh = tpMv(0);
  tpDrive(0, LO_470K); delay(5); float vl = tpMv(0);
  tpDrive(0, HIZ);
  if (vl > 0.15 * vcc) return 'h';
  if (vh < 0.85 * vcc) return 'l';
  return 'f';
}

// Fast screen: does anything conduct or hold charge between a and b, in this direction?
bool quickDir(uint8_t a, uint8_t b) {
  bool hit;
  if (a < N_STRIP) {
    muxTo(0, a);
    sinkLow(b);
    analogRead(TPA[0]);
    tpDrive(0, HI_470K);
    analogRead(TPA[0]);
    float early = analogRead(TPA[0]) * vcc / 1023.0;
    delay(1);
    float v = tpMv(0, 2);
    hit = v < 0.97 * vcc || (v - early) > 0.3 * vcc;
  } else {
    muxTo(0, b);
    tpDrive(0, LO_470K);
    analogRead(TPA[0]);
    railDrive(a, DIR_HI);
    analogRead(TPA[0]);
    float early = analogRead(TPA[0]) * vcc / 1023.0;
    delay(1);
    float v = tpMv(0, 2);
    hit = v > 0.03 * vcc || (early - v) > 0.3 * vcc;
  }
  drivesOff();
  return hit;
}
bool quickPair(uint8_t a, uint8_t b) {
  bool h = quickDir(a, b) || quickDir(b, a);
  discharge(a, b, 1);
  return h;
}

void printMeas(const Meas &m, char rng) {
  Serial.print(F("{\"i\":")); Serial.print(m.i_uA, rng == 'h' ? 3 : 0);
  Serial.print(F(",\"v\":")); Serial.print(m.v_mV, 0);
  Serial.print(F(",\"g\":\"")); Serial.print(rng); Serial.print(F("\"}"));
}

void doPair(uint8_t a, uint8_t b, bool always) {
  if (a >= N_STRIP && b >= N_STRIP) { if (always) err(F("rail_to_rail_not_measurable")); return; }
  discharge(a, b, 3);
  Meas f = measure(a, b, false); discharge(a, b, 2);
  Meas r = measure(b, a, false); discharge(a, b, 2);
  bool fc = f.i_uA > LO_MIN_UA, rc = r.i_uA > LO_MIN_UA;
  char fg = 'l', rg = 'l';
  float c_nf = -1;
  if ((fc && f.chg) || (rc && r.chg)) {
    c_nf = capMeasure(a, b, false);
  } else {
    if (!fc) { f = measure(a, b, true); fg = 'h'; discharge(a, b, 2); }
    if (!rc) { r = measure(b, a, true); rg = 'h'; discharge(a, b, 2); }
    if (!fc && !rc && (f.chg || r.chg)) c_nf = capMeasure(a, b, true);
  }
  muxAllOff();
  bool any = fc || rc || (fg == 'h' && f.i_uA >= HI_MIN_UA) || (rg == 'h' && r.i_uA >= HI_MIN_UA) || c_nf > 0;
  if (!any && !always) return;
  Serial.print(F("{\"a\":")); printTp(a); Serial.print(F(",\"b\":")); printTp(b);
  Serial.print(F(",\"f\":")); printMeas(f, fg);
  Serial.print(F(",\"r\":")); printMeas(r, rg);
  if (c_nf > 0) { Serial.print(F(",\"c_nf\":")); Serial.print(c_nf, 1); }
  Serial.println('}');
}

bool railShort() {
  drivesOff();
  railDrive(TP_RAILN, DIR_LO);
  outPin(PIN_RAILP_WEAK, HIGH);
  hwComparator(true);
  bool below = true;
  uint32_t t0 = millis();
  while (millis() - t0 < 1500) {
    if (!hwRailBelow1V1()) { below = false; break; }
    delay(2);
  }
  hwComparator(false);
  hiZ(PIN_RAILP_WEAK);
  railDrive(TP_RAILN, HIZ);
  discharge(TP_RAILP, TP_RAILN, 60);
  return below;
}

// ------------------------------------------------------------------ modes
void leds() {
  digitalWrite(PIN_LED_G, mode == MODE_EDIT && !tripped ? HIGH : LOW);
  digitalWrite(PIN_LED_R, mode == MODE_LIVE ? HIGH : LOW);
}
void dutHold(bool hold) { if (hold) outPin(PIN_DUT_RST, LOW); else hiZ(PIN_DUT_RST); dutHeld = hold; }
void enterEdit(bool announce) {
  relayWrite(PIN_RELAY_P, false); delay(15);
  relayWrite(PIN_RELAY_N, false); delay(15);
  if (autoHoldDut) dutHold(true);
  mode = MODE_EDIT;
  discharge(TP_RAILP, TP_RAILN, 120);
  allHiZ();
  leds();
  if (announce) Serial.println(F("{\"event\":\"mode\",\"mode\":\"edit\"}"));
}
uint8_t enterLive(bool force) {
  allHiZ();
  if (!force && railShort()) return 1;
  allHiZ();
  tripped = false;
  relayWrite(PIN_RELAY_N, true); delay(20);
  relayWrite(PIN_RELAY_P, true);
  mode = MODE_LIVE;
  delay(40);
  if (inaCurrent_mA() > limit_mA) { tripped = true; enterEdit(false); leds(); return 2; }
  dutHold(false);
  leds();
  return 0;
}
void reportLive(uint8_t rc) {
  if (rc == 1) err(F("rail_short"));
  else if (rc == 2) err(F("over_current"));
  else { Serial.print(F("{\"mode\":\"live\",\"ma\":")); Serial.print(inaCurrent_mA(), 1); Serial.println('}'); }
}

// ------------------------------------------------------------------ commands
void cmdStatus() {
  vcc = readVcc();
  Serial.print(F("{\"mode\":\"")); Serial.print(mode == MODE_EDIT ? F("edit") : F("live"));
  Serial.print(F("\",\"vcc_mv\":")); Serial.print(vcc, 0);
  Serial.print(F(",\"ref\":")); Serial.print(refOk ? F("true") : F("false"));
  Serial.print(F(",\"rail_mv\":")); Serial.print(inaBus_mV(), 0);
  Serial.print(F(",\"ma\":")); Serial.print(inaCurrent_mA(), 1);
  Serial.print(F(",\"limit_ma\":")); Serial.print(limit_mA);
  Serial.print(F(",\"trip\":")); Serial.print(tripped ? F("true") : F("false"));
  Serial.print(F(",\"dut\":\"")); Serial.print(dutHeld ? F("held") : F("run"));
  Serial.print(F("\",\"ina\":")); Serial.print(inaOk ? F("true") : F("false"));
  Serial.println('}');
}

void cmdScan() {
  if (mode != MODE_EDIT) { err(F("scan_needs_edit_mode")); return; }
  uint32_t t0 = millis();
  vcc = readVcc();
  allHiZ();
  char bias[N_STRIP + 1];
  for (uint8_t s = 0; s < N_STRIP; s++) bias[s] = biasOf(s);
  bias[N_STRIP] = 0;
  muxAllOff();
  Serial.print(F("{\"scan\":\"start\",\"vcc_mv\":")); Serial.print(vcc, 0);
  Serial.print(F(",\"bias\":\"")); Serial.print(bias); Serial.println(F("\"}"));
  uint16_t checked = 0, hits = 0;
  for (uint8_t a = 0; a < N_TP; a++) {
    if (a < N_STRIP && bias[a] != 'f') continue;          // never drive against something external
    for (uint8_t b = a + 1; b < N_TP; b++) {
      if (b < N_STRIP && bias[b] != 'f') continue;
      if (a >= N_STRIP && b >= N_STRIP) continue;
      checked++;
      if (quickPair(a, b)) { hits++; doPair(a, b, false); }
    }
  }
  muxAllOff();
  bool rs = railShort();
  allHiZ();
  Serial.print(F("{\"done\":\"scan\",\"rail_short\":")); Serial.print(rs ? F("true") : F("false"));
  Serial.print(F(",\"pairs\":")); Serial.print(checked);
  Serial.print(F(",\"hits\":")); Serial.print(hits);
  Serial.print(F(",\"ms\":")); Serial.print(millis() - t0); Serial.println('}');
}

void cmdVolts() {
  vcc = readVcc();
  drivesOff();
  Serial.print(F("{\"mode\":\"")); Serial.print(mode == MODE_EDIT ? F("edit") : F("live"));
  Serial.print(F("\",\"vcc_mv\":")); Serial.print(vcc, 0);
  Serial.print(F(",\"mv\":["));
  for (uint8_t s = 0; s < N_STRIP; s++) {
    muxTo(0, s);
    delayMicroseconds(300);
    if (s) Serial.print(',');
    Serial.print(tpMv(0, 8), 0);
  }
  muxAllOff();
  Serial.print(F("],\"rail_mv\":")); Serial.print(inaBus_mV(), 0);
  Serial.print(F(",\"ma\":")); Serial.print(inaCurrent_mA(), 1);
  Serial.println('}');
}

uint8_t capBuf[2048];
void cmdCapture(int8_t s0, int8_t s1, int8_t s2, uint16_t n, uint16_t us) {
  if (n == 0 || n > sizeof(capBuf)) n = sizeof(capBuf);
  drivesOff();
  int8_t s[3] = {s0, s1, s2};
  for (uint8_t k = 0; k < 3; k++) { if (s[k] >= 0 && s[k] < N_STRIP) muxTo(k, s[k]); else muxOff(k); }
  delayMicroseconds(50);
  for (uint16_t k = 0; k < n; k++) { capBuf[k] = hwLogicSample(); if (us) delayMicroseconds(us); }
  muxAllOff();
  Serial.print(F("{\"capture\":\""));
  for (uint16_t k = 0; k < n; k++) Serial.print(capBuf[k], HEX);
  Serial.print(F("\",\"n\":")); Serial.print(n); Serial.print(F(",\"us\":")); Serial.print(us);
  Serial.print(F(",\"bits\":["));
  for (uint8_t k = 0; k < 3; k++) { if (k) Serial.print(','); if (s[k] >= 0 && s[k] < N_STRIP) printTp(s[k]); else Serial.print(F("null")); }
  Serial.println(F("]}"));
}

void cmdHfe(uint8_t c, uint8_t b, uint8_t e, bool pnp) {
  if (mode != MODE_EDIT) { err(F("needs_edit_mode")); return; }
  if (c >= N_STRIP || b >= N_STRIP || e >= N_STRIP) { err(F("hfe_needs_three_strips")); return; }
  vcc = readVcc();
  allHiZ();
  muxTo(0, c); muxTo(1, b); muxTo(2, e);
  float ic0, ic, ib;
  if (!pnp) {
    tpDrive(2, DIR_LO); tpDrive(0, HI_680); tpDrive(1, LO_470K); delay(10);
    ic0 = (vcc - tpMv(0)) / (R_LO + R_PIN_H);
    tpDrive(1, HI_470K); delay(10);
    ic = (vcc - tpMv(0)) / (R_LO + R_PIN_H);
    ib = (vcc - tpMv(1)) / R_HI;
  } else {
    tpDrive(2, DIR_HI); tpDrive(0, LO_680); tpDrive(1, HI_470K); delay(10);
    ic0 = tpMv(0) / (R_LO + R_PIN_L);
    tpDrive(1, LO_470K); delay(10);
    ic = tpMv(0) / (R_LO + R_PIN_L);
    ib = tpMv(1) / R_HI;
  }
  allHiZ();
  float hfe = ib > 0.0002 ? (ic - ic0) / ib : 0;
  Serial.print(F("{\"hfe\":")); Serial.print(hfe, 0);
  Serial.print(F(",\"ic_ua\":")); Serial.print(ic * 1000.0, 0);
  Serial.print(F(",\"ib_ua\":")); Serial.print(ib * 1000.0, 2);
  Serial.print(F(",\"leak_ua\":")); Serial.print(ic0 * 1000.0, 0);
  Serial.print(F(",\"type\":\"")); Serial.print(pnp ? F("pnp") : F("npn")); Serial.println(F("\"}"));
}

// Path resistance between mux m1 and mux m2 through strip s's node: Ron(m1) + Ron(m2), or -1 if open.
float muxPath(uint8_t m1, uint8_t m2, uint8_t s) {
  allHiZ();
  muxTo(m1, s); muxTo(m2, s);
  tpDrive(m2, DIR_LO); tpDrive(m1, HI_680);
  delay(1);
  float v = tpMv(m1);
  allHiZ();
  if (v > 0.5 * vcc) return -1;
  float i = (vcc - v) / (R_LO + R_PIN_H);
  float r = v / i - R_PIN_L;
  return r < 0 ? 0 : r;
}

// Wiring self-test: the tester core, the LM4040, and every mux channel's link to its strip node.
// It cannot see the strip side of the 330R (sense lead): a break there reads as an empty strip.
void cmdSelfTest() {
  if (mode != MODE_EDIT) { err(F("needs_edit_mode")); return; }
  vcc = readVcc();
  allHiZ();
  const uint16_t LO = 102, HI = 921;
  uint8_t bad = 0;
  Serial.print(F("{\"selftest\":{\"core\":["));
  for (uint8_t k = 0; k < 3; k++) {
    bool ok680 = true, ok470 = true;
    tpDrive(k, HI_680); delay(2); if (adcAvg(TPA[k], 2) < HI) ok680 = false;
    tpDrive(k, LO_680); delay(2); if (adcAvg(TPA[k], 2) > LO) ok680 = false;
    tpDrive(k, HIZ);
    tpDrive(k, HI_470K); delay(8); if (adcAvg(TPA[k], 2) < HI) ok470 = false;
    tpDrive(k, HIZ);
    tpDrive(k, HI_680); delay(2); tpDrive(k, HIZ);
    tpDrive(k, LO_470K); delay(8); if (adcAvg(TPA[k], 2) > LO) ok470 = false;
    tpDrive(k, DIR_LO); delay(1); tpDrive(k, HIZ);
    if (k) Serial.print(',');
    Serial.print(F("{\"tp\":")); Serial.print(k + 1);
    Serial.print(F(",\"r680\":")); Serial.print(ok680 ? F("true") : F("false"));
    Serial.print(F(",\"r470\":")); Serial.print(ok470 ? F("true") : F("false"));
    Serial.print('}');
    if (!ok680 || !ok470) bad++;
  }
  Serial.print(F("],\"ref\":")); Serial.print(refOk ? F("true") : F("false"));
  Serial.print(F(",\"vcc_mv\":")); Serial.print(vcc, 0);
  if (!refOk) bad++;
  Serial.print(F(",\"strips\":["));
  for (uint8_t s = 0; s < N_STRIP; s++) {
    float p12 = muxPath(0, 1, s), p13 = muxPath(0, 2, s), p23 = muxPath(1, 2, s);
    if (s) Serial.print(',');
    Serial.print(F("{\"tp\":")); printTp(s);
    Serial.print(F(",\"m12\":")); Serial.print(p12, 0);
    Serial.print(F(",\"m13\":")); Serial.print(p13, 0);
    Serial.print(F(",\"m23\":")); Serial.print(p23, 0);
    Serial.print('}');
    if (p12 < 0 || p13 < 0 || p23 < 0) bad++;
  }
  allHiZ();
  Serial.print(F("]},\"bad\":")); Serial.print(bad); Serial.println('}');
}

static void upper(char *s) { for (; *s; s++) if (*s >= 'a' && *s <= 'z') *s -= 32; }

void handle(char *s) {
  char *tok[7]; uint8_t n = 0;
  for (char *p = strtok(s, " \t"); p && n < 7; p = strtok(NULL, " \t")) tok[n++] = p;
  if (!n) return;
  upper(tok[0]);
  if (!strcmp(tok[0], "ID")) {
    Serial.println(F("{\"id\":\"sensing-breadboard\",\"build\":\"mux\",\"fw\":\"" FW_VERSION "\",\"strips\":16,"
                     "\"tp\":[\"1L\",\"2L\",\"3L\",\"4L\",\"5L\",\"6L\",\"7L\",\"8L\",\"1R\",\"2R\",\"3R\",\"4R\",\"5R\",\"6R\",\"7R\",\"8R\",\"P+\",\"P-\"]}"));
  } else if (!strcmp(tok[0], "STATUS")) {
    cmdStatus();
  } else if (!strcmp(tok[0], "MODE") && n >= 2) {
    upper(tok[1]);
    if (!strcmp(tok[1], "EDIT")) { enterEdit(false); Serial.println(F("{\"mode\":\"edit\"}")); }
    else if (!strcmp(tok[1], "LIVE")) {
      bool force = false;
      if (n >= 3) { upper(tok[2]); force = !strcmp(tok[2], "FORCE"); }
      reportLive(enterLive(force));
    } else err(F("mode_edit_or_live"));
  } else if (!strcmp(tok[0], "SCAN")) {
    cmdScan();
  } else if (!strcmp(tok[0], "SELFTEST")) {
    cmdSelfTest();
  } else if (!strcmp(tok[0], "PAIR") && n >= 3) {
    int8_t a = parseTp(tok[1]), b = parseTp(tok[2]);
    if (mode != MODE_EDIT) err(F("needs_edit_mode"));
    else if (a < 0 || b < 0 || a == b) err(F("bad_test_point"));
    else { vcc = readVcc(); allHiZ(); doPair(a, b, true); allHiZ(); }
  } else if (!strcmp(tok[0], "VOLTS")) {
    cmdVolts();
  } else if (!strcmp(tok[0], "CAPTURE") && n >= 2) {          // CAPTURE s1 [s2 [s3]] [n] [us]; '-' skips a mux
    int8_t s[3] = {-1, -1, -1}; uint8_t i = 1, k = 0;
    while (i < n && k < 3 && (parseTp(tok[i]) >= 0 || tok[i][0] == '-')) { s[k++] = tok[i][0] == '-' ? -1 : parseTp(tok[i]); i++; }
    uint16_t cnt = i < n ? atoi(tok[i++]) : 256, us = i < n ? atoi(tok[i]) : 100;
    cmdCapture(s[0], s[1], s[2], cnt, us);
  } else if (!strcmp(tok[0], "HFE") && n >= 4) {
    int8_t c = parseTp(tok[1]), b = parseTp(tok[2]), e = parseTp(tok[3]);
    bool pnp = false;
    if (n >= 5) { upper(tok[4]); pnp = !strcmp(tok[4], "PNP"); }
    if (c < 0 || b < 0 || e < 0) err(F("bad_test_point")); else cmdHfe(c, b, e, pnp);
  } else if (!strcmp(tok[0], "DUT") && n >= 2) {
    upper(tok[1]);
    if (!strcmp(tok[1], "HOLD")) dutHold(true);
    else if (!strcmp(tok[1], "RELEASE")) dutHold(false);
    else if (!strcmp(tok[1], "PULSE")) { dutHold(true); delay(50); dutHold(false); }
    else if (!strcmp(tok[1], "AUTO")) autoHoldDut = true;
    else if (!strcmp(tok[1], "MANUAL")) autoHoldDut = false;
    Serial.print(F("{\"dut\":\"")); Serial.print(dutHeld ? F("held") : F("run")); Serial.println(F("\"}"));
  } else if (!strcmp(tok[0], "LIMIT") && n >= 2) {
    int v = atoi(tok[1]); if (v >= 20 && v <= 450) limit_mA = v;
    Serial.print(F("{\"limit_ma\":")); Serial.print(limit_mA); Serial.println('}');
  } else if (!strcmp(tok[0], "BUTTON") && n >= 2) {
    upper(tok[1]); btnLocal = !strcmp(tok[1], "LOCAL");
    Serial.print(F("{\"button\":\"")); Serial.print(btnLocal ? F("local") : F("host")); Serial.println(F("\"}"));
  } else {
    err(F("unknown_command"));
  }
}

// ------------------------------------------------------------------ setup / loop
void setup() {
  relayWrite(PIN_RELAY_P, false);                         // rails cut first
  relayWrite(PIN_RELAY_N, false);
  for (uint8_t m = 0; m < 3; m++) {                       // muxes disabled before anything else is driven
    outPin(MUX_EN[m], HIGH);
    for (uint8_t b = 0; b < 4; b++) outPin(MUX_S0[m] + b, LOW);
  }
  pinMode(PIN_LED_G, OUTPUT); pinMode(PIN_LED_R, OUTPUT);
  pinMode(PIN_BTN, INPUT_PULLUP);
  allHiZ();
  Serial.begin(115200);
  Wire.begin();
#if defined(WIRE_HAS_TIMEOUT)
  Wire.setWireTimeout(3000, true);
#endif
  inaBegin();
  vcc = readVcc();
  enterEdit(false);
  Serial.println(F("{\"event\":\"boot\",\"fw\":\"" FW_VERSION "\"}"));
}

void loop() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n' || ch == '\r') { line[lineLen] = 0; if (lineLen) handle(line); lineLen = 0; }
    else if (lineLen < sizeof(line) - 1) line[lineLen++] = ch;
  }
  static uint8_t btnLast = HIGH; static uint32_t btnT = 0;
  uint8_t bnow = digitalRead(PIN_BTN);
  if (bnow != btnLast && millis() - btnT > 40) {
    btnT = millis(); btnLast = bnow;
    if (bnow == LOW) {
      Serial.println(F("{\"event\":\"button\"}"));
      if (btnLocal) {
        if (mode == MODE_LIVE) enterEdit(true);
        else {
          uint8_t rc = enterLive(false);
          if (rc == 0) Serial.println(F("{\"event\":\"mode\",\"mode\":\"live\"}"));
          else { Serial.print(F("{\"event\":\"refused\",\"why\":\"")); Serial.print(rc == 1 ? F("rail_short") : F("over_current")); Serial.println(F("\"}")); }
        }
      }
    }
  }
  static uint32_t monT = 0; static uint8_t over = 0;
  if (mode == MODE_LIVE && millis() - monT >= 4) {
    monT = millis();
    float ma = inaCurrent_mA();
    over = (ma > limit_mA) ? over + 1 : 0;
    if (over >= 2) {
      tripped = true; over = 0;
      enterEdit(false);
      Serial.print(F("{\"event\":\"trip\",\"ma\":")); Serial.print(ma, 0); Serial.println('}');
    }
  }
  if (tripped) digitalWrite(PIN_LED_R, (millis() / 250) & 1);
}
