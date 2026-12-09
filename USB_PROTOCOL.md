# bdpressureE USB register protocol v1

**Experimental; not hardware-qualified.** ASCII hex, 38400 baud 8N1, no flow
control, factory CH340E UART connection. New frames coexist with legacy `e;`,
`N;`, `d;`, etc. Only one host may own serial connection. Physical Z signal is
independent of USB protocol.

## Frames

Request (terminated by semicolon, optional newline):

```
@IIII O AA LL [DATA] * CCCC ;
```

Spaces above are explanatory; transmit NONE. `IIII` is 16-bit request ID,
`O` is literal `R`, `W`, or `V`; `AA` is 8-bit register address; `LL` is byte
count; DATA is exactly two uppercase hex characters per byte. CRC16-CCITT-FALSE
(poly 0x1021, init 0xffff, non-reflected, xorout 0), over ASCII body BETWEEN
`@` and `*`. CRC known vector `123456789` -> `29B1`.

- R: LL=01..20 hex, no request DATA, reads <=32 bytes.
- W: LL=01, one DATA byte; whitelist below. No multi-register writes.
- V: AA=00, LL=00, no DATA; returns ASCII build ID `bdp-usb-1.0.0`.

Reply (newline terminated):

```
@IIII SS LL QQQQQQQQ TTTTTTTT [DATA] * CCCC\n
```

Again no spaces. SS=status byte; Q=ADC sample sequence uint32; T=timestamp of
that sample, HAL milliseconds uint32. CRC covers reply body between @ and *.
Payload data retains register byte order (little endian for multi-byte data).
Header counters are numeric hex, most significant digit first. Maximum reply
95 bytes. IDs echo request; they identify transactions, not authentication.

Status: 00 OK; 01 invalid shape/range/value; 02 write forbidden; 03 wrong
mode/busy; 04 insufficient sample history; 05 version handshake required after
boot/reset. Malformed/CRC-invalid/overflowed requests are silently discarded
(no trustworthy ID). Host timeout: no automatic write retry, because execution
may have occurred before acknowledgement was lost.

After any MCU reset, framed R/W are rejected with 05 until V handshake. This
is deliberately not automatically repaired while guard armed. Reconnect via
Klipper restart after inspection. Legacy commands and physical I2C remain
compatible, but do not operate two simultaneous controllers.

## Register map

0..71 keep upstream byte layout. Read access only for metadata/results.

| Address decimal | Read meaning |
|---|---|
| 0..15 | upstream family string |
| 16..47 | PA result string, up to 31 chars + NUL |
| 48 | ADC/probe mode: 2 probe, 7 PA |
| 49 | legacy raw stream enabled |
| 50 | probe/load-check threshold |
| 51 | baseline range diagnostic |
| 52 | baseline reset/auto-baseline control state |
| 53 | raw polarity control |
| 54..55 | extension marker BD 02 |
| 56 | check control |
| 57 | check state: bit0 running, bit1 above threshold |
| 58..59 | check peak magnitude uint16 |
| 60..61 | total above-threshold ms uint16, saturated |
| 62..63 | longest above-threshold ms uint16, saturated |
| 64..65 | four-sample average minus baseline, int16 |
| 66 | reset-cause bits (upstream definition) |
| 67 | I2C recovery count |
| 68..69 | I2C errors uint16 |
| 70..71 | uptime seconds uint16, saturated |
| 72..75 | ADC sample sequence uint32 |
| 76..79 | latest sample timestamp ms uint32 |
| 80..83 | scaled raw int32, NOT calibrated force |
| 84..87 | PA result sequence uint32 |
| 88..103 | build ID, NUL padded to 16 bytes |
| 104..105 | UART framing/noise/overrun/ring errors uint16, saturated |
| 106..107 | discarded TX message count uint16, saturated |

Metadata 72..107 is exposed through USB bridge only, not appended to legacy
physical-I2C table. Firmware 1.0 ends at address 107; firmware 1.1 adds the
candidate window at 108..139 described below. Reads are bounded
snapshots generated in main loop. PA driver uses sequence/result/sequence to
reject a result replaced between serial reads; it still cannot establish an
exact waveform-to-candidate association without future per-candidate gating.

Allowed W addresses/values:
- 48: 2 or 7, denied during active check.
- 49: 0 or 1 (raw text cap 50 Hz).
- 50: 1..255, denied during active check.
- 52: 1 only, free baseline reset in probe mode, sufficient history, no check.
- 53: 0 or 1, denied during active check.
- 56: 0 stop / 1 start, probe mode only; start needs >=256 samples and refuses
  already-running check. Sensor applies START/STOP before ACK.

Firmware parser is bounded; UART IRQ only moves ring bytes. Priority replies
reserve 96 TX bytes; raw/log messages can be dropped rather than delaying ADC.
CRC detects typical corruption, not malicious senders. Legacy unchecksummed
commands remain available for backward compatibility. No new firmware flashing,
option-byte programming or arbitrary memory-write command is implemented.

## Firmware 1.1 candidate windows

Registers 108..139 form one 32-byte read-only result snapshot:
`id:uint16, state:uint8, events:uint8, tick:uint32, res/lk/rk/Hk/Ha:int32[5],
sample_sequence:uint32` (little endian).

Write pending ID low/high bytes to 108/109, then write 110=1 to open/reset a
window in PA mode. Write 110=2 to close, or 110=0 to abort. State is 0 idle,
1 collecting, 2 closed. Opening clears detector history and baseline state.
ID writes/open are denied while collecting. Changing to probe mode aborts it.
Only a closed window with matching ID and exactly one event is accepted.
First event is retained, further events counted as ambiguity. Registers 0..71
and physical I2C remain unchanged. Build ID for this implementation is
`bdp-usb-1.1.0`; UART framing is still protocol v1.

## Host safety behavior

`usb_protocol: 1` is explicit opt-in; default remains legacy USB. New transport
has one serial reader and reactor mutex; no competing raw-stream thread.
CRC/ID/size are validated. Guard checks ADC counter and timestamp progress,
and stop mode shuts down on configurable consecutive read/freshness errors
(default 1). Log mode reports errors without shutdown. Sensor reset forces
handshake error; host does not silently reconnect inside an armed phase.

Poll interval is additional to serial request/reply time; no hard real-time
latency guarantee. Fresh counters do not prove analog circuitry is healthy.
An electrically frozen ADC producing plausible repeated samples still needs
separate analog-health detection. I2C fallback remains available, but is not
used or wired by USB configuration.
