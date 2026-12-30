<p align="center"><img src="assets/banner.png" alt="Filament Calibrator: guided per-filament calibration for OrcaSlicer. Temperature, max flow, pressure advance, flow ratio and retraction." width="100%"></p>

# orca-filament-calibrator

Guided per-filament calibration wizard plugin for OrcaSlicer 2.5+. It walks you through the calibration tests, turns what you read off each print into profile values, and writes them into the filament profile.

The UI is in English, Spanish, Brazilian Portuguese, German, Russian or Simplified Chinese, following Orca's language. Any other language falls back to English.

## Demo

<p align="center"><img src="assets/demo.gif" alt="Demo: pick the filament and level, follow each test with the exact values for Orca's dialog, pick the best result, then review the summary and Basic information and apply the profile" width="100%"></p>

[Full-resolution video](assets/demo.mp4)

<details>
<summary>More steps</summary>

| Next to Prepare | Summary next to Prepare |
|---|---|
| <img src="assets/screenshots/panel-step.png" alt="Prepare tab with the temperature tower on the plate and the wizard docked on the right, showing the Temperature step" width="320"> | <img src="assets/screenshots/panel-summary.png" alt="Prepare tab with the wizard docked on the right, showing the calibration summary with the values before and after" width="320"> |

| Start | Temperature |
|---|---|
| <img src="assets/screenshots/start.png" alt="Start screen: brand, filament and how thorough to be, with the Open next to Prepare button" width="320"> | <img src="assets/screenshots/step-temperature.png" alt="Temperature step with the dialog values, the chosen block and the values it will save" width="320"> |

| Max volumetric speed | Pressure advance |
|---|---|
| <img src="assets/screenshots/step-max-flow.png" alt="Max volumetric speed step with a measured height and the computed value" width="320"> | <img src="assets/screenshots/step-pressure-advance.png" alt="Pressure advance step with the PA Pattern dialog and the PA values to pick from" width="320"> |

| Flow ratio | Retraction |
|---|---|
| <img src="assets/screenshots/step-flow-ratio.png" alt="Flow ratio step with the YOLO dialog and modifiers from -0.05 to +0.05" width="320"> | <img src="assets/screenshots/step-retraction.png" alt="Retraction step: height measured with calipers turned into a retraction length" width="320"> |

| I have a problem | Original values restored |
|---|---|
| <img src="assets/screenshots/start-problem.png" alt="Start screen in I have a problem mode, with the list of print symptoms to pick from" width="320"> | <img src="assets/screenshots/restored.png" alt="Start screen after cancelling, confirming which original values were restored" width="320"> |

| Resume an unfinished calibration | Summary |
|---|---|
| <img src="assets/screenshots/resume.png" alt="Filament Calibrator tab offering to resume an unfinished session or start over" width="320"> | <img src="assets/screenshots/summary.png" alt="Calibration summary: each setting before and after, and the profile's Basic information" width="320"> |

</details>

## What it does

The plugin adds a **Filament Calibrator** tab to Orca's main window. In it:

1. **Pick the filament** (brand → filament) and how thorough to be, or tell it what goes wrong in your prints (see [I have a problem](#i-have-a-problem)).
2. **Run each test.** For every step the wizard shows:
   - what the test corrects and how to pick the best value (collapsible tips). For the height-measured tests (max flow, retraction) the tip includes a worked example with that step's real values;
   - a copy of Orca's calibration dialog with the exact values to enter, tuned to the filament type. For example, PLA Silk gets a lower max-flow range and TPU a wider PA range.
3. **Enter the result:** pick the block or pattern you liked, or type a height measured with calipers. The wizard shows the values it will save, and you can edit them, for example to use a different first-layer temperature. If the reading lands at the end of the range (the whole retraction tower strings, or max flow never failed), an orange note says what to do instead; you can still save.
4. **Values are applied right away,** so the next test prints with them. In 2.5.x plugins can't save, so before the next test the wizard shows, step by step, how to save the filament in Orca, and checks that you did. Then, when the test asks about modified presets, you press **Discard**: only the previous test's settings are dropped. The wizard also undoes what each Orca test writes into the filament (the temperature, max flow and pressure advance tests change temperatures, max volumetric speed, layer-time slowdown, wipe and retraction on layer change), so none of it is saved with your results.
5. **Finish:** review the profile's *Basic information*, the same fields as Orca's filament editor (type, vendor, color, diameter, density, shrinkage, price, temperatures). Type a new vendor if the brand doesn't exist yet. Name the profile and save it. Until it is saved, an orange box reminds you that the values are only applied.

Your progress is saved after every step: switch tabs, or close Orca mid-calibration, and resume later. Each open Orca window keeps its own calibration. A second Orca starts fresh and leaves the first one's alone. A calibration left in an Orca that was closed is offered to the next Orca you open.

**Next to Prepare.** Orca's calibration dialogs open in the *Prepare* tab and block the rest of the window, so you can't go back to the wizard's tab to compare values. **Open next to Prepare** (on the start screen and on every step) opens the wizard as a panel beside the 3D view in Prepare. Move it, resize it or float it; Orca remembers where you left it. The tab and the panel show the same thing, and you can answer from either. In Orca 2.5.x switch to Prepare yourself; with `orca.host.tools` the wizard switches for you.

**Changed your mind?** *Cancel* offers **Restore original values**: it puts back the values the filament had before the calibration, for every setting the wizard or one of its tests changed. A setting the calibration did not touch keeps what it has now, even if you changed it in Orca meanwhile. A test is recognised by the values Orca writes for it (the temperature tower's start in both temperatures, at least 200 mm³/s and 0 s layer time for max flow, wipe and retract on layer change off for the pressure advance pattern, or 1 s layer time for its tower), and only when it changed every one of those settings and at least one still shows its value; when the wizard launches the test itself it remembers what the test changed, so nothing has to be deduced and a value you had already set to the same number, even in one variant only, stays yours. Any other value is taken as yours and kept, also one you changed after the test ran. The only exception: a layer time you set to exactly 1 s on the pressure advance step is taken as the tower's. *Back* also undoes the test of the step you leave, before asking you to save.

**Past calibrations** are listed on the start screen with their date, printer and values. **Apply again** selects that filament and writes those values back, for example after a profile was overwritten.

**Copy to ask an AI for help** (on each step, in the summary and for each past calibration) copies a Markdown text to paste into an AI such as Claude or ChatGPT when the results do not convince you: a ready-made request, your setup, the filament values at start and after the tests, and for each test the Orca test and range, your reading, the formula with your numbers and the result. It also lists the steps you undid with Back and what you picked when Orca discarded values, and ends with the filament values Orca has right now, so a discarded or outside change shows up. It goes straight to the clipboard. If Orca cannot copy it, the text appears so you can edit it, add what you see in your prints and copy it by hand. For a past calibration, the text is for the entry you clicked even if the history changed meanwhile, and it says which printer, extruder variant and extruder type it was calibrated with, apart from your current setup, where an extruder type Orca does not report is left out. The summary's text leaves out Orca's current values when another filament or variant is selected. A calibration saved by an older version has only its final values, and the text says so. Only calibration settings go in: no print hosts (an IP address in the printer preset name is removed), accounts or paths. Nothing is sent anywhere.

**Check with a Benchy** (on the start screen) is for reviewing a profile, or for when a Benchy you printed came out wrong. It says where to get the model (Orca already includes it: right-click an empty spot on the plate → Add Handy models → 3DBenchy; otherwise the model site of your printer's brand, or 3dbenchy.com, shown as text with a Copy button). Then you check seven parts: chimney, hull sides, corners, hull layers, cabin roof and bow, dimensions (60 × 31 × 48 mm) and base. Each one is Good, Bad or Not sure, and Not sure counts as good. The result gives the likely cause and what to do for each bad part, and **Calibrate this** starts [I have a problem](#i-have-a-problem) with the matching symptoms. The base, and the fan part of bridges, are advice only, since the plugin does not calibrate them. This mode writes nothing. Copy to ask an AI for help adds the bad parts to the text.

**Copy diagnostics** (on each step and on error screens) copies the plugin and Orca versions, the printer, the filament and the session, without print hosts or credentials, to paste into a bug report. Nothing is sent anywhere.

### Levels

| Level | Tests |
|---|---|
| Quick | Pressure advance, Flow ratio (YOLO) |
| Standard | Temperature, Max volumetric speed, Pressure advance, Flow ratio (YOLO), Retraction |
| Thorough | Like Standard, with 2-pass flow ratio (coarse + fine) |
| Custom | The ones you tick, from Thorough's list. They all start ticked. Flow ratio has a choice inside: the one-test YOLO or the two passes (the default), never both. The two passes go together, since the second refines the first. They run in the usual order, whatever order you tick them in. |

When the flow ratio tests are done, if the final flow ratio is 0.03 or more away from the one pressure advance was measured with, Standard and Thorough repeat the pressure advance test once. Custom does too, but only if you picked pressure advance. Quick never repeats it, to stay quick.

**Back** shows what you entered in the earlier steps; looking changes nothing in the filament. If you correct a reading, only the values of that test are updated: later tests keep their results, because each was measured on its own print. **Repeat from this test** undoes that test and the ones after it, also in the filament, so you can print it again. If you change your mind, **Recover my results** brings back the undone results without printing.

Pressure advance is asked a second time when the flow tests move the flow ratio by 0.03 or more, because pressure advance depends on it. The step says so.

### I have a problem

Pick one or more symptoms and the wizard runs only the tests that fix them, in the usual order:

| Symptom | Tests |
|---|---|
| Strings or oozing between parts | Temperature, Retraction |
| Gaps between lines or a rough top surface | Flow ratio (YOLO) |
| Bulging or rounded corners, gaps after corners | Pressure advance |
| Under-extrusion only in fast sections | Max volumetric speed |
| Layers splitting or brittle parts | Temperature |
| Part bigger or smaller than the model | Part size: no test print; measure a part you already printed |
| Holes too small or parts that do not fit | Part size, then Holes and contours (guide only, see below) |
| Part sticks too hard to the PEI plate | Bed temperature: no test print; lowers the bed temperature for the plate you use |

**Bed temperature:** pick Smooth PEI or Textured PEI. The plate selected in Orca's plate bar comes pre-selected, or else the one you picked last time. The wizard suggests 5 °C less, at most 20 °C less and never below a per-material minimum (PLA 45, PETG 60, ABS/ASA 80 °C). The first-layer temperature keeps its difference from the other layers, but does not drop below that minimum. If the plate is already at the minimum, the step says so and you can leave it as it is. If the filament has 0 for that plate (unsupported), the step says so. Before lowering it, let the plate cool before removing the part; with PETG or TPU on smooth PEI, use glue stick as a release layer instead.

**Holes and contours** writes nothing. Its settings (`xy_hole_compensation`, `xy_contour_compensation`) live in the process profile, which the wizard does not edit. It explains how to build a 20 × 20 × 5 mm cube with a 10 mm hole in Orca (Add Primitive → Cube, Add Negative Part → Cylinder), takes your measurements (outer width in X and in Y, and the hole) and shows the values to enter under Quality → Precision, already added to the ones you have. It uses the average of X and Y, and warns when they differ by more than 0.1 mm, since one setting cannot fix both axes.

Other filament settings only. Elephant's foot, cooling and similar problems belong to the process profile.

### Profile settings written

`nozzle_temperature`, `nozzle_temperature_initial_layer`, `filament_max_volumetric_speed`, `enable_pressure_advance`, `pressure_advance`, `filament_flow_ratio`, `filament_retraction_length`, `filament_retraction_speed` (only if you edit it in the retraction step), `filament_shrink` from *Part size*, and `hot_plate_temp` + `hot_plate_temp_initial_layer` (smooth PEI) or `textured_plate_temp` + `textured_plate_temp_initial_layer` (textured PEI) from *Bed temperature*. Plus any *Basic information* field you changed in the summary (`filament_type`, `filament_vendor`, `default_filament_colour`, `filament_diameter`, `filament_density`, `filament_shrink`, `filament_cost`, …). Fields you leave unchanged are not touched. A retraction setting that was empty in the filament (using the printer's value) is shown as “printer value”, and *Restore original values* leaves it empty again.

### How values are computed

| Test | From your reading |
|---|---|
| Temperature | The temperature of the chosen block. The first layer keeps its difference: `chosen + (current first layer − current other layers)`. Both can be edited. |
| Max volumetric speed | `(start + height × step) × 0.85` (15% safety margin). The height goes up to `(end − start + 1) / step`, where Orca cuts the tower. |
| Pressure advance | The value printed next to the chosen pattern. If several look the same, tick them all: their average is used (0.02 and 0.025 give 0.0225); patterns with a gap between them are refused. |
| Flow ratio YOLO | `current + modifier` |
| Flow ratio 2-pass | `current × (100 + modifier) / 100`. You tick every block that ties: pass 1 uses the highest, pass 2 the average. See below. |
| Retraction | `start + floor(height − 0.4) × step`, the same formula Orca uses to build the tower. *Will save* shows the tower section your height falls in, since the base and the top keep the first and last length. The current retraction speed (the printer's, if the filament has none) is shown for editing; the tower does not test speed. |
| Part size | `current shrinkage × measured / model size`, kept within Orca's 50–150%. It is computed from your two measurements as decimals and rounded once, so 78.46 / 80 gives 98.08 and not 98.07; *Will save* shows the two measurements. |
| Bed temperature | The temperature you enter; the first layer keeps its difference (`chosen + (current first layer − current plate)`), not below the material minimum |
| Holes and contours | `hole = current + (10 − measured hole) / 2`, `contour = current + (20 − measured width) / 2`. Halved because Orca moves each edge, so the diameter changes twice the value. Shown only, never written. |

Results are rounded as decimals, half up (4.25 → 4.3), not with binary floating point. *Will save* shows the formula with your numbers; when a limit changed the result (the bed minimum, the 50–150% shrinkage range), it shows the raw value and the limit (plain rounding is not a limit), for example `= 35 → 45 °C (material minimum)`. Every value is checked against Orca's limits before it is written (for example flow ratio above 0 and up to 2, pressure advance 0–2), whether it was computed or edited by hand.

In the two flow passes it is common not to see a difference between neighbouring blocks, so you tick all that tie. In pass 1 the highest one is used: pass 2 tests 0 to −9 % from it, so it covers both. In pass 2 the average of the ticked ones is used (−2, −3 and −4 give −3 %). Blocks with a gap between them are refused, so you check them again. If pass 1 had a single winner and pass 2 gives −5 % or less, pass 2 lands near the pass 1 block you turned down, so the wizard asks whether they looked almost the same (after any question about discarded values, so the values on its buttons use the profile you chose, and the value on the button you pick is the one saved, even if you had edited the result; if the flow ratio changes in Orca while the question is open, it is asked again with the new values): *yes* uses the midpoint between the two passes, *this one is clearly better* uses pass 2 as read, and *not sure* uses the midpoint and suggests running YOLO later. The summary marks that flow ratio as approximate, and the export lists the ticked blocks and the answer. Next to the blocks of every flow test there is a short guide to read them: light from the side, a fingernail over the surface, gaps mean too little material and ridges too much. If the filament's name says it is transparent (transparent, translucent, clear, crystal), a warning says it is harder to read and that ties are normal.

A result also depends on what the part was printed with. If the shrinkage changes in Orca between starting the calibration and entering the measurement, the wizard asks which value the part was printed with and computes from that one. The same goes for the process profile's X-Y compensation between showing the Holes and contours step and entering the measurement. Shrinkage is checked again before saving: if it changed in Orca after the step, the wizard asks before writing, unless you edited it in the summary. If the wizard generated the YOLO or max flow test, the flow ratio then changes and you continue with the profile Orca has now, the test counts as made with that profile; a change to another setting keeps the flow from the launch. The question names what changed (shrinkage, X-Y compensation or both); another setting that changed too, such as the temperature, is asked about first in a separate question. Every step that writes first checks that the filament selected in Orca is the one being calibrated, with the same printer and extruder variant; otherwise it writes nothing. If you saved a system preset as a copy, the wizard asks once whether the selected profile is that copy and then continues with it. A calibration started with an older version asks once which printer and variant it is for. *Reapply* from the history asks before writing when the printer or variant differs from the calibration's; cancelling leaves the selected filament as it was, and confirming applies the entry that was shown even if the history changed meanwhile. An answer to a changed-values question only covers the rows it showed: if something else changes meanwhile, the question is shown again. A change made before the calibration started cannot be detected.

Orca builds the YOLO and max volumetric speed tests with the flow ratio of the first nozzle variant. On printers whose filament has more than one variant, the wizard corrects for that: YOLO becomes `current + modifier × current / first-variant flow`, and max volumetric speed is multiplied by `current / first-variant flow`. With a single variant both are the formulas above. When the wizard generated the test itself (with `orca.host.tools`), it uses the first-variant flow from that moment, even if it changes before you enter the reading.

Warnings under *Will save*:

- **Max volumetric speed:** the test failed from the base, or it never failed, so the maximum is only a lower bound.
- **Retraction:**
  - the measurement is within 0.05 mm of a section change;
  - the strings reached the top of the tower.
- **Part size:** shrinkage was capped at 50 or 150%.
- **Holes and contours:** X and Y differ.

## Requirements

- OrcaSlicer **2.5.0 or newer**, with the Python plugin system. Tested on 2.5.4.
- Any printer Orca supports. Development used a Klipper printer (Creality K1).

### Guided vs. automatic mode

- **Orca 2.5.x (guided):** plugins can't open the Calibration dialogs. You open each test from the *Calibration* menu, set the values shown and press OK. Before each test and at the end you press **Save** in Orca; the wizard says where.
- **Orca with `orca.host.tools` (currently master/nightly; automatic):** a *Launch automatically* button generates and slices each test for you, the profile is saved at the end without the Save step, and *Open next to Prepare* also switches to the Prepare tab. This path is covered by tests with a fake Orca, but not yet tested in a real nightly.

## Install

### From the OrcaCloud plugin hub (recommended)

1. Open the plugin's page, [cloud.orcaslicer.com/p/34413a89aa36](https://cloud.orcaslicer.com/p/34413a89aa36), and click **Subscribe** while signed in to your OrcaCloud account.
2. In Orca, sign in with the same account, open the main menu (☰) → **Plugins** and click **Refresh**. Filament Calibrator downloads and shows up in the list.
3. Activate it if its card says so. A **Filament Calibrator** tab appears in Orca's top bar, next to Prepare and Preview.

Updates arrive through the hub.

### Manual install

1. Download `filament_calibrator_any.py`. The `_any` suffix is required: Orca expects plugin filenames to end with an OS/arch target, and `any` means pure Python.
2. In Orca, open the main menu (☰) → **Plugins**.
3. Click the **▾** next to *Install plugin* → **Install local plugin**, and pick the file. Don't use *Create plugin*; that's for publishing to the hub.
4. Activate it if its card says so. A **Filament Calibrator** tab appears in Orca's top bar, next to Prepare and Preview. The Speed Dial (**Space**) can also jump to it.

To update a manual install, install the file again over the old one.

### First run

The first time the tab opens, Orca asks whether Filament Calibrator may **create a thread**. Answer **Yes**: the wizard does its work in a background thread so Orca's window stays responsive.

<img src="assets/screenshots/permission-thread.png" alt="Orca dialog: Plugin Filament Calibrator is requesting permission to create a thread, with Yes and No buttons" width="420">

### Settings

- **Show tips:** whether the "What this corrects" and "How to pick" sections start open. Toggle it in the wizard header; it is remembered.

## Customizing per material

The ranges per filament type live in `PROFILES` inside `filament_calibrator_any.py`. Temperature ranges match Orca's own dialog; the max-flow, PA and retraction ranges that differ from Orca's defaults are heuristics. Optional keys:

```python
"TPU": {..., "flow_pattern": "monotonic",                  # flow test top surface
             "pa_accelerations": "1000,5000,10000",        # Adaptive PA patterns
             "pa_speeds": "50,150,300"},
```

Reading several patterns into an adaptive PA model is not implemented yet.

## Development

The core (tests, formulas, session, texts) has no dependency on Orca. The Orca layer is tested against a fake `orca` module.

```sh
python test_filament_calibrator.py   # prints "ok"
```

No test framework is needed: plain asserts, standard library only.

CI runs the tests and checks the page's JavaScript syntax on every push and pull request. It also checks that the changelog has a section for the plugin version, written as plain text (no asterisks or backticks, since Orca does not render Markdown) and under 3900 characters (the plugin hub cuts at 4000).

### Releasing

1. Bump `version` in the header of `filament_calibrator_any.py`.
2. Add a `## <version>` section to [CHANGELOG.md](CHANGELOG.md) with what changed.
3. Commit and push `main`, then push the tag in a separate push: `git tag <version> && git push origin <version>`. Tags carry the bare version, without a `v`.
4. Open the draft release on GitHub and press **Publish release**.

The release workflow checks that the tag matches the plugin version, runs the tests, takes the release notes from that version's section of the changelog (or, if there is none, from the commits since the previous tag), and leaves a draft GitHub release with `filament_calibrator_any.py` attached. Publishing it runs a second workflow that uploads the same file and notes as a new version on the OrcaCloud plugin hub, through the repository connection set up in the hub (*Edit plugin → GitHub publishing*); no secrets are needed. The tag must be higher than the version already on the hub.

## Limitations

- In 2.5.x, applied values are not saved to disk until you press Save, which is why the wizard asks you to save before each test and checks it. If the values were lost anyway (for example Discard pressed before saving), *I saved it* applies them again and asks once more. Values discarded some other way are noticed at the next reading, before generating a test and before saving. It shows current vs. calibrated values and lets you choose. This covers every setting the wizard uses, including ones you changed yourself in Orca, since the test was printed with them. The wizard cannot know which profile a printed test actually used, so pick the values you printed with. Choosing the current ones keeps the calibrated values in the session: the summary offers them again, and they are only lost if you start a new calibration from scratch.
- While Orca's calibration dialog is open, the panel next to Prepare can be read but not clicked: the dialog blocks the whole window.
- The Spanish and Portuguese dialog labels are translations; your Orca may word them slightly differently. The German, Russian and Chinese ones come from Orca 2.5.4's own translations.
- The German, Russian and Chinese texts have not been reviewed by native speakers. If something reads wrong, please open an issue.
- Filament settings hold one value per extruder variant (e.g. Direct Drive Standard / High Flow). The wizard reads and writes only the variant your printer uses and leaves the others untouched. Orca's temperature test puts its value in every variant; when the wizard undoes it, only a variant holding the tower's start temperature is put back, and only while that tower is not yet recorded and both temperatures changed (the same goes for the max flow and pressure advance values; a variant you edit after the test keeps your value while the other variant gets back its own), so a variant you changed keeps its value, also after Restore. Printers whose nozzles use different variants (e.g. some dual-nozzle machines) are not supported yet: the wizard stops with a message instead of guessing.
- If pressure advance is adaptive in the filament, Orca ignores the fixed value; the pressure advance step warns about it.
- Not affiliated with the OrcaSlicer project.

## License

[GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0-only`). You can use, study, share and modify the plugin; if you distribute a modified version, or offer it to users over a network, you must publish its source under the same license.

## Research

`reports/` and `research_notes/` hold the research (in Spanish) that led to building this as a native plugin.
