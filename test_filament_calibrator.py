# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 tecnologer
"""Self-check: python test_filament_calibrator.py

Un `orca` falso (catálogo, selección por begin_update, transacciones, storage, ventana)
deja probar también la capa de Orca: on_message() recibe mensajes como los manda la página.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from datetime import date


class FakePreset:
    def __init__(self, label, cfg, visible=True, compatible=True, default=False):
        self._label, self.cfg, self.name = label, cfg, label
        self.is_visible, self.is_compatible, self.is_default = visible, compatible, default

    def label(self):
        return self._label

    def config_value(self, key):
        return self.cfg.get(key)        # Orca devuelve None si la clave no existe

    def config_keys(self):
        return list(self.cfg)


class FakeOrca:
    """Estado del Orca falso; FAKE.reset() antes de cada conversación."""

    def reset(self, current="Conjure PLA Silk @K1"):
        self.presets = [
            FakePreset("Conjure PLA Silk @K1", {"filament_vendor": "Conjure", "filament_type": "PLA",
                                                "filament_extruder_variant": TWO_VARIANTS,
                                                "nozzle_temperature": "220,225", "nozzle_temperature_initial_layer": "225,230",
                                                "filament_flow_ratio": "0.98,0.95",
                                                "filament_cost": "25", "default_filament_colour": '"#FF0000"',
                                                "filament_shrink": "100%", "filament_soluble": "0"}),
            FakePreset("Generic PETG @K1", {"filament_vendor": "Generic", "filament_type": "PETG",
                                            "nozzle_temperature": "240", "filament_flow_ratio": "1"}),
            FakePreset("Hidden PLA", {"filament_vendor": "Conjure"}, visible=False),
            FakePreset("Other printer PLA", {"filament_vendor": "Conjure"}, compatible=False),
            FakePreset("Default Filament", {"filament_vendor": "Generic"}, default=True),
        ]
        self.current = current
        self.extruder = "Direct Drive"
        self.printer = FakePreset("K1", {"printer_extruder_variant": '"Direct Drive Standard"', "printer_model": "Creality K1",
                                         "printhost_apikey": "s3cr3t", "print_host": "192.168.1.9"})
        self.commits = []           # [(slot, {clave: valor})]
        self.bed_type = None        # curr_bed_type del proyecto
        self.process = FakePreset("0.20mm Standard", {"xy_hole_compensation": "0.05", "xy_contour_compensation": "0"})
        self.config = None
        self.storage = tempfile.mkdtemp()
        self.posts = []
        self.panels = []

    def preset(self, name):
        return next(p for p in self.presets if p.label() == name)


TWO_VARIANTS = '"Direct Drive Standard";"Direct Drive High Flow"'
FAKE = FakeOrca()


def _install_fake_orca():
    orca = types.ModuleType("orca")

    class Base:
        def get_config(self):
            return FAKE.config

        def save_config(self, text):
            FAKE.config = text
            return True

    class Tx:
        def __init__(self, slot):
            self.slot, self.staged = slot, {}

        def set(self, key, value):
            assert isinstance(value, str), (key, value)     # Orca solo acepta strings serializados
            assert key not in self.staged, key
            self.staged[key] = value

        def commit(self):
            FAKE.preset(FAKE.current).cfg.update(self.staged)
            FAKE.commits.append((self.slot, dict(self.staged)))

    def begin_update(slot, name=""):
        if name:
            FAKE.current, FAKE.selected_slot = name, slot
        return Tx(slot)

    class Page(Base):
        def post_message(self, data):          # Orca: thread-safe, llega a orca.onMessage de la página
            json.dumps(data)                    # debe ser serializable a JSON
            FAKE.posts.append(data)

    def full_config_value(key):
        if key == "extruder_type":
            if isinstance(FAKE.extruder, Exception):
                raise FAKE.extruder
            return FAKE.extruder
        if key == "curr_bed_type":
            if isinstance(FAKE.bed_type, Exception):
                raise FAKE.bed_type
            return FAKE.bed_type
        return FAKE.preset(FAKE.current).config_value(key)

    class Filaments:
        def size(self):
            return len(FAKE.presets)

        def preset(self, i):
            return FAKE.presets[i]

    bundle = types.SimpleNamespace(
        full_config_value=full_config_value,
        current_filament_preset_names=lambda: [FAKE.current],
        current_filament_presets=lambda: [FAKE.preset(FAKE.current), FAKE.preset("Hidden PLA")],  # slots 1 y 2
        current_printer_preset=lambda: FAKE.printer,
        current_process_preset=lambda: FAKE.process,
        filaments=Filaments())
    class Panel:                                # orca.host.ui.create_dock_panel
        def __init__(self, html, title="OrcaSlicer", width=320, height=480, on_message=None, on_close=None,
                     dock="right"):
            self.html, self.dock, self.on_message, self.on_close = html, dock, on_message, on_close
            self.posts, self.shown, self.open = [], True, True
            FAKE.panels.append(self)

        def post(self, data):
            json.dumps(data)
            if self.open:
                self.posts.append(data)

        def show(self):
            self.shown = True

        def is_open(self):
            return self.open

        def close(self):                        # el usuario cierra el panel
            self.open = False
            self.on_close()

    orca.host = types.SimpleNamespace(
        ui=types.SimpleNamespace(create_dock_panel=Panel),
        preset_bundle=lambda: bundle,
        preset=types.SimpleNamespace(filament=types.SimpleNamespace(begin_update=begin_update)),
        plugin=types.SimpleNamespace(storage=lambda: FAKE.storage),
        app_info=lambda: {"language": FAKE.language, "version": "2.5.4", "build": "abc123", "is_signed_in": True})
    orca.pages = types.SimpleNamespace(PagesPluginCapabilityBase=Page)
    orca.base = object
    orca.plugin = lambda cls: cls
    orca.register_capability = lambda cls: None
    sys.modules["orca"] = orca


_install_fake_orca()

import filament_calibrator_any as fc  # noqa: E402
from filament_calibrator_any import (I18N, custom_steps, CUSTOM, default_plate, plate_view, same_value, xy_compensation, diagnostic, drift, redact, SYMPTOMS, lang_of, restore_values, steps_for, apply_overrides, describe, LEVELS, Session, clean, compute, filament_kind, finish_extras,
                                     filament_base, first_float, fmt, reading_choices, reading_limit, reading_range, step_params, length_at, tower_from_gcode, tower_from_params, tower_mismatch, tower_range,
                                     step_view, variant_get, variant_index, variant_set, FilamentWizard, PAGE, TAB_ICON)


def check_compute():
    base = {"filament_flow_ratio": "0.98", "nozzle_temperature": "220"}
    yolo = compute("flow_yolo", -0.02, base, step_params("flow_yolo", False, base))
    pass1 = compute("flow_pass1", -2, base, step_params("flow_pass1", False, base))
    assert yolo == {"filament_flow_ratio": "0.96"}, yolo          # aditiva
    assert pass1 == {"filament_flow_ratio": "0.96"}, pass1        # 0.98 * 98/100 = 0.9604
    assert compute("flow_pass1", 5, base, {})["filament_flow_ratio"] == "1.029"
    assert compute("flow_yolo", 0.05, base, {})["filament_flow_ratio"] == "1.03"

    p = step_params("temp", False, base)
    assert (p["start"], p["end"]) == (230, 190), p              # PLA, como el diálogo de Orca
    assert (lambda q: (q["start"], q["end"]))(step_params("temp", False, base, "PETG")) == (250, 230)
    assert (lambda q: (q["start"], q["end"]))(step_params("temp", False, base, "OTHER")) == (240, 200)  # base 220 + 20, torre de 40
    assert compute("temp", 215, base, p) == {"nozzle_temperature": "215", "nozzle_temperature_initial_layer": "215"}

    p = step_params("mvs", False, base)
    assert compute("mvs", 20, base, p) == {"filament_max_volumetric_speed": "12.8"}  # (5+10)*0.85
    assert compute("mvs", 30, base, p) == {"filament_max_volumetric_speed": "17"}    # tope: (20-5)/0.5 = 30 mm
    assert compute("mvs", 0, base, p) == {"filament_max_volumetric_speed": "4.2"}    # falla desde la base: 5*0.85

    p = step_params("pa", False, base)
    assert compute("pa", 0.035, base, p) == {"enable_pressure_advance": "1", "pressure_advance": "0.035"}
    assert step_params("pa", True, base)["end"] == 1.0

    p = step_params("retraction", False, base)
    assert compute("retraction", 4.6, base, p) == {"filament_retraction_length": "0.4"}   # floor(4.2)=4 pasos
    assert compute("retraction", 0.3, base, p) == {"filament_retraction_length": "0"}
    assert compute("retraction", 21.4, base, p) == {"filament_retraction_length": "2"}   # tope en end
    pb = step_params("retraction", True, base)
    assert compute("retraction", 5.4, base, pb) == {"filament_retraction_length": "2"}   # bowden: 1 + 5*0.2
    assert compute("retraction", 26.4, base, pb) == {"filament_retraction_length": "6"}  # tope bowden: 0.4 + 25 + 1
    assert compute("retraction", 4.4, base, p) == {"filament_retraction_length": "0.4"}   # justo en el borde
    assert compute("retraction", 4.39, base, p) == {"filament_retraction_length": "0.3"}  # justo antes
    assert reading_range("retraction", p) == (0, 21.4)
    assert reading_range("retraction", pb) == (0, 26.4)


def check_tower():
    p = {"start": 0, "end": 0.3, "step": 0.1}
    assert tower_from_params(p) == ((0, 0), (1.4, 0.1), (2.4, 0.2), (3.4, 0.3), (4.4, 0.3))   # último: tope
    t = tower_from_params(p)
    assert tower_range(t) == (0, 4.4)
    assert [length_at(t, z) for z in (0, 1.39, 1.4, 3.5, 4.4)] == [0, 0, 0.1, 0.3, 0.3]


# ponytail: fixture sintético con el formato de GCode.cpp:6853 (v2.5.4); cambiar por líneas
# reales del spike en Orca. Capas de 0.2 mm, start 0, end 0.3, step 0.1.
TOWER_GCODE = ["; HEADER_BLOCK_START", "G1 Z0.2"] + [
    f"; Calib_Retraction_tower: Z_HEIGHT: {z:g}, length:{max(0, int(z - 0.4 + 1e-9)) * 0.1:g}\nG1 X10"
    for z in (round(0.2 * i, 1) for i in range(1, 23))]


def check_tower_gcode():
    lines = "\n".join(TOWER_GCODE).splitlines(keepends=True)     # como al iterar un archivo
    p = {"start": 0, "end": 0.3, "step": 0.1}
    gcode = tower_from_gcode(lines)
    assert gcode[:4] == tower_from_params(p)[:4]          # mismas secciones que la fórmula
    # Orca no recorta en end: la capa de la cima (z = 4.4) imprime un paso más.
    assert gcode[4:] == ((4.4, 0.4),) and length_at(gcode, 4.4) == 0.4
    assert tower_from_gcode(lines[:-2])[-1] == (4.2, 0.3)   # cima sin sección nueva: marca la altura
    assert tower_from_gcode(["G1 X0", "; otra cosa"]) == ()
    assert tower_from_gcode(["; Calib_Retraction_tower: Z_HEIGHT: 0.2, length:0.5"]) == ((0, 0.5), (0.2, 0.5))   # una capa

    # La sesión usa la torre impresa: el usuario tecleó paso 0.2 en vez de 0.1.
    printed = tower_from_params({"start": 0, "end": 0.6, "step": 0.2})
    s = Session(filament="PLA", slot=1, level="quick", bowden=False, base={}, steps=["retraction"])
    assert tower_mismatch(printed, s.params()) and not tower_mismatch(tower_from_params(s.params()), s.params())
    s.tower = printed
    s = Session.from_json(s.to_json())                     # sobrevive a cerrar Orca
    assert s.record(2.5) == {"filament_retraction_length": "0.4"}       # sin la torre: 0.2
    old = json.loads(Session(filament="PLA", slot=1, level="quick", bowden=False, base={}).to_json())
    del old["tower"]
    assert Session.from_json(json.dumps(old)).tower is None             # sesiones de 0.2.0


def check_kinds():
    assert filament_kind("PLA", "Conjure PLA Silk") == "PLA_SILK"
    assert filament_kind("PLA-Silk") == "PLA_SILK"
    assert filament_kind("PLA", "ELEGOO PLA") == "PLA"
    assert filament_kind("PETG") == "PETG" and filament_kind("ASA") == "ABS_ASA"
    assert filament_kind("PET-CF") == "PET_CF" and filament_kind("PA12-CF") == "PA_CF"
    assert filament_kind("TPU") == "TPU" and filament_kind("") == "OTHER"
    assert filament_kind("PA12") == "OTHER" and filament_kind("PETG-CF") == "PET_CF"   # CF decide
    assert filament_kind("PLA-CF") == "PLA" and filament_kind("pctg") == "PCTG" and filament_kind("Flex") == "TPU"
    assert step_params("mvs", False, {}, "PLA_SILK")["end"] == 12
    assert step_params("pa", False, {}, "TPU")["end"] == 0.15
    assert step_params("pa", True, {}, "TPU")["end"] == 1.0          # bowden manda
    assert clean('"Generic";"Other"') == "Generic" and clean("PLA,PETG") == "PLA" and clean(None) == ""


def check_ranges():
    base = {"nozzle_temperature": "220"}
    for step, bad in [("pa", 0.09), ("flow_yolo", 0.06), ("flow_pass2", 1), ("temp", 250), ("retraction", -0.1), ("retraction", 30), ("mvs", 30.5)]:
        try:
            compute(step, bad, base, step_params(step, False, base))
        except ValueError:
            continue
        raise AssertionError(f"{step} accepted {bad}")
    try:
        compute("retraction", 26.5, base, step_params("retraction", True, base))      # bowden: tope 26.4
    except ValueError:
        pass
    else:
        raise AssertionError("bowden retraction accepted 26.5")


def check_session():
    s = Session(filament="PLA", slot=1, level="standard", bowden=False,
                base={"filament_flow_ratio": "1.0", "nozzle_temperature": "210"})
    for reading in (210, 20, 0.04):
        s.record(reading)
    assert s.step == "flow_yolo"
    s.record(-0.04)                         # Δ 0.04 >= 0.03 -> PA de verificación
    assert s.steps == ["temp", "mvs", "pa", "flow_yolo", "pa", "retraction"], s.steps
    s.record(0.03)
    s.record(0.5)
    assert s.done and s.values["pressure_advance"] == "0.03"
    assert s.values["filament_flow_ratio"] == "0.96"

    q = Session(filament="PLA", slot=1, level="quick", bowden=False, base={"filament_flow_ratio": "1.0"})
    q.record(0.02)
    q.record(-0.05)
    assert q.done and q.steps == LEVELS["quick"]  # Rápido no repite PA

    small = Session(filament="PLA", slot=1, level="standard", bowden=False, base={"filament_flow_ratio": "1.0"}, idx=3)
    small.record(-0.02)                                                   # Δ 0.02 < 0.03: sin PA extra
    assert small.steps == LEVELS["standard"]
    t = Session(filament="PLA", slot=1, level="thorough", bowden=False, base={"filament_flow_ratio": "1.0"}, idx=3)
    t.record(-10)                                                         # Δ 0.1 -> PA extra
    t.idx += 1                                                            # salta ese PA
    t.record(-9)                                                          # otro Δ grande: no repite
    assert t.steps.count("pa") == 2, t.steps

    r = Session.from_json(s.to_json())
    assert r == s and r is not s
    assert s.calibrated["pressure_advance"] == ["0.03", "pa"]            # último resultado de cada clave y su paso
    assert s.calibrated["nozzle_temperature"] == ["210", "temp"]
    assert {k: v for k, (v, _) in s.calibrated.items()} == s.values

    old = json.loads(q.to_json())
    del old["calibrated"], old["guide"]                                   # session.json de 0.2.3
    assert Session.from_json(json.dumps(old)).calibrated == {}


def check_redact():
    cfg = {"printhost_apikey": "k", "print_host": "h", "print_host_webui": "w", "PrintHost_Password": "p",
           "octoprint_api_key": "a", "cloud_secret": "x", "auth_token": "t", "retraction_length": "0.8", "printer_model": "K1"}
    assert redact(cfg) == {"retraction_length": "0.8", "printer_model": "K1"}
    assert len(cfg) == 9                                                  # no muta el original


def check_diagnostic():
    s = Session(filament="PLA X", slot=1, level="quick", bowden=False, base={"pressure_advance": "0.02"})
    s.record(0.04)
    text = diagnostic({"version": "2.5.4", "build": "abc", "language": "es_MX", "is_signed_in": True},
                      ("K1", {"printer_model": "Creality K1", "printhost_apikey": "s3cr3t"}),
                      ("PLA X", {"nozzle_temperature": "215", "api_key": "k9q7"}), s)
    for part in ("Filament Calibrator", "2.5.4", "abc", "es_MX", "K1", "Creality K1", "PLA X", "nozzle_temperature",
                 "215", "pa", "0.04", "quick"):
        assert part in text, part
    for secret in ("s3cr3t", "k9q7", "is_signed_in", "printhost_apikey"):
        assert secret not in text, secret
    assert "PLA X" in diagnostic({}, ("", {}), ("PLA X", {}), None)       # sin sesión ni datos de Orca
    version = re.search(r'^# version = "([^"]+)"', Path("filament_calibrator_any.py").read_text(), re.M)[1]
    assert text.startswith(f"Filament Calibrator {version}\n")           # la versión sale de la cabecera


def check_wizard_diagnostic():
    FAKE.reset()
    _, _, diag = talk({"action": "ready"}, {"action": "diagnostic"})
    assert diag["screen"] == "diagnostic"
    for part in ("2.5.4", "abc123", "K1", "Creality K1", "Conjure PLA Silk @K1", "220,225"):
        assert part in diag["text"], part
    for secret in ("s3cr3t", "192.168.1.9", "is_signed_in"):
        assert secret not in diag["text"], secret
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"},
         {"action": "reading", "value": 0.04, "overrides": {}})
    diag, = talk({"action": "diagnostic"})
    assert "[session]" in diag["text"] and "pressure_advance" in diag["text"]


def check_drift():
    assert drift({"nozzle_temperature": "215"}, {"nozzle_temperature": "215.0"}) == []
    assert drift({"nozzle_temperature": "215"}, {"nozzle_temperature": "200"}) == [("nozzle_temperature", "215", "200")]
    assert drift({"filament_retraction_length": "nil"}, {"filament_retraction_length": "nil"}) == []
    assert drift({"filament_retraction_length": "0.8"}, {"filament_retraction_length": "nil"}) == [
        ("filament_retraction_length", "0.8", "nil")]
    assert drift({"pressure_advance": "0.04"}, {}) == [("pressure_advance", "0.04", None)]
    assert same_value(None, None) and not same_value(None, "None") and not same_value("1", "nil")
    assert not same_value("nil", "1") and same_value(" nil", "nil")


def _discard(key="nozzle_temperature", raw="220,225"):
    """Orca descartó los cambios sin guardar al crear la prueba: el preset vuelve a su valor."""
    FAKE.preset("Conjure PLA Silk @K1").cfg.update({key: raw, "nozzle_temperature_initial_layer": "225,230"})


def check_wizard_drift():
    es = I18N["es"]
    FAKE.reset()
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "standard"},
         {"action": "reading", "value": 215, "overrides": {}})
    ok = [*FAKE.commits]
    assert talk({"action": "reading", "value": 20, "overrides": {}})[0]["title"] == es["name_pa"]   # nada descartado
    talk({"action": "back"})
    _discard()
    FAKE.commits = []
    mvs = {"action": "reading", "value": 20, "overrides": {}}
    d, = talk(mvs)
    assert d["screen"] == "drift" and FAKE.commits == []                 # no registra ni escribe nada
    assert d["rows"] == [[es["k_nozzle_temperature"], "220 °C", "215 °C", es["name_temp"]],
                         [es["k_nozzle_temperature_initial_layer"], "225 °C", "215 °C", es["name_temp"]]]
    assert d["pending"] == mvs
    step, = talk({**mvs, "drift": "session"})
    assert FAKE.commits[0] == (1, {"nozzle_temperature": "215,225", "nozzle_temperature_initial_layer": "215,230"})
    assert "filament_max_volumetric_speed" in FAKE.commits[1][1] and step["title"] == es["name_pa"]

    _discard()
    FAKE.commits = []
    talk({"action": "reading", "value": 0.04, "overrides": {}, "drift": "current"})
    assert FAKE.commits == [(1, {"enable_pressure_advance": "1", "pressure_advance": "0.04"})]   # no reescribe 215
    talk({"action": "reading", "value": 0, "overrides": {}})
    summary, = talk({"action": "reading", "value": 0.5, "overrides": {}})
    assert summary["screen"] == "summary"
    assert summary["rows"][0] == [es["k_nozzle_temperature"], "220 °C", "220 °C"]           # la sesión adoptó el valor de Orca
    assert summary["unused"] == [[es["k_nozzle_temperature"], "220 °C", "215 °C", es["name_temp"]],
                                 [es["k_nozzle_temperature_initial_layer"], "225 °C", "215 °C", es["name_temp"]]]
    FAKE.commits = []
    summary, = talk({"action": "use_calibrated"})
    assert FAKE.commits == [(1, {"nozzle_temperature": "215,225", "nozzle_temperature_initial_layer": "215,230"})]
    assert summary["screen"] == "summary" and summary["unused"] == []

    _discard()                                                             # descartado justo antes de guardar
    FAKE.commits = []
    form = {r[0]: r[3] for r in summary["basic"]}
    d, = talk({"action": "finish", "name": "PLA", "basic": form})
    assert d["screen"] == "drift" and FAKE.commits == []
    done, = talk({**d["pending"], "drift": "current"})
    assert done["screen"] == "done" and "215,225" not in str(FAKE.commits)

    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"},
         {"action": "reading", "value": 0.04, "overrides": {}})
    del FAKE.preset("Conjure PLA Silk @K1").cfg["pressure_advance"]                  # Orca ya no tiene la clave
    d, = talk({"action": "reading", "value": 0, "overrides": {}})
    assert d["rows"][0][1] == "-"
    summary, = talk({**d["pending"], "drift": "current"})
    assert es["k_pressure_advance"] not in [r[0] for r in summary["rows"]]          # la sesión la soltó
    assert summary["unused"][0][:3] == [es["k_pressure_advance"], "-", "0.04"]       # pero el resultado sigue guardado

    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "standard"})
    assert step["screen"] == "step"                                         # sesión nueva: sin valores calibrados viejos
    s = FilamentWizard()
    assert s._load().calibrated == {}


def check_bed():
    assert default_plate("High Temp Plate", None) == "smooth"
    assert default_plate("Textured PEI Plate", None) == "textured"
    for bed in ("Cool Plate", "", None):
        assert default_plate(bed, None) is None
    assert default_plate("", "textured") == "textured"
    assert default_plate("High Temp Plate", "textured") == "smooth"                 # la placa de Orca gana
    assert default_plate(None, "glass") is None

    cur = {"hot_plate_temp": "65", "hot_plate_temp_initial_layer": "70", "textured_plate_temp": "60",
           "textured_plate_temp_initial_layer": "60"}
    p = step_params("bed", False, cur, "PLA")
    assert p == {"plates": {"smooth": 65.0, "textured": 60.0}, "floor": 45}
    smooth = {**p, "plate": "smooth"}
    assert reading_range("bed", smooth) == (45, 65)
    assert reading_range("bed", {**p, "plate": "textured"}) == (45, 60)
    assert reading_range("bed", p) == (45, 65)                                        # sin placa: todas las admitidas
    assert compute("bed", 60, cur, smooth) == {"hot_plate_temp": "60", "hot_plate_temp_initial_layer": "65"}  # misma baja
    assert compute("bed", 55, cur, {**p, "plate": "textured"}) == {"textured_plate_temp": "55",
                                                                   "textured_plate_temp_initial_layer": "55"}
    assert step_params("bed", False, {"hot_plate_temp": "80"}, "PETG")["floor"] == 60
    assert step_params("bed", False, {"hot_plate_temp": "80"}, "PETG")["plates"]["textured"] == 0     # sin la clave: 0
    petg = step_params("bed", False, {"hot_plate_temp": "90", "textured_plate_temp": "0"}, "PETG")
    assert reading_range("bed", petg) == (70, 90)                                     # la placa en 0 no abre el rango
    assert reading_range("bed", step_params("bed", False, {}, "PLA")) == (45, 0)        # ninguna admitida: vacío
    assert compute("bed", 60, {"hot_plate_temp": "65"}, smooth) == {"hot_plate_temp": "60",
                                                                    "hot_plate_temp_initial_layer": "60"}  # sin capa inicial
    assert plate_view("smooth", 1, 45, I18N["en"])["unsupported"] is False
    assert plate_view("smooth", 0, 45, I18N["en"])["unsupported"] is True
    assert reading_range("bed", {**step_params("bed", False, {"hot_plate_temp": "90"}, "PETG"), "plate": "smooth"}) == (70, 90)
    no_smooth = step_params("bed", False, {"hot_plate_temp": "0", "textured_plate_temp": "60"}, "PLA")
    for value, params in ((70, smooth), (40, smooth), (55, {**no_smooth, "plate": "smooth"}), (55, {**p, "plate": "glass"})):
        try:
            compute("bed", value, cur, params)
        except ValueError:
            continue
        raise AssertionError((value, params))


def check_wizard_bed():
    es = I18N["es"]
    FAKE.reset()
    FAKE.preset("Conjure PLA Silk @K1").cfg.update({"hot_plate_temp": "65", "hot_plate_temp_initial_layer": "70",
                                                    "textured_plate_temp": "0", "textured_plate_temp_initial_layer": "0"})
    FAKE.bed_type = "Textured PEI Plate"
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["sticks"]})
    assert step["title"] == es["name_bed"] and step["can_launch"] is False and "dialog" not in step
    assert step["plate"] == "textured"                                                # la de la barra de Orca
    plates = {p["id"]: p for p in step["plates"]}
    assert plates["smooth"] == {"id": "smooth", "label": es["plate_smooth"], "current": 65.0, "min": 45, "max": 65,
                                "suggest": 60, "unsupported": False}
    assert plates["textured"]["unsupported"] is True
    preview, = talk({"action": "preview", "value": 60, "extra": {"plate": "smooth"}})
    assert [f[0] for f in preview["fields"]] == ["hot_plate_temp", "hot_plate_temp_initial_layer"]
    summary, = talk({"action": "reading", "value": 60, "overrides": {}, "extra": {"plate": "smooth"}})
    assert FAKE.commits == [(1, {"hot_plate_temp": "60", "hot_plate_temp_initial_layer": "65"})]
    assert summary["screen"] == "summary"
    assert json.loads(Path(FAKE.storage, "prefs.json").read_text()) == {"last_plate": "smooth"}
    FAKE.commits = []
    talk({"action": "restore"})
    assert FAKE.commits == [(1, {"hot_plate_temp": "65", "hot_plate_temp_initial_layer": "70"})]

    FAKE.bed_type = "Cool Plate"                                                      # no es PEI: la última elegida
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["sticks"]})
    assert step["plate"] == "smooth"
    FAKE.bed_type = RuntimeError("sin proyecto")                                      # Orca no la da: también la última
    assert talk({"action": "resume"})[0]["plate"] == "smooth"
    talk({"action": "reset"})
    Path(FAKE.storage, "prefs.json").unlink()
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["sticks"]})
    assert step["plate"] is None                                                      # sin datos: el usuario elige
    FAKE.commits = []
    err, = talk({"action": "reading", "value": 60, "overrides": {}})                  # sin placa
    assert err["error"] is True and FAKE.commits == []


def check_xy():
    assert xy_compensation(20, 9.6) == (0.0, 0.2)
    assert xy_compensation(20.3, 10) == (-0.15, 0.0)
    assert xy_compensation(20, 9.6, 0.05, 0.1) == (0.05, 0.3)                        # se suma a lo que ya había
    assert xy_compensation(18, 8) == (1.0, 1.0) and xy_compensation(22, 12) == (-1.0, -1.0)   # bordes incluidos
    assert str(xy_compensation(20.008, 10.008)) == "(0.0, 0.0)"                        # sin -0.0
    for outer, hole in ((17.9, 10), (22.1, 10), (20, 7.9), (20, 12.1)):
        try:
            xy_compensation(outer, hole)
        except ValueError:
            continue
        raise AssertionError((outer, hole))
    assert reading_range("xy", step_params("xy", False, {})) == (8, 12)
    assert compute("xy", 9.6, {}, {"outer": 20}) == {"xy_contour_compensation": "0", "xy_hole_compensation": "0.2"}
    s = Session(filament="X", slot=1, level="problem", bowden=False, base={}, steps=["xy"])
    assert s.record(9.6, None, {"outer": 20.3, "cur_hole": 0.05}) == {}                   # no se escribe
    assert s.done and s.values == {} and s.calibrated == {}
    assert s.guide == {"xy_contour_compensation": "-0.15", "xy_hole_compensation": "0.25"}


def check_wizard_xy():
    es = I18N["es"]
    FAKE.reset()
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["holes"]})
    step, = talk({"action": "reading", "value": 99, "overrides": {}})
    assert step["title"] == es["name_xy"] and step["xy"] is True and step["can_launch"] is False
    assert step["process"] == {"xy_contour_compensation": 0.0, "xy_hole_compensation": 0.05}
    assert (step["min"], step["max"]) == (8, 12)
    preview, = talk({"action": "preview", "value": 9.6, "extra": {"outer": 20.3}})
    assert preview["guide"] is True and [f[:3] for f in preview["fields"]] == [
        ["xy_contour_compensation", es["k_xy_contour_compensation"], "-0.15"],
        ["xy_hole_compensation", es["k_xy_hole_compensation"], "0.25"]]
    FAKE.commits = []
    summary, = talk({"action": "reading", "value": 9.6, "overrides": {}, "extra": {"outer": 20.3}})
    assert FAKE.commits == [] and summary["screen"] == "summary"                       # el perfil de proceso no se toca
    assert summary["guide"] == [[es["k_xy_contour_compensation"], "0 mm", "-0.15 mm"],
                                [es["k_xy_hole_compensation"], "0.05 mm", "0.25 mm"]]
    talk({"action": "restore"})
    assert "xy_hole_compensation" not in str(FAKE.commits)
    FAKE.process = FakePreset("raro", {"xy_hole_compensation": None})                  # sin valores: se toma 0
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["holes"]})
    step, = talk({"action": "reading", "value": 99, "overrides": {}})
    assert step["process"] == {"xy_contour_compensation": 0.0, "xy_hole_compensation": 0.0}
    FAKE.process = None                                                                # sin preset de proceso
    assert talk({"action": "resume"})[0]["process"] == {"xy_contour_compensation": 0.0, "xy_hole_compensation": 0.0}


def check_extras():
    base = {"filament_type": "PLA", "filament_vendor": "Conjure", "filament_cost": "25", "filament_shrink": "100",
            "default_filament_colour": "", "filament_soluble": "0", "idle_temperature": "0"}
    same = {k: v for k, v in base.items()}
    assert finish_extras({}, "Def", base) == ("Def", {})
    assert finish_extras({"name": "  ", "basic": same}, "Def", base) == ("Def", {})        # sin cambios: nada
    name, values = finish_extras({"name": "Mi PLA", "basic": {
        **same, "filament_vendor": 'Nueva "Marca"; x', "filament_cost": "0", "filament_shrink": "99.5",
        "default_filament_colour": "#ff8800", "filament_soluble": "1", "idle_temperature": "150.4",
        "not_a_key": "x"}}, "Def", base)
    assert name == "Mi PLA"
    assert values == {"filament_vendor": '"Nueva \\"Marca\\"; x"', "filament_cost": "0", "filament_shrink": "99.5%",
                      "default_filament_colour": '"#FF8800"', "filament_soluble": "1", "idle_temperature": "150"}, values
    assert finish_extras({"basic": {**same, "default_filament_colour": "#00FF00"}}, "D", {**base, "default_filament_colour": "#FF0000"})[1] == \
        {"default_filament_colour": '"#00FF00"'}
    assert finish_extras({"basic": {**same, "default_filament_colour": ""}}, "D", {**base, "default_filament_colour": "#FF0000"})[1] == \
        {"default_filament_colour": '""'}                                  # Quitar = sin color, como Orca
    assert finish_extras({"basic": {**same, "filament_shrink": "50", "idle_temperature": "0.4"}}, "D", base)[1] == \
        {"filament_shrink": "50%", "idle_temperature": "0"}               # límites incluidos; 0.4 °C redondea a 0
    assert finish_extras({"basic": {**same, "filament_shrink": "150"}}, "D", base)[1] == {"filament_shrink": "150%"}
    for bad in ({"filament_cost": "-1"}, {"filament_cost": "abc"}, {"filament_shrink": "40"}, {"filament_shrink": "151"},
                {"filament_cost": ""}, {"filament_soluble": " "},
                {"default_filament_colour": "red"}, {"filament_vendor": " "}, {"filament_type": ""},
                {"filament_soluble": "yes"}, {"idle_temperature": "nan"}):
        try:
            finish_extras({"basic": {**same, **bad}}, "Def", base)
        except ValueError:
            continue
        raise AssertionError(bad)


def check_basic_display():
    from filament_calibrator_any import basic_display
    assert basic_display("filament_type", '"PLA";"PLA"') == "PLA"
    assert basic_display("filament_vendor", '"Mi Marca"') == "Mi Marca"
    assert basic_display("filament_shrink", "100%,100%") == "100"
    assert basic_display("filament_density", "1.24,1.24") == "1.24"
    assert basic_display("idle_temperature", "0") == "0" and basic_display("temperature_vitrification", "") == ""
    assert basic_display("filament_soluble", "1") == "1" and basic_display("filament_is_support", "0;0") == "0"
    assert basic_display("default_filament_colour", '"#ff0000"') == "#FF0000"
    assert basic_display("default_filament_colour", '""') == ""


def check_views():
    p = step_params("temp", False, {}, "PLA")
    assert reading_choices("temp", p) == [230, 225, 220, 215, 210, 205, 200, 195, 190]
    assert len(reading_choices("pa", step_params("pa", False, {}))) == 17
    assert reading_choices("flow_pass2", {}) == list(range(-9, 1))
    assert reading_choices("flow_pass1", {}) == list(range(-20, 21, 5))
    assert reading_choices("flow_yolo", {})[0] == -0.05 and len(reading_choices("flow_yolo", {})) == 11
    assert reading_choices("mvs", step_params("mvs", False, {})) is None
    assert reading_choices("retraction", step_params("retraction", False, {})) is None
    for kind in ("PLA", "TPU", "OTHER"):
        for bowden in (False, True):
            s = Session(filament="X", slot=1, level="thorough", bowden=bowden, kind=kind,
                        base={"nozzle_temperature": "210", "filament_flow_ratio": "1"},
                        steps=["temp", "mvs", "pa", "flow_yolo", "flow_pass1", "flow_pass2", "retraction"])
            for i in range(len(s.steps)):
                s.idx = i
                for lang in ("es", "en"):
                    v = step_view(s, I18N[lang])
                    lo, hi = v["min"], v["max"]
                    assert all(lo - 1e-9 <= c[0] <= hi + 1e-9 for c in v["choices"] or []), (s.step, v["choices"])
    v = step_view(Session(filament="X", slot=1, level="quick", bowden=False, base={}), I18N["en"])
    assert v["progress"] == I18N["en"]["step_of"].format(n=1, total=2) and v["can_back"] is False
    assert v["groups"][0] == {"label": "Extruder type", "radio": "DDE"} and v["dialog"] == "PA Calibration"
    s = Session(filament="X", slot=1, level="quick", bowden=False, base={}, idx=1)
    f = step_view(s, I18N["en"])
    assert f["can_back"] is True and [c[1] for c in f["choices"][4:7]] == ["-0.01", "0", "+0.01"]
    assert f["groups"][1]["rows"] == [["Top Surface Pattern", "Archimedean Chords", "", "choice"]]
    assert s.params()["top_surface_pattern"] == "archimedeanchords"
    rows = v["groups"][2]["rows"]
    assert [r[0] for r in rows] == ["Start PA", "End PA", "PA step", "Print numbers", "Accelerations", "Speeds"]
    assert rows[3][3] == "check" and rows[4][1] == "" and rows[5][1] == ""
    from filament_calibrator_any import PROFILES
    PROFILES["TPU"]["pa_accelerations"] = "1000,5000"
    try:
        p = step_params("pa", False, {}, "TPU")
        assert p["accelerations"] == "1000,5000" and "speeds" not in p
    finally:
        del PROFILES["TPU"]["pa_accelerations"]


def check_describe():
    assert describe({"nozzle_temperature": "215"}, I18N["en"]) == "Nozzle temp 215 °C"
    assert describe({"enable_pressure_advance": "1", "pressure_advance": "0.04"}, I18N["es"]) == "Pressure advance 0.04"
    assert describe({"filament_max_volumetric_speed": "10.2", "filament_flow_ratio": "0.96"}, I18N["en"]) == \
        "Max volumetric speed 10.2 mm³/s · Flow ratio 0.96"


def check_overrides():
    r = {"nozzle_temperature": "215", "nozzle_temperature_initial_layer": "215"}
    assert apply_overrides(r, {"nozzle_temperature_initial_layer": 220.4}) == \
        {"nozzle_temperature": "215", "nozzle_temperature_initial_layer": "220"}
    assert apply_overrides(r, {"pressure_advance": 1}) == r            # clave ajena: se ignora
    assert apply_overrides({"filament_retraction_length": "0.4"}, {"filament_retraction_length": 0}) == \
        {"filament_retraction_length": "0"}                              # 0 es un valor válido
    for bad in ({"nozzle_temperature": -1}, {"nozzle_temperature": "x"}):
        try:
            apply_overrides(r, bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    s = Session(filament="X", slot=1, level="standard", bowden=False, base={"filament_flow_ratio": "1"})
    s.record(215, {"nozzle_temperature_initial_layer": 225})
    assert s.values["nozzle_temperature"] == "215" and s.values["nozzle_temperature_initial_layer"] == "225"
    s.idx = 3                                                            # flow_yolo
    s.record(0.0, {"filament_flow_ratio": 0.95})                         # editado: Δ 0.05 -> PA extra
    assert s.steps[4] == "pa" and s.values["filament_flow_ratio"] == "0.95"


def check_problem():
    assert steps_for(["corners", "stringing"]) == ["temp", "pa", "retraction"]
    assert steps_for(["layers", "stringing"]) == ["temp", "retraction"]          # sin repetir
    assert steps_for(["size"]) == ["shrink"]
    assert steps_for(list(SYMPTOMS)) == ["temp", "mvs", "pa", "flow_yolo", "retraction", "shrink", "xy", "bed"]  # todos
    assert steps_for(["holes"]) == ["shrink", "xy"]                               # primero la contracción
    assert steps_for(["sticks"]) == ["bed"]
    assert steps_for(["sticks", "stringing"]) == ["temp", "retraction", "bed"]
    for bad in ([], None, ["nope"]):
        try:
            steps_for(bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    s = Session(filament="X", slot=1, level="problem", bowden=False, base={"filament_flow_ratio": "1"},
                steps=steps_for(["extrusion"]))
    s.record(-0.05)                                     # Δ grande: en modo problema no se añade PA
    assert s.done and s.steps == ["flow_yolo"]


def check_custom():
    assert list(CUSTOM) == ["temp", "mvs", "pa", "flow", "retraction"]            # las de Exhaustivo
    assert custom_steps(list(CUSTOM)) == LEVELS["thorough"]                        # todas: igual que Exhaustivo
    assert custom_steps(["retraction", "temp"]) == ["temp", "retraction"]          # en el orden de siempre
    assert custom_steps(["flow"]) == ["flow_pass1", "flow_pass2"]                  # las dos pasadas juntas
    for bad in ([], None, ["nope"], ["shrink"]):
        try:
            custom_steps(bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    s = Session(filament="X", slot=1, level="custom", bowden=False, base={"filament_flow_ratio": "1"},
                steps=custom_steps(["flow"]))
    s.record(-20)                                       # Δ grande sin PA elegida: no se añade
    assert s.steps == ["flow_pass1", "flow_pass2"]
    s = Session(filament="X", slot=1, level="custom", bowden=False, base={"filament_flow_ratio": "1"},
                steps=custom_steps(["pa", "flow"]))
    s.record(0.04)
    s.record(-20)                                       # con PA elegida: se vuelve a revisar
    assert s.steps == ["pa", "flow_pass1", "pa", "flow_pass2"]


def check_wizard_custom():
    FAKE.reset()
    start, = talk({"action": "reset"})
    es = I18N["es"]
    assert start["tests"] == [["temp", es["name_temp"]], ["mvs", es["name_mvs"]], ["pa", es["name_pa"]],
                              ["flow", es["custom_flow"]], ["retraction", es["name_retraction"]]]
    err, = talk({"action": "start", "filament": "Generic PETG @K1", "level": "custom", "tests": []})
    assert err["error"] is True and FAKE.current == "Conjure PLA Silk @K1"      # nada cambió
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "custom", "tests": ["mvs", "pa"]})
    assert step["steps"] == [es["name_mvs"], es["name_pa"]]
    assert "custom" in talk({"action": "diagnostic"})[0]["text"]


def check_shrink():
    p = step_params("shrink", False, {})
    assert compute("shrink", 99, {"filament_shrink": "100"}, p) == {"filament_shrink": "99"}
    assert compute("shrink", 101, {"filament_shrink": "98"}, p) == {"filament_shrink": "98.98"}
    assert compute("shrink", 99.5, {}, p) == {"filament_shrink": "99.5"}                 # sin valor: 100 %
    assert compute("shrink", 80, {"filament_shrink": "60"}, p) == {"filament_shrink": "50"}  # mínimo de Orca
    try:
        compute("shrink", 70, {}, p)
    except ValueError:
        pass
    else:
        raise AssertionError("70 % fuera de rango")
    v = step_view(Session(filament="X", slot=1, level="problem", bowden=False, base={}, steps=["shrink"]), I18N["en"])
    assert v["measure"] is True and v["choices"] is None and "dialog" not in v
    assert (v["min"], v["max"]) == (80, 120) and v["title"] == I18N["en"]["name_shrink"]


def check_restore():
    s = Session(filament="X", slot=1, level="quick", bowden=False,
                base={"pressure_advance": "0.02", "enable_pressure_advance": "0", "filament_flow_ratio": ""})
    assert restore_values(s) == {}
    s.record(0.04)
    assert restore_values(s) == {"enable_pressure_advance": "0", "pressure_advance": "0.02"}
    s.values["filament_flow_ratio"] = "0.95"            # sin valor original: no hay qué restaurar
    assert "filament_flow_ratio" not in restore_values(s)


def check_i18n():
    for lang in I18N:
        assert I18N[lang].keys() == I18N["en"].keys(), (lang, I18N[lang].keys() ^ I18N["en"].keys())
    assert [lang_of(c) for c in ("es_MX", "pt_BR", "pt", "en_US", "de_DE", None)] == ["es", "pt", "pt", "en", "en", "en"]
    assert first_float("0.98;0.98") == 0.98 and first_float(["1.02"]) == 1.02 and first_float("") == 0.0


def talk(*msgs, language="es_MX"):
    """La pestaña se (re)carga y manda `msgs`; devuelve lo que el plugin mostró."""
    FAKE.language, FAKE.posts = language, []
    page = FilamentWizard()
    assert page.get_ui() == PAGE and page.get_name() == "Filament Calibrator"
    for m in msgs:
        page.on_message(m)
    page._q.join()                              # el hilo de trabajo terminó todos los mensajes
    return FAKE.posts


def send(page, *msgs):
    for m in msgs:
        page.on_message(m)
    page._q.join()


def check_wizard_dock():
    FAKE.reset()
    home = FilamentWizard()
    send(home, {"action": "ready"}, {"action": "dock"})     # desde la pantalla de inicio, sin calibración
    start = FAKE.posts[-1]
    assert len(FAKE.panels) == 1 and start["screen"] == "start" and start["notice"] == I18N["es"]["docked"]
    FAKE.panels[0].on_message({"action": "ready"})
    home._q.join()
    assert screens(FAKE.panels[0].posts[-2:]) == ["i18n", "start"]       # el panel también empieza en el inicio
    send(home, {"action": "start", "filament": "Generic PETG @K1", "level": "quick"})
    assert FAKE.panels[0].posts[-1]["screen"] == "step"                  # y sigue la calibración que se inicia
    FAKE.panels[0].close()
    send(home, {"action": "reset"})

    FAKE.reset()
    page = FilamentWizard()
    send(page, {"action": "start", "filament": "Generic PETG @K1", "level": "quick"}, {"action": "dock"})
    assert len(FAKE.panels) == 1
    panel = FAKE.panels[0]
    assert panel.html == PAGE and panel.dock == "right"
    tab_step = FAKE.posts[-1]
    assert tab_step["screen"] == "step" and tab_step["notice"] == I18N["es"]["docked"]

    send(page, {"action": "dock"})                       # ya abierto: lo muestra, no crea otro
    assert len(FAKE.panels) == 1 and panel.shown

    panel.on_message({"action": "ready"})                # la página del panel cargó
    page._q.join()
    i18n, step = panel.posts[-2:]
    assert i18n["screen"] == "i18n" and i18n["docked"] is True    # sin el botón de abrir
    assert step["screen"] == "step" and step["title"] == I18N["es"]["name_pa"]   # directo al paso
    assert FAKE.posts[-1]["screen"] == "step"            # la pestaña muestra lo mismo

    n = len(panel.posts)
    send(page, {"action": "ready"})                      # la pestaña se recarga con el panel abierto
    assert FAKE.posts[-2]["screen"] == "i18n" and FAKE.posts[-2]["docked"] is False
    assert "i18n" not in screens(panel.posts[n:])        # sus textos no van al panel

    panel.on_message('{"action": "resume"}')             # Orca puede entregar texto JSON
    page._q.join()
    panel.on_message({"action": "reading", "value": 0.04, "overrides": {}})   # se responde desde el panel
    page._q.join()
    assert panel.posts[-1]["title"] == I18N["es"]["name_flow_yolo"] == FAKE.posts[-1]["title"]

    panel.close()
    n = len(panel.posts)
    send(page, {"action": "back"})
    assert len(panel.posts) == n and FAKE.posts[-1]["screen"] == "step"   # cerrado: ya no recibe
    send(page, {"action": "ready"})
    assert FAKE.posts[-2]["docked"] is False             # la pestaña sí lleva el botón
    assert not hasattr(sys.modules["orca"].host, "tools")   # 2.5.x: abrir no intentó cambiar de pestaña

    # Orca con orca.host.tools (master): además de abrir el panel, cambia a Prepare.
    host, calls = sys.modules["orca"].host, []
    host.tools = types.SimpleNamespace(call=lambda name, args: calls.append((name, args)) or {"status": "ok"})
    try:
        send(page, {"action": "dock"})
        assert calls == [("view_set", {"tab": "prepare"})] and len(FAKE.panels) == 2
        host.tools.call = lambda name, args: 1 / 0          # Orca rechaza el cambio: el panel se abre igual
        send(page, {"action": "dock"})
        assert FAKE.posts[-1]["notice"] == I18N["es"]["docked"] and FAKE.posts[-1]["error"] is False
    finally:
        del host.tools


def screens(posts):
    return [p["screen"] for p in posts]


def check_wizard_start():
    FAKE.reset()
    i18n, start = talk({"action": "ready"})
    assert i18n["lang"] == "es" and i18n["tips"] is True and i18n["t"] is I18N["es"]
    assert start["catalog"] == {"Conjure": ["Conjure PLA Silk @K1"], "Generic": ["Generic PETG @K1"]}
    assert (start["vendor"], start["filament"]) == ("Conjure", "Conjure PLA Silk @K1")
    assert start["symptoms"] == [[k, I18N["es"]["sym_" + k]] for k in SYMPTOMS] and start["history"] == []
    assert talk({"action": "ready"}, language="en_US")[0]["lang"] == "en"
    assert talk({"action": "ready"}, language="pt_BR")[0]["t"] is I18N["pt"]

    # El usuario cambia en Orca qué filamentos están activos: la página pide la lista otra vez.
    FAKE.preset("Generic PETG @K1").is_visible = False
    FAKE.preset("Hidden PLA").is_visible = True
    FAKE.current = "Hidden PLA"
    cat, = talk({"action": "catalog"})
    assert cat == {"screen": "catalog", "catalog": {"Conjure": ["Conjure PLA Silk @K1", "Hidden PLA"]},
                   "vendor": "Conjure", "filament": "Hidden PLA"}


def check_wizard_flow():
    FAKE.reset()
    posts = talk({"action": "start", "filament": "Generic PETG @K1", "level": "quick"},
                 {"action": "preview", "value": 0.04},
                 {"action": "preview", "value": 9},
                 {"action": "reading", "value": 0.04, "overrides": {}})
    assert (FAKE.current, FAKE.selected_slot) == ("Generic PETG @K1", 1)  # start seleccionó el filamento en el slot 1
    step, ok_preview, bad_preview, after = posts
    assert step["screen"] == "step" and step["title"] == I18N["es"]["name_pa"] and step["can_launch"] is False  # sin tools
    assert "PETG" in step["notice"]
    assert ok_preview == {"screen": "preview", "fields": [["pressure_advance", I18N["es"]["k_pressure_advance"], "0.04", ""]]}
    assert bad_preview == {"screen": "preview", "fields": []}       # fuera de rango: sin campos
    assert FAKE.commits == [(1, {"enable_pressure_advance": "1", "pressure_advance": "0.04"})]
    assert after["title"] == I18N["es"]["name_flow_yolo"] and after["error"] is False
    assert after["notice"] == I18N["es"]["applied"].format(step=I18N["es"]["name_pa"], values="Pressure advance 0.04")

    # Se cierra la ventana a mitad: al volver se ofrece retomar.
    _, resume = talk({"action": "ready"})
    assert resume == {"screen": "resume", "text": I18N["es"]["resume"].format(filament="Generic PETG @K1", n=2, total=2)}
    posts = talk({"action": "resume"}, {"action": "back"}, {"action": "reading", "value": 0.05, "overrides": {}},
                 {"action": "reading", "value": -0.02, "overrides": {}})
    assert [p["title"] for p in posts[:3]] == [I18N["es"]["name_flow_yolo"], I18N["es"]["name_pa"], I18N["es"]["name_flow_yolo"]]
    summary = posts[3]
    assert summary["screen"] == "summary"
    basic = {r[0]: r for r in summary["basic"]}
    assert list(basic)[:2] == ["filament_type", "filament_vendor"] and len(basic) == 15
    assert basic["filament_type"][1:4] == [I18N["es"]["b_filament_type"], "type", "PETG"]
    assert basic["filament_vendor"][3] == "Generic" and basic["default_filament_colour"][3] == ""  # sin color
    assert basic["filament_cost"][3] == "" and basic["filament_shrink"][4:] == ["%", 50, 150]
    assert "PETG" in summary["types"] and summary["vendors"] == ["Conjure", "Generic"]
    assert [r[0] for r in summary["rows"]] == [I18N["es"]["k_pressure_advance"], I18N["es"]["k_filament_flow_ratio"]]
    assert summary["rows"][1] == [I18N["es"]["k_filament_flow_ratio"], "1", "0.98"]

    FAKE.commits = []
    form = {r[0]: r[3] for r in summary["basic"]}
    done, = talk({"action": "finish", "name": "Mi PETG", "basic": {
        **form, "filament_vendor": "Marca Nueva", "filament_cost": "300", "default_filament_colour": "#00ff00"}})
    assert done["screen"] == "done" and "Mi PETG" in done["text"] and done["warn"] is True   # sin guardar: aviso
    assert FAKE.commits == [(1, {"pressure_advance": "0.05", "enable_pressure_advance": "1", "filament_flow_ratio": "0.98",
                                 "filament_vendor": '"Marca Nueva"', "filament_cost": "300",
                                 "default_filament_colour": '"#00FF00"'})]
    assert screens(talk({"action": "ready"})) == ["i18n", "start"]   # sesión cerrada


def check_wizard_errors():
    FAKE.reset()
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "standard"})
    err, = talk({"action": "reading", "value": 999, "overrides": {}})   # fuera de rango
    assert err["screen"] == "step" and err["error"] is True and err["title"] == I18N["es"]["name_temp"]
    assert FAKE.commits == []
    assert screens(talk({"action": "launch"})) == ["step"] and FAKE.posts[0]["error"] is True  # sin tools
    for bad in ("abc", None, float("nan")):
        assert talk({"action": "reading", "value": bad})[0]["error"] is True
    assert FAKE.commits == []
    # Acción sin sesión: la página espera respuesta -> pantalla de inicio, nunca silencio.
    talk({"action": "reset"})
    assert screens(talk({"action": "reset"})) == ["start"]               # reset sin sesión no falla
    assert screens(talk({"action": "back"})) == ["start"]
    assert screens(talk({"action": "finish"})) == ["start"]
    assert talk({"action": "preview", "value": 1}) == []
    crash, = talk({"action": "start", "level": "quick"})                # falta el filamento, sin sesión
    assert crash["screen"] == "done" and "filament" in crash["text"]
    assert screens(talk({"action": "nonsense"})) == ["start"]


def check_variants():
    assert variant_index(TWO_VARIANTS, '"Direct Drive High Flow"') == 1
    assert variant_index(TWO_VARIANTS, '"Direct Drive Standard"') == 0
    assert variant_index('"Direct Drive Standard"', '"Bowden Standard"') == 0      # una sola variante
    assert variant_index(None, None) == 0
    assert variant_index('"A";"B"', "B") == 1                                      # sin comillas también
    assert variant_index(TWO_VARIANTS, '"Bowden Standard"') is None                # la activa no está
    assert variant_index(TWO_VARIANTS, '"Direct Drive High Flow";"Direct Drive High Flow"') == 1
    assert variant_index(TWO_VARIANTS, '"Direct Drive Standard";"Direct Drive High Flow"') is None
    assert variant_get("220,225", 1) == "225" and variant_get("220", 1) == "220" and variant_get(None, 0) == ""
    assert variant_set("220,225", 1, "215") == "220,215" and variant_set("220,225", 0, "215") == "215,225"
    assert variant_set("220", 1, "215") == "215" and variant_set(None, 0, "215") == "215"
    try:
        variant_set("220,225", 2, "215")
        raise AssertionError("índice fuera de la lista")
    except ValueError:
        pass


def check_wizard_variants():
    """Solo cambia la entrada de la variante activa; las demás quedan igual."""
    FAKE.reset()
    FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "standard"})
    base = json.loads(own_session().read_text())["base"]
    assert (base["nozzle_temperature"], base["filament_flow_ratio"]) == ("225", "0.95"), base
    talk({"action": "reading", "value": 215, "overrides": {}})
    assert FAKE.commits == [(1, {"nozzle_temperature": "220,215", "nozzle_temperature_initial_layer": "225,215"})]
    # Dos boquillas con variantes distintas: no se sabe cuál cambiar -> error, nada escrito.
    FAKE.reset()
    FAKE.printer.cfg["printer_extruder_variant"] = TWO_VARIANTS
    crash, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"})
    assert crash["screen"] == "done" and I18N["es"]["variant_unknown"] in crash["text"] and FAKE.commits == []


def check_tab_icon():
    FAKE.reset()
    icon = Path(FilamentWizard().get_icon())
    assert icon.is_absolute() and icon.suffix == ".svg" and icon.parent == Path(FAKE.storage)
    assert icon.read_text() == TAB_ICON and "clipPath" not in TAB_ICON     # nanosvg no soporta clipPath
    assert FilamentWizard().get_icon() == str(icon)                        # idempotente
    icon.write_text("<svg/>")                                              # icono de una versión anterior
    FilamentWizard().get_icon()
    assert icon.read_text() == TAB_ICON


def own_session():
    return Path(FAKE.storage, "sessions", f"{fc.INSTANCE}.json")


HOLDER = "import fcntl, sys, time; f = open(sys.argv[1], 'a+'); fcntl.lockf(f, fcntl.LOCK_EX); print(1, flush=True); time.sleep(60)"


def other_instance(lock):
    """Otra instancia de Orca abierta: otro proceso con el bloqueo de su sesión."""
    proc = subprocess.Popen([sys.executable, "-c", HOLDER, str(lock)], stdout=subprocess.PIPE)
    proc.stdout.readline()
    return proc


def check_try_lock():
    folder = Path(tempfile.mkdtemp())
    proc = other_instance(folder / "a.lock")
    try:
        assert fc.try_lock(folder / "a.lock") is None                        # lo tiene otro proceso
    finally:
        proc.kill()
        proc.wait()
    held = fc.try_lock(folder / "a.lock")
    assert held is not None                                                  # se soltó al terminar
    held.close()
    real_stat = fc.os.stat
    fc.os.stat = lambda p: (_ for _ in ()).throw(FileNotFoundError(p))      # lo borraron mientras se bloqueaba
    try:
        assert fc.try_lock(folder / "b.lock") is None
    finally:
        fc.os.stat = real_stat
    FAKE.reset()                                                             # carpeta nueva: bloqueo nuevo
    tries, real_lock = iter([None, "bloqueado"]), fc.try_lock
    fc.try_lock = lambda path: next(tries)                                   # se lo borraron al crearlo
    try:
        talk({"action": "ready"})
    finally:
        fc.try_lock = real_lock
    assert fc._LOCKS[own_session().with_suffix(".lock")] == "bloqueado"     # el segundo intento queda


def check_instances():
    """Cada instancia de Orca tiene su sesión: la de otra instancia abierta no se ofrece ni se pisa.
    En Flatpak todas ven el mismo pid, así que la instancia se reconoce por su bloqueo, no por el pid."""
    FAKE.reset()
    sessions = Path(FAKE.storage, "sessions")
    talk({"action": "start", "filament": "Generic PETG @K1", "level": "quick"})
    other = sessions / "otra.json"
    own_session().rename(other)                                              # otra instancia, a medias
    proc = other_instance(sessions / "otra.lock")
    try:
        assert screens(talk({"action": "ready"})) == ["i18n", "start"]      # no ofrece la ajena
        talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"},
             {"action": "reset"})                                            # nueva desde cero, y la cancela
        assert json.loads(other.read_text())["filament"] == "Generic PETG @K1"   # la otra sigue igual
    finally:
        proc.kill()
        proc.wait()                                                          # la otra instancia se cerró
    resume, = talk({"action": "ready"})[1:]
    assert resume["screen"] == "resume" and "Generic PETG @K1" in resume["text"]
    assert not other.exists() and own_session().exists()                     # ahora es de esta instancia
    assert not (sessions / "otra.lock").exists()
    for old in (sessions / "2.json", Path(FAKE.storage, "session.json")):   # versiones anteriores, sin bloqueo
        own_session().rename(old)
        assert talk({"action": "ready"})[1]["screen"] == "resume" and not old.exists()
    (sessions / "cerrada.lock").write_text("")                              # instancia cerrada sin sesión
    proc = other_instance(sessions / "abierta.lock")                         # instancia abierta sin sesión
    try:
        own_session().unlink()
        talk({"action": "ready"})
        assert not (sessions / "cerrada.lock").exists() and (sessions / "abierta.lock").exists()
        assert own_session().with_suffix(".lock").exists()                   # el propio no se limpia
    finally:
        proc.kill()
        proc.wait()
    own_session().write_text("roto")                                         # una sesión ilegible no rompe
    assert talk({"action": "ready"})[1]["screen"] == "start"


def check_wizard_problem():
    FAKE.reset()
    err, = talk({"action": "start", "filament": "Generic PETG @K1", "level": "problem", "symptoms": []})
    assert err["error"] is True and FAKE.current == "Conjure PLA Silk @K1"      # nada cambió
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["size"]})
    assert step["measure"] is True and step["can_launch"] is False
    assert step["progress"] == I18N["es"]["step_of"].format(n=1, total=1)
    assert screens(talk({"action": "reapply", "index": 0})) == ["resume"]       # con sesión abierta no reaplica
    summary, = talk({"action": "reading", "value": 99, "overrides": {}})
    assert FAKE.commits == [(1, {"filament_shrink": "99%"})]                     # Orca guarda el porcentaje
    assert summary["rows"] == [[I18N["es"]["k_filament_shrink"], "100 %", "99 %"]]
    form = {r[0]: r[3] for r in summary["basic"]}
    assert form["filament_shrink"] == "99"                                       # el formulario ve el valor nuevo
    FAKE.commits = []
    talk({"action": "finish", "name": "PLA chico", "basic": form})
    assert FAKE.commits == [(1, {"filament_shrink": "99%"})]                     # formulario sin cambios: nada extra

    _, start = talk({"action": "ready"})
    shrink = I18N["es"]["k_filament_shrink"] + " 99 %"
    assert start["history"] == [[date.today().isoformat(), "PLA chico", "K1", shrink]]
    begin = sys.modules["orca"].host.preset.filament.begin_update
    begin(1, "Generic PETG @K1")
    FAKE.commits = []
    done, = talk({"action": "reapply", "index": 0})
    assert (FAKE.current, FAKE.selected_slot) == ("Conjure PLA Silk @K1", 1) and FAKE.commits == [(1, {"filament_shrink": "99%"})]
    assert done["screen"] == "done" and "PLA chico" in done["text"] and done["warn"] is True

    Path(FAKE.storage, "history.json").write_text("roto")
    assert talk({"action": "ready"})[1]["history"] == []                         # historial corrupto: vacío


def check_example_limit():
    """Pasos de altura: ejemplo resuelto con los parámetros reales y aviso en el extremo del rango."""
    for bowden in (False, True):
        s = Session(filament="X", slot=1, level="standard", bowden=bowden, base={}, steps=["retraction", "mvs"])
        for i, key, h in ((0, "filament_retraction_length", 3.6), (1, "filament_max_volumetric_speed", None)):
            s.idx = i
            p = s.params()
            h = h if h is not None else reading_range(s.step, p)[1] / 2
            for lang in ("es", "en", "pt"):
                v = step_view(s, I18N[lang])
                ex = v["example"]
                assert v["how"] == I18N[lang][f"how_{s.step}"] and compute(s.step, h, {}, p)[key] in ex, (lang, ex)
                assert fmt(p["start"]) in ex and fmt(p["step"]) in ex and fmt(h) in ex
            hi = reading_range(s.step, p)[1]
            assert reading_limit(s.step, hi, p) == f"limit_{s.step}"
            assert reading_limit(s.step, hi - 1.01, p) is None                 # una sección/unidad abajo
    assert reading_limit("pa", 0.1, step_params("pa", False, {})) is None
    pa = step_view(Session(filament="X", slot=1, level="quick", bowden=False, base={}), I18N["en"])
    assert pa["example"] == ""                                              # sin ejemplo fuera de los pasos de altura
    FAKE.reset()
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["fast"]})
    top, below = talk({"action": "preview", "value": step["max"]}, {"action": "preview", "value": step["max"] - 1})
    assert top["limit"] == I18N["es"]["limit_mvs"] and top["fields"]
    assert "limit" not in below and below["fields"]


def check_wizard_restore():
    FAKE.reset()
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "standard"},
         {"action": "reading", "value": 215, "overrides": {}})
    assert FAKE.preset("Conjure PLA Silk @K1").cfg["nozzle_temperature"] == "215,225"
    FAKE.commits = []
    start, = talk({"action": "restore"})
    assert FAKE.commits == [(1, {"nozzle_temperature": "220,225", "nozzle_temperature_initial_layer": "225,230"})]
    assert start["screen"] == "start" and start["error"] is False and start["notice"] == I18N["es"]["restored"].format(
        values=describe({"nozzle_temperature": "220", "nozzle_temperature_initial_layer": "225"}, I18N["es"]))
    assert screens(talk({"action": "ready"})) == ["i18n", "start"]               # sesión cerrada
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"})
    FAKE.commits = []
    assert screens(talk({"action": "restore"})) == ["start"] and FAKE.commits == []  # nada aplicado: nada que restaurar


def check_filament_base():
    class Raising(FakePreset):
        def config_value(self, key):
            if key == "pressure_advance":
                raise KeyError(key)                     # Orca sin la clave: se omite
            return super().config_value(key)
    p = Raising("X", {"filament_retraction_length": "0.8,nil", "filament_retraction_speed": "nil,40",
                      "nozzle_temperature": "nil,210"})
    base = filament_base(p, 1, FakePreset("K1", {"retraction_speed": "35,30"}))
    assert (base["filament_retraction_length"], base["filament_retraction_speed"]) == ("nil", "40")
    assert base["nozzle_temperature"] == "210" and "pressure_advance" not in base and base["retraction_speed"] == "35"
    assert filament_base(p, 0, FakePreset("K1", {}))["filament_retraction_speed"] == "nil"
    assert "retraction_speed" not in filament_base(p, 0, FakePreset("K1", {}))   # impresora sin la clave: nada
    class RaisingPrinter(FakePreset):
        def config_value(self, key):
            raise KeyError(key)
    assert "retraction_speed" not in filament_base(p, 0, RaisingPrinter("K1", {}))   # impresora que lanza: nada


def check_wizard_retraction_speed():
    """Velocidad de retracción opcional: se muestra, solo se escribe si se edita; nil se respeta y se restaura."""
    def to_retraction(speed=None):
        FAKE.reset()
        cfg = FAKE.preset("Conjure PLA Silk @K1").cfg
        cfg.update({"filament_retraction_length": "nil,0.8", "filament_retraction_speed": "nil,40"})  # columna 0: nil
        FAKE.printer.cfg["retraction_speed"] = "35"
        talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["stringing"]},
             {"action": "reading", "value": 215, "overrides": {}})
        FAKE.commits = []
        return cfg

    cfg = to_retraction()
    base = json.loads(own_session().read_text())["base"]
    assert (base["filament_retraction_length"], base["filament_retraction_speed"], base["retraction_speed"]) == ("nil", "nil", "35")
    pv, = talk({"action": "preview", "value": 3.6})
    assert [f[0] for f in pv["fields"]] == ["filament_retraction_length", "filament_retraction_speed"]
    assert pv["fields"][1][2:] == ["35", "mm/s"]                          # nil: se muestra el de la impresora
    summary, = talk({"action": "reading", "value": 3.6, "overrides": {}})
    assert list(FAKE.commits[0][1]) == ["filament_retraction_length"]    # sin editar: la velocidad no se escribe
    assert cfg["filament_retraction_speed"] == "nil,40"
    old = {r[0]: r[1] for r in summary["rows"]}
    assert old[I18N["es"]["k_filament_retraction_length"]] == I18N["es"]["printer_value"]   # no "nil mm" ni "0 mm"
    start, = talk({"action": "restore"})
    assert cfg["filament_retraction_length"] == "nil,0.8" and cfg["nozzle_temperature"] == "220,225"   # nil vuelve a nil
    assert I18N["es"]["k_filament_retraction_length"] + " " + I18N["es"]["printer_value"] in start["notice"]
    assert "nil" not in start["notice"]

    cfg = to_retraction()
    talk({"action": "reading", "value": 3.6, "overrides": {"filament_retraction_speed": 30}})
    assert cfg["filament_retraction_speed"] == "30,40"                    # editada: solo la columna activa
    talk({"action": "restore"})
    assert cfg["filament_retraction_speed"] == "nil,40"


def check_wizard_tips():
    FAKE.reset()
    assert talk({"action": "set_tips", "value": False}) == []
    assert json.loads(FAKE.config) == {"show_tips": False}
    assert talk({"action": "ready"})[0]["tips"] is False
    FAKE.config = "not json"
    assert talk({"action": "ready"})[0]["tips"] is True              # config corrupta -> defecto


def check_wizard_kind():
    FAKE.reset()
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "standard"})
    assert "PLA_SILK" in step["notice"] and step["dialog"] == I18N["es"]["dlg_temp"]
    FAKE.reset()
    FAKE.extruder = "Bowden"
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"})
    step, = talk({"action": "resume"})
    assert step["groups"][0]["radio"] == "Bowden" and step["max"] == 1.0
    FAKE.reset()
    FAKE.extruder = KeyError("extruder_type")                           # Orca sin la clave: direct drive
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"})
    assert step["groups"][0]["radio"] == "DDE"
    FAKE.reset()
    del FAKE.preset("Generic PETG @K1").is_default                       # Preset sin el atributo: no es default
    assert "Generic" in talk({"action": "ready"})[1]["catalog"]


def check_wizard_auto():
    """Modo automático (Orca con orca.host.tools): genera, lamina y guarda sin el diálogo."""
    host = sys.modules["orca"].host
    calls = []

    def call(name, args):
        calls.append((name, args))
        if name == "plate_slice":
            return {"status": "running", "job": 7}                  # un job -> app_wait
        if name == "calibration_generate_test" and FAKE.fail:
            raise RuntimeError("busy")
        return {"status": "ok"}

    host.tools = types.SimpleNamespace(call=call)
    try:
        FAKE.reset()
        FAKE.fail = False
        step, = talk({"action": "start", "filament": "Generic PETG @K1", "level": "quick"})
        assert step["can_launch"] is True
        ok, = talk({"action": "launch"})
        assert ok["notice"] == I18N["es"]["auto_ready"] and ok["error"] is False
        gen = calls[0][1]
        assert calls[0][0] == "calibration_generate_test" and gen["test"] == "pressure_advance"
        assert (gen["filament_slot"], gen["silent"], gen["preset_changes"]) == (1, True, "keep")
        assert "tower" not in gen                                   # solo argumentos que Orca conoce
        assert [c[0] for c in calls[1:]] == ["plate_slice", "app_wait"] and calls[2][1] == {"for": "job", "job": 7}

        FAKE.fail = True
        bad, = talk({"action": "launch"})
        assert bad["notice"] == I18N["es"]["auto_failed"] and bad["error"] is True

        talk({"action": "reading", "value": 0.04, "overrides": {}}, {"action": "reading", "value": 0, "overrides": {}})
        calls.clear()
        done, = talk({"action": "finish", "name": ""})
        assert calls == [("preset_save", {"type": "filament", "name": "Generic PETG @K1 - calibrado " + date.today().isoformat(),
                                          "filament_slot": 1})]
        assert done["text"] == I18N["es"]["saved"].format(name=calls[0][1]["name"]) and done["warn"] is False
        saved = calls[:]
        calls.clear()
        again, = talk({"action": "reapply", "index": 0})                 # el historial también guarda con tools
        assert calls == saved and again["warn"] is False
    finally:
        del host.tools


if __name__ == "__main__":
    check_compute()
    check_tower()
    check_tower_gcode()
    check_kinds()
    check_ranges()
    check_session()
    check_redact()
    check_diagnostic()
    check_wizard_diagnostic()
    check_drift()
    check_wizard_drift()
    check_bed()
    check_wizard_bed()
    check_xy()
    check_wizard_xy()
    check_extras()
    check_basic_display()
    check_views()
    check_describe()
    check_overrides()
    check_problem()
    check_try_lock()
    check_instances()
    check_custom()
    check_wizard_custom()
    check_shrink()
    check_restore()
    check_i18n()
    check_wizard_start()
    check_wizard_flow()
    check_wizard_errors()
    check_wizard_tips()
    check_tab_icon()
    check_variants()
    check_wizard_variants()
    check_wizard_kind()
    check_wizard_auto()
    check_wizard_problem()
    check_wizard_restore()
    check_wizard_dock()
    check_example_limit()
    check_wizard_retraction_speed()
    check_filament_base()
    print("ok")
