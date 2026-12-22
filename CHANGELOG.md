# Changelog

Each `## <version>` section becomes the notes of that release on GitHub and the changelog on the OrcaCloud plugin hub.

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
