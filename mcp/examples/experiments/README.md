# Experiment templates — electrical engineering research

Ready-to-run `experiment_run` templates for the Hantek 6022BL. Each JSON
file is an envelope `{meta: {...}, steps: [...]}`: `meta` carries title,
purpose, wiring/setup, safety and expected results; `steps` is the exact
step list the MCP `experiment_run` tool executes (configure → capture →
measure/assert/decode). Pass the whole file content as `steps_json`, or
load it in Python and call `DeviceManager.experiment_run(template)`.

> **Safety first.** Direct input limit is **±5 V at the BNC** (~±50 V
> with a 10x probe). The probe ground is USB/PC ground — never clip it
> to mains, a floating high side, or a bridge node. Logic-analyzer
> inputs take logic levels only. These templates have **not been
> validated on real hardware**; limits in asserts are plausible starting
> points — edit them to your circuit before trusting a pass/fail.

| # | Template | What it answers |
|---|---|---|
| 01 | cal-output-selftest | Is probe/trigger/measurement sane? (0/2 V, 1 kHz) |
| 02 | power-supply-ripple | 5 V supply ripple Vpp + switching frequency |
| 03 | load-step-brownout | Rail dip under load step vs brownout threshold |
| 04 | current-shunt-power | Current via shunt (I=V/R), power P=V·I, energy |
| 05 | pwm-duty-jitter | PWM frequency/duty, period jitter over repeats |
| 06 | button-bounce | Contact bounce duration for debounce sizing |
| 07 | rc-filter-bode | RC gain/phase sweep 32 Hz–100 kHz (square-wave caveat) |
| 08 | rlc-resonance-ring | Ringing frequency, Q from decay, snubber check |
| 09 | buck-converter | Ripple, switching freq, efficiency vs manual load |
| 10 | motor-pwm-backemf | Motor PWM, current ripple, back-EMF plateau |
| 11 | led-flicker | Flicker frequency + modulation depth |
| 12 | crystal-oscillator | Clock frequency/amplitude/startup |
| 13 | audio-thd | FFT/THD and clipping onset |
| 14 | battery-discharge-trend | Long CC/CV trend, capacity by integration |
| 15 | solar-panel-iv | I–V points by manual load stepping |
| 16 | uart-decode | UART bytes/ASCII + framing (logic) |
| 17 | spi-decode | SPI words per CS frame (logic) |
| 18 | i2c-decode | I2C address/data/ACK (logic) |
| 19 | encoder-quadrature | Encoder direction/counts/bounce (logic) |
| 20 | noise-emi-grounding | Noise floor vs grounding technique |

Scope templates assume the H/P switch in **H** (oscilloscope), logic
templates in **P** (logic analyzer) — flip only while unplugged.
`meta.simulator_runnable` marks templates the test-suite also executes
against the simulator; the rest are validated structurally (parse +
known steps) and need the real bench.
