# Alternatives to an Orca Slicer plugin: MCP server + Claude Code / Codex skill (state as of 2026-12-19)

## 1. Do MCP servers for Orca Slicer / slicers / printers already exist, and what do they expose?

### Takeaway
Yes, and the landscape changed in late 2026: **OrcaSlicer merged an official, built-in MCP server on 2026-11-26 (PR #17819, available in nightly builds, expected in 2.6.0)**. It reportedly covers ~130 commands including presets, filaments, printers/prints and **calibration tests**, slicing and send-to-printer. Several third-party MCPs (slicer and printer-side) also exist. The user's idea should be built **on top of** the official Orca MCP (or a printer MCP), not by writing a new Orca MCP from scratch.

### Cited Findings
**Official Orca MCP (most important finding)**
- PR #17819 "Official OrcaSlicer MCP support", merged 2026-11-26 by SoftFever into `main` (280 commits). It describes ~130 slicer-side commands covering projects, objects/parts, plates, presets and settings, filaments, printers and prints, **calibration tests**, plugins and gizmos (+88 for a Design tab). Agents can slice and send the result to the printer. Off by default, localhost only, token auth; enabled in Preferences > General > AI features or with `--mcp` / `--mcp-port` on the command line. The PR page does **not** say whether agents can create/save filament presets, or exactly how calibration tests are started. — [PR #17819](https://github.com/OrcaSlicer/OrcaSlicer/pull/17819)
- Issue #13763 (opened 2026-05-21) asked for a native MCP server (disabled by default, read-only by default, loopback, random port, bearer token). It was closed on 2026-11-26 with maintainer comment "OrcaSlicer now have official MCP support in nightly". — [Issue #13763](https://github.com/OrcaSlicer/OrcaSlicer/issues/13763)
- An earlier proposal (Discussion #12668) described a compiled-in server behind a CMake flag on port 13619 with 21 tools. That was a proposal, and the shipped design may differ. — [Discussion #12668 via search](https://github.com/OrcaSlicer/OrcaSlicer/discussions/12668)
- The MaxEllis connector README says: "OrcaSlicer 2.6.0 will have its own MCP server built in, so I'm putting this project in maintenance mode". Its listing says to enable it in Preferences > General > AI features. — [MaxEllis/orcaslicer-mcp](https://github.com/maxellis/orcaslicer-mcp)

**Third-party Orca MCPs**
- **MaxEllis/orcaslicer-mcp** (AGPL-3.0, v0.1.29 on LobeHub, listing dated Dec 15 2026). It drives a *running* OrcaSlicer 2.5 in one of two ways:
  - a modified "build" (fork), or
  - a **plugin installed into stock Orca 2.5 through the Plugins menu** (`orcaslicer_mcp_plugin.py`, from OrcaCloud or "Install local plugin", with permissions for network to 127.0.0.1, a thread, and temp-folder read).

  Only the build can save/rename/delete presets, start slices, or render the plate. The plugin can read and change settings, switch presets, read slice results and read printer status. Calibration is not mentioned. A Claude Code plugin/skill is installed with `/plugin install orcaslicer-mcp --marketplace MaxEllis/orcaslicer-mcp`. — [GitHub](https://github.com/maxellis/orcaslicer-mcp); [LobeHub](https://lobehub.com/mcp/maxellis-orcaslicer-mcp)
- **ShreddyKrueger75/claude-orcaslicer-mcp** (MIT, marked "Inactive" on Glama, tested with Orca 2.4.1). It has 15 tools:
  - presets: `list_profiles`, `get_profile`, `update_profile` (user presets only)
  - slicing: `slice_model`, `analyze_gcode`, `gui_project_state`
  - printer setup: `printer_setup`, `configure_printer`
  - monitoring: `printer_status`, `printer_snapshot`, `printer_attributes`, `printer_files`
  - printing: `upload_gcode`, `start_print`, `print_control`

  It slices headlessly **through Orca's CLI** and controls Klipper/Moonraker, OctoPrint, PrusaLink, Duet and Elegoo Centauri Carbon. Bambu is experimental. It has no calibration tool. — [Glama](https://glama.ai/mcp/servers/xtblmkh9kb)
- **Galactic-Luddite/OrcaMCP**: an OrcaSlicer fork with an MCP server ("115 tools"). It is a fork, so it is ruled out by the user's "no recompiling" constraint. — [GitHub (search result)](https://github.com/Galactic-Luddite/OrcaMCP)
- The PyPI package `orcaslicer-mcp` describes itself as needing an Orca build with an embedded API (2.3.2-based). The PyPI page did not render for verification. — [PyPI](https://pypi.org/project/orcaslicer-mcp/)

**Printer-side MCPs**
- **DMontgomery40/mcp-3D-printer-server** (GPL-2.0, v1.2.26) is the broadest one.
  - Backends: Bambu (most tested), OctoPrint, Klipper/Moonraker, PrusaLink/Connect (community-reported), Duet, Repetier, Creality (implemented, untested).
  - Tools: `upload_gcode`, `start_print`, `get_printer_status`, `camera_snapshot`/`camera_frame`, `print_3mf`, `set_ams_slot`, `slice_stl`, `slice_with_template` and STL editing.
  - Slicers via CLI: PrusaSlicer, Slic3r, OrcaSlicer, CuraEngine, Bambu Studio, FULU OrcaSlicer-bambulab. The README notes that the FULU CLI currently crashes on every slice.
  - Bambu needs LAN Only mode (plus Developer Mode on firmware ≥01.08.05 for LAN print commands), serial, access code and model. Upload goes over FTPS, commands over MQTT.
  - [GitHub](https://github.com/DMontgomery40/mcp-3D-printer-server)
- **Klipper/Moonraker MCPs**:
  - Charleslotto/klipper-mcp: Voron-oriented, HTTP/stdio, API key, audit log.
  - "Topsail": multi-printer, Moonraker websocket.
  - LauOtero klipper-mcp-server: Spanish docs, GPLv3.
  - KlipperClaudeMCP: config-file management.

  None is official from the Moonraker project. — [Glama klipper-mcp](https://glama.ai/mcp/servers/Charleslotto/klipper-mcp); [LobeHub KlipperClaudeMCP](https://lobehub.com/ar/mcp/yourusername-klipperclaudemcp)
- **Bambu-only MCPs**:
  - schwarztim/bambu-mcp: MQTT, FTP upload, X.509 auth, camera, AMS. Recommends Developer Mode and notes the January 2025 firmware auth change that broke third-party LAN tools. — [GitHub](https://github.com/schwarztim/bambu-mcp)
  - synman/bambu-mcp (v0.9.0). — [GitHub](https://github.com/synman/bambu-mcp)
- npm `3d-printer-mcp-server` 0.1.0 (OctoPrint + Bambu) is an early release with about 7 weekly downloads. — [npm](https://npmjs.com/package/3d-printer-mcp-server)

### Inferences
- With Orca's native MCP (nightly, then 2.6), the "MCP server for Orca" part of the idea is mostly solved. What remains unsolved and valuable is the **guided calibration workflow**: the skill plus a thin state/session layer that chains tests, interprets results and writes the profile. No existing project found does this.
- The official server's printer path uses Orca's own connections, which already span every printer family Orca supports. That directly meets the "compatible with everything Orca supports" goal, without maintaining per-printer adapters.
- Because the official MCP drives the GUI app, the GUI must be running. That fits a desktop wizard better than a headless server.

### Gaps
- Exact tool names and parameters of the official Orca MCP:
  - whether a calibration test (PA pattern/tower, flow pass 1/2, temp tower, MVS, retraction, VFA) can be generated by a tool call
  - whether it can create or save a new *filament* user preset
  - whether 2.6.0 stable is out yet

  The PR page lists the categories only. Next step: read the code or docs in `feature/mcp` / the nightly.
- The maintenance status of the community Klipper MCPs was not checked.

## 2. Can Orca's CLI slice headlessly with given profiles and generate calibration tests?

### Takeaway
The CLI slices headlessly with explicit printer/process/filament JSONs, but **no calibration flags are documented**. External reproduction therefore needs either Orca's calibration models plus per-test setting overrides, or firmware/G-code generators. The official MCP (which exposes "calibration tests") may make this unnecessary.

### Cited Findings
- The Orca wiki says the app "can run headless from the command line for automation, batch processing, and CI pipelines". — [Orca wiki CLI](https://github.com/OrcaSlicer/OrcaSlicer/wiki/command-line-usage)
- Loading and output flags: `--load-settings "machine.json;process.json"`, `--load-filaments "f1.json;..."`, `--datadir dir`, `--outputdir dir`, `--export-statistics`, `--debug 0-5`, `--logfile`. The page mentions calibration only as arrange's `--avoid-extrusion-cali-region`. — [cli_misc](https://github.com/OrcaSlicer/OrcaSlicer/wiki/cli_misc)
- Action flags: `--slice 0|i`, `--export-3mf`, `--export-settings settings.json`, `--export-stl(s)`, `--pipe <pipename>` (progress), `--info`, `--uptodate`. **No calibration-related flags are listed.** — [cli_actions](https://github.com/OrcaSlicer/OrcaSlicer/wiki/cli_actions)
- The ShreddyKrueger75 MCP and DMontgomery40's server both slice via Orca's CLI, which shows the CLI route is practical. DMontgomery40 reports CLI instability in the FULU fork. — [Glama](https://glama.ai/mcp/servers/xtblmkh9kb); [GitHub](https://github.com/DMontgomery40/mcp-3D-printer-server)
- The official Orca MCP also adds `--mcp` / `--mcp-port` launch flags. — [PR #17819](https://github.com/OrcaSlicer/OrcaSlicer/pull/17819)
- Klipper's `TUNING_TOWER` changes a parameter by height during a print, for example `TUNING_TOWER COMMAND=SET_VELOCITY_LIMIT PARAMETER=ACCEL START=1500 STEP_DELTA=500 STEP_HEIGHT=5`. The same mechanism is used in Klipper's Pressure Advance tuning doc. — [Klipper Resonance Compensation](https://www.klipper3d.org/Resonance_Compensation.html); [Klipper Pressure Advance](https://www.klipper3d.org/Pressure_Advance.html#tuning-pressure-advance)

### Inferences
External reproduction strategies, from least to most effort:
1. **Use the official MCP's calibration commands** if they exist as callable tools. This gives Orca-native tests on every printer.
2. Use **Orca CLI + calibration models**. Load the printer/process/filament JSONs and override the per-test keys in a generated process/filament JSON:
   - flow ratio for each patch
   - `pressure_advance` (or per-layer custom G-code for a PA tower)
   - per-band temperature via layer-change G-code
   - volumetric speed ramp

   This is fragile: Orca's calibration dialogs write special internal settings that a plain CLI slice won't reproduce.
3. **Firmware-side towers on Klipper only**: `TUNING_TOWER` for PA, or a standalone PA-pattern generator. These are not portable to Bambu or Marlin without G-code rewriting.

### Gaps
- I did not fetch the `resources/calib` listing or check whether the CLI accepts any hidden calibration mode. Treat "no CLI calibration" as "not documented", not as proven absent.
- I did not research Ellis' PA pattern generator or other community generators.

## 3. Printer APIs for sending and monitoring (Moonraker first, then the others)

### Takeaway
Moonraker can upload a file and start the print in a single call. For portability across all Orca-supported printers, it is cheaper to reuse Orca's own send-to-printer (through the official MCP) or DMontgomery40's multi-backend server than to write adapters.

### Cited Findings
- Moonraker `POST /server/files/upload` (multipart) takes the fields `file`, `root` (`gcodes`|`config`), `path`, `checksum` (SHA256) and `print=true`, which starts printing after upload (gcodes root only). — [Moonraker file manager API](https://moonraker.readthedocs.io/en/latest/external_api/file_manager/)
- Bambu: LAN Only mode, uploads over FTPS, commands over MQTT. It needs the serial, access code and model, and Developer Mode on firmware ≥01.08.05 for LAN print commands. — [DMontgomery40 README](https://github.com/DMontgomery40/mcp-3D-printer-server). The January 2025 firmware change added authentication for local control and broke third-party tools. — [schwarztim/bambu-mcp](https://github.com/schwarztim/bambu-mcp)
- Existing MCPs already expose a camera snapshot (`camera_snapshot`, `printer_snapshot`). An agent can therefore fetch a photo of the finished test and inspect it with vision. — [DMontgomery40](https://github.com/DMontgomery40/mcp-3D-printer-server); [Glama ShreddyKrueger75](https://glama.ai/mcp/servers/xtblmkh9kb)

### Inferences
- The flow would be: upload with `print=true`, poll the print status until done, take a snapshot, have the agent pre-read the result, then the user confirms the value.
- Fixed printer webcams are often at the wrong angle to judge PA lines or flow patches. Agent vision should only *suggest* a value; the user decides. A phone photo dropped into the chat is likely more reliable.

### Gaps
- I did not fetch the Moonraker endpoints for print status (`/printer/objects/query?print_stats`), job start (`/printer/print/start`), or webcam snapshots. They are well known but not verified here.
- I did not verify the OctoPrint REST or PrusaLink endpoints directly.

## 4. Packaging a skill + MCP pair for both Claude Code and Codex

### Takeaway
Both tools now use the same `SKILL.md` skill format plus MCP. One repo can ship:
- an MCP server, published on PyPI/npm and run with `uvx` or `npx`
- a skill folder with a `SKILL.md`
- thin per-tool packaging: a Claude Code plugin/marketplace manifest, and for Codex an `agents/openai.yaml` that declares the MCP dependency, or a Codex plugin

### Cited Findings
- Codex skill structure: a directory with a `SKILL.md` (required `name` and `description`) plus optional scripts and references. Codex loads metadata first and the full instructions on demand. — [Codex Skills](https://developers.openai.com/codex/skills)
- A Codex skill can declare MCP dependencies in `agents/openai.yaml`, which lets Codex install and wire the server. Codex plugins bundle skills, MCP config and assets, and OpenAI recommends plugins for installable distribution. The docs say MCP is for external systems and skills are for repeatable processes, and recommend pairing them. — [Codex Skills](https://developers.openai.com/codex/skills); [Codex customization](https://developers.openai.com/codex/concepts/customization)
- Precedent on the Claude Code side: MaxEllis ships its Orca MCP with a Claude Code skill installed via `/plugin install ... --marketplace`, and with a `.mcpb` bundle for Claude Desktop. — [MaxEllis/orcaslicer-mcp](https://github.com/maxellis/orcaslicer-mcp)

### Inferences
- The skill should hold the *process*:
  - the intensity menu
  - the test order
  - how to read each result
  - stop/retry rules

  The MCP should hold the *state and actions*:
  - session file
  - generate test
  - send/print
  - wait
  - snapshot
  - write profile

  Keeping session state in the MCP, or in a JSON file, lets the user resume across chat sessions, since a print can take 20 to 60 minutes.
- If the official Orca MCP can generate calibrations and send prints, the custom piece can shrink to the **skill alone**, plus perhaps a small "profile writer / session" MCP. That is the lowest-effort path.

### Gaps
- I did not fetch the Claude Code skills/plugin docs page in this pass. The format compatibility claim rests on the Codex docs and the MaxEllis precedent.

## 5. Writing Orca user filament profiles from an external process

### Takeaway
User presets live in the config folder under `user/default` (not signed in) or `user/<UUID>` (signed in to OrcaCloud, 2.4+). An external writer has to pick the right folder. Child presets point to their parent through `inherits`. Expect to restart Orca, or to use the official MCP's preset commands, for the change to show up.

### Cited Findings
- Config folders:

  | OS | Path |
  |---|---|
  | Windows | `%APPDATA%\OrcaSlicer` |
  | macOS | `~/Library/Application Support/OrcaSlicer` |
  | Linux | `~/.config/OrcaSlicer` |
  | Linux (Flatpak) | `~/.var/app/com.orcaslicer.OrcaSlicer/config/OrcaSlicer` |

  Presets go in `user/default` when not signed in, or in `user/<UUID>` when signed in to OrcaCloud (2.4+). `user/<10-digit>` is the legacy Bambu Cloud folder, unused since 2.4. — [Orca wiki: User Profiles](https://www.orcaslicer.com/wiki/user_profiles/user_profiles)
- `inherits` creates inheritance, and the child keeps the parent's values for any setting it omits. Orca caches profiles, and edits may need a cache delete and a restart (this was stated for system profiles). Bambu Cloud sync was replaced by OrcaCloud in 2.4. — [Orca wiki: How to create profiles](https://www.orcaslicer.com/wiki/guides/how_to_create_profiles.html) (via search summary)
- A forum user reports that syncing with Bambu Studio deleted Orca filament presets, so back up presets first. This is anecdotal. — [Bambu forum](https://forum.bambulab.com/t/orca-filament-presets-deleted-by-studio-sync/181271)

### Inferences
- The safest write path, in order:
  1. the official MCP's preset commands, if they include save (no restart, Orca handles sync)
  2. otherwise, write `user/<id>/filament/<name>.json` (+ `.info`) while Orca is closed, then restart Orca

  If the user is on OrcaCloud, writing to the UUID folder may be overwritten or synced. This needs testing.

### Gaps
- The exact `filament/` subfolder layout, the `.info` sidecar, and the required keys (`from`, `filament_settings_id`, `base_id`, `inherits`) were not confirmed from a primary page in this pass.
- I did not confirm whether a running Orca hot-reloads user presets.

## 6. Alternatives compared, and what "intensity" could mean

### Takeaway
The best path is: **official Orca MCP (2.6 / nightly) + a cross-tool skill + a tiny session/profile MCP**. It covers nearly all of the user's idea, works with every printer Orca supports, and needs no recompiling. The fallback is a **standalone Python CLI/MCP** that slices through Orca's CLI and sends through Moonraker, which can grow to other printers via DMontgomery40-style adapters.

### Cited Findings
- The official MCP has calibration tests, slicing, send-to-printer and presets as command groups. — [PR #17819](https://github.com/OrcaSlicer/OrcaSlicer/pull/17819)
- Stock Orca 2.5 has a Python **Plugins** menu with a permission model (network/thread/filesystem). An in-app wizard plugin without recompiling is therefore plausible. — [MaxEllis/orcaslicer-mcp](https://github.com/maxellis/orcaslicer-mcp)
- Existing multi-printer slicing+printing MCPs show a standalone tool can reach Klipper, OctoPrint, PrusaLink, Duet and Bambu. — [DMontgomery40](https://github.com/DMontgomery40/mcp-3D-printer-server); [Glama ShreddyKrueger75](https://glama.ai/mcp/servers/xtblmkh9kb)

### Inferences

**Comparison** (coverage of the core idea / effort / main risk):

| Option | Coverage | Effort | Main risk |
|---|---|---|---|
| **A. Skill + official Orca MCP** (+ small session/profile MCP if needed) | ~90%: auto-generate the test, send, wait, write the profile. Every printer Orca supports. | Low (skill + small MCP) | Nightly/2.6-only. The tool surface for calibration and preset save is unverified. Orca GUI must run. Token setup. |
| **B. Skill + own MCP using Orca CLI + printer APIs** (Moonraker first) | ~75%. Calibration prints must be rebuilt from calib models + overrides, which may not match Orca's built-in tests. | Medium-high | Per-printer adapters (Bambu auth, Developer Mode). Fragile CLI overrides. Duplicates Orca. |
| **C. Orca 2.5+ Python plugin (in-app wizard, no LLM)** | Wizard UI inside Orca, no AI. Could call Orca's internal calibration. | Medium | Plugin API capabilities and stability unknown (other researchers cover this). |
| **D. Standalone web app / CLI companion** (no LLM) | Same as B minus the conversational guidance | Medium-high | Same as B, plus UI work |
| **E. Klipper-side tool** (macros / Moonraker component + Mainsail/Fluidd panel, `TUNING_TOWER`) | Good on Klipper only. Doesn't write Orca profiles natively. | Medium | Not portable to Bambu/Marlin |
| **F. Spoolman integration** | Complementary: store calibrated values per spool/filament and read them back when generating profiles | Low add-on | It is a data store, not a wizard |
| **G. Browser extension** | Little benefit. Can only touch the Mainsail/Fluidd/OctoPrint web UIs. | — | Not recommended |

**Intensity levels** (proposed, based on standard Orca calibration order; not sourced in this pass):
- *Quick* (~3 prints): temperature tower → flow rate (one pass, or pass 1 only) → pressure advance (pattern).
- *Standard*: Quick + flow pass 2 + max volumetric speed.
- *Thorough*: Standard + retraction tower + VFA + (Klipper) input-shaper/accel, which is printer-level rather than filament-level, so offer it once per printer.
- Ordering rule: temperature first, because flow and PA depend on it; PA after flow; MVS can go last.

### Gaps
- No source found for the time or filament cost of each Orca test, so intensity tiers can't be quantified yet.
- I could not confirm the Orca plugin API surface, for example whether a plugin can trigger the Calibration menu or save presets.
