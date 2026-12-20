# Existing solutions: guided per-filament calibration wizard for Orca Slicer (as of 2026-12-19)

Requirements for a full match: (a) step-by-step guide through filament calibrations, (b) selects/launches the correct Orca calibration at each step, (c) takes the user's result for each test, (d) generates the filament profile and saves it into Orca. A "plugin" here means something installed on top of the official Orca Slicer without recompiling.

## Q1. Does Orca Slicer itself (latest release) have a built-in wizard that chains tests and saves results into a filament profile?

### Takeaway
No. As of v2.5.4 (14 Dec 2026), Orca has a Calibration menu with individual tests and a recommended order in its wiki, but no wizard that chains them, and no automatic write-back of results into the filament preset for generic (Klipper/Marlin) printers. What changed in 2.5.0 is that Orca now has an official **Python plugin system** (with a plugin hub on Orca Cloud). That is the first supported way to add such a wizard without recompiling, and community calibration plugins are starting to appear (see Q2).

### Cited Findings
- Latest releases: v2.5.4 (14 Dec, marked Latest), v2.5.3 (28 Nov), v2.5.2 (21 Nov), v2.5.1 (14 Nov), v2.5.0 (07 Nov). The visible release notes mention no calibration wizard, calibration manager or auto-save of results to filament profiles. — [GitHub releases](https://github.com/OrcaSlicer/OrcaSlicer/releases)
- Calibration fixes in recent releases: v2.5.4 fixed a crash when quitting during a "calibration send". v2.5.3 fixed a Calibration-tab crash on multi-nozzle printers (Snapmaker U1) and added a flow-calibration checkbox for Flashforge Creator 5/5 Pro that runs the printer firmware's calibration. v2.5.2 fixed the max-flowrate test's first loop. — [GitHub releases](https://github.com/OrcaSlicer/OrcaSlicer/releases)
- The official calibration guide gives this order for filament calibration: Temperature, Max Volumetric Speed, Pressure Advance, Flow Ratio, Retraction. Optional advanced tests: Cornering (Jerk/JD), Input Shaping, VFA, Adaptive PA, then Tolerance last. It says to create a new project to leave calibration mode. It does not mention a wizard or auto-saving results. — [Orca calibration guide](https://www.orcaslicer.com/wiki/guides/calibration_guide.html)
- Secondary guides describe the current flow: each test produces a model you print, then you enter the best value into the filament/printer profile by hand and save it (e.g. flow ratio pass 1 has 9 blocks, then you save the updated filament profile). — [Obico comprehensive guide](https://www.obico.io/blog/orcaslicer-comprehensive-calibration-guide/), [All3DP](https://all3dp.com/2/orca-slicer-calibration-simply-explained/) (from search snippets)
- Earlier history: 2.3.1-alpha redesigned the flow-rate pattern and added input shaping and junction deviation calibration tools. 2.4.0 fixed the YOLO flow calibration tile order. 2.4.2 fixed a PA pattern crash. — [release 2.4.0](https://www.orcaslicer.com/wiki/releases/release_2_4_0), [release 2.4.2](https://www.orcaslicer.com/wiki/releases/release_2_4_2), [newreleases 2.3.1-alpha](https://newreleases.io/project/github/OrcaSlicer/OrcaSlicer/release/v2.3.1-alpha)
- **Plugin system (2.5.0):** plugins are Python (`.py`, dependencies installed with a bundled `uv`). They can add one-click tools, change layer/G-code generation, and add UI panels. A Permissions tab gates File system, Network, Execution and Audit events. It is "not a sandbox". Plugins are shared on the **Orca Cloud plugin hub**, where you subscribe and Orca installs and updates them. — [release 2.5.0](https://www.orcaslicer.com/wiki/releases/release_2_5_0.html)
- Plugin capability types: `slicing-pipeline`, `script` (Run button), `printer-connection` (printer agent used by the network agent factory), and `pages` (adds a main-window tab with `get_ui()`/`on_message()`). Network access goes through an audit hook with per-plugin consent. — [Plugin system docs](https://www.orcaslicer.com/wiki/developer_reference/plugin_development/plugin_system)
- The API is a single embedded Python module, `orca`. Presets can be read through `orca.host.preset_bundle()`. Plugins that write printer, filament or process presets into a local bundle can call `orca.host.preset.bundles.reload_local(bundle_id)` to load them without restarting. The 2.5.0-alpha notes say the API may still change. — [Plugin development](https://www.orcaslicer.com/wiki/developer_reference/plugin_development/plugin_development), [Registry API](https://www.orcaslicer.com/wiki/developer_reference/plugin_development/api_reference/registry) (search snippets only, not fully read)
- The Hotkeys wiki lists the "Python Plugin System" as available in nightly builds and releases above 2.4.2. — [Hotkeys wiki](https://github.com/SoftFever/OrcaSlicer/wiki/Hotkeys) (search snippet)
- Comparison point: users on the Bambu forum note that Bambu Studio's calibration saves results to the printer, not to the filament profile on the PC, while in Orca you enter the results and save them as a user preset. — [Bambu forum thread](https://forum.bambulab.com/t/is-orca-slicer-still-the-recommended-route-to-calibrate-filament/117550?page=2) (search snippet, date not verified)

### Inferences
- A `pages` tab plus local preset-bundle writes plus `reload_local` appear to cover (a), (c) and (d) natively inside Orca. Whether a plugin can trigger Orca's own built-in calibration generators, requirement (b), is undocumented in what I read. Existing plugins work around it by loading their own test plates (Filament Lab) or generating G-code (K3D), or by telling the user to open the Orca menu item (Filament Lab for retraction).
- The `printer-connection` capability could in principle let a plugin send prints to Moonraker, but the docs I read name no specific host or protocol.

### Gaps
- The full 2.5.0 release notes (the GitHub page was truncated) and the full Host/Preset API reference were not read. Exact preset write API signatures and whether calibration generators are exposed to Python are unconfirmed.
- No official GitHub issue or discussion requesting a "calibration wizard" was found with the searches used.

## Q2. Third-party plugins/extensions/companion tools for Orca (full or partial wizard)

### Takeaway
**PerfectFit (Django1982/Filament_Calibration_Wizard)** is the closest complete external tool. It guides you through all core steps, takes your results, computes values, and exports or writes an Orca preset (direct write is experimental and verified on Windows only). It does not launch the tests in Orca; it tells you which menu to use. It is a companion app, not an in-Orca plugin. Among real Orca 2.5 plugins, **Filament Lab (ValenokMC)** and **OverCalibrated** come closest: both run inside Orca and write results to presets. Both are very new, low-maturity, and limited (Windows only and Russian UI, or "vibe coded" with sparse documentation). Nothing found fully meets (a)+(b)+(c)+(d) with Orca's own calibration generators and solid Klipper support.

### Cited Findings

**PerfectFit / Filament Calibration Wizard** — https://github.com/Django1982/Filament_Calibration_Wizard (companion app, not an Orca plugin)
- Steps: temperature, flow ratio (2 passes), pressure advance, retraction, max volumetric speed, and a final verification print (7 tests defined). No VFA mentioned. Coach Mode and Expert Mode, a confidence score, retest recommendations, and a printable summary card. Photos are stored but not analyzed. — [GitHub](https://github.com/Django1982/Filament_Calibration_Wizard), [3DBoma, 13 Dec 2026](https://3dboma.com/en/news/perfectfit-walks-you-through-filament-calibration-for-orcaslicer-and-bambu)
- (b) Does not launch Orca tests. It gives slicer-specific instructions for where each test lives in the menus. — [GitHub](https://github.com/Django1982/Filament_Calibration_Wizard)
- (d) Generates, diffs, validates and exports Orca-family presets behind an experimental feature flag. Direct install into the slicer profile folder is verified only on Windows, per slicer version. File export is the fallback everywhere. — [GitHub](https://github.com/Django1982/Filament_Calibration_Wizard)
- Platforms: static web app/PWA (offline), self-hosted Docker (SQLite), or Tauri desktop. v1.3.2 has installers for Windows, macOS and Linux. Likely TypeScript (inferred). Targets OrcaSlicer 2.4 and Bambu Studio 1.7+. — [GitHub](https://github.com/Django1982/Filament_Calibration_Wizard), [3DBoma](https://3dboma.com/en/news/perfectfit-walks-you-through-filament-calibration-for-orcaslicer-and-bambu)
- Maturity: about 153 stars, 6 forks, 230 commits. Versions 1.3.1/1.3.2, with 1.4.0 in progress. AGPL-3.0 (earlier versions used a non-commercial license). Described as actively maintained with new maintainers. — [GitHub](https://github.com/Django1982/Filament_Calibration_Wizard), [3DBoma](https://3dboma.com/en/news/perfectfit-walks-you-through-filament-calibration-for-orcaslicer-and-bambu)
- Printers: has a printer database (direct drive vs Bowden). No mention of Klipper or Moonraker. It does not send prints to the printer. It warns that Orca's built-in tests always target filament slot 1. — [GitHub](https://github.com/Django1982/Filament_Calibration_Wizard), [WebSearch summary](https://3dboma.com/en/news/perfectfit-walks-you-through-filament-calibration-for-orcaslicer-and-bambu)
- 3DBoma says the original author works on "ForcaSlicer", an OrcaSlicer **fork** with a built-in wizard. I could not confirm that it exists; a search returned nothing. If it exists, it is a fork and does not count as a plugin. — [3DBoma](https://3dboma.com/en/news/perfectfit-walks-you-through-filament-calibration-for-orcaslicer-and-bambu)

**Filament Lab (kalibrovka)** — https://github.com/ValenokMC/Filament-Lab (also published as ValenokMC/OrcaSlicer-Calibration-Plugin). This is a real Orca 2.5 plugin.
- Adds a calibration tab inside Orca. You pick or create a spool, load a ready test plate into Orca using the current printer and process, slice and print, then enter the raw measurement. It converts the measurement to a value and rejects implausible ones. — [GitHub](https://github.com/ValenokMC/Filament-Lab)
- Covers temperature, flow ratio, shrinkage (its own 100 mm bar), pressure advance, max volumetric speed, and optional retraction (you open Orca's own Retraction test yourself). No VFA. Tests are run one at a time; it is not described as a chained wizard. — [GitHub](https://github.com/ValenokMC/Filament-Lab)
- (d) Saves a per-spool filament preset as an overlay that writes only measured fields and inherits the rest. Stored under `%APPDATA%\OrcaSlicer\user\<account>\_local\kalibrovka\`. — [GitHub](https://github.com/ValenokMC/Filament-Lab)
- Maturity: preview. 1 star, 13 commits, updated 11 Dec 2026. No 2.x release published yet. MIT. Windows 10/11 only. UI in Russian (English planned). Tested on an Elegoo Centauri Carbon (Klipper-based, but Klipper is not mentioned). No network or telemetry. — [GitHub](https://github.com/ValenokMC/Filament-Lab), [topic page](https://github.com/topics/orcaslicer-plugin)

**OverCalibrated** — https://cloud.orcaslicer.com/p/36056a166aeb (Orca Cloud plugin hub)
- 12 "one-print calibration tests, inside OrcaSlicer". You pick the best result in the preview or enter caliper readings, and "Apply to Orca" writes the values into the active presets. The page does not say which preset types are written. — [Orca Cloud](https://cloud.orcaslicer.com/p/36056a166aeb)
- Per a search summary: AGPL-3.0, requires Orca 2.5.1+, tested on Linux, the author calls it "vibe coded", and one comment says RRF is not supported. These details were not visible on the fetched page. — [WebSearch summary of Orca Cloud listing](https://cloud.orcaslicer.com/p/36056a166aeb)
- No GitHub repo found, and author, version and date are unknown.

**K3D calibrators for Orca** — https://github.com/dmitry-sorkin/k3d-orca-plugins
- Only Max Volumetric Flow is implemented; it generates G-code for the current printer and filament. PA, retraction and accuracy are planned. Not documented as writing presets. 2 stars, 5 commits. Russian README. For Orca 2.5.2 (per search). — [GitHub](https://github.com/dmitry-sorkin/k3d-orca-plugins)

**Ghostship Orca** — https://github.com/ghostship-io/ghostship-orca
- Per its search snippet: a local Orca plugin and CLI that builds Ellis-style flow-ratio plates with per-object `print_flow_ratio` overrides. Needs Python 3.12+. The repo returned **404** on 2026-12-19, so it is deleted, renamed or private. — [search result](https://github.com/ghostship-io/ghostship-orca)

**Bridgetown Labs Filament Calibration Wizard** — https://bridgetownlabs.com/tools/filament-calibration/ (web page)
- Guided order: starting profile, temperature tower, coarse flow, PA, fine flow, retraction, max volumetric speed, shrinkage/dimensional accuracy, then a Voron cube check and a summary listing where each value goes in Orca. Values are entered manually; nothing is exported; nothing is saved (a reload starts over). Covers (a) and (c), not (b) or (d). — [Bridgetown Labs](https://bridgetownlabs.com/tools/filament-calibration/)

**Adjacent Orca plugins (filament profiles, not calibration)** — from the GitHub topic `orcaslicer-plugin` (41 repos as of 2026-12-19):
- `bloodf/spooler`: Spoolman inventory with auto-synced filament profiles (13 stars, updated 18 Dec 2026). `StodgyWaif/orcaslicer-spoolman-plugin`: imports Spoolman inventory into presets. `tommasobbianchi/printprofiles-orca-plugin`: finds and imports filament profiles into Orca's library. `bloodf/u1control`: Snapmaker U1 with RFID profiles and Spoolman. These show that writing filament presets from a plugin works in practice. — [GitHub topic](https://github.com/topics/orcaslicer-plugin)

**Other calculators (partial):**
- calibration-tool-ivory.vercel.app (cube/flow/PA calculators for Orca users) and orcaslicer-tools/orcaslicer-retraction-profiles (retraction STL plus .ini). Status not verified. — [Hackaday page](https://hackaday.io/page/399536-orcaslicer-profile-tools-retraction-pla-petg-tpu-settings-stl-tests) (search snippet)
- Printables "Calibration STLs, Calculators and Recommendations". — [Printables](https://www.printables.com/model/1355379-calibration-stls-calculators-and-recommendations)
- The [r]evo Slicer "New Filament Wizard" uses the same order (temperature, flow, max flow, PA, retraction). It is a different slicer, so it does not count as an Orca plugin. — [The Cold Pull](https://thecoldpull.com/guides/orcaslicer-calibration/) (search snippet)

### Comparison (a = guided, b = launches Orca test, c = takes result, d = writes Orca preset)

| Tool | Type | a | b | c | d | Klipper/Moonraker | Maturity |
|---|---|---|---|---|---|---|---|
| Orca built-in Calibration menu (v2.5.4) | core | No (order in wiki only) | Yes, manual per test | No | No (manual entry) | Prints via normal send | Stable |
| PerfectFit | external web/desktop | Yes | No (instructions only) | Yes | Export yes; direct write experimental, Windows only | Not mentioned, no printer control | ~153 stars, active |
| Filament Lab | Orca 2.5 plugin | Partial (per-test tab) | Own plates (Orca's for retraction) | Yes | Yes (overlay preset) | Not mentioned | Preview, 1 star, Windows only, RU UI |
| OverCalibrated | Orca 2.5.1+ plugin (hub) | Unknown | Own one-print tests | Yes | Yes ("Apply to Orca", presets not specified) | Not stated; RRF reportedly unsupported | Unknown, "vibe coded" |
| K3D Orca plugins | Orca plugin | No | MVS G-code only | ? | Not documented | Not stated | 2 stars |
| Ghostship Orca | plugin + CLI | No | Flow plates only | ? | ? | ? | Repo 404 |
| Bridgetown Labs | web page | Yes | No | Yes | No (summary only, no persistence) | No | Static page |

### Inferences
- Answer for the coordinator's stop condition: **no plugin found that fully covers (a)+(b)+(c)+(d) robustly**. Partial overlap is significant: Filament Lab and OverCalibrated show the plugin API can host an in-Orca calibration tab that writes presets, and PerfectFit has the most complete wizard UX but sits outside Orca. A new plugin is still justified, especially one that chains all steps, reuses Orca's native calibration generators (if the API allows it), works on Linux and macOS, and integrates with Moonraker.
- Because these plugins are very new (Nov–Dec 2026), the landscape may change quickly. Check the Orca Cloud plugin hub again before building.

### Gaps
- Full Orca Cloud plugin hub catalogue not browsed; other calibration plugins may exist there.
- OverCalibrated's test list, author, repo and exact preset targets could not be retrieved.
- Last-commit dates for PerfectFit and K3D were not shown on the fetched pages.
- Reddit (r/OrcaSlicer, r/klippers) and YouTube were not searched within the tool budget.

## Q3. Sibling slicers and ecosystems (Bambu Studio, PrusaSlicer, Cura, Klipper tools)

### Takeaway
I gathered little sourced material here within the budget. The only sourced point is that Bambu Studio's calibration stores results on the printer (K-value / "Manage Results") rather than in a desktop filament profile. No sibling-ecosystem tool was found that writes Orca filament profiles, apart from PerfectFit, which also targets Bambu Studio.

### Cited Findings
- Bambu Studio calibration saves to the printer, not the PC filament profile. The newer "Manage Results" page lets you edit the K value and preset name. Users repeatedly ask for results to be saved to filament profiles. — [Bambu forum: save auto calibration to BS filament profiles](https://forum.bambulab.com/t/save-auto-calibration-to-bambu-studio-filament-profiles/6260), [Bambu forum: K-factor storage](https://forum.bambulab.com/t/k-factor-storage-in-filament-settings-filament-profile/49893) (search snippets)
- Bambu Studio's built-in calibration covers only two tests, versus Orca's larger set. — [Bambu forum thread](https://forum.bambulab.com/t/is-orca-slicer-still-the-recommended-route-to-calibrate-filament/117550?page=2) (search snippet)
- PerfectFit supports Bambu Studio 1.7+ as well as Orca. — [3DBoma](https://3dboma.com/en/news/perfectfit-walks-you-through-filament-calibration-for-orcaslicer-and-bambu)
- An "orcaslicer-mcp" (maxellis) MCP server and a Hermes agent OrcaSlicer plugin exist, which drive Orca from an AI agent. Calibration features not verified. — [LobeHub](https://lobehub.com/mcp/maxellis-orcaslicer-mcp), [Hermes docs](https://hermes-agent.nousresearch.com/docs/plugins/orcaslicer) (search snippets only)

### Inferences
- Klipper-side helpers (Ellis' tuning guide, TUNING_TOWER macros) are well known, but I did not verify them in this session, and to my knowledge none write Orca filament profiles.

### Gaps
- Cura calibration plugins (e.g. Calibration Shapes), PrusaSlicer, Ellis' print tuning guide, Klipper macros and Teaching Tech's calibration site were not researched with citations in this pass.
- The maxellis orcaslicer-mcp and Hermes plugin were not examined; they may be relevant to the MCP idea in the broader project.
