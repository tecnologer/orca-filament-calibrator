# Changelog

Each "## <version>" section becomes the notes of that release on GitHub and the changelog on the OrcaCloud plugin hub.

Orca shows the changelog as plain text, so write it without Markdown emphasis or code marks: no asterisks, no backticks. Start a line with "Fix:" for a fix and keep "- " for each item. The section must stay under 4000 characters, because the plugin hub cuts it there.

## 0.2.7

Back no longer undoes your work, and the wizard speaks German, Russian and Simplified Chinese.

- Fix: Back undid the previous step and rewrote the filament, so the save screen covered every earlier step. Back now only shows what you entered, and changes nothing. If you correct a reading, only the values of that test are updated; later tests keep their results. To print a test again, use Repeat from this test: it undoes that test and the ones after it.
- New: steps that were undone show the value they had, and Recover my results brings them back without printing again. It also works for steps undone with Back in an earlier version.
- Fix: the discarded-values question could call the starting values Calibrated. It no longer asks if Orca already has your results, and settings no test has calibrated are labeled At start.
- Fix: in a narrow panel, buttons with long labels wrapped out of line, and the summary form and the dialog guide cut off units, the profile name and long labels.
- When pressure advance is asked a second time because the flow ratio changed by 0.03 or more, the step now says why.
- New: German, Russian and Simplified Chinese UI. The wizard follows Orca's language, and the names of menus, dialogs and fields are the ones Orca itself shows in that language. With Traditional Chinese it stays in English.
- The new texts were not reviewed by native speakers. If something reads wrong, please open an issue on GitHub.

## 0.2.6

Fixes from a second review of the formulas, a Benchy check, and ties in pressure advance.

- New: Check with a Benchy, on the start screen. It says where to get the model, then you mark seven parts as Good, Bad or Not sure. Each bad part gets its likely cause and what to do, and Calibrate this runs the tests that fix it. It writes nothing.
- Fix: if the shrinkage changed in Orca between starting and entering the measurement, the result used the new value even when the part was printed with the old one. The wizard now asks which one the part was printed with. The same goes for the X-Y compensation in the Holes and contours step, and the question names the setting that changed. Another changed setting is asked about first. Shrinkage is also checked again before saving, so a change made in Orca after the step is no longer overwritten without asking; a value you edit in the summary wins.
- Fix: when the wizard generates the YOLO or max flow test itself, it now uses the first-variant flow ratio from that moment, not from when you enter the reading. If the flow ratio then changes and you continue with the profile as Orca has it now, the test counts as made with that profile; a change to another setting keeps the value from the launch.
- Fix: part size used binary floating point (78.46 / 80 gave 98.07, not 98.08), and max flow lost exact halves when the test used another flow ratio (5.95 gave 5.9). Both are now decimal, rounded once.
- Fix: the formula under Will save left out the limits that change the result. It now shows the raw value and the limit (bed minimum, shrinkage 50-150%) only when a limit changed the value, not for normal rounding, and for retraction the tower section your height falls in.
- Fix: the AI export did not show a shrinkage edited in the summary. Shrinkage is now in the filament tables, with its % shown once. The At start column keeps the starting value. From the history, it exports the entry you clicked and names the printer, variant and extruder type it was calibrated with. An extruder type Orca does not report, or another selected filament, is left out.
- Fix: on printers with two extruder variants, recording the temperature or restoring could undo a change you made to the other variant. A test now counts only when all the settings it writes changed and one still shows Orca's value (tower start, max flow 200, PA pattern or tower); anything else is yours and kept, also an edit made after the test. If the wizard launched the test, it remembers what was written. Back undoes the test it leaves before asking to save.
- Fix: a late preview could show the previous step's values. Readings with data from another step, a repeated pick or the same reading sent twice are refused or counted once.
- Fix: in flow pass 2, the almost-the-same question broke the page when it came after the discarded-values question, and the value saved could be an earlier edit of the result instead of the button you picked. The discarded-values question now comes first, the almost-the-same question then shows values from the profile you chose and works on its own, and the value on the button is the one saved. If the flow ratio changes while it is open, it is asked again with the new numbers.
- Fix: if another filament was selected in Orca during a calibration, I saved it, a reading, Back, Restore or Finish could write the calibrated values into it. The wizard now checks that the selected filament is the one being calibrated, and otherwise writes nothing. A saved copy of a system preset is confirmed once; looking the same is not enough. A printer or extruder variant change is refused too; Reapply asks first and applies the entry it showed.
- Pressure advance: tick every pattern that looks the same; their average is used, and patterns with a gap between them are refused.
- Flow passes: when the midpoint was used because pass 2 looked almost the same as pass 1, the summary marks the flow ratio as approximate.

## 0.2.5

Fixes from a review of the formulas and of how each result is applied, and a new export to ask an AI for help.

- Fix: when a test created its project, Orca asked about unsaved changes, and Discard lost the values already applied, so the next test ran without them. Before each test the wizard now asks you to save the filament, step by step, checks that it was saved and tells you to press Discard. It also undoes what each Orca test writes into the filament.
- Fix: a negative hole or contour compensation (part too big) blocked the step. It now reaches the summary. The guide values can no longer be edited, since you copy them by hand.
- Fix: confirming a reading right after changing it could save the values of the previous preview. Now only the fields you edit by hand are sent, and a late preview is ignored.
- Fix: Back only moved to the previous step, so repeating a reading applied the correction twice. It now undoes the step, also in the profile.
- Fix: values are checked against Orca's limits before they are written, whether they were computed or edited by hand. A reading that is not a printed block is rejected. An unreadable value in the profile counts as missing, not as 0.
- Fix: the check for discarded values now covers every setting the wizard uses, including ones changed in Orca before the step. It also runs before generating a test. If you keep the current values, Restore keeps a change you made yourself.
- Fix: on printers with more than one nozzle variant, YOLO flow and max volumetric speed now account for Orca building those tests with the first variant's flow ratio.
- Fix: max volumetric speed accepts heights up to where Orca cuts the tower. It warns when the test failed from the base and when it never failed.
- Fix: pressure advance is repeated by comparing the final flow ratio with the one it was measured with, in thousandths. The step warns when adaptive pressure advance is on.
- Fix: a PEI plate already at the material minimum no longer blocks the bed step, and the first layer no longer drops below that minimum.
- Fix: rounding is decimal, half up, so 4.25 becomes 4.3.
- Flow passes: tick every block that ties. Pass 1 uses the highest, pass 2 the average; blocks with a gap are refused. If pass 2 lands on the block pass 1 turned down, it asks whether they looked almost the same and can use the midpoint. The export lists the ticked blocks. A short reading guide sits next to the blocks, with a warning for transparent filament.
- Custom level: flow ratio is one tick with a choice inside, the one-test YOLO or the 2 passes (the default). The ticks no longer stick to their labels in Orca.
- Fix: Spanish and Portuguese wording. For example, the Portuguese retraction warnings now say "comprimento" for length.
- Temperature: the first layer keeps its difference from the other layers instead of copying the chosen temperature.
- Formulas: “Will save” shows the formula with your numbers. After the coarse flow pass, it also shows the range the fine pass will test.
- Warnings: a retraction reading close to a section change, strings up to the top of the tower, and part size capped at 50 or 150%.
- Holes and contours: the outer width is measured in X and in Y. The average is used, warning if they differ by over 0.1 mm.
- History: saves what was actually written, including values edited in the summary, with the readings that explain it.
- Restore: says which settings could not be restored because they had no original value.
- Copy to ask an AI for help: on each step, in the summary and for each past calibration. It copies a ready-made request with your setup, each test with its range, reading, formula and result and the values Orca has now. If Orca cannot copy it, the text appears so you can edit it. Hosts, accounts and paths are left out; nothing is sent.
- Removed the unused G-code reader for the retraction tower.

## 0.2.4

- Fix: with two Orca instances open, the second one offered to resume the first one's calibration, and starting from scratch erased it. Each instance now keeps its own calibration. A calibration left by an instance that was closed is offered to the next one that opens.
- Custom level: pick which of the Thorough tests to run: temperature, max volumetric speed, pressure advance, 2-pass flow ratio or retraction. They all start ticked and run in the usual order. If flow ratio changes a lot, pressure advance is repeated only when you picked it.
- Part sticks too hard to the PEI plate: a new “I have a problem” symptom. It lowers the bed temperature of the filament for the plate you use, smooth or textured PEI. The plate selected in Orca comes pre-selected (otherwise the one you picked last time). The first layer drops by the same amount, with a per-material minimum, and the step says when the filament does not support that plate. It also covers what to try first: letting the plate cool, glue stick with PETG or TPU on smooth PEI, and the Z offset.
- Holes too small or parts that do not fit: a new symptom that runs “Part size” and then a guide step. You build a cube with a hole in Orca (no download), measure it, and the wizard shows the X-Y hole and contour compensation to enter in the process profile. It changes no profile.
- Discarded values: if Orca discarded the applied values when a test created a new project, the wizard now notices at the next reading and before saving. It shows the current values next to the calibrated ones and lets you pick. The calibrated values stay in the session until you start from scratch, and the summary offers them again.
- Copy diagnostics: copies versions, printer, filament and session to paste into a bug report. Print hosts, passwords, API keys and tokens are left out, and nothing is sent anywhere.

## 0.2.3

- Fix: the brand and filament lists now follow the filaments you activate or hide in Orca. Before, they kept the list from when the tab first opened. The start screen reloads the list when you come back to it, and keeps your own pick if it is still there.
- Retraction speed (optional): the retraction step now shows the current retraction speed under “Will save”. If the filament has none, it shows the printer's. It is only written if you change it, to the active nozzle variant. Orca's tower does not test speed, so change it only if you already know which value to use.
- Fix: a retraction length that the filament left to the printer is now kept that way. Before, the wizard read it as 0 mm, so “Restore original values” could write a retraction of 0. It now restores the empty value, and the summary shows “printer value”.

## 0.2.2

- Worked example: in the max flow and retraction steps, “How to pick” now ends with an example built from that step's real values, such as "with start 0 mm and step 0.1 mm, measuring 3.6 mm saves 0.3 mm". The number comes from the same formula the wizard saves with.
- Limit warning: when the reading lands at the end of the range, “Will save” shows an orange note. If the whole retraction tower strings, dry the filament, lower the temperature or check for oozing before making retraction longer. If max flow never failed, the real value may be higher: repeat with a higher range. You can still save.
- Accessibility:
  - A value you edit under “Will save” now says what is wrong, not only turns red.
  - Error text and warning borders keep their contrast in light and dark themes.
  - Escape closes the cancel confirmation and returns focus to where you were.
  - Screen readers now announce "Applied …" notices.
  - The color button reads out the chosen color.
  - Small labels are a little larger.

## 0.2.1

- Next to Prepare: Orca's calibration dialog opens in Prepare and blocks the rest of the window. “Open next to Prepare”, on the start screen and on every step, shows the wizard as a panel beside the 3D view, so the values stay in sight while you fill in the dialog. Move it, resize it or float it; Orca remembers where you left it. The tab and the panel show the same thing, and you can answer from either.
- On Orca builds with host tools (currently master), “Open next to Prepare” also switches to the Prepare tab.

## 0.2.0

- Own tab: the wizard now lives in a Filament Calibrator tab in Orca's main window, with its own icon.
- I have a problem: pick what goes wrong in your prints (strings, rough top surface, bulging corners, under-extrusion at speed, weak layers, part too big or small) and run only the tests that fix it.
- Part size: corrects the filament's shrinkage from a measured part, without printing a test.
- Restore original values: cancelling now offers to put back the values the filament had before the calibration.
- Past calibrations: the start screen lists finished calibrations with date, printer and values, and can apply one again.
- Save reminder: an orange box reminds you to save the profile in Orca.
- Brazilian Portuguese UI.
- Extruder variants: only the variant your printer uses is changed (e.g. Direct Drive Standard vs. High Flow).
- The profile name in the summary is now part of the Basic information form.

## 0.1.0

- First release: guided calibration of temperature, max volumetric speed, pressure advance, flow ratio and retraction, in three levels.
- Values tuned per filament type, editable before saving, applied as you go.
- Summary with the profile's Basic information, including a new vendor.
- English and Spanish UI.
