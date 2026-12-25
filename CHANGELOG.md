# Changelog

Each `## <version>` section becomes the notes of that release on GitHub and the changelog on the OrcaCloud plugin hub.

## 0.2.4

- **Fix:** with two Orca instances open, the second one offered to resume the first one's calibration, and starting from scratch erased it. Each instance now keeps its own calibration. A calibration left by an instance that was closed is offered to the next one that opens.
- **Custom level:** pick which of the Thorough tests to run: temperature, max volumetric speed, pressure advance, 2-pass flow ratio or retraction. They all start ticked and run in the usual order. If flow ratio changes a lot, pressure advance is repeated only when you picked it.
- **Part sticks too hard to the PEI plate:** a new *I have a problem* symptom. It lowers the bed temperature of the filament for the plate you use, smooth or textured PEI. The plate selected in Orca comes pre-selected (otherwise the one you picked last time). The first layer drops by the same amount, with a per-material minimum, and the step says when the filament does not support that plate. It also covers what to try first: letting the plate cool, glue stick with PETG or TPU on smooth PEI, and the Z offset.
- **Holes too small or parts that do not fit:** a new symptom that runs *Part size* and then a guide step. You build a cube with a hole in Orca (no download), measure it, and the wizard shows the X-Y hole and contour compensation to enter in the process profile. It changes no profile.
- **Discarded values:** if Orca discarded the applied values when a test created a new project, the wizard now notices at the next reading and before saving. It shows the current values next to the calibrated ones and lets you pick. The calibrated values stay in the session until you start from scratch, and the summary offers them again.
- **Copy diagnostics:** copies versions, printer, filament and session to paste into a bug report. Print hosts, passwords, API keys and tokens are left out, and nothing is sent anywhere.

## 0.2.3

- **Fix:** the brand and filament lists now follow the filaments you activate or hide in Orca. Before, they kept the list from when the tab first opened. The start screen reloads the list when you come back to it, and keeps your own pick if it is still there.
- **Retraction speed (optional):** the retraction step now shows the current retraction speed under *Will save*. If the filament has none, it shows the printer's. It is only written if you change it, to the active nozzle variant. Orca's tower does not test speed, so change it only if you already know which value to use.
- **Fix:** a retraction length that the filament left to the printer is now kept that way. Before, the wizard read it as 0 mm, so *Restore original values* could write a retraction of 0. It now restores the empty value, and the summary shows “printer value”.

## 0.2.2

- **Worked example:** in the max flow and retraction steps, *How to pick* now ends with an example built from that step's real values, such as "with start 0 mm and step 0.1 mm, measuring 3.6 mm saves 0.3 mm". The number comes from the same formula the wizard saves with.
- **Limit warning:** when the reading lands at the end of the range, *Will save* shows an orange note. If the whole retraction tower strings, dry the filament, lower the temperature or check for oozing before making retraction longer. If max flow never failed, the real value may be higher: repeat with a higher range. You can still save.
- **Accessibility:**
  - A value you edit under *Will save* now says what is wrong, not only turns red.
  - Error text and warning borders keep their contrast in light and dark themes.
  - Escape closes the cancel confirmation and returns focus to where you were.
  - Screen readers now announce "Applied …" notices.
  - The color button reads out the chosen color.
  - Small labels are a little larger.

## 0.2.1

- **Next to Prepare:** Orca's calibration dialog opens in Prepare and blocks the rest of the window. *Open next to Prepare*, on the start screen and on every step, shows the wizard as a panel beside the 3D view, so the values stay in sight while you fill in the dialog. Move it, resize it or float it; Orca remembers where you left it. The tab and the panel show the same thing, and you can answer from either.
- On Orca builds with host tools (currently master), *Open next to Prepare* also switches to the Prepare tab.

## 0.2.0

- **Own tab:** the wizard now lives in a Filament Calibrator tab in Orca's main window, with its own icon.
- **I have a problem:** pick what goes wrong in your prints (strings, rough top surface, bulging corners, under-extrusion at speed, weak layers, part too big or small) and run only the tests that fix it.
- **Part size:** corrects the filament's shrinkage from a measured part, without printing a test.
- **Restore original values:** cancelling now offers to put back the values the filament had before the calibration.
- **Past calibrations:** the start screen lists finished calibrations with date, printer and values, and can apply one again.
- **Save reminder:** an orange box reminds you to save the profile in Orca.
- **Brazilian Portuguese** UI.
- **Extruder variants:** only the variant your printer uses is changed (e.g. Direct Drive Standard vs. High Flow).
- The profile name in the summary is now part of the Basic information form.

## 0.1.0

- First release: guided calibration of temperature, max volumetric speed, pressure advance, flow ratio and retraction, in three levels.
- Values tuned per filament type, editable before saving, applied as you go.
- Summary with the profile's Basic information, including a new vendor.
- English and Spanish UI.
