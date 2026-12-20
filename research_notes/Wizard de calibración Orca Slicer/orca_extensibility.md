# Orca Slicer extensibility for a guided filament calibration wizard (status as of 19 Dec 2026)

Method note: the findings come mostly from the source code. I cloned the official repo, which has moved from `SoftFever/OrcaSlicer` to `OrcaSlicer/OrcaSlicer`. I compared two points in it:
- the latest stable tag, **v2.5.4**, released 2026-12-14;
- the development branch (HEAD, commit `3e1f6ed`, 2026-12-19).

Below, "master" means that HEAD commit. Links point to the tag or to that commit.
- REL = https://github.com/OrcaSlicer/OrcaSlicer/tree/v2.5.4
- DEV = https://github.com/OrcaSlicer/OrcaSlicer/tree/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc

**The headline change: since 2.5.0 (late 2026), Orca has an official Python plugin system.** The earlier premise, that Orca has no plugin API, is out of date.

## 1. Does Orca Slicer have a plugin, extension or scripting API (Dec 2026)?

### Takeaway
Yes. Since **v2.5.0** (first pre-release mid-October 2026, stable around 7–10 Nov 2026), official Orca ships an embedded CPython 3.12 runtime.
- **What a plugin is:** a `.py` file or `.whl` file, installed without recompiling, locally or through Orca Cloud.
- **What it can do:** add an HTML tab, window or dock panel, run scripts, edit presets, and hook into slicing.

The Bambu network plugin is a proprietary binary. It is not an extension point for third parties.

### Cited Findings
- The v2.5.0 release added Python plugin support. The app bundles its own Python runtime, and a plugin can be a single `.py` file or a `.whl` with assets. — [all3dp: OrcaSlicer 2.5.0 released adds plug-ins](https://all3dp.com/6/orcaslicer-2-5-0-released-adds-plug-ins-native-cad-design-space-texture-mapping-and-more/); [Orca wiki release 2.5.0](https://www.orcaslicer.com/wiki/releases/release_2_5_0.html); [all3dp 2.5 alpha](https://all3dp.com/4/orcaslicer-to-get-plug-ins-color-mixing-and-native-parametric-cad/)
- The v2.5.0 tag commit is dated 2026-11-07. v2.5.4 was published 2026-12-14. — git tags in the repo; [GitHub release v2.5.4](https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v2.5.4)
- The v2.5.4 notes include "A plugin that fails to load says why" (PR 18091). This confirms the plugin system is live in the stable line. — [Release v2.5.4](https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v2.5.4)
- v2.5.1 installs plugin Python dependencies from PyPI with a bundled `uv`. — [Orca wiki release 2.5.1](https://www.orcaslicer.com/wiki/releases/release_2_5_1)
- **Capability types in v2.5.4:**
  - `Script`: run from the Plugins dialog, on a background worker.
  - `Pages`: a main-window tab showing your HTML.
  - `SlicingPipeline`: Python at each slicing step and on the exported G-code.
  - `ResourceTexture`
  - `ResourcePrinterAsset`
  - `PrinterAgent`: a printer connection.

  — source tree `src/slic3r/plugin/pluginTypes/{script,pages,slicingPipeline,resourceTexture,resourcePrinterAsset,printerAgent}` at [REL](https://github.com/OrcaSlicer/OrcaSlicer/tree/v2.5.4/src/slic3r/plugin/pluginTypes); [wiki: plugin system](https://www.orcaslicer.com/wiki/developer_reference/plugin_development/plugin_system)
- **Plugin anatomy:** a PEP 723 `# /// script` header with `[tool.orcaslicer.plugin] name/description/author/version`, plus `dependencies`. There is one `@orca.plugin` class per file, which registers capability classes with `orca.register_capability(...)`. — [DEV .claude/skills/orca-plugins/SKILL.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/.claude/skills/orca-plugins/SKILL.md)
- **Install location:**
  - local and side-loaded plugins: `data_dir()/orca_plugins/`;
  - cloud-subscribed plugins: `data_dir()/orca_plugins/_subscribed/<user_id>/`;
  - side-loading: "Install local plugin" (`.py`/`.whl`);
  - distribution: through the "Browse plugins" hub (Orca Cloud), with updates.

  — [wiki: plugin system](https://www.orcaslicer.com/wiki/developer_reference/plugin_development/plugin_system)
- **UI API in v2.5.4** (`orca.host.ui`, bound in `PluginHostUi.cpp`):
  - `message`
  - `create_window(html, …, on_message, on_submit)`, a modeless or modal HTML window
  - `create_dock_panel(html, dock="right"|…)`
  - `create_progress_dialog`
  - `push_notification`

  HTML talks to Python through `window.orca.postMessage/onMessage/submit/close`. Pages run in an opaque origin: no network, no external resources, styled with `--orca-*` theme variables. — [REL PluginHostUi.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/plugin/host/PluginHostUi.cpp); [DEV host-api.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/.claude/skills/orca-plugins/references/host-api.md)
- **Preset API in v2.5.4** (`orca.host.preset.process/printer/filament`, `PluginHostPresets.cpp`):
  - `begin_update(slot, preset_name)` → `tx.set(key, value)` → `tx.commit()`.
  - Reading goes through `orca.host.preset_bundle()` (`find_preset`, `preset_names`, `config_value`, `current_filament_presets`, …).
  - `orca.host.preset.bundles.reload_local(bundle_id)` reloads local preset bundles.

  — [REL PluginHostPresets.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/plugin/host/PluginHostPresets.cpp); [DEV host-api.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/.claude/skills/orca-plugins/references/host-api.md)
- **Important limit of the preset API:** "The API edits Orca's managed edited preset… It does not save to disk. Saving, discarding, and transferring unsaved edits remain under Orca's existing preset workflow." Under "No hidden persistence", plugin edits stay unsaved until the user saves them. — [REL docs/HLSD/preset-plugin-api.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/docs/HLSD/preset-plugin-api.md)
- **Permissions:**
  - A CPython audit-hook policy, not an OS sandbox.
  - Grant types: `fs_read`, `fs_readwrite`, `network`/`network_http`/`network_socket` (URL/host lists), `process` and `threading`.
  - One combined prompt at load; denying it aborts the load.
  - Every install or update revokes earlier grants.
  - `data_dir()` is read-write without a grant.

  — [DEV docs/HLSD/plugin-permissions.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/docs/HLSD/plugin-permissions.md); [wiki: plugin system](https://www.orcaslicer.com/wiki/developer_reference/plugin_development/plugin_system)
- **`orca.host.tools` exists only on master, not in v2.5.4.**
  - `orca.host.tools.call(name, args)` runs the app's command catalog, the same commands the MCP server exposes. It needs the `tools` permission.
  - In v2.5.4, `src/slic3r/plugin/host/` has no `PluginHostTools.cpp`, and `src/slic3r/GUI/Mcp/` does not exist.

  — [DEV PluginHostTools.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/src/slic3r/plugin/host/PluginHostTools.cpp); tree listing of [REL src/slic3r/plugin/host](https://github.com/OrcaSlicer/OrcaSlicer/tree/v2.5.4/src/slic3r/plugin/host)
- **Bambu network plugin:**
  - It is a proprietary library (`bambu_networking`) that Bambu Studio and Orca download.
  - The SFC alleges that distributing it violates the AGPL.
  - A third-party fork that re-enabled cloud features was shut down after Bambu's legal threats.

  There is no public API or licence that lets third parties extend it. — [Tom's Hardware](https://www.tomshardware.com/3d-printing/developer-re-enables-3d-printer-features-that-bambu-lab-disabled-firm-promptly-threatens-legal-action-orcaslicer-bambulab-project-now-shuttered); [SFC May 2026](https://sfconservancy.org/news/2026/may/18/bambu-studio-3d-printer-agpl-violation-response/); [Notebookcheck](https://notebookcheck.net/bambu-lab-backtracks-after-sfc-accuses-company-of-agpl-violations-and-legal-threats.1303904.0.html)

### Inferences
- The plugin requirement ("install without recompiling") can be met with a native Orca Python plugin. The wizard UI can be a `Pages` tab, or an HTML window or dock panel opened by a `Script` capability.
- The real mechanism for third-party printer and network code is the new `PrinterAgent` capability, not the Bambu network plugin.

### Gaps
- I found no exact date for the stable v2.5.0 release. The tag commit is 2026-11-07, and all3dp dates its article around 2026-11-10.
- Orca Cloud's plugin publishing and review policy (who may publish, and any review step) was not checked.

## 2. Extension points that need no recompiling (besides plugins)

### Takeaway
The classic extension points still exist: post-processing scripts, custom G-code with placeholders, the CLI, the `orcaslicer://open` deep link and profile files on disk. None of them can open the calibration dialogs.

On master only (not in a stable release as of Dec 2026), there is an MCP/automation server. Plugins (`orca.host.tools`) and external processes (HTTP on 127.0.0.1:13619, or `--mcp-stdio`) can use it to generate calibration tests, set settings, save presets, slice and send.

### Cited Findings
- **CLI options in v2.5.4** include `--slice`, `--export-3mf`, `--load-settings`, `--load-filaments`, `--load-defaultfila`, `--export-settings`, `--outputdir` and `--datadir`. No CLI option generates a calibration test: "calib" appears in `src/OrcaSlicer.cpp` only for thumbnails. — [REL PrintConfig.cpp (CLI defs ~L12790–13203)](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/libslic3r/PrintConfig.cpp); [REL OrcaSlicer.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/OrcaSlicer.cpp)
- **URL scheme:** Orca registers `orcaslicer://` (`associate_url(L"orcaslicer")`). The handler is the `orcaslicer://open/?file=<url>` model-download form. There is no calibration action. — [REL GUI_App.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/GUI/GUI_App.cpp)
- **MCP server (master):**
  - Endpoint `http://127.0.0.1:<port>/mcp`, default port 13619, loopback only.
  - Bearer token in `<datadir>/mcp/token`; `<datadir>/mcp/server.json` is a discovery file.
  - Off by default. Turned on with `--mcp`, `--mcp-port` or the `mcp_enabled` preference.
  - `orca-slicer --mcp-stdio` acts as a bridge.
  - A `--run file.py` mode runs scripts with the plugin API.

  — [DEV docs/HLSD/mcp-server.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/docs/HLSD/mcp-server.md)
- **MCP and plugin commands relevant to the wizard (master):**
  - `calibration_generate_test`, with `test`: temperature, max_volumetric, pressure_advance, flow_ratio, retraction, vfa, cornering, input_shaping_freq or input_shaping_damp. It takes the test values (`start`, `end`, `step`, `method`, `test_model`…), `filament_slot` and `preset_changes`: keep or discard.
  - `settings_set` (`reset_all`, `values`): "drops the test's settings and sets a measured value in one call".
  - `preset_save` (`type`, `name`, `filament_slot`, `overwrite`, `detach`), which works "as the tab's Save does".
  - `preset_select`, `preset_import` (file, archive or bundle; `on_conflict`), `preset_sync` (cloud), `preset_list`.
  - `plate_slice`, `printer_send` / `print_start` (they open the same dialogs as the Print button) and `printer_status`.

  — [DEV docs/HLSD/mcp-tools.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/docs/HLSD/mcp-tools.md)
- `orca.host.tools.call()` gives plugins "same tools, arguments and results as an agent". Long calls return a job to wait on with `app_wait`. — [DEV host-api.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/.claude/skills/orca-plugins/references/host-api.md)
- `SlicingPipeline` capabilities can act "on the exported G-code" (the in-process successor to post-processing scripts). — [DEV capability-types.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/.claude/skills/orca-plugins/references/capability-types.md)

### Inferences
- Post-processing scripts and custom G-code can only change G-code. They cannot drive the wizard, read results or save presets.
- The CLI can slice a 3MF with given profiles headlessly, but it cannot produce Orca's calibration objects.
- The MCP/tools path is the "missing link" for launching calibrations programmatically. It will probably ship in the next minor release (2.6?). That is speculation, and I found no roadmap date.

### Gaps
- I found no published roadmap or date for when the MCP server and `orca.host.tools` reach a stable release.
- Printer support of the embedded Device tab (Fluidd/Mainsail web UI for Moonraker) was not checked in detail.

## 3. How calibration tests are implemented, and whether they can be triggered or reproduced externally

### Takeaway
Each test is a wx dialog in `calib_dlg.cpp`. On OK it calls a `Plater::calib_*` method. That method:
- builds a new project from a model in `resources/calib/`;
- changes print, filament and printer settings in memory, for example a per-layer temperature, PA or speed ramp, sometimes through custom G-code.

In v2.5.4 these methods can only be reached from the GUI (menu or dialog). On master they can be reached through `calibration_generate_test` (MCP or plugin tools). Reproducing the tests outside Orca is possible but costly, because the logic is C++ inside `Plater`.

### Cited Findings
- **Dialogs and their calls in v2.5.4:**

  | Dialog | `on_start` calls |
  |---|---|
  | `PA_Calibration_Dlg` | `m_plater->calib_pa(m_params)` |
  | `Temp_Calibration_Dlg` | `calib_temp` |
  | `MaxVolumetricSpeed_Test_Dlg` | `calib_max_vol_speed` |
  | `VFA_Test_Dlg` | `calib_VFA` |
  | `Retraction_Test_Dlg` | `calib_retraction` |
  | `Input_Shaping_Freq/Damp_Test_Dlg` | (input shaping tests) |
  | `Cornering_Test_Dlg` | (cornering test) |

  — [REL calib_dlg.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/GUI/calib_dlg.cpp)
- **Plater methods in v2.5.4:**
  - `calib_pa`, with `_calib_pa_pattern`, `_calib_pa_pattern_gen_gcode` and `_calib_pa_tower`
  - `calib_flowrate(bool is_linear, int pass, InfillPattern)`
  - `calib_temp`
  - `calib_max_vol_speed`
  - `calib_retraction`
  - `calib_VFA`
  - `calib_input_shaping_freq/damp`
  - belt-printer variants

  — [REL Plater.cpp ~L16780–18011](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/GUI/Plater.cpp)
- **Calibration assets in v2.5.4** live in `resources/calib/`. They are mostly `.drc`, `.3mf` and `.stl`:
  - `temperature_tower/temperature_tower.drc`, plus belt STL variants and `gen_belt_temp_tower.py`
  - `pressure_advance/pa_pattern.3mf`, `tower_with_seam.drc`, `pressure_advance_test.drc`, `auto_pa_line_*.3mf`
  - `filament_flow/Orca-LinearFlow.3mf`, `flowrate-test-pass1/2.3mf`
  - `volumetric_speed/SpeedTestStructure.drc`
  - `retraction/retraction_tower.drc`
  - `vfa/vfa.drc`
  - `input_shaping/*.drc`
  - `cornering/SCV-V2.drc`

  — [REL resources/calib](https://github.com/OrcaSlicer/OrcaSlicer/tree/v2.5.4/resources/calib)
- There is a separate wizard, `CalibrationWizard*.cpp` / `CalibrationPanel.cpp` (the Calibration tab), plus `DeviceCore/DevCalib`. It is Bambu-device oriented: flow dynamics and auto PA through the printer. — [REL src/slic3r/GUI](https://github.com/OrcaSlicer/OrcaSlicer/tree/v2.5.4/src/slic3r/GUI)
- On master, `calibration_generate_test` exposes all of the Calibration-menu tests with their parameters, and can run `silent: true` without the dialog. — [DEV mcp-tools.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/docs/HLSD/mcp-tools.md)
- v2.5.4 fixed a "crash quitting or switching language during a calibration send". This shows the calibration print-send path is still active. — [Release v2.5.4](https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v2.5.4)

### Inferences
- **On stable v2.5.4, a plugin cannot invoke `Plater::calib_*`.** The Python bindings expose no calibration call (`git grep -i calib` in `src/slic3r/plugin` matches only `PrinterAgent` AMS-calibrate commands). The wizard can only tell the user to open Calibration → <test>, or rebuild the test itself through `orca.host.model` and the preset API.
- **On master,** a Script-capability plugin can call `orca.host.tools.call("calibration_generate_test", {...})`, then `plate_slice`, then `printer_send`/`print_start` (these open a dialog the user confirms). That covers the whole "launch each test" step inside Orca.
- **External reproduction is possible but not trivial:** the CLI with a 3MF generated by Orca's own `export_3mf`, plus the same models and settings ramps. Most tests change settings per layer or per object, and PA pattern G-code is generated programmatically. Doing this outside Orca means porting C++ logic and keeping it in sync.

### Gaps
- I did not read the full bodies of each `calib_*` to list the exact settings each test changes.
- I did not check whether `orca.host.model` in v2.5.4 is enough to rebuild a test from Python (loading a `.drc`, adding per-layer custom G-code).

## 4. User filament profile format and location, loading, sync, and result-to-key mapping

### Takeaway
User filament presets are JSON files in `<data_dir>/user/<user_id|default>/filament/`. Each has a `.info` sidecar (`sync_info`, `user_id`, `setting_id`, `base_id`, `updated_time`).

Writing JSON directly works, but Orca reads presets when it loads them, not live. The safe paths are:
- in v2.5.4: the plugin preset API plus the user clicking Save (or the "Import Configs" import);
- on master: `preset_save` or `preset_import`.

The calibration results map to standard filament keys.

### Cited Findings
- **Constants:** `PRESET_USER_DIR "user"`, `PRESET_FILAMENT_NAME "filament"`, `PRESET_PRINT_NAME "process"`, `PRESET_PRINTER_NAME "machine"`. The default user folder is `"default"` when not logged in (`DEFAULT_USER_FOLDER_NAME`). — [REL Preset.hpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/libslic3r/Preset.hpp); [REL PresetBundle.hpp L31](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/libslic3r/PresetBundle.hpp)
- **JSON keys used by the preset system:** `version`, `is_custom_defined`, `name`, `type`, `from`, `setting_id`, `base_id`, `user_id`, `filament_id`, `updated_time`, `created_time`, `inherits`, `include`, `instantiation`. `filament_settings_id`, `compatible_printers` and `inherits` are config options in `PrintConfig.cpp`. — [REL Preset.hpp L55–78](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/libslic3r/Preset.hpp)
- **`.info` sidecar:** `Preset::save_info` writes `sync_info`, `user_id`, `setting_id`, `base_id` and `updated_time`. It writes atomically under an `InstanceLock` on the user-presets lock path. Project-embedded and bundle presets get no `.info`. A preset file that fails to load is removed together with its `.info` ("Removes a preset file the scan could not load, and its .info, under the lock"). — [REL Preset.cpp ~L151–168, L701–771](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/libslic3r/Preset.cpp)
- **Data dir:** `~/.config/OrcaSlicer` on Linux unless `--datadir` is set. — [DEV anatomy.md L115](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/.claude/skills/orca-plugins/references/anatomy.md). The data dir comes from `wxStandardPaths::GetUserDataDir()`. — [REL GUI_App.cpp L2790](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/GUI/GUI_App.cpp)
- **Cloud sync:** user presets sync with the cloud account (master `preset_sync` "Synchronize user presets with the cloud account"), and the `.info` `sync_info`/`setting_id` fields track it. — [DEV mcp-tools.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/docs/HLSD/mcp-tools.md); [REL Preset.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/libslic3r/Preset.cpp)
- **v2.5.4 preset fixes:** user filament presets were being turned into project presets when a 3MF was reopened (PR 18277). The delete button showed on the wrong presets (PR 18357). Preset handling is still actively fixed. — [Release v2.5.4](https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v2.5.4)
- **Calibration result → filament key mapping** (all keys exist in v2.5.4):

  | Calibration result | Filament key(s) |
  |---|---|
  | Flow ratio | `filament_flow_ratio` |
  | Pressure advance | `pressure_advance`, `enable_pressure_advance` (and `adaptive_pressure_advance`) |
  | Temperature | `nozzle_temperature`, `nozzle_temperature_initial_layer` |
  | Max volumetric speed | `filament_max_volumetric_speed` |
  | Retraction | `filament_retraction_length` and `filament_retraction_speed` (filament overrides; they appear in system filament JSON such as `OrcaFilamentLibrary/filament/Generic PLA Matte @System.json`) |
  | Shrinkage | `filament_shrink` (XY), `filament_shrinkage_compensation_z` |

  — [REL PrintConfig.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/libslic3r/PrintConfig.cpp); [DEV resources/profiles/OrcaFilamentLibrary](https://github.com/OrcaSlicer/OrcaSlicer/tree/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/resources/profiles/OrcaFilamentLibrary/filament)

### Inferences
- **Writing JSON straight into `user/<id>/filament/` while Orca runs is risky:**
  - Orca scans that folder when it loads presets, so the new file is not picked up until a restart or re-login.
  - The write races with Orca's own locked writes.
  - A malformed file is deleted on the next scan.
  - A missing or wrong `.info` or `setting_id` can confuse cloud sync.

  It is acceptable for an external app when Orca is closed. Even then, the plugin API or the import path is better.
- Value types matter. Most filament keys are per-extruder arrays of strings in JSON, for example `"filament_flow_ratio": ["0.98"]`.
- A new profile should normally `inherits` the system or base filament the user calibrated, and store only the changed keys plus `filament_settings_id`/`name`, `from: "User"`, `version` and `compatible_printers` (or inherit them). This is inferred from the key list and from system profiles, and is not verified against a saved user file.

### Gaps
- I did not verify the exact Windows and macOS paths in source. By wx convention they are `%APPDATA%\OrcaSlicer` and `~/Library/Application Support/OrcaSlicer`, and Flatpak uses `~/.var/app/<id>/config/OrcaSlicer`; these are not confirmed here.
- I found no file-watcher or hot-reload for user presets: grep in `PresetBundle.cpp` found none. Absence is inferred, not proven.
- In v2.5.4, I could not confirm whether `bundles.reload_local()` also rescans plain user presets or only local bundles (`_local`).
- In v2.5.4, I could not confirm whether a plugin can trigger the Save of an edited preset without the user. The docs say no ("No hidden persistence").

## 5. Conclusion: what is feasible as a plugin, piece by piece

### Takeaway
On **stable v2.5.4**, a native Orca Python plugin covers most of the wizard:
- the UI inside Orca;
- collecting the results;
- staging the values into the filament preset.

Two steps still need the user's hand: launching each test (a guided "open Calibration → X") and the final Save. On **master** (the next release), every step can be automated from the plugin through `orca.host.tools` (`calibration_generate_test`, `settings_set`, `preset_save`, `plate_slice`, `printer_send`). An external companion app is not required. It only adds value for headless or remote operation, or for older Orca versions.

### Cited Findings (summary table; sources as cited above)

| Piece | v2.5.4 stable (Dec 2026) | master / next release | Notes |
|---|---|---|---|
| UI inside Orca | **Yes**: `Pages` tab, `create_window`, `create_dock_panel` | Yes | HTML sandboxed, no network from the page; Python side does I/O |
| Launch each calibration | **Partial**: no API; guide the user to the Calibration menu, or rebuild the test via `orca.host.model` (costly) | **Yes**: `orca.host.tools.call("calibration_generate_test", …)`, then `plate_slice`, `print_start`/`printer_send` (opens a send dialog) | `tools` permission required |
| Send to printer (Klipper/Moonraker) | Via Orca's own Print/Send (user clicks); or the plugin calls Moonraker HTTP directly with a `network` grant | `printer_send`/`print_start`, `printer_status` | v2.5.4 also has a Moonraker printer agent fix (PR 18247/18276) |
| Collect user results | **Yes**: HTML form → `orca.postMessage` → Python | Yes | Optional storage in `orca.host.plugin.storage()` |
| Write profile values | **Yes, unsaved**: `orca.host.preset.filament.begin_update(slot, name)` → `set` → `commit` | Yes: `settings_set` + `preset_save` (name, overwrite, detach) | Direct JSON write = companion-app fallback only |
| Orca sees the new profile | **Yes once the user saves** (normal Save dialog) | **Yes, immediate**: `preset_save` is the tab's Save | Disk-written JSON: needs restart or import |

### Inferences
- **Recommended architecture:** a single Orca Python plugin with a Script or Pages capability. It has:
  - an HTML wizard;
  - a Python state machine;
  - test launching that uses `orca.host.tools` when it is present (feature-detect with `hasattr(orca.host, "tools")`) and falls back to guided manual steps on 2.5.x;
  - preset staging through `orca.host.preset`.
- **Printer differences:**
  - **Klipper/Moonraker:** the plugin can read and post Moonraker directly (`network` permission).
  - **Bambu:** sending and AMS go through Bambu's proprietary network plugin. The wizard should use only Orca's own send dialogs; it has no third-party API there.
  - **OctoPrint/PrusaLink/Marlin:** use Orca's print-host upload (`printer_send`). Plain Marlin has no network, so the user exports to SD.
- A plugin installed from Orca Cloud is installed and updated per user. Each update revokes its permissions, so the user is prompted again.
- **Main risks:**
  - The master APIs (`orca.host.tools`, MCP) are unreleased and may change.
  - The plugin API is about 1–2 months old (since 2.5.0) and still changes between point releases.
  - The plugin runs in-process: a crash or hang affects Orca.

### Gaps
- I found no announced date for the release that will ship `orca.host.tools` and MCP.
- I did not check whether a ready-made calibration-wizard plugin already exists in the Orca Cloud plugin hub (out of scope here).
- I did not prototype a plugin to confirm the end-to-end flow at runtime.
