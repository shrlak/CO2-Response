# Quick start: running a test

One page for the operator, for the Uno R4 board. It assumes the board is wired, the firmware is on it and the app is installed ([README §2–3](README.md#3-running-a-session-step-by-step)). **Research use only: never a basis for a clinical decision.** Keep a certified CO2 monitor on the subject as the primary alarm. Follow the approved protocol and [docs/safety.md](docs/safety.md).

## 1. Connect (2 min)

1. Plug the **flow sensor cable** into the laptop, and the **Arduino** through the USB isolator. Plug in the pump's power.
2. Open the app (or [the website](https://shrlak.github.io/CO2-Response/) in Chrome or Edge) and press **Connect Arduino (USB)**. The header shows about **100 Hz** and the firmware.
3. **Settings > Connection > Flow sensor cable:** choose its port and turn on **Use the flow cable** (the app remembers this). The card says `Connected: SFM3300-D`.
4. **Settings > Connection > Hardware check.** Every item should pass. Fix any failure before you go on: each one says how.

## 2. Zero (3 min, every session)

5. **Flow:** cap the mouthpiece, with the pump running. The flow shown is the sample flow (about 0.2 L/min). In **Settings > Calibration**, on the flow card, press **Zero now (no flow)**, then **Save calibration**. Uncap.
6. **CO2:** turn the stopcock to room air (fresh air, not the room you have been breathing in) for a minute, then **Settings > Connection > CO2 sensor zero > Zero in room air**. Turn the stopcock back to the breath.
7. **Settings > General:** the **barometric pressure** says *Looked up: … mmHg* (about 735 in Pittsburgh). If it says not looked up, enter the lab's elevation or type the pressure from a lab barometer.
8. **Settings > Alarms:** check the limits (warning 60 mmHg, stop 65 mmHg), press **Arm audio** until it is green, then **Test alarm**. You must hear the tone and see the board's LED.

## 3. Baseline (3–5 min)

9. Enter the **study code** (never a name, MRN or date of birth), and height and weight if wanted. Press **● Record**.
10. The subject breathes room air through the mouthpiece, nose clip on, valve on **room air**.
11. After a minute of quiet breathing, the first time on this sample line: **Settings > General > Use measured delay** (under CO2 signal delay). It lines each breath's CO2 up with its flow.
12. Press **Start baseline**. Wait until the line beside the keys says breathing is **steady**.

## 4. Rebreathe (up to 5 min)

13. Turn the valve to the **bag**. The reed switch on the valve marks the start of rebreathing; without it, press **Start rebreathing**. The subject takes the coached deep breaths. The first 30 s and the first 4 breaths are not fitted.
14. Watch the **Ventilatory response** tab: the slope, r and the points rising. Click a point to take out an erratic breath (a cough, a swallow).
15. **End the test** when any of these happens: the **amber warning** (60 mmHg), the subject asks, the CO2 stops rising, or the time limit (5 min). Turn the valve to **room air** (the reed switch marks the end; without it, press **End test**). At **STOP TEST (red)**, or if anything is wrong, turn the valve at once; **Emergency stop** marks it.
16. Let the subject recover on room air for a minute or two, then press **■ Stop rec**.

## 5. Report (2 min)

17. **Settings > Recordings:** open the session. Check the response plot, and click out any breath that should not be fitted (the file remembers it).
18. Press **CO2 response report (.pdf)**. On page 1, check:
    - **Breaths:** how many were rejected and why. Many *noisy signal* rejections mean a leak, a kinked sample line or water in the filter.
    - **CO2 rise after exp. start:** *delay looks right*. If it says *about N ms not removed*, the CO2 delay was wrong: use **Use measured delay** before the next test.
    - **Barometric pressure:** *looked up* or *entered by hand*, not *(default)*.
    - **r²** and the **EtCO2 range fitted:** a short range (under about 10 mmHg) gives an unreliable slope.

## If something goes wrong

| You see | Do this |
| --- | --- |
| DEVICE DISCONNECTED | Plug the USB cable back in: the app reconnects, and the recording carries on in the same file |
| FLOW SENSOR NOT ANSWERING | The cable is not chosen, not plugged in, or the sensor is not clipped into it |
| CO2 SENSOR NOT ANSWERING | Check the sensor's wires and power (README: [If something does not work](README.md#if-something-does-not-work)) |
| SIGNAL TOO NOISY | Check the mouthpiece seal, the nose clip, the sample line and the filter |
| Inspiration reads negative | **Settings > Connection > Flow sensor cable > Flow direction > Reversed** |
| The app freezes or closes | The board's LED flashes within 3 s: turn the valve to room air yourself |

More detail: [README](README.md) · [calibration](docs/calibration.md) · [wiring](docs/wiring.md) · [safety](docs/safety.md) · [the file and the report](docs/data-format.md).
