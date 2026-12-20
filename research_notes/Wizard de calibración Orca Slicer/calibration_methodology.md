# Per-filament calibration methodology in Orca Slicer (domain model for a calibration wizard)

State as of 2026-12-19. Latest stable OrcaSlicer release: **v2.5.4, published 2026-12-14** (v2.5.0 on 2026-11-07, then 2.5.1, 2.5.2 and 2.5.3 roughly weekly) — [GitHub releases API](https://api.github.com/repos/OrcaSlicer/OrcaSlicer/releases). Source-code facts below were read from the `main` branch on 2026-12-19. Where I spot-checked against the `v2.5.4` tag, the default values match. The wiki pages (orcaslicer.com/wiki) carry **no version or date stamps**.

## Q1. Which calibration tests exist in Orca's Calibration menu, and which are per-filament vs per-printer?

### Takeaway
The Calibration menu in v2.5.4 has these entries: Temperature, Max flowrate, Pressure advance, Flow ratio, Retraction, Cornering, Input Shaping (Frequency and Damping), VFA and Calibration Guide. Tolerance is a "Handy Model", not a menu entry. Adaptive PA is a variant of the PA pattern test. Orca's guide says the five main tests are per-filament and the advanced ones are per-printer. There is **no** shrinkage calibration test, only the `filament_shrink` / `filament_shrinkage_compensation_z` settings.

### Cited Findings
- v2.5.4 `MainFrame.cpp` menu items: "Temperature", "Max flowrate", "Pressure advance", "Flow ratio", "Retraction", "Cornering", an "Input Shaping" submenu ("Input Shaping Frequency", "Input Shaping Damping/zeta factor"), "VFA", "Calibration Guide" — [MainFrame.cpp @v2.5.4](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/GUI/MainFrame.cpp)
- Internal enum `CalibMode`: `Calib_PA_Line, Calib_PA_Pattern, Calib_PA_Tower, Calib_Auto_PA_Line, Calib_Flow_Rate, Calib_Temp_Tower, Calib_Vol_speed_Tower, Calib_VFA_Tower, Calib_Retraction_tower, Calib_Input_shaping_freq, Calib_Input_shaping_damp, Calib_Cornering` — [calib.hpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/calib.hpp)
- The Flow ratio test has four variants in code: "Orca YOLO Flow Calibration" (`Orca-LinearFlow.3mf`), "Orca YOLO Flow Calibration - Perfectionist version" (`Orca-LinearFlow_fine.3mf`), and "Flowrate Test - Pass1/Pass2" (`flowrate-test-pass1/2.3mf`). The top pattern is passed as a parameter — [Plater.cpp `calib_flowrate`](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/slic3r/GUI/Plater.cpp)
- The Pressure Advance test has three methods: Line, Pattern and Tower. On belt printers only Tower is allowed ("PA Line and PA Pattern tests are not enabled yet on belt printers") — [Plater.cpp `calib_pa`](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/slic3r/GUI/Plater.cpp); [Orca wiki PA](https://www.orcaslicer.com/wiki/calibration/pressure_advance_calib)
- The Orca guide splits the tests into two groups. **Filament Calibration (per filament, repeat for each new filament)**: Temperature, Max Volumetric Speed, Pressure Advance, Flow Ratio, Retraction. **Advanced Calibration (optional, mostly per printer)**: Cornering, Input Shaping, VFA, Adaptive Pressure Advance. Tolerance is run last. The advanced tests "tune the printer rather than the filament" and only need repeating "after hardware changes" — [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)
- Tolerance test: "Add Handy Model" → "Orca Tolerance Test". It has 6 hexagonal holes (0.0, 0.05, 0.1, 0.2, 0.3, 0.4 mm) and a hex tester. The result is used to adjust X-Y hole compensation and X-Y contour compensation, which are **process** settings — [Orca wiki tolerance](https://www.orcaslicer.com/wiki/calibration/tolerance_calib)
- Shrinkage settings exist in the filament profile: `filament_shrink` ("Shrinkage (XY)", %, default 100, range 50–150, "94% if you measure 94mm instead of 100mm") and `filament_shrinkage_compensation_z` ("Shrinkage (Z)") — [PrintConfig.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/PrintConfig.cpp). The tolerance page lists them but gives no procedure — [Orca wiki tolerance](https://www.orcaslicer.com/wiki/calibration/tolerance_calib)
- Bambu Lab printers have a separate device-side "Calibration" tab (`TAB_ID_CALIBRATION`) in Orca's main frame — [MainFrame.cpp @v2.5.4](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/GUI/MainFrame.cpp)

### Inferences
- The wizard's per-filament core is 5 tests. Tolerance/shrinkage should be an optional "dimensional" step. Tolerance writes to process settings, not filament settings, unless the wizard converts a measured scale error into `filament_shrink`.
- A shrinkage step could be built by the wizard itself: print a known-size cube, measure it, and compute `filament_shrink = measured/nominal × 100`. That formula follows from the tooltip's example. Orca has no built-in shrinkage test.

### Gaps
- I did not read the dialog for the newer "Calib_Auto_PA_Line" mode. It is probably the Bambu printer-side auto PA line, but this is unconfirmed.
- I could not confirm whether the v2.5.x Flow ratio menu entry opens a dialog or submenus. The v2.5.4 menu shows one "Flow ratio" item, so the method is probably chosen in a dialog.

## Q2. Recommended order and dependencies; comparison with other guides

### Takeaway
Orca's current guide order is: (prerequisite: E-steps/rotation distance) → Temperature → Max Volumetric Speed → Pressure Advance → Flow Ratio → Retraction → [advanced, per printer: Cornering, Input Shaping, VFA, Adaptive PA] → Tolerance last. Ellis also puts PA before EM. Teaching Tech's video uses a different, older order (flow before retraction, and retraction before temperature).

### Cited Findings
- "Follow them in the order shown, as each test builds on the results of the ones before it." The guide assumes the extruder is already calibrated in firmware (E-steps or rotation distance) — [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)
- Reasons the guide gives for this order: Temperature sets the viscosity baseline. Max volumetric speed sets a safe flow limit so later tests don't under-extrude. PA comes before Flow Ratio because it is "the value most often wrong (or never calibrated at all)". Flow Ratio starts from the profile's value, so it is usually a small correction. Retraction comes after PA and Flow because both change nozzle pressure — [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)
- PA and Flow Ratio "affect each other slightly. If Flow Ratio changed a lot, rerun a quick Pressure Advance test." Adaptive PA tests should not exceed the acceleration limit found with Input Shaping — [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)
- "After completing the calibration process, remember to create a new project in order to exit the calibration mode." — [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)
- Ellis: "You should tune pressure advance first." Extrusion multiplier "is a per-filament setting" and should be tuned "at a minimum, per filament brand/type" — [Ellis EM](https://ellis3dp.com/Print-Tuning-Guide/articles/extrusion_multiplier.html). Ellis's menu order: Extruder calibration → First layer → PA → EM → Cooling → Retraction → … Max volumetric flow is under "Advanced Tuning" — [Ellis guide](https://ellis3dp.com/Print-Tuning-Guide/)
- Teaching Tech video chapters, per a search summary I did not verify against the video: frame check, PID, baseline, E-steps, flow rate, driver current, retraction, temperature, then acceleration and linear advance — [Class Central listing](https://classcentral.com/classroom/youtube-3d-printer-calibration-revolutionised-step-by-step-to-better-print-quality-147530/641c09c1023be)
- Conflict: a search-engine summary said Orca's guide "starts with max volumetric speed". The primary page I fetched starts with Temperature. I treat the fetched page as authoritative. The summary probably reflects an older wiki revision — [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)

### Inferences
- Dependency graph for the wizard: E-steps (precondition, outside the wizard) → Temp → MaxVol → PA → Flow → (optional PA re-check if |Δflow| is large) → Retraction → [Tolerance/Shrink]. Per-printer steps (Input shaping → Cornering → Adaptive PA) should be a separate track, run once per printer.
- The guide gives no numeric threshold for "Flow Ratio changed a lot". The wizard needs its own, for example |Δ| ≥ 0.03 (that number is my assumption).

### Gaps
- I found no authoritative written Teaching Tech order. The video chapters come only from a third-party listing.

## Q3. Per-test parameters, what to observe, value to read, formula, and destination setting keys

### Takeaway
Every test except Flow (blocks) and PA Line/Pattern (numbered lines) maps tower height to a value by `value = start + height × step`. All results go into the **filament preset**, except tolerance (process) and input shaping/cornering (printer/firmware). Defaults below come from `calib_default_params()`.

### Cited Findings

**Default parameters (source):** Temp tower 230→190 °C in fixed 5 °C blocks. Vol speed 5→20 mm³/s step 0.5. PA: start 0. End is 0.1 for Line/Tower DDE, 0.08 for Pattern DDE, and 1.0 for Bowden. Step is 0.002 for Line/Tower DDE, 0.005 for Pattern DDE, 0.02 for Line/Tower Bowden and 0.05 for Pattern Bowden. Retraction 0→2 mm step 0.1. VFA 40→200 mm/s step 10. Input-shaping frequency 15–110 Hz at damping 0.15. Damping 0–0.4 at 30 Hz. Cornering is 0–0.25 with junction deviation or 1–15 for jerk — [calib.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/calib.cpp). The temp 230/190 and PA 0.002/0.08/0.005 defaults also appear in [calib_dlg.cpp @v2.5.4](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/GUI/calib_dlg.cpp). The temp test only accepts 170–500 °C — [calib_dlg.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/slic3r/GUI/calib_dlg.cpp)

**1. Temperature tower**
- With "Auto-scale for nozzle" (default on), the tower is scaled to the nozzle and the layer height is half the nozzle diameter. Look for stringing, layer adhesion, overhang warping and bridging. "If a range of temperatures looks good, use its middle value". Use the upper end for high speed/flow — [Orca wiki temp](https://www.orcaslicer.com/wiki/calibration/temp_calib)
- Destination keys: `nozzle_temperature` ("Other layers") and `nozzle_temperature_initial_layer` ("First layer") — [PrintConfig.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/PrintConfig.cpp). The user reads the temperature of the best block. Blocks are 5 °C apart, starting from the start temperature at the bottom (code comment "in fixed 5 °C blocks").

**2. Max volumetric speed**
- Reprint with a higher end if the tower does not fail. Read three heights: gloss lost → Max external volumetric speed. Quality lost (walls deform, curves first) → Max volumetric speed. Failure → hotend limit. Formula: `Volumetric Speed = start + (HeightMeasured * step)`. Example with start 5 and step 0.5: 8.5 mm → 9.25, 36 mm → 23, 40 mm → 25. The value can also be read in Preview with the "Flow" color scheme. Margin: "reduce the Max volumetric speed by 10%-20% (or even further)" — [Orca wiki vol speed](https://www.orcaslicer.com/wiki/calibration/volumetric_speed_calib); the guide says 10–20% below — [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)
- Destination keys: `filament_max_volumetric_speed` (mm³/s, "cannot be zero") and `filament_max_external_volumetric_speed` (0 = no extra limit; "Set it to the highest flow at which this material still prints glossy") — [PrintConfig.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/PrintConfig.cpp)
- The test is printed in spiral (vase) mode, 1 wall, layer height = 0.8 × nozzle, with `slow_down_layer_time` forced to 0. Orca converts the mm³/s range into mm/s internally (step / mm3_per_mm, scaled by `filament_flow_ratio`) — [Plater.cpp `calib_max_vol_speed`](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/slic3r/GUI/Plater.cpp)

**3. Pressure Advance**
- Tower: examine corners and seams and measure the best height. `PA = Start + (Step × measured height)`, one step per mm. Example: 0 + 0.002 × 8 = 0.016. The tower does not depend on first-layer quality. Line: pick the most even line. Accuracy "depends heavily on first-layer quality". Pattern: one test or a batch with printed numbers, adapted from Andrew Ellis's generator. Marlin needs Linear Advance enabled in firmware. Bambu users should not select the "Flow calibration" option — [Orca wiki PA](https://www.orcaslicer.com/wiki/calibration/pressure_advance_calib)
- Destination keys: `enable_pressure_advance` (bool; tooltip: "auto calibration result will be overwritten once enabled") and `pressure_advance` (float, default 0.02, max 2; "Pressure advance (Klipper) AKA Linear advance factor (Marlin)") — [PrintConfig.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/PrintConfig.cpp)
- Klipper's own method: `TUNING_TOWER COMMAND=SET_PRESSURE_ADVANCE PARAMETER=ADVANCE START=0 FACTOR=.005` (DDE) or `.020` (long Bowden), with `SQUARE_CORNER_VELOCITY=1 ACCEL=500`. `pressure_advance = start + height × factor`. Typical values are 0.050–1.000. Above about 0.200 the extruder may skip. The value is persisted with `pressure_advance` in `[extruder]` — [Klipper docs](https://www.klipper3d.org/Pressure_Advance.html)

**3b. Adaptive PA (advanced)**
- Run a batch of PA Pattern tests over a grid of accelerations × speeds. Baseline: 1k/2k/4k × 50/100/150/200 mm/s = 12 tests, up to about 20. Use a PA step of about 0.001. Since 2.3.0 the batch dialog takes comma lists. Each sample prints its flow and acceleration. Model format: one line per test, `PA, flow(mm³/s), accel`, e.g. `0.036 , 3.84 , 1000`. Use at least 3 distinct flows and 3 distinct accelerations. Also set a median static PA as fallback. Klipper fix for dynamic PA artifacts: stable 0.13.0 or dev builds from 2024-07-11. On Marlin each M900 forces the planner to drain, which causes hesitation — [Orca wiki APA](https://www.orcaslicer.com/wiki/calibration/adaptive_pressure_advance_calib)
- Destination keys: `adaptive_pressure_advance` (bool), `adaptive_pressure_advance_model` (strings), `adaptive_pressure_advance_overhangs` and `adaptive_pressure_advance_bridges` — [PrintConfig.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/PrintConfig.cpp)

**4. Flow ratio**
- YOLO (recommended): 11 blocks using the Archimedean-chords top pattern. Recommended range [-0.05, +0.05] step 0.01. Perfectionist range [-0.04, +0.035] step 0.005. **Formula: `new = OldFlowRatio ± modifier`** (additive), e.g. 0.98 + 0.01 = 0.99. Look for the smoothest top, no gaps between arcs, and a minimal line between the inner spiral and the outer arcs. The inner spiral is printed last to show buildup — [Orca wiki flow](https://www.orcaslicer.com/wiki/calibration/flow_ratio_calib.html). The top pattern changed to Archimedean chords from Monotonic after v2.3.0 — [Orca site mirror](https://orca-website-dcl.pages.dev/wiki/calibration/flow-rate-calib)
- Legacy 2-pass: Pass 1 has 9 blocks. Pass 2 has 10 blocks with modifiers −9…0. **Formula: `new = OldFlowRatio × (100 + modifier) / 100`** (multiplicative, in %), e.g. 0.98 × 1.05 = 1.029, then 1.029 × 0.94 = 0.96726 — [Orca wiki flow](https://www.orcaslicer.com/wiki/calibration/flow_ratio_calib.html)
- Destination key: `filament_flow_ratio` (recommended range 0.95–1.05). It is separate from the process-level `print_flow_ratio` — [PrintConfig.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/PrintConfig.cpp)
- Ellis's method uses 30×30×3 mm cubes in EM steps of 1–2%, then 0.5%, judged by feel on the top surface. "If you can't decide, pick the higher EM." — [Ellis EM](https://ellis3dp.com/Print-Tuning-Guide/articles/extrusion_multiplier.html)

**5. Retraction**
- Defaults are 0→2 mm step 0.1 (DDE). For Bowden the wiki suggests 1→6 mm step 0.2. Pick "the shortest one that produces the cleanest tower". Read the value from the `Calib_Retraction_tower` G-code comment, not from `; retract`. PLA/ABS may need only 0.2–0.4 mm. Persistent stringing points to drying the filament or a leaking nozzle — [Orca wiki retraction](https://www.orcaslicer.com/wiki/calibration/retraction_calib)
- The test forces `use_firmware_retraction=false`, 2 walls, and a layer height of 0.05, 0.1 or 0.2 depending on the nozzle — [Plater.cpp `calib_retraction`](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/slic3r/GUI/Plater.cpp)
- Destination keys (filament overrides of the printer's retraction): `filament_retraction_length`, `filament_retraction_speed`, `filament_deretraction_speed`, `filament_z_hop`, `filament_wipe`, and others. A nil value means the override is disabled — [PrintConfig.cpp `filament_extruder_override_keys`](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/PrintConfig.cpp)

**6. Advanced / per-printer**
- Cornering: defaults are JD 0–0.25 (max 0.3) or jerk 1–15 (max 100, warning above 20). "Lower values = sharper corners but slower speeds". "High values may cause Layer shift" — [calib.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/calib.cpp), [calib_dlg.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/slic3r/GUI/calib_dlg.cpp). Most printers don't need it. Orca can't check the firmware's cornering limit — [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)
- Input shaping: frequency test 15–110 Hz, then damping 0–0.4. RRF takes a single frequency range for both axes. Automatic (accelerometer) calibration "is usually more accurate" — [calib.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/calib.cpp), [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)
- VFA: 40–200 mm/s step 10 — [calib.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/calib.cpp)

### Inferences
- The wiki does **not** give a height→value formula for retraction. Combining the tower's per-section structure with the defaults, `start + section_index × step` is likely, but the wizard should read the G-code comment or ask for the printed label. Do not hard-code a mm→value mapping.
- For the temp tower, the value is `start − 5 × block_index` counting blocks from the bottom. That follows from the "fixed 5 °C blocks" comment and start 230 > end 190, so the temperature decreases going up. This should be confirmed against the model.
- The wizard has to handle two flow formulas: additive for YOLO and multiplicative-% for Pass1/2. Mixing them up is a classic bug.
- The wizard must also set `enable_pressure_advance = true` when writing `pressure_advance`, or the value is not emitted.

### Gaps
- I did not read the VFA, input-shaping or cornering wiki pages in detail. I did not confirm which printer keys receive cornering results (likely `default_jerk`/`outer_wall_jerk` or `machine_max_junction_deviation`).
- I did not inspect the exact print-config overrides in `adjust_settings_for_flowrate_calib` (top layers, pattern).

## Q4. What can be automated or judged from a photo vs human judgment

### Takeaway
Numeric readout is automatable: compute the value from a reported height or label and write it to the preset. The judgment of which block or height is "best" is visual and subjective in every test. PA Pattern and YOLO flow are the most photo-friendly because each sample carries a printed number or modifier label.

### Cited Findings
- PA Line and Pattern print numbers (`print_numbers = mode != Calib_PA_Tower`) — [calib.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/calib.cpp)
- APA samples print their flow and acceleration parameters (2.2.0+) — [Orca wiki APA](https://www.orcaslicer.com/wiki/calibration/adaptive_pressure_advance_calib)
- The flow criteria are visual and tactile: smoothest top, no gaps between arcs — [Orca wiki flow](https://www.orcaslicer.com/wiki/calibration/flow_ratio_calib.html). Ellis judges by touch ("the top should feel noticeably smoother") — [Ellis EM](https://ellis3dp.com/Print-Tuning-Guide/articles/extrusion_multiplier.html)
- Vol speed: the "gloss lost" and "quality lost" heights need calipers or the Preview "Flow" slider — [Orca wiki vol speed](https://www.orcaslicer.com/wiki/calibration/volumetric_speed_calib)
- Bambu auto flow dynamics calibration is "fully automated" and its results are saved on the printer — [Bambu wiki (search snippet)](https://wiki.bambulab.com/en/software/bambu-studio/calibration_pa)

### Inferences
- Photo-assisted, with a vision model proposing and the user confirming: PA Pattern (corner sharpness per numbered line), YOLO flow (gaps or ridges per labeled block), PA Line.
- Measurement-based: towers (temp, vol speed, PA tower, retraction). The user enters a height in mm or a block number. A photo with a scale could help but is error-prone.
- Human-only: stringing and oozing severity, tactile top-surface smoothness, layer-adhesion and strength checks (snap test), dimensional fits (tolerance).
- The wizard can also skip tests. Temperature can be skipped when the profile's range is trusted. Max-vol can be skipped when a vendor value exists, but the guide warns vendors overstate it.

### Gaps
- I found no published accuracy data for photo or vision judgment of these test prints.

## Q5. Proposed intensity levels

### Takeaway
I could not find a published "quick / standard / thorough" scheme from Orca or the other guides. The levels below are my design proposal based on the dependency order and the guide's "optional/advanced" labels.

### Cited Findings
- Orca labels the five filament tests as the core set and the advanced tests as optional and mostly per printer. Tolerance runs last — [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide)
- Defaults for retraction and some PLA/ABS cases "often work well" and 0.2–0.4 mm may suffice — [Orca Calibration Guide](https://www.orcaslicer.com/wiki/guides/calibration_guide); [Orca wiki retraction](https://www.orcaslicer.com/wiki/calibration/retraction_calib)
- YOLO is a single pass and the recommended flow method. Perfectionist mode uses steps of 0.005 — [Orca wiki flow](https://www.orcaslicer.com/wiki/calibration/flow_ratio_calib.html)

### Inferences (proposal; times and material use are unsourced estimates and need measuring)
- **Quick** (known material, trusted profile): PA (Pattern for a single test, or Line) → Flow YOLO (recommended). About 2 prints.
- **Standard** (the Orca core set): Temp → MaxVol → PA Pattern → Flow YOLO → Retraction, plus a quick PA re-check if Δflow is large. About 5–6 prints.
- **Thorough**: Standard, plus Flow YOLO Perfectionist or Pass 2, Adaptive PA (12–20 pattern tests), a second MaxVol run with a higher end value, and Tolerance/Shrinkage (XY/Z). The per-printer track (Input shaping → Cornering → VFA) is offered once per printer, not per filament.

### Gaps
- I found no sourced print times or filament use (g) for any Orca test. These need measuring from slicing the bundled 3mf/drc models (`resources/calib/...`) with typical profiles.

## Q6. Printer/firmware-specific differences

### Takeaway
Orca stores PA per filament and injects it as G-code at print time. The command depends on firmware flavor: Klipper `SET_PRESSURE_ADVANCE`, Marlin `M900 K`, RRF `M572`, Repetier `M233`, and Bambu `M900 K… L1000 M10`. Bambu printers can also run on-printer auto calibration and store K values on the printer. That path is separate from Orca's manual tests, and the two can override each other.

### Cited Findings
- `GCodeWriter::set_pressure_advance` emits: BBL `M900 K<pa> L1000 M10`. Klipper `SET_PRESSURE_ADVANCE ADVANCE=<pa> EXTRUDER=extruder[N]` (keeping the space before ';' for Anycubic's Klipper port). RRF `M572 D<tool> S<pa>`. Repetier `M233 X<pa> Y<pa>`. Marlin 2 `M900 K<pa> T<tool>`. Legacy Marlin and others: `M900 K<pa>` — [GCodeWriter.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/GCodeWriter.cpp)
- PA is only emitted when `enable_pressure_advance` is true for that filament. Adaptive PA requires both `adaptive_pressure_advance` and `enable_pressure_advance` — [GCode.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/GCode.cpp)
- Klipper's persistent PA lives in `[extruder] pressure_advance`. Orca's per-filament `SET_PRESSURE_ADVANCE` overrides it at runtime — [Klipper docs](https://www.klipper3d.org/Pressure_Advance.html); [GCodeWriter.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/GCodeWriter.cpp)
- Marlin: Linear Advance must be enabled in firmware (M900) — [Orca wiki PA](https://www.orcaslicer.com/wiki/calibration/pressure_advance_calib). With adaptive PA, each M900 causes the toolhead to stop — [Orca wiki APA](https://www.orcaslicer.com/wiki/calibration/adaptive_pressure_advance_calib)
- Bambu: automatic flow dynamics calibration is fully automated and the result is saved on the printer. A K value above about 0.04–0.05 is a signal to clean the extruder and hotend. The wiki notes about 10% jitter — [Bambu wiki (search snippet; page returned HTTP 402 on fetch)](https://wiki.bambulab.com/en/software/bambu-studio/calibration_pa). Users report about 30 K-value slots, results from the start-of-print auto calibration not being saved, and the need to uncheck "Flow Dynamics Calibration" to use a stored K. These are forum reports, not official — [Bambu forum](https://forum.bambulab.com/t/is-k-factor-flow-dynamics-saved-per-filament-type/50173)
- Orca warns Bambu users not to select the "Flow calibration" option in the print dialog during manual tests, and that enabling PA in the filament overwrites the auto calibration result — [Orca wiki flow](https://www.orcaslicer.com/wiki/calibration/flow_ratio_calib.html); [PrintConfig.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/PrintConfig.cpp)
- Belt printers can only use the PA tower and get a special temp tower ("Standard" sectioned or "Overhang" inverted-L) — [Plater.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/slic3r/GUI/Plater.cpp); [Orca wiki temp](https://www.orcaslicer.com/wiki/calibration/temp_calib)

### Inferences
- For Klipper/Moonraker (the user's first target), the wizard only needs to write filament-preset keys and enable PA. Orca handles emission. Uploading and printing the calibration G-code via Moonraker is firmware-agnostic.
- For Bambu, the wizard should offer two paths: (a) printer-side auto calibration, with no Orca filament keys written, or (b) manual Orca tests with `enable_pressure_advance=true`. It must warn the user to disable "Flow Dynamics Calibration" in the print dialog.
- Prusa (Marlin-based Prusa firmware) falls under the Marlin M900 branch. I did not research Prusa-specific LA (K) ranges.

### Gaps
- I did not research Prusa-specific Linear Advance (Prusa firmware K ranges, MK4 vs MK3). I did not check whether Orca handles Bambu flow-rate auto calibration (X1 lidar) in its Calibration tab.
- The Bambu wiki page could not be fetched (HTTP 402). Bambu facts come from search snippets and forums.
