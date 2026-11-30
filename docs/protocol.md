# Serial protocol

One protocol is shared by the firmware (`firmware/CO2Response/`), the monitor app's parser
(`co2response/protocol.py`), its simulator (`co2response/sim/`) and the Python acquisition
package (`python/co2r/protocol.py`), which also produces it for other DAQs (NI, LabJack) and is
what `bridge/serial_ws_bridge.py` runs. Change it here first.

`docs/protocol-fixtures.json` holds shared test vectors. The monitor app (`tests/test_protocol.py`),
the firmware's formatter (`firmware/test/test_line_format.cpp`) and the Python acquisition package
(`python/tests/test_protocol.py`) are all tested against them, so their lines stay byte-identical.
Numbers are formatted with 4 decimals, rounding halves away from zero (as the firmware's `lroundf`
does; Python's own formatting would round halves to even, so both Python packages use their own
`to_fixed`).

## Transport

- USB serial, 8N1, **115200 baud** by default (`BAUD_RATE` in `firmware/CO2Response/config.h`).
- ASCII text, one message per line, terminated by `\n` (a preceding `\r` is ignored).
- The ADC board sends **volts**. Every conversion to engineering units happens in the monitor app,
  so recalibrating never requires reflashing.
- The Uno R4 board with digital sensors (`firmware/CO2ResponseR4/`) sends **% CO2 and L/min**,
  as its sensors report them, and says `UNITS,1` in its info line. See
  [The Uno R4 board](#the-uno-r4-board-digital-sensors) below.

## Device → host

| Prefix | Meaning | Example |
| --- | --- | --- |
| `D` | Data: one sample of every channel | `D,1042,10420,2.6316,2.5000,2.5000*5C` |
| `I` | Info, sent at boot and in reply to `INFO` | `I,FW,1.2.0,ADC,ADS1115,CH,3,RATE,100,BAUD,115200,ADDR,0x48,FSR,6.144,WD,3000,VALVE,1` |
| `E` | Error | `E,ADC_NOT_FOUND` |
| `A` | Acknowledgement of a command | `A,RATE,100` |

### Data line

```
D,<seq>,<t_ms>,<v0>,<v1>,<v2>*<checksum>
```

Firmware built with `SPO2_CHANNEL 1` sends a fourth voltage, `<v3>` (a pulse oximeter's analog
output on A3), and says `CH,4` in its info line. The host reads as many voltages as the line has.

| Field | Type | Notes |
| --- | --- | --- |
| `seq` | 0–65535 | Increments by 1 per **scheduled** sample slot and wraps to 0. A skipped slot still advances `seq`, so the host can count dropped samples from gaps. |
| `t_ms` | uint32 | Device `millis()` at the sample. Processing uses this clock for integration (`dt`). |
| `v0…vN` | decimal volts | 4 decimals. CH0 = CO2, CH1 = flow sensor, CH2 = pneumotach transducer. Extra channels are allowed and ignored by the app. |
| `checksum` | 2 hex digits | XOR of every byte **after** the leading `D` and **before** `*` (so it starts with the first comma). Upper or lower case is accepted. |

The host discards a data line, and counts it as a checksum failure, if the checksum is missing or
wrong, or if any field fails to parse.

### Checksum example

For `D,1,10,1.0000,2.0000,3.0000*XX` the checksum covers `,1,10,1.0000,2.0000,3.0000`.

### Info line

`I,` followed by key/value pairs: `FW` firmware version, `ADC` converter type, `CH` channel count,
`RATE` samples per second per channel, and optionally `BAUD`, `ADDR` (the ADC's I2C address),
`FSR` (the ADC's full-scale input range in volts, set by the PGA gain), `WD` (the host
watchdog's timeout in ms; its presence tells the host to send heartbeats, see below) and
`VALVE,1` (the board has a valve output, see below).

When the ADC does not answer, the firmware also sends an I2C scan, `I,I2C_SCAN,<addresses>`, with
the addresses that did answer separated by spaces (or `none`). The app shows it in
Diagnostics and in the hardware check. An ADS1115 answers at 0x48 (ADDR to GND), 0x49 (VDD),
0x4A (SDA) or 0x4B (SCL).

### Errors

| Code | Meaning |
| --- | --- |
| `ADC_NOT_FOUND[,reason]` | The ADC did not answer on I2C (or, from the Python package, the DAQ could not be opened; the reason follows the code). The device sends this once a second (with an `I2C_SCAN` every 5 s), keeps retrying, and does not stream until the ADC answers. |
| `BAD_RATE` | `RATE` was outside the supported range (1–200 Hz). |
| `UNKNOWN_CMD` | The command was not recognized. |
| `OVERRUN` | Sampling fell behind schedule; slots were skipped (also visible as `seq` gaps). |
| `HOST_LOST` | The host's heartbeat stopped (see below). Sent once a second while the buzzer sounds. |

## Host → device

Plain text commands, one per line, case-insensitive.

| Command | Reply | Effect |
| --- | --- | --- |
| `INFO` | `I,…` | Report firmware, ADC, channels and rate. |
| `START` | `A,START` | Start streaming data lines. |
| `STOP` | `A,STOP` | Stop streaming. |
| `RATE <hz>` | `A,RATE,<hz>` or `E,BAD_RATE` | Set samples per second per channel (1–200). |
| `HB` | none | Heartbeat: the host is alive. Arms the watchdog on first use. |
| `HB OFF` | `A,HB,OFF` | The host is disconnecting on purpose: disarm the watchdog. |
| `VALVE 1` | `A,VALVE,1` (or `A,VALVE,0` if the heartbeat is lost) | Valve output to the bag (rebreathing). |
| `VALVE 0` | `A,VALVE,0` | Valve output to room air. |

The app sends `INFO` then `START` after opening the port. Opening the port resets an Uno, so if no `I,…` line has arrived 2.5 s later the app sends them once more.

## The Uno R4 board (digital sensors)

The board in the wiring diagram (`firmware/CO2ResponseR4/`, [wiring.md](wiring.md#uno-r4-board-digital-sensors))
uses the same lines, checksums, sequence numbers, heartbeat and commands, with these differences:

- **Info line:** `I,FW,2.3.0,BOARD,UNO_R4,UNITS,1,CO2,SPRINTIR-R,FLOW,CABLE,CH,2,RATE,100,BAUD,115200,CO2_MULT,10,PUMP_DUTY,140,PUMP_HZ,490,WD,3000,WDT,2796,REED,1,ALARM,1,PUMP,1`
  (`FLOW,CABLE`: the flow sensor is read by the app through Sensirion's evaluation cable, `FLOW_ON_ARDUINO 0`, this build. With `FLOW_ON_ARDUINO 1` it is `FLOW,SFM3300,...,ADDR,0x40,SFM_SN,<serial>` instead; `VALVE,1` too when a valve servo is fitted; `SFM_SN` only when the flow sensor gave its serial number; `HEAT,1` only for a flow sensor with a heater; `PUMP_HZ` is the pump's PWM frequency; `WDT` is the microcontroller watchdog's timeout in ms, the shortest the chip offers at or above `MCU_WATCHDOG_MS`; `RST,WDT` is added after that watchdog has restarted the board, see below). `UNITS,1` tells the app the values are engineering
  units, so it uses the bundled `co2response/config/channels-digital.json` (1:1 trims) and keeps
  that board's calibration in its own file.
- **Data line:** two values, `D,<seq>,<t_ms>,<CO2 %>,<flow L/min>*<checksum>`. With `FLOW,CABLE` the
  board sends the flow as `9999` and the app replaces it with the evaluation cable's flow (the mean of
  the cable's readings since the previous line; `co2response/sources/flow_cable.py`) before anything
  else sees the line, and changes the info line's `FLOW` to `SFM_CABLE`. With `FLOW_ON_ARDUINO 1` flow is the
  SFM3300-250-D's reading in standard L/min, inspiration positive: the mean of the reads taken every
  1 ms since the previous line (`SFM_AVERAGE`), which lowers its noise. CO2 is the SprintIR-R's latest
  reading (it reports 50 times a second, so at 100 Hz each value is sent twice). One flow sensor does both
  jobs: the app shows one Flow waveform and computes breaths, VT and MV from it.
- **A sensor that is not answering** (no CO2 reading for 0.5 s; an I2C error from the flow sensor) is
  sent as `9999`. The app shows `---` and raises "… NOT ANSWERING". The firmware restarts the flow
  sensor once a second until it answers, and sends `E,FLOW_NOT_FOUND` at boot if it is missing. While
  the CO2 sensor is not answering, the firmware sends it its set-up commands again every 2 s
  (`CO2_REINIT_MS`): the wall adapter that powers it is plugged in after the USB cable, so at the
  board's start it often misses them, and a dip in its supply can restart it. The first resend after
  a sensor that had been answering goes silent is reported once as `E,CO2_RESTART`.
- **A data line never waits for the computer.** If the USB buffer has no room for it (the app has
  stopped reading), the line is skipped and its `seq` still counted, so the loop, the alarm outputs
  and the host watchdog keep running.
- **The microcontroller's own watchdog** (`MCU_WATCHDOG_MS`, 2 s; the RA4M1's watchdog timer)
  restarts the board if its main loop stops running. After such a restart the info line carries
  `RST,WDT` (until the board is next powered up or reset), and the board arms the host watchdog
  straight away, so its buzzer sounds unless heartbeats arrive within `WD`. The app shows the
  advisory "The board restarted itself (firmware watchdog)" for that connection and writes
  `DEVICE_ERROR WDT_RESET` into the recording.
- **Device events:** `A,BUTTON` when the stop / marker button is pressed (during rebreathing the app
  treats it as an emergency stop; otherwise it places a marker). `A,REED,1` / `A,REED,0` when the
  valve handle's reed switch says the valve is at the bag / room air (the app starts the
  rebreathing phase / ends the test); also sent after `INFO` when the handle is at the bag.
- **Extra commands:**

| Command | Reply | Effect |
| --- | --- | --- |
| `ALARM 0`, `ALARM 1`, `ALARM 2` | `A,ALARM,<n>` | The board's alarm LED and buzzer: off; LED blinking (a medium alarm); LED on and buzzer pulsing (a high alarm). The app sends it whenever its alarm level changes and every 5 s. A silenced high alarm is sent as 1. With the alarms turned off by the operator, 0 is sent whatever is alarming. |
| `PUMP 0`, `PUMP 1`, `PUMP <2-255>` | `A,PUMP,<on>,<duty>` | The sample pump (Q1, D10): off, on, or on at that PWM duty (kept until the board restarts; the default is `PUMP_DUTY` in `config.h`). It also starts with `START` and stops with `STOP`. |
| `CO2ZERO AIR`, `CO2ZERO N2` | `A,CO2ZERO,AIR` / `A,CO2ZERO,N2` | Zero the SprintIR-R with its sample line in fresh air (taken as 400 ppm) or in nitrogen (0 ppm), the pump running. **Settings > Connection > CO2 sensor zero** sends it. |
| `HEAT 0`, `HEAT 1` | `A,HEAT,<n>` | Only for a flow sensor with a heater (`HEATER_PIN` set in `config.h`); the SFM3300 has none. |

The host watchdog works as on the ADC board, and also flashes the alarm LED and pulses the buzzer.

## Host watchdog (heartbeat)

Firmware 1.1.0 and later. All CO2 alarms are checked in the monitor app, so if the app stops
(closed, crashed, the computer asleep, a browser tab in the background) nothing is watching.
The board therefore watches the app:

- The info line carries `WD,<ms>` (3000 by default; `WATCHDOG_TIMEOUT_MS` in `config.h`, 0 turns
  the watchdog off and removes the field).
- A host that sees `WD` sends `HB` once a second. There is no reply.
- The first `HB` arms the watchdog. If no `HB` arrives for `<ms>`, the board sounds its buzzer
  (`BUZZER_PIN`, 250 ms pulses), blinks its LED and sends `E,HOST_LOST` once a second, until the
  next `HB`.
- On a deliberate disconnect the host sends `HB OFF` (then `STOP`), so closing the app normally
  is silent.

A host that never sends `HB` (older software, a serial terminal) never arms the watchdog, and
older firmware (no `WD` field) is never sent `HB`, so mixed versions keep working. Opening the
serial port resets an Uno, which also disarms the watchdog until the next `HB`.

## Valve output (automatic stop)

Firmware 1.2.0 and later, when `VALVE_PIN` is set (pin 7 by default; -1 for none). The info
line then carries `VALVE,1`.

- The pin is HIGH only while the subject should breathe from the bag. The valve must be wired so
  that LOW, and no power, mean **room air**.
- `VALVE 1` is sent by the app at **Start rebreathing** and `VALVE 0` at **End test**, when the
  stop alarm, the apnea alarm or the low-SpO2 alarm starts, and at an **emergency stop**. The app does this only when
  **Switch the valve from the app** is on (Settings > Alarms); the emergency stop always sends
  `VALVE 0`.
- The board returns to room air by itself at power-up, at reset, and when the host's heartbeat
  is lost (it then also sends `A,VALVE,0`). `VALVE 1` is refused while the heartbeat is lost.
- Before a deliberate disconnect the app sends `VALVE 0`, then `HB OFF`, then `STOP`. It sends
  `VALVE 0` whatever it believes the valve is doing.
- The board answers each command with `A,VALVE,<0|1>`. The app matches answers to the commands
  it has sent: an answer that newer commands have already overtaken is not taken for the valve
  moving, while an `A,VALVE,0` nobody asked for (the watchdog) is believed and recorded.

A board without a valve output answers `E,NO_VALVE` and has no `VALVE` field, so the app never
sends it the command.

## Rates and bandwidth

At 100 Hz a data line is about 45 bytes, so 4.5 kB/s against roughly 11.5 kB/s available at
115200 baud. 200 Hz uses about 80 % of the link; above that, raise the baud rate.
The ADS1115 tops out at 860 conversions per second shared across channels. With three channels
read in single-shot mode (about 1.5 ms each including I2C), a sample set takes about 4.5 ms, so
200 Hz is the practical ceiling and 100 Hz leaves comfortable margin. If the firmware falls behind
it skips slots, advances `seq` and sends `E,OVERRUN` (at most once a second).
