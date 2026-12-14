# Session files: saving, importing, exporting and analysis

Every recording is saved as **one CSV file** that holds everything about the session: every sample of every channel (raw volts and calibrated values), every breath, every alarm, every marker, and the calibration and settings that were in use. Excel, MATLAB, Python and R all open it directly.

## Saving

1. Press **Record** on the monitor (or **Start recording** in **Settings > Recordings**).
2. While it records, the file `co2r_<study code>_<YYYYMMDD-HHMMSS>.csv` is written to the sessions folder every second (**Documents/CO2-Response/sessions**, or `sessionsDir` in `settings.json`). If the app crashes or the laptop restarts, at most the last second is lost; the next time the app opens it lists the recording as **Recovered**.
3. Press **Stop rec**. The file is finished and listed in **Settings > Recordings**, where you can open, export or delete it (replay is in **Settings > Connection**). In the desktop app the list can be filtered (study code, file name, date or status) and sorted by any column (click its title); a double click opens a session.

The sessions folder holds the CSV files themselves plus a small `index.json` with each session's status and summary. Copy the CSVs to the lab's storage like any other data file.

## Importing

**Settings > Recordings > Import files…** (in the desktop app you can also drag files onto that page). Each file is checked as it is read; a CSV that is not a session file is rejected and nothing is kept. Imported sessions can be opened, replayed on the monitor and exported like recorded ones. Files made by earlier versions of the app import too (formats v1 to v3) and are written as v4 when exported. A v1 to v3 file has no breath-length column, so each breath's length is taken from the time between breath rows. Breaths in a v1/v2 file have no quality yet, so they are screened as they are read (for isolated EtCO2 jumps and impossible values; noise and partial breaths can only be judged live, from the samples).

### LabChart (PowerLab) text exports

The same Import also takes a `.txt` exported from LabChart (File > Export > Text, with the time column, the header and the comments), so recordings made on the current CHOP setup can be analysed here and compared.

- **Channels** are found by name and unit: a flow channel (L/s, mL/s or L/min) and an airway CO2 channel (mmHg, % or kPa; a transcutaneous CO2 channel is not taken for it). Other channels (SpO2, transcutaneous CO2, ECG …) are ignored. A file without both a flow and a CO2 channel is rejected, with the channel names it does have.
- **Flow direction:** inspiration is made positive, whichever way the export has it (decided from which half-cycle carries the low CO2).
- **Comments** become markers at their times, so "Baseline", "Rebreathing" and "End" comments split the test the same way the test keys do.
- **Blocks** (recording stopped and started) are joined on one time axis.
- The result is an ordinary session file (v4) with the source noted in its header. The flow is stored as the pneumotach channel and the header holds the scaling that was used to store it, so the file replays and re-exports like any other. The breaths, EtCO2, volumes, the response and the report are then worked out by this app's own processing.

This importer was written from LabChart's documented export layout and tested on exports built from the sample session, not on a real one. For the first real file, compare a few breaths' EtCO2 and tidal volume with LabChart's own.

## Reviewing

**Open** a session to see:

- a summary: length, breaths (and how many were left out as noisy), mean/min/max EtCO2, mean RR, VT and MV, alarms, markers, sample rate and dropped samples
- EtCO2 and RR per breath, VT and MV per breath (clean breaths only, see [Noise removal](#noise-removal)), and the CO2/flow/pneumotach waveforms; drag across any chart to zoom all three
- the alarms and events list; click a time to zoom to 30 s either side
- the **CO2 response**: slope, r, x-intercept and the baseline averages, worked out the way the live monitor does ([Ventilatory response](#ventilatory-response))
- **Replay on the monitor**, which plays the raw volts back through the live processing and alarms. The recording's own markers are replayed too, so a rebreathing test is split and fitted as it was live
- the **in-depth analysis** ([below](#in-depth-analysis)), and **In-depth analysis (.csv)** to save it
- **Continue recording** ([below](#continuing-a-recording-resume))

A long recording (over about 4 MB, a few minutes) is opened in small steps, so the monitor keeps polling the device and checking alarms while the file is read. An hour of recording is about 39 MB and takes about a second to read on a laptop.

## Replaying a recorded file

Any session CSV recorded by this app (or imported) replays **from its first sample to its last**. Start one from the monitor's start screen (**Replay a recorded CSV…**, desktop and browser), from **Open > Replay on the monitor**, from **Settings > Connection > Replay a saved session / Replay a file…**, from the terminal monitor's `o` menu (the sessions in the sessions folder), or with `--replay file.csv`.

The replay controls appear **only while a recorded file is replayed**, never during a live test on the Arduino or a simulated one (those cannot be paused: nothing should stop watching them). A bar under the waveforms has:

- the **timeline** of the whole recording: drag it to go to any moment. Going forward plays everything in between as fast as the computer can, so every breath, marker and alarm on the way is on the monitor; going back starts the replay again from the beginning and plays up to there
- **⏮ Start**, **❚❚ Pause / ▶ Play** (or **P**), and **Show all ⏭**, which plays the rest at once
- where it is (`REPLAY · 1:12 / 3:00`) and the speed (½×, 1×, 2×, 5×, 10×, 20×)
- **Close replay**

At the end the replay **stays open**, showing the whole recording: every breath in the trends and on the response graph, every marker, the test as it ended (`END OF RECORDING`). **⟲ Play again** starts it over; **Close replay** ends it. In the terminal monitor: `p` play/pause, `←`/`→` 30 s back/on, `Home` the start, `End` show all, `+`/`-` the speed.

The monitor runs on the recording's own time while it replays, so the trends, the rebreathing timer, the seconds left out of the fit and the alarm delays come out as they were recorded at any speed, paused, or after a jump. A paused replay raises no "no data" alarm. Files that span a reconnect or a resumed recording replay as one stream (`time_s` never goes backwards).

## Continuing a recording (resume)

A saved session can be picked up again and recorded on: **Open > Continue recording** in Settings > Recordings (import a CSV from another computer first), or `co2response --resume file.csv` (with `--port`, `--sim` or `--tui`).

- The earlier session goes back on the monitor: its breaths in the trends and on the response graph (with breaths excluded by hand still excluded), its markers, so the test carries on in the phase it was in (a baseline continues as baseline; after **Start rebreathing** the response is fitted across both parts), and the smooth EtCO2 line through its breaths.
- A new file `<name>_resumed.csv` is recorded: the whole earlier session (converted to v4 if it is older), a `# resumed_from,<file>` header line, then the new rows. **The earlier file is never changed.** Resuming a resumed file makes `<name>_resumed-2.csv`, and so on.
- `time_s` carries on 1 s after the end of the earlier part, so plots and fits run straight on. `wall_time_iso` stays the real time of day; the `RECORDING_RESUMED from=<file> gap_s=<seconds> source=<source>` event says how long the real gap was. Breath numbers carry on from the earlier part's.
- The new rows use the calibration in use now. If it differs from the one in the file's header, a `CALIBRATION_CHANGED` event says so.
- Connect the board (or the simulator) before or after pressing it; the recording waits for data.

## In-depth analysis

Worked out again from the samples of any session file (recorded, imported, LabChart, resumed), so it does not depend on what the monitor showed live. It is on the review screen, saved with **In-depth analysis (.csv)**, and on the command line:

```bash
co2response --analyze co2r_STUDY-01_20261105-010203.csv
```

which prints it and writes `<name>_analysis.csv` (one row per number: `section, metric, value, unit, note`) and `<name>_breath_detail.csv` (one row per breath) next to the file (`--out DIR` for elsewhere).

| Section | What is in it |
| --- | --- |
| recording | file, study, source, firmware, length, samples, measured sample rate, gaps over 0.5 s (pauses, reconnects, a resume) and their total time, dropped samples, times resumed, alarms, markers with their times |
| quality | breaths, and how many were `ok`, `noisy`, `artifact`, `outlier` or `excluded`; % of samples with no CO2 or flow; the flow's range and the % of samples at the SFM3300's ±250 L/min limit; the CO2 range |
| set-up | **CO2 delay after expiration starts** (median of clean breaths: the sample line's delay plus ~0.1–0.3 s of dead space; set **Settings > General > CO2 signal delay** to (this − 0.2 s)), the delay already removed, the **flow bias** (net flow over a breath: a sidestream pump drawing through the flow sensor shows up here as its sample flow), inspired − expired volume % |
| phase: before the test / baseline / rebreathing / after the test | breaths, span, and the mean and SD of EtCO2, RR, VT, MV (each breath's own), Ti, Te, Ti/Ttot, mean inspiratory flow (VT/Ti) and the capnogram's phase III slope; the CVs of VT and RR |
| response | the slope (each breath's own MV against its EtCO2, the breaths the report fits), its standard error and 95 % confidence interval (Student t), r, r², breaths fitted, x-intercept, baseline EtCO2 and MV, breaths excluded and left out, the EtCO2 rise during rebreathing (mmHg/min) and the EtCO2 range fitted, the rebreathing length |

`<name>_breath_detail.csv` columns: `breath, time_s, time_mmss, phase, quality, etco2_mmHg, fico2_mmHg, rr_bpm, vt_ml, vte_ml, mv_breath_lpm, period_s, ti_s, te_s, ti_ttot, mean_insp_flow_lpm, phase3_slope_mmHg_s, co2_delay_s, net_flow_lpm`. Ti and Te are the time the flow is above +0.5 and below −0.5 L/min within the breath; the CO2 delay is from the first expiratory sample to where the CO2 crosses half-way from its inspired level to the breath's EtCO2; phase III is the slope over the second half of the time the CO2 is above 80 % of its rise.

## Exporting

| Export | What you get |
| --- | --- |
| Whole session (one .csv) | The complete session file, exactly as recorded |
| Breaths (.csv) | **One row per time point (breath), one column per value**: `breath, time_s, wall_time_iso, etco2_mmHg, fico2_mmHg, rr_bpm, vt_ml, mv_lpm, peak_insp_lpm, period_s, vte_ml, mv_breath_lpm, quality, time_mmss, phase, curve_mv_lpm`. `time_mmss` is the time of the recording as m:ss; `phase` says where in the test the breath was (`baseline`, `calibration`, `fitted`, `left out (start of rebreathing)`, `after the test`, `excluded by hand`, `rejected (why)`, or `-` before the baseline); `curve_mv_lpm` is the minute ventilation of the smooth curve on the response graph at that breath's EtCO2 (empty outside the curve). Every breath is listed; filter `quality == ok` for the clean ones. It opens in Excel with every value in its own cell |
| Alarms & events (.csv) | `time_s, wall_time_iso, type, event` |
| CO2 response report (.pdf) | The test report: results, the response plot, EtCO2 and MV against time, how it was measured, and a table of every second ([The test report](#the-test-report)) |
| Zoomed range | The same three exports, limited to the time range you zoomed to |

## File layout (format v4)

```
# CO2-Response session,v4
# research use only,not for clinical decision-making
# study_code,STUDY-01
# started,2026-11-05T05:00:00.000Z
# app_version,0.4.0
# source,Arduino (USB 2341:0043)
# firmware,1.1.0
# rate_hz,100
# time_base,...
# units,...
# channels,{...calibration JSON...}
# processing,{...}
# alarm_settings,{...}
# test,{"responseSkipSec":30,"calibrationBreaths":4,"calibrationSec":15,"heightCm":null,"weightKg":null,"ageYears":null}
time_s,wall_time_iso,t_ms,seq,v0,v1,v2,v3,co2_mmHg,co2_pct,flow_lpm,pneumo_pa,pneumo_lpm,spo2_pct,breath,etco2_mmHg,fico2_mmHg,rr_bpm,vt_ml,mv_lpm,peak_insp_lpm,period_s,vte_ml,breath_quality,event
0.070,2026-11-05T05:00:00.070Z,20,1,1.6738,2.5315,2.5361,,30.67,4.035,0.32,5.6,1.11,,,,,,,,,,,,
...
4.120,2026-11-05T05:00:04.120Z,4070,406,0.6037,2.6499,2.6431,,15.04,1.979,3.99,19.3,3.87,,1,38.0,0.0,15.0,500,7.47,35.5,4.010,497,ok,
...
12.110,2026-11-05T05:00:12.110Z,12060,1205,0.7618,2.6258,2.6251,,19.15,2.519,2.98,15.4,3.07,,3,25.7,0.0,14.9,173,7.42,12.5,3.930,173,artifact,
```

- Lines starting with `#` are metadata. Free text never contains `#`, so `comment='#'` readers are safe.
- **Every row has the same 25 columns.** One row per sample. `v3`, `spo2_pct`, `period_s` and `vte_ml` are new in v4. `v3` and `spo2_pct` are always empty now (they held an optional oximeter, since removed) and are kept so the layout stays the same.
- **Breath columns** (`breath` to `breath_quality`) are filled only on the sample where that breath ended; they are empty on other rows.
- **`breath_quality`** is the result of the breath screen: `ok`, `noisy`, `artifact` or `outlier` (see [Noise removal](#noise-removal)). Only `ok` breaths count in the numbers, the trend, the response plot and the EtCO2 alarms. The others stay in the file so nothing is lost. A breath the operator took out of the response fit by hand reads back as `excluded` (see `BREATH_EXCLUDED` below).
- **`period_s`** is the breath's own length (from the start of its inspiration to the start of the next). **`vte_ml`** is its expired volume, which should match `vt_ml` (the inspired volume); a difference means a leak or a drifted pneumotach zero.
- **Two minute ventilations.** `mv_lpm` is the 60 s average (the monitor used to show it; it now shows each breath's own MV, `mv_breath_lpm` below). The breath's own minute ventilation is `vt_ml / 1000 × 60 / period_s`; the response slope is fitted to that, because an average over the last minute lags the EtCO2 it is paired with. The loaders and the breath export give it as `mv_breath_lpm`.
- **`# test`** holds how the response is analysed (`responseSkipSec`: the seconds of rebreathing left out of the fit; `calibrationBreaths` and `calibrationSec`: the calibration at the start of rebreathing, see [Ventilatory response](#ventilatory-response)) and the subject's height, weight and age if they were entered (never a name, MRN or date of birth).
- **`event`** holds alarms (`ALARM_START`, `ALARM_ACKNOWLEDGED`, `ALARM_SILENCED`, `ALARM_RESOLVED`, `ALARM_CLEARED`, `ALARM_REARMED`), markers (`MARK <label>`, and `MARK_RENAMED <id> <label>` when a marker placed with the M key is labelled), breaths found to be isolated jumps one breath later (`BREATH_REJECTED <n> outlier: <reason>`, which overrides that breath's `breath_quality`), breaths taken out of the response fit by hand or put back (`BREATH_EXCLUDED <n> manual`, `BREATH_INCLUDED <n>`), a recording continued from a saved file (`RECORDING_RESUMED from=<file> gap_s=<s> source=<source>`, see [Continuing a recording](#continuing-a-recording-resume)), a stale calibration at the start (`CALIBRATION_STALE …`), where the barometric pressure came from, at the start (`BAROMETER 733.1 mmHg looked up: <place> (<how found>, <lat>, <lon>), elevation <m> m …`, or `BAROMETER 735 mmHg entered by hand`), the valve output (`VALVE BAG`, `VALVE AIR (automatic stop: stop limit)`, `EMERGENCY_STOP`), connections, device errors and calibration changes and simulation speed changes (`SIM_SPEED 5`) on the row where they happened. Several on one row are joined with ` | `. An event while no data was flowing gets a row with only `time_s`, `wall_time_iso` and `event`.
- **`time_s`** is seconds since the recording started, from the Arduino's clock, so samples are exactly 1/rate apart. `wall_time_iso` is the same instant on the computer's clock. `t_ms` and `seq` are the raw device clock and 16-bit sequence number (gaps in `seq` are dropped samples). A simulator recording made at a faster simulation speed (2×–10×) says so on its `source` line, e.g. `Simulator (5× speed)`; its `time_s` and `wall_time_iso` follow the simulated clock, so they run that much faster than the real time of day.
- `v0`–`v2` are the raw values as the device sent them: ADC volts (CO2, flow, pneumotach) for the ADC board; CO2 in % and flow in L/min for the Uno R4 board, whose `v2` is the **airway pressure in cmH2O** from the pressure sensor in the flow cable's clip-on cap (the `FLOW_SENSOR … PRESSURE=… v2=cmH2O` event says so; empty without the cable; 9999 = no reading). All are untouched by any noise removal, so the session can be re-processed later with a different calibration or different cleaning. `v3` and `spo2_pct` are empty; files from earlier versions may have them filled, with a `# spo2,{…}` header line, and still open.
- The calibrated columns (`co2_mmHg` … `pneumo_lpm`) are the cleaned signal: spikes removed and low-pass filtered, as shown on the monitor. Because the spike filter looks 3 samples ahead, they lag the raw volts by 30 ms at 100 Hz; `time_s` is the time of the raw sample.

| Column | Unit |
| --- | --- |
| `v0`, `v1`, `v2`, `v3` | V (ADC board); Uno R4 board: `v0` %, `v1` L/min, `v2` cmH2O (airway pressure, with the flow cable) |
| `co2_mmHg`, `etco2_mmHg`, `fico2_mmHg` | mmHg |
| `co2_pct`, `spo2_pct` | % |
| `flow_lpm`, `pneumo_lpm`, `peak_insp_lpm`, `mv_lpm` | L/min |
| `pneumo_pa` | Pa |
| `vt_ml`, `vte_ml` | mL |
| `rr_bpm` | breaths/min |
| `period_s` | s |

`pneumo_lpm`, `vt_ml`, `vte_ml` and the minute ventilations include the gas-condition settings that were on (`volumeBtps` and `rebreathingGasFactor` in `# processing`); the raw volts never do. With a CO2 delay set (`co2DelayMs`), the flow columns on a row are the flow from that much earlier, lined up with the row's CO2.

## Noise removal

Noise is removed before anything is interpreted, both live and when a recording is analysed. The steps run in this order:

1. **Spike removal** (Hampel filter; `processing.despike` in `settings.json`). Each sample is compared with the median of the 7 samples around it. If it is more than 3.5 robust standard deviations away, it is replaced with that median. Single glitchy samples (ADC hiccups, electrical pickup, a bumped cable) disappear. Real fast changes such as the capnogram upstroke are kept, because the median follows a monotonic edge. Adds 30 ms of delay. No samples are dropped.
2. **Low-pass filter**: a 2nd-order Butterworth at 10 Hz (`processing.filterHz`) on every channel.
3. **Breath detection** on the cleaned flow (or CO2) signal.
4. **Breath screen** (`processing.rejectBadBreaths`). Each finished breath is checked and given a `breath_quality`:

| Quality | Meaning |
| --- | --- |
| `ok` | Used everywhere |
| `noisy` | Signal-to-noise below 8: CO2 noise (measured sample to sample during that breath, before filtering) above 1/8 of the breath's CO2 amplitude and above 1 mmHg, or flow noise above 1/8 of peak inspiratory flow and above 1.5 L/min |
| `artifact` | A partial breath: no alveolar plateau (less than 10 % of expiration within 90 % of EtCO2) and an EtCO2 more than 5 mmHg (12 %) under the median of the last 8 breaths (a shallow breath, sample-line kink or cough; the first two breaths of a recording are judged by the plateau alone), an impossible EtCO2 (outside −2 to 120 mmHg), a tidal volume under 1 mL, or inspiratory flow beyond the sensor's range for more than 0.1 s (the volume under-reads) |
| `outlier` | An isolated EtCO2 jump: more than 8 mmHg and 3× the usual breath-to-breath change away from both the breath before and the breath after. A real step (the start of rebreathing) is kept, because the next breath stays at the new level. Known one breath later, so it is written as a `BREATH_REJECTED` event |

Breaths that are not `ok` are left out of the EtCO2/RR/VT/MV numbers, the EtCO2 trend's breath points (the CO2 waveform behind them is drawn as measured), the PDF report's smooth line (which goes over a rejected breath from the clean breaths either side), the MV-versus-EtCO2 response plot, the review summary and charts, the EtCO2 alarms and `s.breaths` in `analysis/load_session.py`. The loader also blanks (NaN) the calibrated values of every sample inside a rejected breath in `s.samples`, so averages, plots and fits of the samples skip them too; the raw volts and the rows stay. They stay in the recording, marked. If 3 of the last 5 breaths are rejected as noisy or partial, the **SIGNAL TOO NOISY** technical alarm (medium priority) sounds instead of false CO2 alarms; it clears when no more than 1 of the last 5 is rejected. A flat CO2 trace (sample line off) is not called noisy, so the low-CO2 and apnea alarms still see it.

Turn both switches off to see the signal exactly as it arrives, for example while calibrating.

## Analysis examples

### Python (pandas)

`analysis/load_session.py` splits a file into samples, breaths and events:

```python
import sys; sys.path.append("analysis")
from load_session import load_session

s = load_session("co2r_STUDY-01_20261105-010203.csv")
s.breaths.plot(x="time_s", y=["etco2_mmHg", "mv_breath_lpm"], secondary_y="mv_breath_lpm")   # clean breaths only
alarms = s.events[s.events.type == "ALARM_START"]
s.breaths_all.breath_quality.value_counts()                                     # every breath, with its quality
```

Each row of `s.samples` has a `breath_quality` column: the quality of the breath it belongs to (empty before the first breath and after the last). `load_session(path, clean=False)` keeps every breath in `s.breaths` and every calibrated value in `s.samples`.

Or by hand:

```python
import pandas as pd
df = pd.read_csv(path, comment="#")
samples = df[df.t_ms.notna()]
breaths = df[df.breath.notna() & (df.breath_quality == "ok")]   # clean breaths (see BREATH_REJECTED events too)
events  = df[df.event.notna()]
```

From the command line, `python analysis/load_session.py file.csv --breaths breaths.csv` prints a summary and writes the clean breath table (`--all-breaths` keeps the rejected ones, marked).

### MATLAB

```matlab
T = readtable('co2r_STUDY-01_20261105-010203.csv', 'CommentStyle', '#', 'TextType', 'string');
breaths = T(~isnan(T.breath) & T.breath_quality == "ok", :);
plot(breaths.time_s, breaths.etco2_mmHg)
```

(Not tested here; MATLAB was not available to check it.)

### Excel

Open the file directly. The `#` lines appear as text rows at the top. Filter the `breath` column to non-blank rows and `breath_quality` to `ok` to get one row per clean breath, or export **Breaths (.csv)** from the app for a smaller sheet. Excel stops at 1,048,576 rows, which is about 2.9 hours at 100 Hz, so for longer sessions use the breath export or Python/MATLAB for the raw samples.

### Ventilatory response

`co2_response(s)` reports a rebreathing test the way CHOP does (Read's method), with the same rules as the live monitor:

- **Baseline:** clean breaths from the marker labelled "Baseline" (or from the start, if there is none) to the start of rebreathing. They are averaged, not fitted.
- **Rebreathing starts** at the marker whose label contains "rebreath" (for example `MARK Rebreathing`, or `MARK Event 2` then `MARK_RENAMED 2 Rebreathing`). With several tests in one file, the last one is used.
- **Fitted:** each later breath's own minute ventilation (`mv_breath_lpm`) against its EtCO2, leaving out the first `responseSkipSec` seconds of rebreathing (from the file's header; the coached deep breaths and the time the bag, lungs and blood take to come to equilibrium) and the **calibration** at the start (the first `calibrationBreaths` breaths and `calibrationSec` seconds, whichever lasts longer, also from the header; files from before it existed have none), so the fit begins after whichever is longer, everything from the end marker on ("End of test", "Test ended", "Rebreathing stopped" …), breaths the noise screen rejected, and breaths excluded by hand.

```python
from co2r.session import co2_response
r = co2_response(s)
r["baseline_etco2_mmHg"], r["baseline_mv_lpm"], r["baseline_n"]
r["slope"], r["r"], r["x_intercept"], r["n"]   # L/min per mmHg; x-intercept in mmHg (MV = 0)
r["skipped_n"], r["skip_s"], r["end_s"]        # what was left out of the fit, and why
r["slope_per_kg"], r["slope_per_m2"]           # mL/min/mmHg/kg and L/min/mmHg/m2, if height and weight are in the header
co2_response(s, start=t, end=t2)                # choose the start and end of rebreathing yourself
co2_response(s, skip_s=20, exclude=[41, 42])    # another skip; leave breaths 41 and 42 out
```

From the command line: `python analysis/load_session.py file.csv --skip 20 --exclude 41,42`.

Or for any stretch of breaths:

```python
import numpy as np
step = s.breaths[(s.breaths.time_s > t_start) & (s.breaths.time_s < t_end)]   # clean breaths only
slope, intercept = np.polyfit(step.etco2_mmHg, step.mv_breath_lpm, 1)
```

## The test report

**CO2 response report (.pdf)** (in the review screen, and in the Export menu of the sessions list) makes a PDF from a recording. The desktop app, the browser version and the command line all make the same report:

```bash
python -m co2response --report co2r_STUDY-01_20261105-010203.csv
```

That writes `co2r_STUDY-01_20261105-010203.pdf` next to the file and prints the numbers. `--out report.pdf` chooses the name; `--skip 20` changes the seconds of rebreathing left out.

- **Page 1:** the study code, start time, length and subject size; the results (test phases, baseline means, slope with its 95 % confidence interval (Student t, n − 2 degrees of freedom) and standard error, r, r², x-intercept, the EtCO2 range fitted, the slope per kg and per m² when height and weight were entered, how many breaths were rejected and why (noisy signal, partial or impossible, isolated jump), not fitted or excluded by hand, alarms); the response plot, labelled with the slope, its 95 % confidence interval, r and r² (fitted breaths filled, baseline as rings, breaths outside the fit faint, excluded as crosses); EtCO2 and MV against time with the markers, each as a smooth line through the clean breaths; and how it was measured (source, firmware, the barometric pressure and whether it was looked up (and for where), typed in or the 760 mmHg default, the CO2 delay removed and a check of it: the median time from the start of expiration to the CO2 rise over the clean breaths, which is about 0.2–0.4 s of washout when the delay is right, with how many ms look not removed or removed too much when it is more than 150 ms off, gas-condition settings, alarm limits, when each channel was calibrated).
- **Following pages:** every second of the recording, from the first clean breath to the last, a minute down each column (two minutes a page; minutes with no breaths are left out). Each second has EtCO2, VT, RR and MV on the straight line between the clean breaths before and after it, the usual way breath-by-breath data are put on a second-by-second grid: a breath's values belong to the moment it ended, so a second at a breath's own time has that breath's values, and nothing is averaged. Where clean breaths are more than 15 s apart the seconds in between are blank. The last column is the part of the test of the breath the second is in: `baseline`, `calibration`, `not fitted` (the start of rebreathing), `fitted`, `after test`, `excluded` (by hand), `rejected` (by the noise screen; the values are interpolated across it) or `-` (before the baseline). The table of breaths is the **Breaths (.csv)** export.

The report is made by a small PDF writer inside the app (`co2response/storage/pdf.py`), so it needs nothing installed and works offline.
