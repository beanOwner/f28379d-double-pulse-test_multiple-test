# F28379D Double Pulse Test

Firmware and desktop GUI for running a **double pulse test (DPT)** on a power
switch with the TI **TMS320F28379D** (C2000). Enter the test values in the
GUI. It calculates the EPWM timing, checks it against safety limits, writes
the firmware configuration, then builds, loads and runs the test through Code
Composer Studio (CCS).

![Timing diagram](docs/timing_diagram.png)

> ⚠️ **High-voltage test equipment.** A double pulse test drives large
> currents through a power stage at DC-link voltages of up to several hundred
> volts. Check your power stage, isolation, probes and bench limits before
> every run. The GUI checks the timing and the expected peak current, but it
> cannot measure or limit the real bus voltage or current.

---

## Features

- **One-click workflow:** write the config header, build `Double_Pulse_Test.out`,
  then connect, load and run on the target from the GUI.
- **Live timing preview:** Counter, u_GSa, u_GS2 and i_L are redrawn as you
  type, along with t1, t4, idle, I_peak and CMPA / CMPB / TBPRD.
- **Safety checks before any build:** the GUI rejects input combinations the
  firmware cannot run, and inputs whose expected peak current is above your
  limit.
- **High-DPI aware:** sharp rendering on 125 % or 150 % Windows displays.
- **Standard library only:** the GUI needs no `pip install`.

## Repository structure

```
.
├── DPT_GUI.py                    # Tkinter GUI: inputs, preview, build and run
├── DPT_CCS_Session.mjs           # CCS scripting: validate, load, run, stop
├── Double_Pulse_Test/            # CCS project
│   ├── DPT_main.c                # EPWM setup and DPT timing calculation
│   ├── DPT_gui_config.h          # Test parameters, written by the GUI
│   ├── targetConfigs/
│   │   └── TMS320F28379D.ccxml   # Debug probe / target configuration
│   └── CPU1_RAM/                 # Build configuration (makefile)
└── docs/
    └── DPT_Timing_Summary.pdf    # Full derivation of the timing equations
```

## Requirements

| Item | Version / notes |
|---|---|
| Target | TMS320F28379D (e.g. LAUNCHXL-F28379D or controlCARD) |
| Code Composer Studio | 20.x (the GUI looks for `C:\ti\ccs*`) |
| C2000Ware | Version used by the CCS project (driverlib) |
| Python | 3.9 or newer, with Tcl/Tk (tick *tcl/tk* in the Windows installer) |
| Debug probe | XDS100 / XDS110 matching the `.ccxml` |

## Quick start

1. Clone the repository:
   ```bash
   git clone https://github.com/<your-user>/f28379d-double-pulse-test.git
   ```
2. Import `Double_Pulse_Test` into CCS once and build it to check that the
   project and C2000Ware paths resolve.
3. Start the GUI:
   ```bash
   python DPT_GUI.py
   ```
4. Check the CCS installation, project, `.ccxml` and session script paths,
   then press **Validate Connection**.
5. Enter the test parameters, check the waveform preview, and press
   **Start Test**. Confirm the summary dialog to build and run.

## Test parameters

| Input | Range | Meaning |
|---|---|---|
| Voltage V | 100 to 800 V | DC-link voltage. Must match the real bus voltage. |
| Change in current ΔI | 1 to 100 A | Target current at the end of the first pulse |
| Inductance L | 1 to 100 µH | Load inductor |
| Second pulse ON-time t3 | 1 to 10 µs | Length of the second pulse |
| Pulse gap t2 | 1 to 50 µs | Gap between the pulses, must be longer than t3 |
| Max peak current | 1 to 500 A | Safety limit (DUT or probe rating) |

The GUI writes these values to `Double_Pulse_Test/DPT_gui_config.h` as
`DPT_CONFIG_*` macros.

## How the timing works

The EPWM counts **up and down**. The counter turns around at TBPRD, in the
middle of the second pulse. With `k = EPWM_COUNTS_PER_US` (100 counts/µs at
100 MHz TBCLK):

```
t1    = L · ΔI / V                 first pulse (current rises 0 → ΔI)
CMPA  = round(t1 · k)
CMPB  = CMPA + round(t2 · k)
TBPRD = CMPB + round(t3 · k / 2)   ≈ (t1 + t2 + t3/2) · k

I_peak = ΔI + V · t3 / L
t4     = t1 + t3                   current decays to 0
idle   = t2 − t3
```

| Counter event | u_GSa | u_GS2 |
|---|---|---|
| 0 | ON | ON |
| CMPA, going up | ON | OFF (turn-off measured) |
| CMPB, going up | ON | ON (turn-on measured) |
| CMPB, going down | OFF | OFF |

**Example:** 400 V, 20 A, 60 µH, t2 = 4 µs, t3 = 1 µs gives
t1 = 3 µs, CMPA = 300, CMPB = 700, TBPRD = 750 and I_peak = 26.7 A.

See [`docs/DPT_Timing_Summary.pdf`](docs/DPT_Timing_Summary.pdf) for the full
derivation, the event table and all assumptions.

### Checks the GUI runs before a build

- t2 > t3, so the current reaches 0 before the next period
- t1 is at least 1 count (10 ns)
- TBPRD ≤ 65535 (16-bit register)
- I_peak ≤ max peak current

## Configuration

`EPWM_COUNTS_PER_US` must be **the same in the firmware and in `DPT_GUI.py`**,
and it must match the real prescaler setting:

```c
EPWM_setClockPrescaler(base, EPWM_CLOCK_DIVIDER_1, EPWM_HSCLOCK_DIVIDER_1);
```

After reset, HSPCLKDIV defaults to /2. If the firmware does not set it to /1,
the real k is 50 and every pulse runs **twice as long** as calculated.

## Assumptions and limitations

- The firmware does not set the bus voltage. The entered V is only used to
  calculate t1.
- The current droop during t2 is ignored, so I_peak is a worst-case estimate.
- t4 = t1 + t3 assumes the current falls with the same |V|/L slope it rose
  with.

## License

Add a license of your choice (for example MIT) as `LICENSE`.
