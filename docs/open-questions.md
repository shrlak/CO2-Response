# Open questions

Decisions CO2-Response still needs. Until each is answered, the system uses the assumption shown. What the mentors and team documents have already settled is marked **Partly answered**, with its source in [project-background.md](project-background.md). **Discuss and answer in [issue #4](https://github.com/shrlak/CO2-Response/issues/4)** (reply by number); this page records where each answer gets entered.

| # | Question | Assumed until answered | Where the answer goes |
| --- | --- | --- | --- |
| **Sensors** | | | |
| 1 | Which CO2 sensor? **Answered for the Uno R4 board:** a GSS SprintIR-R-20 (0–20 %, UART, 50 readings a second, sidestream with a sample pump), on the purchase list; a Medtronic Capnostream 35 can stand in for it ([capnostream.md](capnostream.md)). **Still open for the ADC board:** which capnograph and its analog scaling (the lab may lend one; CHOP uses a Novametrix with analog output, set to no averaging) | Uno R4: the sensor's factory calibration, zeroed in room air. ADC board: 0–5 V linear, 0–10 % CO2 | Uno R4: `co2response/config/channels-digital.json` → `co2.calibration`. ADC board: `co2response/config/channels.json` → `co2.calibration` (or Settings → Calibration) |
| 2 | Which flow sensor, and what is its output scaling? **Answered for the Uno R4 board:** a Sensirion SFM3300-250-D (±250 L/min), read through Sensirion's evaluation cable; it sends L/min, so there is no scaling to set. **Still open for the ADC board** | Uno R4: factory calibration, trimmed by a 3 L syringe check. ADC board: 2.5 V = 0 L/min, 40 L/min per V | `channels-digital.json` → `pneumo.flowModel.k1`; `channels.json` → `flow.calibration` |
| 3 | Which pneumotachograph and pressure transducer? **Not needed on the Uno R4 board** (the SFM3300 is the airway flow sensor). Still open for the ADC board | 2.5 V = 0 Pa, 200 Pa per V; k1 0.2 L/min/Pa | `channels.json` → `pneumo.calibration`, `pneumo.flowModel` |
| 4 | Does the flow sensor measure the patient's airflow, or a gas-delivery line? **Answered:** patient airflow, through an in-line pneumotach at the mouthpiece (Read's circuit) | patient airflow | `channels.json` → `flow.label`; PLAN.md UI |
| 5 | Are all sensor outputs within 0–5 V? (ADC board only: the Uno R4 board's sensors are digital) | yes | `firmware/CO2Response/config.h` → `ADS_GAIN`; `channels.json` → `adc.railHighV`; a divider if over 5 V |
| **Acquisition** | | | |
| 6 | Which DAQ for the second version (NI model, LabJack, MCC, other)? | not decided | `co2r-daq --driver`, `python/examples/*.json`; new driver in `python/co2r/drivers/` if not NI/LabJack |
| 7 | Which Arduino board? **Answered:** an Arduino Uno R4 Minima (ABX00080), on the purchase list. The earlier ADC board used an Uno | Uno R4 Minima; firmware 2.3.0, which the app checks the board for | `firmware/platformio.ini` env; `FW_VERSION` in `firmware/CO2ResponseR4/config.h` and `EXPECTED` in `co2response/firmware.py` (change both together) |
| 8 | Is 100 samples/s per channel enough? | yes | `config.h` → `DEFAULT_RATE_HZ`; `co2r-daq --rate` |
| **Alarms** | | | |
| 9 | EtCO2 limits. **Partly answered:** CHOP ends the test at 60–65 mmHg; the team's design is a warning near 60 and a stop alert at 65. Both tiers are built with those values as defaults. **Confirm the two numbers with the mentors** | warning 60 mmHg, stop 65 mmHg | `co2response/settings.py` → `AlarmSettings.high_mm_hg`, `stop_mm_hg` (or Settings → Alarms) |
| 10 | Low EtCO2 limit | off | `AlarmSettings.low_mm_hg` |
| 11 | Alarm on EtCO2 per breath or live CO2? (The team's design checks each breath) | EtCO2 per breath | `AlarmSettings.source` |
| 12 | Seconds without a breath before the apnea alarm | 20 s | `AlarmSettings.apnea_sec` |
| 13 | Breaths past the warning limit before alarming (the stop limit does not wait: 0.5 s of CO2 at or above it, or one breath) | 2 | `AlarmSettings.delay_breaths` |
| **Display** | | | |
| 14 | CO2 in mmHg or %? | mmHg | `settings.py` → `Settings.co2_unit` |
| 15 | Sweep speed | 12 s per screen | `Settings.sweep_sec` |
| 16 | Lab barometric pressure | 760 mmHg (Pittsburgh is usually near 735) | `ProcessingOptions.barometric_mm_hg` |
| 17 | Water-vapor (BTPS) correction | off | `ProcessingOptions.water_vapor` |
| 35 | Report VT and MV at body conditions (BTPS) or as measured? BTPS is about 9 % higher at room temperature, close to the ±10 % accuracy target | as measured | `ProcessingOptions.volume_btps`, `ambient_temp_c` (Settings → Display & units) |
| 36 | What is the CO2 sensor's delay behind the flow? **Partly answered:** the SprintIR-R is sidestream, so its CO2 arrives late (about 1.5 s for 1 m of 2.5 mm tubing at 0.2 L/min, plus the sensor's response). The delay has to be measured on the real sample line ([wiring.md](wiring.md#setting-the-sample-flow-and-zeroing-the-flow-sensor)) | 0 ms until measured; the field shows the lag the monitor measures | `ProcessingOptions.co2_delay_ms` (Settings → Display & units → CO2 signal delay) |
| **Calibration** | | | |
| 18 | CO2 calibration gas and certified concentration | 5 % | `SPAN_DEFAULT` in `co2response/calibration_draft.py`; `docs/calibration.md` |
| 19 | 3 L syringe? Reference flowmeter or manometer? | syringe available | `docs/calibration.md` |
| 37 | Is the pneumotach calibrated in air or in the bag gas? A linear pneumotach calibrated in air over-reads by about 10 % in pure O2 | air, with no correction | `ProcessingOptions.rebreathing_gas_factor` (Bag gas correction) |
| 38 | How old may a calibration be before a test? | a notice after 24 h | `AlarmSettings.calibration_max_age_h` |
| **Use and safety** | | | |
| 20 | People, animals, or bench only? **Partly answered:** cooperative adult volunteers first (mouthpiece and nose clip), then infants and children. Needs approval before any person is tested | bench until approved | `docs/safety.md`; lab safety review |
| 21 | Certified monitor alongside as the primary alarm? | required for live use | `docs/safety.md`, SETUP-GUIDE checklist |
| 22 | Auto-start recording on connect for overnight runs? | off | `Settings.auto_record` |
| 23 | Study-code format (no identifiers) | `STUDY-01` | `Settings.study_code`; SETUP-GUIDE |
| 24 | Where recordings are stored after a session | `Documents/CO2-Response/sessions` (desktop app); browser storage + export (Pages site) | SETUP-GUIDE §9 |
| **Repository** | | | |
| 25 | Private or public repo? | private | GitHub settings (Pages from a private repo needs GitHub Pro) |
| 26 | License | all rights reserved | `LICENSE` |
| 27 | Clinician review of the screen layout? | not yet | PLAN.md Phase 0 |
| **Test protocol (Read's rebreathing method)** | | | |
| 28 | Rebreathing-bag gas mix (O2 %) and starting volume (ask CHOP) | not set | `docs/project-background.md` §2 |
| 29 | Should the response slope be normalized for body size (weight, height, BSA) for children? **Partly answered:** height, weight and age can be entered and go in the file header; the report gives the slope per kg and per m² (Mosteller) beside the plain slope. Which one to report is still open | the plain slope is the headline; normalized values are shown when the size is entered | `processing/metrics.py` → `normalized_slopes`; `storage/report.py` |
| 30 | Which breaths count as baseline: all before the marker, or only the last N / a stable stretch? **Partly answered:** the **Start baseline** key marks where the baseline begins, and a steadiness indicator says when to start rebreathing | clean breaths from the Baseline marker (or the start, or the end of an earlier test) to the Rebreathing marker | `processing/metrics.py` → `test_window`, `stability`; `python/co2r/session.py` |
| 31 | Should the clinician be able to exclude breaths by hand, as CHOP does? **Answered: yes, built.** A click on a breath in the response plot takes it out of the fit, on the monitor during the test and in the review of a saved recording afterwards; either way it is written into the file. From Python: `co2_response(s, exclude=[…])` or `--exclude` | built | `MonitorEngine.set_breath_excluded`; `storage/session_file.py` → `exclude_breath`; `BREATH_EXCLUDED` events |
| 39 | How many seconds at the start of rebreathing should be left out of the fit (the coached deep breaths; the bag, lungs and blood coming to equilibrium)? Ask CHOP what they discard | 30 s | `TestSettings.response_skip_sec` (Data & recordings → Leave out the start of rebreathing) |
| 43 | How long should the calibration at the start of rebreathing be (breaths and seconds), and should it end by itself when the breathing has settled? Today it is the first 4 breaths and 15 s, inside the left-out start of question 39 | 4 breaths, 15 s | `TestSettings.calibration_breaths`, `calibration_sec` (Data & recordings → Calibration at the start) |
| 45 | Should the standalone app update itself by default? It does now (off with Settings or `CO2R_NO_UPDATE=1`): it checks, downloads and installs every time the app is closed, and installs a background download at start-up; the terminal program installs a background download at start-up. Every installation can also be updated on demand (the header's Update button, Settings → Updates, or `u` in the terminal). A study may need a frozen version | on | `Settings.auto_update`; `updater.py` |
| 44 | What does the Capnostream 35's data export look like (waveform or trend? columns, units, clock)? Send one file; the offline merge was written without one | tolerant reader, found from the column names | `storage/capno_export.py` ([capnostream.md](capnostream.md)) |
| 46 | Should volumes be corrected for the CO2 sample flow? The SprintIR's pump draws about 0.2 L/min through the sample port on the subject's side of the SFM3300, so every breath reads that much too much inspired and too little expired flow. At a resting MV of 6–8 L/min that is about 3 %, enough to show in the inspired-against-expired leak check | no correction | not built yet: a sample-flow setting in `ProcessingOptions` subtracted from the flow channel in `processing/pipeline.py`; `PUMP_DUTY` in `firmware/CO2ResponseR4/config.h` sets the flow |
| 40 | Is a time limit on rebreathing wanted, and how long? Read's original test ran about 4 minutes | medium alarm after 5 min | `AlarmSettings.rebreathing_max_sec` |
| 41 | When is the baseline steady enough to start? | 6 or more breaths in the last minute, EtCO2 SD ≤ 1.5 mmHg, MV variation ≤ 20 % | `processing/metrics.py` → `stability` |
| 42 | How much may expired volume differ from inspired before the operator is told (leak, drifted zero)? | a notice above 20 % over 5 breaths | `AlarmSettings.leak_pct` |
| 32 | Can CHOP share a PowerLab (LabChart) export, so it can be imported and the analysis compared? **Partly answered:** a LabChart text export with a flow and a CO2 channel is imported and analysed like any session. It was written from LabChart's documented layout and tested on exports built from the sample session, not on a real one: channel names, units and the flow's sign in CHOP's files still need checking | imports `.txt` exports; untested on a real file | `co2response/storage/labchart.py` |
| 33 | Will the valve stay manual, or should the software switch it (automatic stop ≤ 1 s, emergency stop)? **Partly answered:** the board has a valve output (pin 7) and the app can switch it: to the bag at Start rebreathing; back to room air at End test, at the stop alarm (about 0.5 s after CO2 reaches the limit), on apnea, on low SpO2, at an Emergency stop, on disconnect, and by the board itself if the app stops. Off by default. Still open: which valve and driver, its polarity and switching time, and whether apnea and SpO2 should stop the test | manual valve; alarms only | `AlarmSettings.auto_valve`; `MonitorEngine._set_valve`, `AUTO_STOP`; firmware `VALVE_PIN`; `docs/safety.md` |
| 34 | Record SpO2 as a safety channel? **Partly answered:** on the ADC board, an oximeter's analog output on A3 gives a tile, a low-SpO2 alarm and a column in the recording. The Uno R4 board has no SpO2 input (the oximeter's parts on the purchase list are spare). Still open: whether the R4 build needs one, which oximeter, its output scaling and the limit | off; 1 V = 100 %, alarm below 90 % for 10 s | `Spo2Settings`; firmware `SPO2_CHANNEL` |

When a question is settled, tick it in issue #4 and update the file in the last column (or ask Claude Code to).
