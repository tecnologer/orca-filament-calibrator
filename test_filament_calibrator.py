# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 tecnologer
"""Self-check: python test_filament_calibrator.py

Un `orca` falso (catálogo, selección por begin_update, transacciones, storage, ventana)
deja probar también la capa de Orca: on_message() recibe mensajes como los manda la página.
"""
import itertools
import json
import re
import string
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from dataclasses import asdict
from datetime import date
from decimal import Decimal


class FakePreset:
    def __init__(self, label, cfg, visible=True, compatible=True, default=False):
        self._label, self.cfg, self.name = label, cfg, label
        self.is_visible, self.is_compatible, self.is_default = visible, compatible, default
        self.is_dirty, self.is_system = False, False      # Orca: cambios sin guardar; preset de sistema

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
            FAKE.preset(FAKE.current).is_dirty = True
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
from filament_calibrator_any import (I18N, reading_of, pass2_doubt, TEST_WRITES, test_cleanup, custom_steps, CUSTOM, default_plate, plate_view, same_value, xy_compensation, diagnostic, drift, redact, SYMPTOMS, lang_of, restore_values, steps_for, apply_overrides, describe, LEVELS, Session, clean, compute, filament_kind, finish_extras,
                                     filament_base, first_float, fmt, reading_choices, reading_limit, reading_range, step_params, length_at, tower_from_params, tower_range,
                                     step_view, variant_get, variant_index, variant_set, FilamentWizard, PAGE, TAB_ICON)


def check_compute():
    base = {"filament_flow_ratio": "0.98", "nozzle_temperature": "220"}
    yolo = compute("flow_yolo", -0.02, base, step_params("flow_yolo", False, base))
    pass1 = compute("flow_pass1", -5, base, step_params("flow_pass1", False, base))
    assert yolo == {"filament_flow_ratio": "0.96"}, yolo          # aditiva
    assert pass1 == {"filament_flow_ratio": "0.931"}, pass1       # 0.98 * 95/100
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
    assert compute("mvs", 0, base, p) == {"filament_max_volumetric_speed": "4.3"}    # falla desde la base: 5*0.85 = 4.25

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


def check_rounding():
    """Redondeo decimal, mitad hacia arriba, sin errores de la representación binaria (auditoría B1)."""
    from decimal import Decimal, ROUND_HALF_UP
    q = lambda x: str(x.quantize(Decimal("0.001"), ROUND_HALF_UP).normalize())     # noqa: E731
    for milli in range(900, 1101):
        f = Decimal(milli) / 1000
        cur = {"filament_flow_ratio": str(f)}
        for d in reading_choices("flow_yolo", {}):
            assert Decimal(compute("flow_yolo", d, cur, {})["filament_flow_ratio"]) == Decimal(q(f + Decimal(str(d)))), (f, d)
        for step in ("flow_pass1", "flow_pass2"):
            for r in reading_choices(step, {}):
                want = q(f * (100 + Decimal(str(r))) / 100)
                assert Decimal(compute(step, r, cur, {})["filament_flow_ratio"]) == Decimal(want), (f, step, r)
    assert compute("mvs", 0, {}, step_params("mvs", False, {})) == {"filament_max_volumetric_speed": "4.3"}   # 4.25
    assert compute("mvs", 40, {}, step_params("mvs", False, {}, "ABS_ASA")) == {"filament_max_volumetric_speed": "21.3"}
    assert fc.dround(2.675, 2) == 2.68 and fc.dround(Decimal("0.0005"), 3) == 0.001


def check_tower():
    p = {"start": 0, "end": 0.3, "step": 0.1}
    assert tower_from_params(p) == ((0, 0), (1.4, 0.1), (2.4, 0.2), (3.4, 0.3), (4.4, 0.3))   # último: tope
    t = tower_from_params(p)
    assert tower_range(t) == (0, 4.4)
    assert [length_at(t, z) for z in (0, 1.39, 1.4, 3.5, 4.4)] == [0, 0, 0.1, 0.3, 0.3]


def check_old_tower():
    """0.2.4 guardaba una torre leída del G-code; Orca 2.5.4 no deja leerlo, así que se descarta al cargar."""
    old = json.loads(Session(filament="PLA", slot=1, level="quick", bowden=False, base={}).to_json())
    old["tower"] = [[0, 0], [1.4, 0.2]]
    assert not hasattr(Session.from_json(json.dumps(old)), "tower")


def check_heights():
    """MVS hasta donde Orca corta la torre; avisos en la base, la cima y las fronteras de retracción (M1, M2)."""
    mvs = step_params("mvs", False, {})
    assert reading_range("mvs", mvs) == (0, 32)                              # (20 - 5 + 1) / 0.5
    assert compute("mvs", 32, {}, mvs) == {"filament_max_volumetric_speed": "17.9"}  # 21 * 0.85
    assert rejects(compute, "mvs", 32.5, {}, mvs)
    assert reading_limit("mvs", 0, mvs) == "limit_mvs_low" and reading_limit("mvs", 0.5, mvs) is None
    assert reading_limit("mvs", 32, mvs) == "limit_mvs"
    ret = step_params("retraction", False, {})
    assert reading_limit("retraction", 5.39, ret) == reading_limit("retraction", 5.41, ret) == "limit_retraction_edge"
    assert reading_limit("retraction", 5.0, ret) is None and reading_limit("retraction", 0.04, ret) is None
    assert reading_limit("retraction", 5.35, ret) == "limit_retraction_edge"             # justo a 0.05 mm
    assert reading_limit("retraction", 21.4, ret) == "limit_retraction"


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
    for step, bad in [("pa", 0.09), ("flow_yolo", 0.06), ("flow_pass2", 1), ("temp", 250), ("retraction", -0.1), ("retraction", 30), ("mvs", 32.5)]:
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
    t.record(-10)                                                         # Δ 0.1, pero falta la pasada fina
    assert t.steps.count("pa") == 1
    t.record(-9)                                                          # al final del flujo: PA extra, una vez
    assert t.steps.count("pa") == 2, t.steps

    r = Session.from_json(s.to_json())
    assert r == s and r is not s
    assert s.calibrated["pressure_advance"] == ["0.03", "pa"]            # último resultado de cada clave y su paso
    assert s.calibrated["nozzle_temperature"] == ["210", "temp"]
    assert {k: v for k, (v, _) in s.calibrated.items()} == s.values

    old = json.loads(q.to_json())
    del old["calibrated"], old["guide"]                                   # session.json de 0.2.3
    assert Session.from_json(json.dumps(old)).calibrated == {}


def check_pa_recheck():
    """La PA se repite si el flujo FINAL se alejó 0.03 o más del flujo con el que se midió (auditoría M4)."""
    def run(level, flow, *readings):
        s = Session(filament="PLA", slot=1, level=level, bowden=False, base={"filament_flow_ratio": fmt(flow)},
                    steps=["pa", *(["flow_yolo"] if level == "standard" else ["flow_pass1", "flow_pass2"]), "retraction"])
        s.record(0.04)
        for r in readings:
            s.record(r)
        return s.steps.count("pa") == 2

    assert run("standard", 0.91, 0.03)                                    # 0.91 + 0.03 en binario da < 0.03
    for milli in range(900, 1101):                                         # nunca depende de la representación binaria
        assert run("standard", milli / 1000, 0.03) and run("standard", milli / 1000, -0.03), milli
        assert not run("standard", milli / 1000, 0.02), milli
    assert run("thorough", 0.5, -5, -5)                                    # 0.475 y 0.451: dos saltos chicos que suman
    assert not run("thorough", 1.0, 10, -9)                                # 1.1 y luego 1.001: volvió al de la PA
    s = Session(filament="PLA", slot=1, level="thorough", bowden=False, base={"filament_flow_ratio": "1"},
                steps=["pa", "flow_pass1", "flow_pass2"])
    s.record(0.04)
    s.record(10)
    assert s.steps == ["pa", "flow_pass1", "flow_pass2"]                   # la decisión espera a la pasada fina
    s.record(0)
    assert s.steps == ["pa", "flow_pass1", "flow_pass2", "pa"] and s.pa_flow == 1.0
    q = Session(filament="PLA", slot=1, level="quick", bowden=False, base={"filament_flow_ratio": "1.0"})
    q.record(0.04)
    q.record(-0.05)
    assert q.steps == LEVELS["quick"]                                      # Rápido no repite PA


def check_wizard_adaptive_pa():
    FAKE.reset()
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"})
    assert "caution" not in step
    FAKE.preset("Conjure PLA Silk @K1").cfg["adaptive_pressure_advance"] = "1,0"
    step, = talk({"action": "resume"})
    assert step["caution"] == I18N["es"]["pa_adaptive"]                      # Orca ignoraría la PA fija


def check_record_and_back():
    """Cada lectura guarda su contexto; Atrás deshace el paso entero (auditoría A3)."""
    s = Session(filament="PLA", slot=1, level="custom", bowden=False, base={"filament_flow_ratio": "0.98"},
                steps=["flow_pass1", "flow_pass2"])
    assert s.record(5) == {"filament_flow_ratio": "1.029"}
    entry = s.readings[0]
    assert {k: entry[k] for k in ("step", "reading", "extra", "before", "computed", "saved", "overrides")} == {
        "step": "flow_pass1", "reading": 5, "extra": {}, "before": {"filament_flow_ratio": "0.98"},
        "computed": {"filament_flow_ratio": "1.029"}, "saved": {"filament_flow_ratio": "1.029"}, "overrides": {}}
    assert entry["params"]["method"] == "pass1" and "tower" not in entry["params"]
    assert s.idx == len(s.readings) == 1
    assert s.back() == {"filament_flow_ratio": "0.98"}                   # lo que hay que reescribir en Orca
    assert (s.idx, s.readings, s.values, s.calibrated) == (0, [], {}, {})
    assert [u["step"] for u in s.undone] == ["flow_pass1"] and "undo" not in s.undone[0]
    assert s.record(5) == {"filament_flow_ratio": "1.029"}                # misma entrada, mismo resultado
    s = Session.from_json(s.to_json())                                     # sobrevive a cerrar Orca
    assert s.back() == {"filament_flow_ratio": "0.98"} and len(s.undone) == 2

    k = Session(filament="PLA", slot=1, level="custom", bowden=False, base={"filament_shrink": "100"}, steps=["shrink"])
    k.record(99)
    k.back()
    assert k.record(99) == {"filament_shrink": "99"}                       # no 98.01

    # La PA insertada por un cambio grande de flujo se quita al deshacer ese paso.
    t = Session(filament="PLA", slot=1, level="thorough", bowden=False, base={"filament_flow_ratio": "1.0"}, idx=4)
    steps = list(t.steps)
    t.record(-9)
    assert t.steps != steps
    t.back()
    assert t.steps == steps and t.idx == 4 and not t.pa_rechecked

    g = Session(filament="X", slot=1, level="problem", bowden=False, base={}, steps=["xy"])
    g.record(9.6, None, {"outer": 20.3})
    assert g.back() == {} and g.guide == {}                                # la guía no escribió nada

    old = Session(filament="PLA", slot=1, level="quick", bowden=False, base={}, idx=1,
                  readings=[{"step": "pa", "reading": 0.04}])              # sesión de 0.2.4
    old = Session.from_json(old.to_json())
    mixed = Session.from_json(old.to_json())
    mixed.steps = ["pa", "flow_yolo"]
    mixed.record(0.02)                                                       # lectura nueva tras una de 0.2.4
    assert mixed.back() == {} and mixed.idx == 1 and mixed.readings == [{"step": "pa", "reading": 0.04}]
    assert old.back() == {} and old.idx == 0                               # como antes: solo retrocede
    assert old.back() == {} and old.idx == 0
    legacy = json.loads(old.to_json())
    del legacy["undone"]
    assert Session.from_json(json.dumps(legacy)).undone == []


def check_wizard_back():
    """Atrás devuelve el perfil a como estaba antes del paso deshecho."""
    FAKE.reset()
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "custom", "tests": ["flow"]},
         {"action": "reading", "value": 5, "overrides": {}})
    assert FAKE.commits[-1] == (1, {"filament_flow_ratio": "1.029,0.95"})
    FAKE.commits = []
    step, = talk({"action": "back"})
    assert FAKE.commits == [(1, {"filament_flow_ratio": "0.98,0.95"})]
    assert step["title"] == I18N["es"]["name_flow_pass1"]
    FAKE.commits = []
    talk({"action": "back"})                                               # ya en el primer paso: nada que deshacer
    assert FAKE.commits == []


def check_review():
    """El botón Atrás enseña lo que se puso sin deshacer nada; solo una corrección cambia valores."""
    es, name, flow = I18N["es"], "Conjure PLA Silk @K1", "filament_flow_ratio"
    send = lambda action, **kw: talk(dict(action=action, **kw))[0]
    cfg = lambda: FAKE.preset(name).cfg
    session = lambda: json.loads(own_session().read_text())
    # El caso reportado: con cambios sin guardar, Atrás no se queda en la pantalla de guardar ni toca el filamento.
    FAKE.reset()
    send("start", level="custom", tests=["temp", "mvs", "flow"], filament=name)
    send("reading", value=215, at=0)
    _saved()
    v = send("reading", value=20, at=1)
    assert v["save"] and v["can_back"]
    before, saved, FAKE.commits = dict(cfg()), session(), []
    v = send("prev")
    assert v["title"] == es["name_mvs"] and "save" not in v and v["review"]["reading"] == 20 and v["can_back"], v
    assert send("ready", view="panel") and send("preview", value=20)["fields"][0][2] == saved["values"]["filament_max_volumetric_speed"]
    v = send("prev")
    assert v["title"] == es["name_temp"] and v["review"]["reading"] == 215 and not v["can_back"] and not v["can_launch"], v
    assert send("prev")["title"] == es["name_temp"]                    # no hay más atrás
    assert send("next")["title"] == es["name_mvs"]
    assert send("next")["save"]                                        # de vuelta al paso en curso
    assert FAKE.commits == [] and cfg() == before and session() == saved, FAKE.commits
    # Corregir la temperatura escribe solo la temperatura; el flujo máximo medido se queda.
    send("prev"), send("prev")
    v = send("reading", value=210, at=0)
    assert v["title"] == es["name_mvs"] and "210" in v["notice"] and v["review"], v
    assert FAKE.commits == [(1, {"nozzle_temperature": "210,225", "nozzle_temperature_initial_layer": "215,230"})], FAKE.commits
    assert send("reading", value=210, at=0)["title"] == es["name_mvs"] and len(FAKE.commits) == 1      # entrega repetida
    assert send("next")["save"] and send("reading", value=999, at=0)["error"] is False
    # Repetir desde la segunda deshace esa, y conserva la corrección de la primera.
    send("prev")
    v = send("back")
    assert v["title"] == es["name_mvs"] and "review" not in v and session()["values"]["nozzle_temperature"] == "210", v
    assert cfg()["nozzle_temperature"] == "210,225" and session()["calibrated"]["nozzle_temperature"] == ["210", "temp"]
    # Desde la primera, todas.
    _saved()
    send("reading", value=20)
    send("prev"), send("prev")
    assert send("back")["title"] == es["name_temp"] and cfg()["nozzle_temperature"] == "220,225" and session()["values"] == {}

    # Lo deshecho se ofrece y se recupera de una vez, con una sola escritura; también lo deshecho por una versión anterior (sin `at`).
    data = session()
    for e in data["undone"]:
        e.pop("at", None)
    own_session().write_text(json.dumps(data))
    v = send("resume")
    assert v["prior"]["reading"] == 210 and [x[0] for x in v["undone"]] == [es["name_temp"], es["name_mvs"]], v
    assert send("redo", at=3, all=True)["title"] == es["name_temp"]     # de otra pantalla: no vale
    FAKE.commits = []
    v = send("redo", at=0, all=True)
    assert v["title"] == es["name_flow_pass1"] and v["save"] and "prior" not in v and len(FAKE.commits) == 1, v
    assert cfg()["nozzle_temperature"] == "210,225" and session()["values"]["filament_max_volumetric_speed"] == saved["values"]["filament_max_volumetric_speed"]
    # Paso a paso: Siguiente sin tocar recupera solo ese; una lectura nueva también deja ofrecer la siguiente.
    send("prev"), send("prev"), send("back")
    assert send("redo", at=0)["prior"]["reading"] == 20 and session()["idx"] == 1
    send("prev"), send("back")
    assert send("reading", value=215, at=0)["prior"]["reading"] == 20

    # El caso reportado: el Atrás viejo deshizo todo, pero Orca conserva lo calibrado. No se pregunta, y mucho menos llamando
    # «calibrados» a los valores iniciales; recuperar repite la PA porque el flujo sí cambió, y Restaurar vuelve al original.
    for step_by_step in (False, True):
        FAKE.reset()
        send("start", level="standard", filament=name)
        original = dict(cfg())
        for value in (215, 20, 0.04, 0.05):
            send("reading", value=value)
            _saved()
        good, steps = dict(cfg()), session()["steps"]
        for _ in range(4):
            send("back")
        cfg().update(good)
        FAKE.commits = []
        assert send("resume")["prior"]["reading"] == 215 and FAKE.commits == []
        if step_by_step:            # escribir la primera a mano, como en el reporte
            v = send("reading", value=215)
            assert v["screen"] == "step" and v["title"] == es["name_mvs"] and v["prior"]["reading"] == 20, v
        v = send("redo", at=session()["idx"], all=True)
        assert v["title"] == es["name_pa"] and "0.98" in v["why"] and session()["steps"] == steps and cfg() == good, v
        send("restore")
        assert {k: cfg()[k] for k in original} == original, {k: (cfg()[k], original[k]) for k in original if cfg()[k] != original[k]}
    # Un ajuste que ninguna prueba calibró no se presenta como calibrado.
    FAKE.reset()
    send("start", level="standard", filament=name)
    cfg()[flow] = "0.91,0.95"
    v = send("reading", value=215)
    assert v["screen"] == "drift" and v["start"] and v["text"] == es["drift_start"], v

    # Flujo: la segunda pasada se midió sobre lo impreso. Corregir la primera no la mueve, y corregirla usa su base original.
    FAKE.reset()
    send("start", level="custom", tests=["flow"], filament=name)
    send("reading", value=5)
    _saved()
    v = send("reading", value=-2)
    assert v["screen"] == "summary" and v["can_back"]
    final = cfg()[flow]
    send("prev"), send("prev")
    FAKE.commits = []
    v = send("reading", value=0, at=0)
    assert v["notice"] == es["review_same"].format(step=es["name_flow_pass1"]) and cfg()[flow] == final and not FAKE.commits, v
    send("reading", value=-1, at=1)
    assert cfg()[flow].split(",")[0] == "1.019", cfg()[flow]            # 1.029 * 0.99, no 0.98 * 0.99
    assert [u["step"] for u in session()["undone"]] == ["flow_pass1", "flow_pass2"]

    # La PA repetida dice por qué, y se quita si al corregir el flujo ya no hace falta.
    FAKE.reset()
    send("start", level="custom", tests=["pa", "yolo"], filament=name)
    v = send("reading", value=0.04)
    _saved()
    assert "why" not in v
    v = send("reading", value=0.05)
    assert v["title"] == es["name_pa"] and "0.98" in v["why"] and "1.03" in v["why"] and v["save"], v
    send("prev")
    assert send("reading", value=0.01, at=1)["screen"] == "summary" and session()["steps"] == ["pa", "flow_yolo"]
    send("prev")
    v = send("reading", value=0.05, at=1)
    assert v["title"] == es["name_pa"] and v["why"] and session()["steps"] == ["pa", "flow_yolo", "pa"], v

    # La PA repetida no ofrece la lectura de la primera; una pasada fina hecha sobre otra gruesa tampoco.
    p = Session(filament="X", slot=1, level="custom", bowden=False, base={"filament_flow_ratio": "0.98"}, steps=["pa", "flow_yolo"])
    p.record(0.04), p.record(0.05), p.back(), p.back()
    assert [e["step"] for e in p.redo()] == ["pa", "flow_yolo"] and p.step == "pa" and p.undone == [] and p.prior() is None
    f = Session(filament="X", slot=1, level="custom", bowden=False, base={"filament_flow_ratio": "0.98"}, steps=["flow_pass1", "flow_pass2"])
    f.record(5), f.record(-2), f.back(), f.back(), f.record(0)
    assert f.step == "flow_pass2" and f.prior() is None

    # Cambiar de placa devuelve la primera a lo de antes.
    s = Session(filament="X", slot=1, level="problem", bowden=False, steps=["bed"],
                base={"hot_plate_temp": "60", "hot_plate_temp_initial_layer": "60",
                      "textured_plate_temp": "65", "textured_plate_temp_initial_layer": "65"})
    s.record(55, None, {"plate": "smooth"})
    s.revise(0, 60, None, {"plate": "textured"})
    assert s.values["hot_plate_temp"] == "60" and s.values["textured_plate_temp"] == "60", s.values
    assert set(s.calibrated) == {"textured_plate_temp", "textured_plate_temp_initial_layer"}, s.calibrated
    # Agujeros: solo cambia la guía.
    g = Session(filament="X", slot=1, level="problem", bowden=False, base={}, steps=["xy"])
    g.record(9.6, None, {"outer_x": 20.3, "outer_y": 20.3, "cur_contour": 0, "cur_hole": 0})
    was = dict(g.guide)
    assert g.revise(0, 9.8, None, {"outer_x": 20.3, "outer_y": 20.3, "cur_contour": 0, "cur_hole": 0}) == {} and g.guide != was
    talk({"action": "reset"})


def rejects(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return True
    return False


def check_limits():
    """Lo que se escribe respeta los límites de Orca (PrintConfig.cpp v2.5.4), con o sin edición (auditoría A5)."""
    validate = fc.validate
    assert validate({"filament_flow_ratio": "2", "pressure_advance": "0", "filament_shrink": "50", "nozzle_temperature": "0",
                     "xy_hole_compensation": "-0.3", "filament_retraction_length": "nil"}) is None
    for key, bad in (("filament_flow_ratio", "2.16"), ("filament_flow_ratio", "0"), ("filament_max_volumetric_speed", "0"),
                     ("pressure_advance", "3"), ("pressure_advance", "-0.01"), ("filament_shrink", "200"),
                     ("nozzle_temperature", "1501"), ("hot_plate_temp", "301"), ("filament_retraction_speed", "0"),
                     ("filament_retraction_length", "-1"), ("filament_flow_ratio", "nan"), ("xy_hole_compensation", "inf"),
                     ("filament_flow_ratio", "x")):
        assert rejects(validate, {key: bad}), (key, bad)
    s = Session(filament="PLA", slot=1, level="custom", bowden=False, base={"filament_flow_ratio": "1.8"}, steps=["flow_pass1"])
    assert rejects(s.record, 20) and s.idx == 0 and s.readings == []        # 2.16 > 2: no registra nada
    s = Session(filament="PLA", slot=1, level="quick", bowden=False, base={}, steps=["pa"])
    assert rejects(s.record, 0.04, {"pressure_advance": 3}) and s.idx == 0
    assert rejects(s.record, 0.003)                                          # no es un patrón impreso (pasos de 0.005)
    assert s.record(0.035) == {"enable_pressure_advance": "1", "pressure_advance": "0.035"}
    m = Session(filament="PLA", slot=1, level="quick", bowden=False, base={}, steps=["mvs"])
    assert rejects(m.record, 20, {"filament_max_volumetric_speed": 0})

    # La contracción que satura avisa: queda error residual.
    p = step_params("shrink", False, {})
    assert reading_limit("shrink", 120, {**p}, {"filament_shrink": "150"}) == "limit_shrink"
    assert reading_limit("shrink", 99, {**p}, {"filament_shrink": "100"}) is None
    assert compute("shrink", 120, {"filament_shrink": "150"}, p) == {"filament_shrink": "150"}

    # Valores ilegibles se tratan como ausentes, no como 0.
    preset = FakePreset("x", {"filament_flow_ratio": "nil", "nozzle_temperature": "abc"})
    assert filament_base(preset, 0, FakePreset("p", {}), ["filament_flow_ratio", "nozzle_temperature"]) == {}
    assert compute("flow_yolo", 0.02, {}, {}) == {"filament_flow_ratio": "1.02"}
    t = step_params("temp", False, {"nozzle_temperature": "0"}, "OTHER")
    assert (t["start"], t["end"]) == (230, 190)                              # 0 explícito: como sin dato (210)
    t = step_params("temp", False, {}, "OTHER")
    assert (t["start"], t["end"]) == (230, 190)                              # sin la clave: 210
    shrink = step_params("shrink", False, {})
    assert reading_limit("shrink", 100, shrink, {"filament_shrink": "150"}) is None      # justo en el tope
    assert reading_limit("shrink", 80, shrink, {"filament_shrink": "62.5"}) is None      # justo en el mínimo (50)

    # La página recibe los límites de cada campo editable.
    fields = fc.editable_fields({"pressure_advance": "0.04", "xy_hole_compensation": "0.1"}, I18N["es"])
    assert [f[4:] for f in fields] == [[0, 2], [None, None]]


def check_wizard_stale_edits():
    """Una edición hecha sobre una vista previa o una base vieja no se impone (auditoría A2)."""
    FAKE.reset()
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "custom", "tests": ["flow"]})
    pv, = talk({"action": "preview", "value": 5, "seq": 7})
    assert pv["seq"] == 7                                                   # la página descarta las respuestas viejas
    assert pv["formula"] == "0.98 × (100 + 5) / 100 = 1.029 " + I18N["es"]["pass2_range"].format(lo="0.936", hi="1.029")
    talk({"action": "reading", "value": 5, "overrides": {}})                # 0.98 -> 1.029
    _saved()
    _discard("filament_flow_ratio", "0.98,0.95")                           # Orca descartó el cambio
    pass2 = {"action": "reading", "value": -3, "overrides": {"filament_flow_ratio": 0.998}}
    FAKE.commits = []
    talk({**pass2, "drift": "current"})                                     # sigue con 0.98: la edición sobre 1.029 se va
    assert FAKE.commits == [(1, {"filament_flow_ratio": "0.951,0.95"})], FAKE.commits


def check_wizard_base():
    """La lectura se calcula con la base con la que se imprimió la prueba (auditoría A4)."""
    es = I18N["es"]
    FAKE.reset()
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"},
         {"action": "reading", "value": 0.04, "overrides": {}})
    _saved()
    FAKE.preset("Conjure PLA Silk @K1").cfg["filament_flow_ratio"] = "1,0.95"   # el usuario cambió el flujo en Orca
    yolo = {"action": "reading", "value": 0.03, "overrides": {}}
    d, = talk(yolo)
    assert d["screen"] == "drift" and d["rows"] == [[es["k_filament_flow_ratio"], "1", "0.98", ""]]
    FAKE.commits = []
    talk({**yolo, "drift": "current"})                                      # se imprimió con 1.00
    assert FAKE.commits == [(1, {"filament_flow_ratio": "1.03,0.95"})]
    talk({"action": "restore"})
    assert FAKE.commits[-1][1]["filament_flow_ratio"] == "1,0.95"           # restaurar respeta el cambio del usuario

    # Antes de generar la prueba también se revisa.
    host = sys.modules["orca"].host
    host.tools = types.SimpleNamespace(call=lambda name, args: {"status": "ok"})
    try:
        FAKE.reset()
        talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"})
        FAKE.preset("Conjure PLA Silk @K1").cfg["filament_flow_ratio"] = "1,0.95"
        assert talk({"action": "launch"})[0]["screen"] == "drift"
        assert talk({"action": "launch", "drift": "current"})[0]["notice"] == es["auto_ready"]
    finally:
        del host.tools

    # Orca genera YOLO y MVS con la columna 0 del flujo (Plater.cpp 17279 y 17788, v2.5.4).
    assert compute("flow_yolo", 0.03, {"filament_flow_ratio": "0.98"}, {"flow0": 0.95}) == {"filament_flow_ratio": "1.011"}
    p = step_params("mvs", False, {})
    assert compute("mvs", 20, {"filament_flow_ratio": "0.98"}, {**p, "flow0": 0.95}) == {"filament_max_volumetric_speed": "13.2"}
    assert compute("mvs", 20, {"filament_flow_ratio": "0.98"}, p) == {"filament_max_volumetric_speed": "12.8"}
    FAKE.reset()
    FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'   # columna 1: flujo 0.95, columna 0: 0.98
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"},
         {"action": "reading", "value": 0.04, "overrides": {}})
    _saved()
    FAKE.commits = []
    talk({"action": "reading", "value": 0.03, "overrides": {}})
    assert FAKE.commits == [(1, {"filament_flow_ratio": "0.98,0.979"})]       # 0.95 * (0.98 + 0.03) / 0.98

    # C1: si el plugin generó la prueba, vale la columna 0 de ese momento, no la de al registrar.
    host = sys.modules["orca"].host
    host.tools = types.SimpleNamespace(call=lambda name, args: {"status": "ok"})
    try:
        FAKE.reset()
        FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'
        talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"},
             {"action": "reading", "value": 0.04, "overrides": {}})
        _saved()
        talk({"action": "launch"})
        FAKE.preset("Conjure PLA Silk @K1").cfg["filament_flow_ratio"] = "0.9,0.95"   # columna 0 cambiada después
        FAKE.commits = []
        talk({"action": "reading", "value": 0.03, "overrides": {}})
        assert FAKE.commits == [(1, {"filament_flow_ratio": "0.9,0.979"})], FAKE.commits   # con 0.98, no 0.9
        host.tools = types.SimpleNamespace(call=lambda name, args: (_ for _ in ()).throw(RuntimeError("busy")))
        FAKE.reset()
        FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'
        talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"},
             {"action": "reading", "value": 0.04, "overrides": {}})
        _saved()
        talk({"action": "launch"})                                                       # falló: se imprimirá a mano
        FAKE.preset("Conjure PLA Silk @K1").cfg["filament_flow_ratio"] = "0.9,0.95"
        FAKE.commits = []
        talk({"action": "reading", "value": 0.03, "overrides": {}})
        assert FAKE.commits == [(1, {"filament_flow_ratio": "0.9,0.982"})], FAKE.commits   # la columna 0 de ahora
    finally:
        del host.tools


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
    _saved()
    assert talk({"action": "reading", "value": 20, "overrides": {}})[0]["title"] == es["name_pa"]   # nada descartado
    talk({"action": "back"})
    _saved()
    _discard()
    FAKE.commits = []
    mvs = {"action": "reading", "value": 20, "overrides": {}}
    d, = talk(mvs)
    assert d["screen"] == "drift" and d["printed"] is False and FAKE.commits == []   # no registra ni escribe nada
    assert d["rows"] == [[es["k_nozzle_temperature"], "220 °C", "215 °C", es["name_temp"]],
                         [es["k_nozzle_temperature_initial_layer"], "225 °C", "220 °C", es["name_temp"]]]
    assert {k: v for k, v in d["pending"].items() if k != "drift_rows"} == mvs
    step, = talk({**mvs, "drift": "session"})
    assert FAKE.commits[0] == (1, {"nozzle_temperature": "215,225", "nozzle_temperature_initial_layer": "220,230"})
    assert "filament_max_volumetric_speed" in FAKE.commits[1][1] and step["title"] == es["name_pa"]

    _saved()
    _discard()
    FAKE.commits = []
    talk({"action": "reading", "value": 0.04, "overrides": {}, "drift": "current"})
    assert FAKE.commits == [(1, {"enable_pressure_advance": "1", "pressure_advance": "0.04"})]   # no reescribe 215
    _saved()
    talk({"action": "reading", "value": 0, "overrides": {}})
    _saved()
    summary, = talk({"action": "reading", "value": 0.5, "overrides": {}})
    assert summary["screen"] == "summary"
    assert summary["rows"][0] == [es["k_nozzle_temperature"], "220 °C", "220 °C"]           # la sesión adoptó el valor de Orca
    assert summary["unused"] == [[es["k_nozzle_temperature"], "220 °C", "215 °C", es["name_temp"]],
                                 [es["k_nozzle_temperature_initial_layer"], "225 °C", "220 °C", es["name_temp"]]]
    FAKE.commits = []
    summary, = talk({"action": "use_calibrated"})
    assert FAKE.commits == [(1, {"nozzle_temperature": "215,225", "nozzle_temperature_initial_layer": "220,230"})]
    assert summary["screen"] == "summary" and summary["unused"] == []

    _discard()                                                             # descartado justo antes de guardar
    FAKE.commits = []
    form = {r[0]: r[3] for r in summary["basic"]}
    d, = talk({"action": "finish", "name": "PLA", "basic": form})
    assert d["screen"] == "drift" and FAKE.commits == []
    done, = talk({**d["pending"], "drift": "current"})
    assert done["screen"] == "done" and "215,225" not in str(FAKE.commits)

    _orca_saves()                                                          # guardó al terminar
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"},
         {"action": "reading", "value": 0.04, "overrides": {}})
    _saved()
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
    assert reading_range("bed", step_params("bed", False, {}, "PLA")) == (0, 0)         # ninguna admitida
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


def check_bed_floor():
    """La cama en el mínimo del material no bloquea el paso, y la primera capa no baja de él (auditoría M3)."""
    low = step_params("bed", False, {"hot_plate_temp": "40", "hot_plate_temp_initial_layer": "45"}, "PLA")
    assert reading_range("bed", {**low, "plate": "smooth"}) == (40, 40)           # PLA a 40: solo dejarla como está
    assert plate_view("smooth", 40, 45, I18N["en"])["at_floor"] is True
    assert plate_view("smooth", 45, 45, I18N["en"])["at_floor"] is True
    assert plate_view("smooth", 60, 45, I18N["en"])["at_floor"] is False
    assert plate_view("smooth", 0, 45, I18N["en"])["at_floor"] is False             # no admitida: otro aviso
    assert plate_view("smooth", 1, 45, I18N["en"])["at_floor"] is True
    at45 = step_params("bed", False, {"hot_plate_temp": "45"}, "PLA")
    assert reading_range("bed", {**at45, "plate": "smooth"}) == (45, 45)
    cur = {"hot_plate_temp": "60", "hot_plate_temp_initial_layer": "50"}
    p = {**step_params("bed", False, cur, "PLA"), "plate": "smooth"}
    assert compute("bed", 45, cur, p) == {"hot_plate_temp": "45", "hot_plate_temp_initial_layer": "45"}   # no 35
    zero = {"hot_plate_temp": "60", "hot_plate_temp_initial_layer": "0"}
    assert compute("bed", 55, zero, {**step_params("bed", False, zero, "PLA"), "plate": "smooth"})["hot_plate_temp_initial_layer"] == "0"


def check_temp_offset():
    """La primera capa conserva su diferencia con las demás capas (decisión 5.2)."""
    p = step_params("temp", False, {})
    def temp(cur, t):
        out = compute("temp", t, cur, p)
        return out["nozzle_temperature"], out["nozzle_temperature_initial_layer"]
    assert temp({"nozzle_temperature": "215", "nozzle_temperature_initial_layer": "225"}, 210) == ("210", "220")
    assert temp({"nozzle_temperature": "215", "nozzle_temperature_initial_layer": "215"}, 210) == ("210", "210")
    assert temp({"nozzle_temperature": "215", "nozzle_temperature_initial_layer": "205"}, 220) == ("220", "210")
    assert temp({"nozzle_temperature": "215"}, 210) == ("210", "210")                 # sin primera capa


def check_formula():
    """La fórmula con los números de la lectura; sale del mismo cálculo que el valor (B1)."""
    es = I18N["es"]
    def run(step, reading, base, extra=None, kind="PLA", bowden=False):
        s = Session(filament="X", slot=1, level="custom", bowden=bowden, base=base, kind=kind, steps=[step])
        s.record(reading, None, extra)
        return fc.formula_text(s.readings[0], es)
    assert run("flow_pass1", 5, {"filament_flow_ratio": "0.98"}) == "0.98 × (100 + 5) / 100 = 1.029"
    assert run("flow_pass2", -3, {"filament_flow_ratio": "1.029"}) == "1.029 × (100 − 3) / 100 = 0.998"
    assert run("flow_yolo", 0.03, {"filament_flow_ratio": "0.98"}) == "0.98 + 0.03 = 1.01"
    assert run("flow_yolo", 0.03, {"filament_flow_ratio": "0.95"}, {"flow0": 0.98}) == "0.95 + 0.03 × 0.95 / 0.98 = 0.979"
    assert run("mvs", 15, {}) == "(5 + 15 × 0.5) × 0.85 = 10.6 mm³/s"
    assert run("retraction", 5.6, {}) == "0 + 5 × 0.1 = 0.5 mm (a 5.6 mm: tramo desde 5.4 mm)"
    # C3 (auditoría 2.3): los límites que se aplican salen en la fórmula.
    assert run("retraction", 0, {}) == "0 + 0 × 0.1 = 0 mm (a 0 mm: tramo desde 0 mm)"
    assert run("retraction", 21.4, {}) == "0 + 20 × 0.1 = 2 mm (a 21.4 mm: tramo desde 21.4 mm)"
    assert run("shrink", 120, {"filament_shrink": "150"}) == f"150 % × 120 / 100 = 180 → 150 % ({es['f_cap']})"
    assert run("bed", 45, {"hot_plate_temp": "60", "hot_plate_temp_initial_layer": "50"}, {"plate": "smooth"}) == \
        f"{es['k_hot_plate_temp_initial_layer']}: 45 + (50 − 60) = 35 → 45 °C ({es['f_floor']})"
    for lang in I18N:                                                                  # mismo número final
        s2 = Session(filament="X", slot=1, level="custom", bowden=False, base={"filament_shrink": "150"}, steps=["shrink"])
        s2.record(120)
        assert fc.formula_text(s2.readings[0], I18N[lang]).endswith(f"→ 150 % ({I18N[lang]['f_cap']})"), lang
    assert run("shrink", 99, {"filament_shrink": "98"}) == "98 % × 99 / 100 = 97.02 %"
    assert run("temp", 210, {"nozzle_temperature": "215", "nozzle_temperature_initial_layer": "225"}) == \
        f"{es['k_nozzle_temperature_initial_layer']}: 210 + (225 − 215) = 220 °C"
    assert run("bed", 55, {"hot_plate_temp": "60", "hot_plate_temp_initial_layer": "65"}, {"plate": "smooth"}) == \
        f"{es['k_hot_plate_temp_initial_layer']}: 55 + (65 − 60) = 60 °C"
    assert run("xy", 9.6, {}, {"outer": 20.3, "cur_hole": 0.05}) == \
        "0 + (20 − 20.3) / 2 = -0.15 mm · 0.05 + (10 − 9.6) / 2 = 0.25 mm"
    assert run("pa", 0.04, {}) == ""                                                   # se transcribe tal cual
    assert run("flow_pass2", 0, {"filament_flow_ratio": "1"}) == "1 × (100 + 0) / 100 = 1"
    assert run("xy", 9.6, {}, {"outer": 20}) == "0 + (20 − 20) / 2 = 0 mm · 0 + (10 − 9.6) / 2 = 0.2 mm"
    assert fc.formula_text({"step": "flow_pass1", "reading": 5}, es) == ""             # lectura de 0.2.4: sin datos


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
                                "suggest": 60, "unsupported": False, "at_floor": False}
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


def check_xy_axes():
    """El exterior se mide en X y en Y: se usa el promedio y se avisa si difieren (auditoría 5.10)."""
    both = {"outer_x": 19.8, "outer_y": 20.2}
    assert compute("xy", 10, {}, both) == compute("xy", 10, {}, {"outer": 20})
    assert reading_limit("xy", 10, both) == "limit_xy_axes"
    assert reading_limit("xy", 10, {"outer_x": 20.05, "outer_y": 20.1}) is None
    assert reading_limit("xy", 10, {"outer_x": 20.0, "outer_y": 20.1}) is None             # justo 0.1 mm
    assert compute("xy", 10, {}, {"outer_x": 18, "outer_y": 22}) == compute("xy", 10, {}, {"outer": 20})   # bordes
    assert reading_limit("xy", 10, {"outer": 20.3}) is None
    assert rejects(compute, "xy", 10, {}, {"outer_x": 17, "outer_y": 23})          # el promedio da 20, pero cada eje se valida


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


def check_wizard_xy_signs():
    """Las cuatro combinaciones de signo llegan al resumen; la página reenvía la guía tal cual (auditoría A1)."""
    for outer, hole in ((20.2, 10.2), (19.8, 9.8), (20.2, 9.8), (19.8, 10.2)):
        FAKE.reset()
        talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["holes"]},
             {"action": "reading", "value": 99, "overrides": {}})
        pv, = talk({"action": "preview", "value": hole, "extra": {"outer": outer}})
        guide = {f[0]: f[2] for f in pv["fields"]}
        FAKE.commits = []
        summary, = talk({"action": "reading", "value": hole, "overrides": guide, "extra": {"outer": outer}})
        assert summary["screen"] == "summary" and FAKE.commits == [], (outer, hole, summary)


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
                for lang in I18N:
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
    assert rejects(apply_overrides, r, {"nozzle_temperature": "x"})
    assert rejects(fc.validate, apply_overrides(r, {"nozzle_temperature": -1}))       # el límite lo pone validate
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
    assert list(CUSTOM) == ["temp", "mvs", "pa", "yolo", "flow", "retraction"]    # las de Exhaustivo + YOLO
    assert custom_steps([k for k in CUSTOM if k != "yolo"]) == LEVELS["thorough"]  # todas menos YOLO: Exhaustivo
    assert custom_steps(["yolo"]) == ["flow_yolo"]
    assert custom_steps(["retraction", "yolo", "temp"]) == ["temp", "flow_yolo", "retraction"]
    assert custom_steps(["retraction", "temp"]) == ["temp", "retraction"]          # en el orden de siempre
    assert custom_steps(["flow"]) == ["flow_pass1", "flow_pass2"]                  # las dos pasadas juntas
    for bad in ([], None, ["nope"], ["shrink"], ["yolo", "flow"], ["pa", "flow", "yolo"]):   # flujo: una sola forma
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
    s.record(-20)
    s.record(0)                                         # con PA elegida: se vuelve a revisar al final del flujo
    assert s.steps == ["pa", "flow_pass1", "flow_pass2", "pa"]


def check_test_cleanup():
    snap = {"nozzle_temperature": "220,225", "nozzle_temperature_initial_layer": "225,230",
            "slow_down_layer_time": "8", "filament_max_volumetric_speed": None}
    tower = dict.fromkeys(TEST_WRITES["temp"], "230")         # lo que la torre pone en todas las columnas
    # la prueba de temperatura puso su temperatura inicial en las dos variantes: la otra vuelve a la suya
    live = {"nozzle_temperature": "230,230", "nozzle_temperature_initial_layer": "230,230", "slow_down_layer_time": "0"}
    assert test_cleanup("temp", snap, {"nozzle_temperature": "215"}, 0, live, tower) == {
        "nozzle_temperature": "215,225", "nozzle_temperature_initial_layer": "225,230"}
    # una columna con otro valor que la activa no la puso la prueba: es del usuario (V6-1)
    assert test_cleanup("temp", snap, {"nozzle_temperature": "215"}, 0, {"nozzle_temperature": "230,250"}, tower) == {
        "nozzle_temperature": "215,250", "nozzle_temperature_initial_layer": "225,230"}
    # sin el valor de la prueba nada se toma por suyo (V11-2); sin valor de antes, no se toca
    assert test_cleanup("mvs", snap, {}, 1, live, {"slow_down_layer_time": "0"}) == {"slow_down_layer_time": "8"}
    assert test_cleanup("mvs", snap, {}, 1, {**live, "slow_down_layer_time": "6"}, {"slow_down_layer_time": "0"}) == {
        "slow_down_layer_time": "6"}
    assert fc.undo_column("8", "8", 1, "5") == "5"        # un escalar es una sola columna, también con la variante 1
    # Orca escribe slow_down_layer_time en una sola columna: vale para todas
    assert test_cleanup("mvs", {**snap, "slow_down_layer_time": "8,9"}, {}, 1, live, {"slow_down_layer_time": "0"}) == {
        "slow_down_layer_time": "8,9"}
    assert test_cleanup("flow_yolo", snap, {}, 0, {}) == {} and test_cleanup("pa", {}, {}, 0, {}) == {}
    assert set(TEST_WRITES["pa"]) == {"filament_retract_when_changing_layer", "filament_wipe", "slow_down_layer_time"}


def _orca_saves():
    """El usuario pulsa Guardar en el filamento."""
    FAKE.preset(FAKE.current).is_dirty = False


def _saved():
    """Guarda y pulsa «Lo guardé»: hasta entonces la página no deja medir la prueba siguiente (C1-09)."""
    _orca_saves()
    return talk({"action": "check_saved"})[0]


def check_reading_of():
    pa = step_params("pa", False, {})
    assert reading_of("pa", 0, {"picks": [0.02, 0.025]}, pa) == 0.0225              # PA: el promedio de las que empatan
    assert reading_of("pa", 0, {"picks": [0.01, 0.025]}, pa) is None                # separadas
    assert reading_of("pa", 0.04, {"picks": [0.04]}, pa) == 0.04                   # una sola: como antes
    assert compute("pa", 0.0225, {}, {**pa, "picks": [0.02, 0.025]}) == {"enable_pressure_advance": "1", "pressure_advance": "0.0225"}
    assert reading_of("flow_pass1", 0, {"picks": [0, -5]}, {}) == 0               # empate: el más alto, la fina cubre los dos
    assert reading_of("flow_pass2", 0, {"picks": [-2, -3, -4]}, {}) == -3          # fina: el promedio
    assert reading_of("flow_pass2", 0, {"picks": [-3, -2]}, {}) == -2.5
    assert reading_of("flow_pass2", 0, {"picks": [-1, -7]}, {}) is None            # separados: revisar de nuevo
    assert reading_of("flow_pass2", -4, {}, {}) == -4 and reading_of("temp", 215, {"picks": [210]}, {}) == 215
    for bad in ([-3.5], []):
        try:
            reading_of("flow_pass2", 0, {"picks": bad}, {})
        except ValueError:
            continue
        raise AssertionError(bad)
    assert compute("flow_pass2", -2.5, {"filament_flow_ratio": "1"}, {"picks": [-2, -3]})["filament_flow_ratio"] == "0.975"
    one, tie = [{"step": "flow_pass1", "extra": {"picks": [-5]}}], [{"step": "flow_pass1", "extra": {"picks": [0, -5]}}]
    assert pass2_doubt(one, -5) and pass2_doubt(one, -9) and not pass2_doubt(one, -4)
    assert not pass2_doubt(tie, -9) and not pass2_doubt([], -9)
    assert pass2_doubt([{"step": "flow_pass1", "extra": {}}], -6)                # 0.2.4: un solo bloque elegido
    es = I18N["es"]
    e = {"step": "flow_pass2", "reading": -3, "extra": {"picks": [-6], "doubt": "same"}}
    assert fc._ai_reading(e, es) == f"-3 % ({es['ai_picks']}: -6; {es['ai_doubt_same']})"
    e = {"step": "flow_pass2", "reading": -3, "extra": {"picks": [-2, -3, -4]}}
    assert fc._ai_reading(e, es) == f"-3 % ({es['ai_picks']}: -2, -3, -4)"
    assert fc._ai_reading({"step": "flow_pass2", "reading": -3, "extra": {"picks": [-3]}}, es) == "-3 %"


def check_shrink_measures():
    """C5 (auditoría 2.5): el cociente de las dos medidas se calcula en decimal, no en el float de la página."""
    assert reading_of("shrink", 98.07499999999999, {"model": "80", "real": "78.46"}, {}) == 98.075
    assert compute("shrink", reading_of("shrink", None, {"model": "80", "real": "78.46"}, {}),
                   {"filament_shrink": "100"}, {}) == {"filament_shrink": "98.08"}
    assert reading_of("shrink", 0, {"model": "40", "real": "39.23"}, {}) == 98.075     # misma proporción
    assert reading_of("shrink", 0, {"model": "0.5", "real": "0.49"}, {}) == 98.0       # cualquier medida positiva
    assert reading_of("shrink", 99, {}, {}) == 99.0                                    # sesión vieja: el número suelto
    # C2 (auditoría 2.4): la contracción editada en el resumen sale en la tabla del filamento.
    es = I18N["es"]
    entry = {"filament": "X", "base": {"filament_shrink": "100"}, "values": {"filament_shrink": "97"},
             "readings": [{"step": "shrink", "reading": 99}]}
    text = fc.ai_report({}, ("K1", {}), entry, es, {"filament_shrink": "97"})
    assert f"| {es['k_filament_shrink']} | 100 % | 97 % |" in text, text
    assert f"| {es['k_filament_shrink']} | 97 % |" in text                                # y en lo que tiene Orca ahora
    e = {"step": "shrink", "reading": 98.075, "extra": {"model": "80", "real": "78.46"}}
    assert fc._ai_reading(e, es) == f"98.075 % · {es['ai_measures']}: 80 mm → 78.46 mm", fc._ai_reading(e, es)
    for bad in ({"model": "0", "real": "1"}, {"model": "x", "real": "1"}):
        assert rejects(reading_of, "shrink", 99, bad, {}), bad


def check_audit_r3():
    """Auditoría, revisión 3 (R1-R8)."""
    es, name = I18N["es"], "Conjure PLA Silk @K1"
    flow = {"action": "start", "filament": name, "level": "custom", "tests": ["flow"]}
    def pass1():
        FAKE.reset()
        FAKE.preset(name).cfg["filament_flow_ratio"] = "1"
        talk(flow, {"action": "reading", "value": -5, "overrides": {}, "extra": {"picks": [-5]}})
        _saved()
    # R1: las 55 selecciones contiguas de la fina llegan al resumen o a la pregunta, nunca a un error.
    for lo in range(-9, 1):
        for hi in range(lo, 1):
            picks = list(range(lo, hi + 1))
            msg = {"action": "reading", "value": picks[0], "overrides": {}, "extra": {"picks": picks}}
            pass1()
            v, = talk(msg)
            assert v["screen"] in ("summary", "doubt"), (picks, v)
            if v["screen"] == "doubt":
                for answer in ("same", "clear", "unsure"):
                    pass1()
                    talk(msg)
                    v, = talk({**msg, "extra": {"picks": picks, "doubt": answer}})
                    assert v["screen"] == "summary", (picks, answer, v)
    pass1()
    one = {"action": "reading", "value": -5, "overrides": {}, "extra": {"picks": [-5]}}
    doubt, = talk(one)
    assert doubt.pop("pending") == {**one, "doubt_base": "0.95"}
    assert doubt == {"screen": "doubt", "text": es["doubt_q"].format(base="0.95", value="0.903"),
                            "same": "0.926", "clear": "0.903"}
    FAKE.commits = []
    talk({**one, "extra": {"picks": [-5], "doubt": "same"}})
    assert FAKE.commits[0][1]["filament_flow_ratio"] == "0.926", FAKE.commits
    # R2 / V4-3: con cambio en Orca, primero el aviso; la duda llega después con la base elegida y sin el DOM del paso.
    pass1()
    FAKE.preset(name).cfg["filament_flow_ratio"] = "0.96"
    six = {"action": "reading", "value": -6, "overrides": {}, "extra": {"picks": [-6]}}
    d, = talk(six)
    assert d["screen"] == "drift", d
    doubt, = talk({**d["pending"], "drift": "current"})
    assert (doubt["screen"], doubt["clear"], doubt["same"]) == ("doubt", "0.902", "0.931"), doubt   # base 0.96
    assert "drift" not in doubt["pending"] and doubt["pending"]["extra"] == {"picks": [-6]}, doubt
    for answer, out in (("clear", "0.902"), ("same", "0.931"), ("unsure", "0.931")):
        FAKE.commits = []
        pending = doubt["pending"]
        summary, = talk({**pending, "extra": {**pending["extra"], "doubt": answer}})
        assert summary["screen"] == "summary" and [c[1]["filament_flow_ratio"] for c in FAKE.commits] == [out], FAKE.commits
        pass1()
        FAKE.preset(name).cfg["filament_flow_ratio"] = "0.96"
        talk({**talk(six)[0]["pending"], "drift": "current"})
    # R5: el número del botón es el que se guarda, aunque el resultado se hubiera editado.
    pass1()
    edited = {**six, "overrides": {"filament_flow_ratio": 0.99}}
    assert talk(edited)[0]["screen"] == "doubt"
    FAKE.commits = []
    summary, = talk({**edited, "extra": {"picks": [-6], "doubt": "same"}})
    assert FAKE.commits[0][1]["filament_flow_ratio"] == "0.922", FAKE.commits
    assert summary["rows"] == [[es["k_filament_flow_ratio"], "1", f"0.922 ({es['approx']})"]], summary["rows"]

    # R3: el plugin generó YOLO a 1.00 y luego el flujo cambió a 0.90.
    host = sys.modules["orca"].host
    host.tools = types.SimpleNamespace(call=lambda name, args: {"status": "ok"})
    try:
        for choice, out in (("current", "0.95"), ("session", "1.05")):
            FAKE.reset()
            FAKE.preset(name).cfg["filament_flow_ratio"] = "1"
            talk({"action": "start", "filament": name, "level": "custom", "tests": ["yolo"]}, {"action": "launch"})
            FAKE.preset(name).cfg["filament_flow_ratio"] = "0.9"
            yolo = {"action": "reading", "value": 0.05, "overrides": {}}
            assert talk(yolo)[0]["screen"] == "drift"
            FAKE.commits = []
            talk({**yolo, "drift": choice})
            assert FAKE.commits[-1][1]["filament_flow_ratio"] == out, (choice, FAKE.commits)
    finally:
        del host.tools

    # R4: la contracción se vigila hasta guardar; una edición en el resumen manda.
    size = {"action": "start", "level": "problem", "symptoms": ["size"], "filament": name}
    for choice, out in (("current", "96%"), ("session", "99%")):
        FAKE.reset()
        summary = talk(size, {"action": "reading", "value": 99})[-1]
        FAKE.preset(name).cfg["filament_shrink"] = "96%"
        form = {r[0]: r[3] for r in summary["basic"]}
        d, = talk({"action": "finish", "name": "PLA", "basic": form})
        assert d["screen"] == "drift" and d["rows"][0][0] == es["k_filament_shrink"], d
        FAKE.commits = []
        assert talk({**d["pending"], "drift": choice})[0]["screen"] == "done"
        assert FAKE.commits[-1][1]["filament_shrink"] == out, (choice, FAKE.commits)
    FAKE.reset()
    summary = talk(size, {"action": "reading", "value": 99})[-1]
    FAKE.preset(name).cfg["filament_shrink"] = "96%"
    form = {r[0]: r[3] for r in summary["basic"]}
    assert talk({"action": "finish", "name": "PLA", "basic": {**form, "filament_shrink": "97"}})[0]["screen"] == "done"
    assert FAKE.commits[-1][1]["filament_shrink"] == "97%", FAKE.commits

    # R6: un redondeo no es un límite.
    e = {"step": "shrink", "reading": 98.075, "extra": {"model": "80", "real": "78.46"}, "before": {"filament_shrink": "100"},
         "computed": {"filament_shrink": "98.08"}}
    assert fc.formula_text(e, es).endswith("= 98.08 %"), fc.formula_text(e, es)
    # R7: la base por la medida, y solo al final se redondea: 98 x 54.5 / 56 = 95.375.
    x = {"model": "56", "real": "54.5"}
    assert compute("shrink", reading_of("shrink", None, x, {}), {"filament_shrink": "98"}, x) == {"filament_shrink": "95.38"}
    # R8: el porcentaje una sola vez y la columna inicial es la de al empezar, aunque se adopte el valor de Orca.
    assert fc.show_value("filament_shrink", "97%", es) == "97 %"
    FAKE.reset()
    talk(size)
    FAKE.preset(name).cfg["filament_shrink"] = "98%"
    summary, = talk({"action": "reading", "value": 99, "drift": "current"})
    form = {r[0]: r[3] for r in summary["basic"]}
    talk({"action": "finish", "name": "PLA", "basic": {**form, "filament_shrink": "97"}})
    text = talk({"action": "ai_report", "history": 0})[0]["text"]
    assert f"| {es['k_filament_shrink']} | 100 % | 97 % |" in text, text
    assert "98 % × 99 / 100 = 97.02 %" in text and "%%" not in text and "% %" not in text, text


def check_audit_r4():
    """Auditoría, revisión 4 (V4-1, V4-2, V4-4, V4-5; V4-3 en check_audit_r3)."""
    es, name = I18N["es"], "Conjure PLA Silk @K1"
    # V4-1: otro filamento activo en el slot: no se escribe nada en él.
    FAKE.reset()
    talk({"action": "start", "filament": name, "level": "standard"}, {"action": "reading", "value": 215, "overrides": {}})
    FAKE.current = "Generic PETG @K1"
    petg = dict(FAKE.preset("Generic PETG @K1").cfg)
    for msg in ({"action": "check_saved"}, {"action": "reading", "value": 20, "overrides": {}}, {"action": "back"},
                {"action": "restore"}, {"action": "launch"}):
        FAKE.commits = []
        v, = talk(msg)
        assert v["screen"] == "target" and "Generic PETG @K1" in v["text"] and name in v["text"], (msg, v)
        assert FAKE.commits == [] and FAKE.preset("Generic PETG @K1").cfg == petg, msg
    FAKE.current = name                                               # de vuelta al correcto: sigue
    assert talk({"action": "check_saved"})[0]["title"] == es["name_mvs"]
    FAKE.reset()                                                      # en el resumen, al guardar
    summary = talk({"action": "start", "level": "problem", "symptoms": ["size"], "filament": name},
                   {"action": "reading", "value": 99})[-1]
    FAKE.current = "Generic PETG @K1"
    FAKE.commits = []
    v, = talk({"action": "finish", "name": "PLA", "basic": {r[0]: r[3] for r in summary["basic"]}})
    assert v["screen"] == "target" and FAKE.commits == [] and FAKE.preset("Generic PETG @K1").cfg == petg, v
    FAKE.reset()
    talk({"action": "start", "filament": name, "level": "standard"}, {"action": "reading", "value": 215, "overrides": {}})
    assert talk({"action": "check_saved"})[0]["title"] == es["name_mvs"]
    # La copia guardada de un preset de sistema: en check_audit_r6 (V5-1), con confirmación.

    # V4-2: un cambio que no es de flujo no cambia el flow0 con el que el plugin generó YOLO.
    host = sys.modules["orca"].host
    host.tools = types.SimpleNamespace(call=lambda n, a: {"status": "ok"})
    try:
        FAKE.reset()
        FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'
        FAKE.preset(name).cfg["filament_flow_ratio"] = "1,0.95"
        talk({"action": "start", "filament": name, "level": "custom", "tests": ["yolo"]}, {"action": "launch"})
        FAKE.preset(name).cfg.update(filament_flow_ratio="0.8,0.95", nozzle_temperature="220,226")
        yolo = {"action": "reading", "value": 0.05, "overrides": {}}
        assert talk(yolo)[0]["screen"] == "drift"
        FAKE.commits = []
        talk({**yolo, "drift": "current"})
        assert FAKE.commits[-1][1]["filament_flow_ratio"] == "0.8,0.998", FAKE.commits    # 0.95 + 0.05 x 0.95 / 1
    finally:
        del host.tools

    # V4-4: el aviso de XY dice qué cambió.
    holes = {"action": "start", "level": "problem", "symptoms": ["holes"], "filament": name}
    xy = {"action": "reading", "value": 9.6, "overrides": {}, "extra": {"outer": 20}}
    for shrink, hole, text in (("96%", "0.05", [es["drift_q_printed"]]), ("99%", "0.1", [es["drift_q_printed_xy"]]),
                               ("96%", "0.1", [es["drift_q_printed"], es["drift_q_printed_xy"]])):
        FAKE.reset()
        talk(holes, {"action": "reading", "value": 99, "overrides": {}})
        FAKE.preset(name).cfg["filament_shrink"] = shrink
        FAKE.process.cfg["xy_hole_compensation"] = hole
        d, = talk(xy)
        assert d["screen"] == "drift" and d["printed"] is True and d["text"] == " ".join(text), (shrink, hole, d["text"])

    # V4-5: con las dos medidas, la fórmula visible es la que se calcula.
    e = {"step": "shrink", "reading": 97.32142857142857, "extra": {"model": "56", "real": "54.5"},
         "before": {"filament_shrink": "98"}, "computed": {"filament_shrink": "95.38"}}
    for lang in I18N.values():
        assert fc.formula_text(e, lang) == "98 % × 54.5 / 56 = 95.38 %", fc.formula_text(e, lang)
    talk({"action": "reset"})


def check_audit_r6():
    """Auditoría, revisiones 5 y 6 (V5-1 a V5-4, V6-1)."""
    es, name = I18N["es"], "Conjure PLA Silk @K1"
    std = {"action": "start", "filament": name, "level": "standard"}
    t215 = {"action": "reading", "value": 215, "overrides": {}}
    # V6-1: una edición en la columna de la otra variante se conserva al registrar y al restaurar.
    for variant, col, other in (('"Direct Drive Standard"', 0, 1), ('"Direct Drive High Flow"', 1, 0)):
        FAKE.reset()
        FAKE.printer.cfg["printer_extruder_variant"] = variant
        talk(std)
        temps = FAKE.preset(name).cfg["nozzle_temperature"].split(",")
        temps[other] = "250"
        FAKE.preset(name).cfg["nozzle_temperature"] = ",".join(temps)
        FAKE.commits = []
        talk(t215)
        saved = FAKE.commits[-1][1]["nozzle_temperature"].split(",")
        assert saved[col] == "215" and saved[other] == "250", (variant, FAKE.commits)
        FAKE.reset()
        FAKE.printer.cfg["printer_extruder_variant"] = variant
        talk(std)
        FAKE.preset(name).cfg["nozzle_temperature"] = ",".join(temps)
        FAKE.commits = []
        talk({"action": "restore"})
        assert FAKE.commits == [] and FAKE.preset(name).cfg["nozzle_temperature"] == ",".join(temps), FAKE.commits
        # Lo que sí puso la torre (su inicio, 230) en la columna activa se sigue deshaciendo; otro valor
        # sin torre es del usuario y se conserva (V10-2).
        FAKE.reset()
        FAKE.printer.cfg["printer_extruder_variant"] = variant
        talk(std)
        temps[col] = "230"
        FAKE.preset(name).cfg["nozzle_temperature"] = ",".join(temps)
        FAKE.preset(name).cfg["nozzle_temperature_initial_layer"] = "230,230"      # la torre escribe las dos claves
        talk({"action": "restore"})
        restored = FAKE.preset(name).cfg["nozzle_temperature"].split(",")
        assert restored[col] == ("220", "225")[col] and restored[other] == "250", restored

    # V5-1: un perfil limpio con los mismos valores no es la copia sin que el usuario lo confirme.
    def other(label):
        FAKE.presets.append(FakePreset(label, {**FAKE.preset(name).cfg, "filament_shrink": "90%"}))
        FAKE.current = label
    for msg in (t215, {"action": "back"}, {"action": "restore"}, {"action": "check_saved"}):
        FAKE.reset()
        talk(std)
        if msg["action"] in ("back", "check_saved"):
            talk(t215)
        other("PLA ya existente")
        FAKE.commits = []
        v, = talk(msg)
        assert v["screen"] == "target" and "PLA ya existente" in v["text"] and name in v["text"], (msg, v)
        assert FAKE.commits == [] and FAKE.preset("PLA ya existente").cfg["filament_shrink"] == "90%", msg
        assert v["pending"] == msg and v["active"] == "PLA ya existente", v
    assert talk({"action": "resume"})[0]["screen"] == "step"      # «No»: no cambia nada
    assert FAKE.commits == []
    # La copia guardada, confirmada, pasa a ser el destino; volver al original también se pregunta.
    FAKE.reset()
    talk(std, t215)
    copy = FakePreset(name + " - copia", dict(FAKE.preset(name).cfg))
    FAKE.presets.append(copy)
    FAKE.current = copy.name
    v, = talk({"action": "check_saved"})
    assert v["screen"] == "target", v
    v, = talk({**v["pending"], "adopt": copy.name})
    assert v["error"] is False and v["notice"] == es["save_ok"], v
    FAKE.commits = []
    talk({"action": "reading", "value": 20, "overrides": {}})
    assert FAKE.commits and copy.cfg["filament_max_volumetric_speed"], FAKE.commits
    FAKE.current = name
    FAKE.commits = []
    assert talk({"action": "back"})[0]["screen"] == "target" and FAKE.commits == []

    # V5-2: otra variante bajo el mismo nombre: no se escribe en su columna.
    for first, second in (('"Direct Drive Standard"', '"Direct Drive High Flow"'),
                          ('"Direct Drive High Flow"', '"Direct Drive Standard"')):
        FAKE.reset()
        FAKE.printer.cfg["printer_extruder_variant"] = first
        talk(std, t215)
        FAKE.printer.cfg["printer_extruder_variant"] = second
        before = dict(FAKE.preset(name).cfg)
        FAKE.commits = []
        for msg in ({"action": "check_saved"}, {"action": "back"}, {"action": "restore"}):
            v, = talk(msg)
            assert v["error"] is True and "Direct Drive Standard" in v["notice"] and "Direct Drive High Flow" in v["notice"], v
        assert FAKE.commits == [] and FAKE.preset(name).cfg == before, FAKE.commits
        FAKE.printer.cfg["printer_extruder_variant"] = first     # de vuelta: sigue
        assert talk({"action": "check_saved"})[0]["title"] == es["name_mvs"]

    # V5-3: el flujo cambia con la pregunta de duda abierta: se vuelve a preguntar con las cifras nuevas.
    FAKE.reset()
    FAKE.preset(name).cfg["filament_flow_ratio"] = "1"
    talk({"action": "start", "filament": name, "level": "custom", "tests": ["flow"]},
         {"action": "reading", "value": -5, "overrides": {}, "extra": {"picks": [-5]}})
    _saved()
    six = {"action": "reading", "value": -6, "overrides": {}, "extra": {"picks": [-6]}}
    d, = talk(six)
    assert d["clear"] == "0.893", d
    FAKE.preset(name).cfg["filament_flow_ratio"] = "0.96"
    p = d["pending"]
    drift_screen, = talk({**p, "extra": {**p["extra"], "doubt": "clear"}})
    assert drift_screen["screen"] == "drift", drift_screen
    FAKE.commits = []
    again, = talk({**drift_screen["pending"], "drift": "current"})
    assert (again["screen"], again["clear"], again["same"]) == ("doubt", "0.902", "0.931") and FAKE.commits == [], again
    p = again["pending"]
    talk({**p, "extra": {**p["extra"], "doubt": "clear"}})
    assert [c[1]["filament_flow_ratio"] for c in FAKE.commits] == ["0.902"], FAKE.commits

    # V5-4: en XY, la contracción decide la pieza; la temperatura se pregunta aparte y no se revierte con ella.
    holes = {"action": "start", "level": "problem", "symptoms": ["holes"], "filament": name}
    xy = {"action": "reading", "value": 9.6, "overrides": {}, "extra": {"outer": 20}}
    FAKE.reset()
    talk(holes, {"action": "reading", "value": 99, "overrides": {}})
    FAKE.preset(name).cfg.update(filament_shrink="96%", nozzle_temperature="230,225")
    d, = talk(xy)
    assert d["screen"] == "drift" and d["printed"] is False and [r[0] for r in d["rows"]] == [es["k_nozzle_temperature"]], d
    d, = talk({**d["pending"], "drift": "current"})
    assert d["screen"] == "drift" and d["printed"] is True and [r[0] for r in d["rows"]] == [es["k_filament_shrink"]], d
    FAKE.commits = []
    talk({**d["pending"], "drift": "session"})
    assert FAKE.preset(name).cfg["nozzle_temperature"] == "230,225" and FAKE.preset(name).cfg["filament_shrink"] == "99%", FAKE.commits
    talk({"action": "reset"})


def check_audit_r7():
    """Auditoría, revisión 7 (V7-1 a V7-5), con los pasos del informe y la escritura correcta tras confirmar."""
    es, name = I18N["es"], "Conjure PLA Silk @K1"
    high = '"Direct Drive High Flow"'
    # V7-1: con el diálogo abierto el flujo pasa a 0.96: las tres respuestas vuelven a preguntar, sin escribir.
    def doubt_open(picks):
        FAKE.reset()
        FAKE.preset(name).cfg["filament_flow_ratio"] = "1"
        talk({"action": "start", "filament": name, "level": "custom", "tests": ["flow"]},
             {"action": "reading", "value": -5, "overrides": {}, "extra": {"picks": [-5]}})
        _orca_saves()
        talk({"action": "check_saved"})
        q, = talk({"action": "reading", "value": picks[0], "overrides": {}, "extra": {"picks": picks}})
        assert q["screen"] == "doubt", q
        return q
    def answer(q, choice):
        p = q["pending"]
        return talk({**p, "extra": {**p["extra"], "doubt": choice}})[0]
    for lo in range(-9, 1):
        for hi in range(lo, 1):
            if lo + hi > -10:
                continue
            for choice in ("clear", "same", "unsure"):
                q = doubt_open(list(range(lo, hi + 1)))
                FAKE.preset(name).cfg["filament_flow_ratio"] = "0.96"
                FAKE.commits = []
                change = answer(q, choice)
                assert change["screen"] == "drift", change
                again, = talk({**change["pending"], "drift": "current"})
                assert again["screen"] == "doubt" and FAKE.commits == [], (lo, hi, choice, again)
    for choice, out, approx in (("same", "0.931", True), ("unsure", "0.931", True), ("clear", "0.902", False)):
        q = doubt_open([-6])
        FAKE.preset(name).cfg["filament_flow_ratio"] = "0.96"
        again, = talk({**answer(q, choice)["pending"], "drift": "current"})
        FAKE.commits = []
        summary = answer(again, choice)
        assert [c[1]["filament_flow_ratio"] for c in FAKE.commits] == [out], (choice, FAKE.commits)
        assert summary["rows"][0][2].endswith(f"({es['approx']})") == approx, summary["rows"]
    q = doubt_open([-6])                    # otra clave sola no vuelve a pedir el desempate
    FAKE.preset(name).cfg["nozzle_temperature"] = "230,225"
    d = answer(q, "same")
    assert d["screen"] == "drift", d
    FAKE.commits = []
    summary, = talk({**d["pending"], "drift": "current"})
    assert summary["screen"] == "summary" and [c[1]["filament_flow_ratio"] for c in FAKE.commits] == ["0.922"], FAKE.commits

    # V7-2: la respuesta vale para las filas que se mostraron; una fila nueva se pregunta antes de escribir.
    holes = {"action": "start", "level": "problem", "symptoms": ["holes"], "filament": name}
    FAKE.reset()
    talk(holes, {"action": "reading", "value": 99, "overrides": {}})
    cfg = FAKE.preset(name).cfg
    cfg["filament_shrink"] = "96%"
    q, = talk({"action": "reading", "value": 9.6, "overrides": {}, "extra": {"outer": 20}})
    assert q["printed"] and len(q["rows"]) == 1, q
    cfg["nozzle_temperature"] = "230,225"
    FAKE.commits = []
    d, = talk({**q["pending"], "drift": "session"})
    assert d["screen"] == "drift" and [r[0] for r in d["rows"]] == [es["k_nozzle_temperature"]], d
    assert FAKE.commits == [] and cfg["nozzle_temperature"] == "230,225"
    d, = talk({**d["pending"], "drift": "current"})
    assert d["printed"] and FAKE.commits == [], d
    talk({**d["pending"], "drift": "session"})
    assert cfg["nozzle_temperature"] == "230,225" and cfg["filament_shrink"] == "99%", FAKE.commits
    # Una fila que cambia de valor o desaparece entre el aviso y la respuesta: se vuelve a mostrar, sin escribir.
    for later, choice in ((x, c) for x in ("97%", "99%") for c in ("session", "current")):
        FAKE.reset()
        talk(holes, {"action": "reading", "value": 99, "overrides": {}})
        FAKE.preset(name).cfg["filament_shrink"] = "96%"
        q, = talk({"action": "reading", "value": 9.6, "overrides": {}, "extra": {"outer": 20}})
        FAKE.preset(name).cfg["filament_shrink"] = later
        FAKE.commits = []
        v, = talk({**q["pending"], "drift": choice})
        assert FAKE.commits == [] and (v["screen"] == "drift") == (later == "97%"), (later, choice, v)

    # V7-3: sin prueba, una edición de la otra columna igual a la activa es del usuario.
    for variant, col in (('"Direct Drive Standard"', 0), (high, 1)):
        for action in ("reading", "restore"):
            FAKE.reset()
            FAKE.printer.cfg["printer_extruder_variant"] = variant
            talk({"action": "start", "filament": name, "level": "standard"})
            cfg = FAKE.preset(name).cfg
            same = cfg["nozzle_temperature"].split(",")[col]
            cfg["nozzle_temperature"] = f"{same},{same}"
            talk({"action": action, "value": 215, "overrides": {}})
            assert cfg["nozzle_temperature"].split(",")[1 - col] == same, (variant, action, cfg["nozzle_temperature"])
    # Una prueba que igualó todas las columnas sí se deshace.
    FAKE.reset()
    talk({"action": "start", "filament": name, "level": "standard"})
    FAKE.preset(name).cfg.update(nozzle_temperature="230,230", nozzle_temperature_initial_layer="230,230")  # torre de PLA: 230 °C
    talk({"action": "restore"})
    assert FAKE.preset(name).cfg["nozzle_temperature"] == "220,225"

    # V7-4: Aplicar de nuevo en otra impresora o variante pregunta antes de escribir.
    def history_entry():
        FAKE.reset()
        talk({"action": "start", "filament": name, "level": "custom", "tests": ["temp"]},
             {"action": "reading", "value": 215, "overrides": {}}, {"action": "finish", "name": "Test", "basic": {}})
    history_entry()
    FAKE.commits = []
    assert talk({"action": "reapply", "index": 0})[0]["screen"] == "done" and FAKE.commits   # mismo origen: sin preguntas
    for change in ("variant", "printer", "old"):
        history_entry()
        if change == "variant":
            FAKE.printer.cfg["printer_extruder_variant"] = high
        elif change == "printer":
            FAKE.printer.name = "K1 Max"
        else:
            hist = Path(FAKE.storage, "history.json")
            data = json.loads(hist.read_text())
            data[0].pop("origin")
            hist.write_text(json.dumps(data))
        FAKE.commits = []
        v, = talk({"action": "reapply", "index": 0})
        assert v["screen"] == "target" and FAKE.commits == [] and es["k_nozzle_temperature"] in v["text"], (change, v)
        before = FAKE.preset(name).cfg["nozzle_temperature"]
        assert talk({**v["pending"], v["key"]: v["active"]})[0]["screen"] == "done" and FAKE.commits, change
        if change == "variant":
            assert FAKE.preset(name).cfg["nozzle_temperature"].split(",")[1] == "215" and before.split(",")[0] == "215"

    # La copia confirmada es el destino que guarda el historial.
    FAKE.reset()
    talk({"action": "start", "filament": name, "level": "custom", "tests": ["temp"]})
    FAKE.presets.append(FakePreset("Mi copia", dict(FAKE.preset(name).cfg)))
    FAKE.current = "Mi copia"
    v, = talk({"action": "reading", "value": 215, "overrides": {}})
    summary, = talk({**v["pending"], "adopt": "Mi copia"})
    talk({"action": "finish", "name": "Test", "basic": {}})
    FAKE.current = name
    talk({"action": "reapply", "index": 0})
    assert FAKE.current == "Mi copia" and FAKE.preset("Mi copia").cfg["nozzle_temperature"].startswith("215"), FAKE.current

    # V7-5: una sesión sin origen (de antes de 0.2.6) pregunta el destino antes de escribir.
    finish = {"action": "finish", "name": "Test", "basic": {}}
    for msg in (finish, {"action": "check_saved"}, {"action": "back"}, {"action": "restore"}):
        FAKE.reset()
        if msg is finish:
            talk({"action": "start", "filament": name, "level": "custom", "tests": ["temp"]}, {"action": "reading", "value": 215, "overrides": {}})
        else:
            talk({"action": "start", "filament": name, "level": "standard"}, {"action": "reading", "value": 215, "overrides": {}})
        data = json.loads(own_session().read_text())
        data.pop("origin")
        own_session().write_text(json.dumps(data))
        FAKE.printer.cfg["printer_extruder_variant"] = high
        before = dict(FAKE.preset(name).cfg)
        FAKE.commits = []
        v, = talk(msg)
        assert v["screen"] == "target" and FAKE.commits == [] and FAKE.preset(name).cfg == before, (msg, v)
    FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive Standard"'
    talk({"action": "resume"})
    v, = talk({"action": "check_saved"})
    talk({**v["pending"], v["key"]: v["active"]})                   # confirmado: queda como origen
    assert json.loads(own_session().read_text())["origin"] == v["active"]
    FAKE.printer.cfg["printer_extruder_variant"] = high
    assert talk({"action": "check_saved"})[0]["error"] is True      # ya conocido: otra variante se rechaza
    talk({"action": "reset"})


def check_audit_r8():
    """Auditoría, revisión 8 (V8-1 a V8-4), con los pasos del informe y sus comprobaciones complementarias."""
    name, other = "Conjure PLA Silk @K1", "Generic PETG @K1"
    temp, initial, high = "nozzle_temperature", "nozzle_temperature_initial_layer", '"Direct Drive High Flow"'
    def hist():
        return Path(FAKE.storage, "history.json")
    def history(*values):
        FAKE.reset()
        for value in values:
            _orca_saves()                       # guardó al terminar la anterior
            talk({"action": "start", "level": "custom", "tests": ["temp"], "filament": name},
                 {"action": "reading", "value": value, "overrides": {}}, {"action": "finish", "name": f"Test {value}", "basic": {}})
        FAKE.printer.cfg["printer_extruder_variant"] = high
        FAKE.commits = []
    # V8-1: cancelar la transferencia no cambia el filamento activo; confirmar sí lo selecciona y escribe.
    history(210, 215)
    FAKE.current = other
    before = dict(FAKE.preset(other).cfg)
    q, = talk({"action": "reapply", "index": 0})
    assert q["screen"] == "target" and FAKE.current == other, (q, FAKE.current)
    talk({"action": "resume"})
    assert FAKE.current == other and FAKE.commits == [] and FAKE.preset(other).cfg == before
    q, = talk({"action": "reapply", "index": 0})
    assert talk({**q["pending"], q["key"]: q["active"]})[0]["screen"] == "done"
    assert FAKE.current == name and len(FAKE.commits) == 1 and FAKE.preset(name).cfg[temp] == "215,215", FAKE.commits
    # Un perfil que ya no existe: error, sin seleccionar ni escribir.
    history(215)
    data = json.loads(hist().read_text())
    data[0]["filament"] = "Borrado"
    hist().write_text(json.dumps(data))
    FAKE.current = other
    v, = talk({"action": "reapply", "index": 0})
    assert v.get("error") is True and "Borrado" in v["text"] and FAKE.current == other and FAKE.commits == [], v

    # V8-2: la confirmación aplica la entrada que se mostró, aunque cambie el orden del historial.
    history(210, 215)
    q, = talk({"action": "reapply", "index": 0})
    assert "215" in q["text"]
    hist().write_text(json.dumps(json.loads(hist().read_text())[::-1]))
    assert talk({**q["pending"], q["key"]: q["active"]})[0]["screen"] == "done"
    assert [(c[1][temp].split(",")[1], c[1][initial].split(",")[1]) for c in FAKE.commits] == [("215", "220")], FAKE.commits
    # Una inserción antes del primer clic: la página manda el id de la fila que se ve.
    history(210, 215)
    row = talk({"action": "reset"})[0]["history"][0]
    data = json.loads(hist().read_text())
    hist().write_text(json.dumps([{**data[1], "date": "2027-01-01"}, *data]))       # otra instancia guardó una nueva
    q, = talk({"action": "reapply", "index": 0, "id": row[4]})
    assert "215" in q["text"], q
    # La entrada desapareció entre la pregunta y la respuesta: no se escribe nada.
    hist().write_text(json.dumps([data[1]]))
    v, = talk({**q["pending"], q["key"]: q["active"]})
    assert v.get("error") is True and FAKE.commits == [], v
    # Dos entradas con el mismo nombre y distinto valor: cada id aplica la suya.
    history(215, 210)
    data = json.loads(hist().read_text())
    for e in data:
        e["name"] = "Igual"
    hist().write_text(json.dumps(data))
    FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive Standard"'
    rows = talk({"action": "reset"})[0]["history"]
    for row, value in zip(rows, ("210", "215")):
        FAKE.commits = []
        assert talk({"action": "reapply", "index": 1 - rows.index(row), "id": row[4]})[0]["screen"] == "done"
        assert FAKE.commits[0][1][temp].split(",")[0] == value, (value, FAKE.commits)

    # V8-3: una torre que empieza en la temperatura activa también iguala la otra columna; se deshace.
    host = sys.modules["orca"].host
    try:
        for variant, col in (('"Direct Drive Standard"', 0), (high, 1)):
            for action in ("reading", "restore"):
                for active, first in ((220, 235), (230, 235), (230, 230)):
                    FAKE.reset()
                    FAKE.printer.cfg["printer_extruder_variant"] = variant
                    cfg = FAKE.preset(name).cfg
                    def cols(a, b):
                        return ",".join((str(a), str(b))[::1 if col == 0 else -1])
                    cfg[temp], cfg[initial] = cols(active, 225), cols(active, first)
                    def tool(method, args):
                        if method == "calibration_generate_test":
                            assert args["start"] == 230
                            cfg[temp] = cfg[initial] = "230,230"
                        return {"status": "ok"}
                    host.tools = types.SimpleNamespace(call=tool)
                    talk({"action": "start", "level": "custom", "tests": ["temp"], "filament": name}, {"action": "launch"})
                    talk({"action": action, "value": 215, "overrides": {}})
                    a = 215 if action == "reading" else active
                    assert (cfg[temp], cfg[initial]) == (cols(a, 225), cols(a, first)), (variant, action, active, first, cfg[temp], cfg[initial])
    finally:
        del host.tools
    # Torre manual (sin el puente) que empieza en la activa: igual; y una edición a otro valor tras laminar se conserva.
    for edit in ("230", "228"):
        FAKE.reset()
        cfg = FAKE.preset(name).cfg
        cfg[temp] = "230,225"
        talk({"action": "start", "level": "custom", "tests": ["temp"], "filament": name})
        cfg[temp], cfg[initial] = f"230,{edit}", "230,230"       # la torre escribe las dos claves
        talk({"action": "reading", "value": 215, "overrides": {}})
        assert cfg[temp] == ("215,225" if edit == "230" else "215,228"), (edit, cfg[temp])

    # V8-4: Restaurar y Atrás conservan una edición posterior de la otra columna, igual o distinta de la activa.
    for action in ("back", "restore"):
        for edit, expected in (("215,215", "220,215"), ("215,240", "220,240"), (None, "220,225")):
            FAKE.reset()
            cfg = FAKE.preset(name).cfg
            talk({"action": "start", "level": "standard", "filament": name}, {"action": "reading", "value": 215, "overrides": {}})
            if edit:
                cfg[temp] = edit
            talk({"action": action})
            assert cfg[temp] == expected, (action, edit, cfg[temp])
    talk({"action": "reset"})


def check_audit_r9():
    """Auditoría, revisión 9 (V9-1 a V9-4), con los pasos del informe y sus controles complementarios."""
    name, temp, high = "Conjure PLA Silk @K1", "nozzle_temperature", '"Direct Drive High Flow"'
    send = lambda action, **kw: talk(dict(action=action, **kw))[0]
    begin = lambda *tests: send("start", level="custom", tests=list(tests), filament=name) and FAKE.preset(name).cfg
    # V9-1: una edición de la inactiva igual al inicio de la torre (230), sin torre, es del usuario; también después de registrar.
    for i in (0, 1):
        for edit in ("228", "230"):
            for action in ("reading", "restore", "after"):
                FAKE.reset()
                if i:
                    FAKE.printer.cfg["printer_extruder_variant"] = high
                cfg = begin("temp")
                if action == "after":
                    send("reading", value=215)
                parts = cfg[temp].split(",")
                parts[1 - i] = edit
                cfg[temp] = ",".join(parts)
                send("reading", value=215) if action == "reading" else send("restore")
                want = ["220", "225"]
                want[1 - i] = edit
                if action == "reading":
                    want[i] = "215"
                assert cfg[temp] == ",".join(want), (i, edit, action, cfg[temp])
    # V9-2: Restaurar solo toca lo que la sesión cambió; con una temperatura calibrada, esa sí vuelve.
    for tests, reading, want in ((("yolo",), False, "235,225"), (("temp", "yolo"), True, "220,225")):
        FAKE.reset()
        cfg = begin(*tests)
        if reading:
            send("reading", value=215)
        cfg[temp] = "235,225"
        FAKE.commits = []
        send("restore")
        assert cfg[temp] == want and (bool(FAKE.commits) == reading), (tests, cfg[temp], FAKE.commits)
    # V9-3 y V9-4: la exportación sigue la fila mostrada por su id y dice con qué equipo se calibró.
    FAKE.reset()
    for value in (210, 215):
        _orca_saves()                           # guardó al terminar la anterior
        begin("temp")
        send("reading", value=value)
        send("finish", name=f"Test {value}", basic={})
    row = send("reset")["history"][0]
    path = Path(FAKE.storage, "history.json")
    entries = json.loads(path.read_text())
    path.write_text(json.dumps(entries[::-1]))
    report = send("ai_report", history=0, id=row[4])["text"]
    assert "Lo que leí: 215 °C" in report, report
    FAKE.printer.name = "K1 Max"
    FAKE.printer.cfg.update(printer_model="Creality K1 Max", printer_extruder_variant=high)
    report = send("ai_report", history=0, id=row[4])["text"]
    assert "## Calibración hecha con\n- K1 · Direct Drive Standard" in report, report
    assert "## Equipo actual\n- Impresora: K1 Max" in report, report
    path.write_text(json.dumps([{k: v for k, v in entries[0].items() if k not in ("origin", "printer")}]))
    old = send("ai_report", history=0)["text"]
    assert "## Calibración hecha con\n- No se guardó" in old, old
    err = send("ai_report", history=0, id=row[4])                      # la fila ya no está: no se exporta otra
    assert err["error"] is True and "text" in err and "Lo que leí" not in err["text"], err

def check_audit_r10():
    """Auditoría, revisión 10 (V10-1 a V10-4), con los pasos del informe y sus controles complementarios."""
    name, temp, mvs, slow = "Conjure PLA Silk @K1", "nozzle_temperature", "filament_max_volumetric_speed", "slow_down_layer_time"
    send = lambda action, **kw: talk(dict(action=action, **kw))[0]
    begin = lambda *tests: send("start", level="custom", tests=list(tests), filament=name)
    host = sys.modules["orca"].host
    # V10-1: una prueba que se dejó con Atrás sigue contando para Restaurar: manual y generada, una y dos veces Atrás.
    for auto in (False, True):
        for backs in (0, 1, 2):
            FAKE.reset()
            cfg = FAKE.preset(name).cfg
            cfg.update({mvs: "12,16", slow: "8"})
            def tool(method, args):
                cfg.update({mvs: "200,200", slow: "0"})
                return {"status": "ok"}
            host.tools = types.SimpleNamespace(call=tool)
            begin("temp", "mvs")
            send("reading", value=215)
            _orca_saves()
            send("check_saved")
            send("launch") if auto else cfg.update({mvs: "200,200", slow: "0"})
            for _ in range(backs):
                send("back")
            send("restore")
            del host.tools
            assert (cfg[mvs], cfg[slow], cfg[temp]) == ("12,16", "8", "220,225"), (auto, backs, cfg[mvs], cfg[slow], cfg[temp])
    # Atrás y seguir: la prueba se relanza y se registra; Restaurar igual vuelve todo.
    FAKE.reset()
    cfg = FAKE.preset(name).cfg
    cfg.update({mvs: "12,16", slow: "8"})
    begin("temp", "mvs")
    send("reading", value=215)
    cfg.update({mvs: "200,200", slow: "0"})
    send("back")
    send("reading", value=215)
    send("restore")
    assert (cfg[mvs], cfg[slow], cfg[temp]) == ("12,16", "8", "220,225"), (cfg[mvs], cfg[slow], cfg[temp])
    # PA: sus ajustes auxiliares también vuelven tras Atrás (el patrón que pide el plugin: wipe y retracción a 0).
    FAKE.reset()
    cfg = FAKE.preset(name).cfg
    retract = "filament_retract_when_changing_layer"
    cfg.update({"filament_wipe": "1", retract: "1"})
    begin("temp", "pa")
    send("reading", value=215)
    cfg.update({"filament_wipe": "0", retract: "0"})
    send("back")
    send("restore")
    assert (cfg["filament_wipe"], cfg[retract]) == ("1", "1"), (cfg["filament_wipe"], cfg[retract])
    # V10-2: estar en el paso no es haber lanzado la prueba; con la torre de verdad, sí se deshace.
    for step in ("yolo", "temp"):
        FAKE.reset()
        cfg = FAKE.preset(name).cfg
        begin(step)
        cfg[temp] = "235,225"
        FAKE.commits = []
        send("restore")
        assert cfg[temp] == "235,225" and not FAKE.commits, (step, cfg[temp], FAKE.commits)
    FAKE.reset()
    cfg = FAKE.preset(name).cfg
    begin("temp")
    cfg.update({temp: "230,230", "nozzle_temperature_initial_layer": "230,230"})   # la torre escribe las dos claves
    send("restore")
    assert cfg[temp] == "220,225", cfg[temp]
    # V10-3: una edición de la otra variante después de registrar 230 se conserva, en las dos direcciones.
    for i in (0, 1):
        for active in (215, 230):
            for action in ("back", "restore"):
                FAKE.reset()
                if i:
                    FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'
                cfg = FAKE.preset(name).cfg
                send("start", level="standard", filament=name)
                send("reading", value=active)
                parts = cfg[temp].split(",")
                parts[1 - i] = "230"
                cfg[temp] = ",".join(parts)
                send(action)
                want = ["220", "225"]
                want[1 - i] = "230"
                assert cfg[temp] == ",".join(want), (i, active, action, cfg[temp])
    # V10-4: el tipo de extrusor de la calibración va en su origen; el de ahora, en Equipo actual.
    for previous in (False, True):
        for current in (False, True):
            FAKE.reset()
            FAKE.preset(name).cfg["filament_extruder_variant"] = '"Direct Drive Standard";"Bowden"'
            FAKE.printer.cfg["printer_extruder_variant"] = '"Bowden"' if previous else '"Direct Drive Standard"'
            FAKE.extruder = "Bowden" if previous else "Direct Drive"
            begin("temp")
            send("reading", value=215)
            send("finish", name="Test", basic={})
            FAKE.extruder = "Bowden" if current else "Direct Drive"
            FAKE.printer.cfg["printer_extruder_variant"] = '"Bowden"' if current else '"Direct Drive Standard"'
            text = send("ai_report", history=0)["text"]
            origin = text.split("## Calibración hecha con\n")[1].split("\n")[0]
            now = next(x for x in text.splitlines() if x.startswith("- Extrusor:"))
            assert origin.endswith(" · Bowden" if previous else " · Directo"), origin
            assert now.startswith("- Extrusor: " + ("Bowden" if current else "Directo")), now
    FAKE.extruder = ValueError("sin extruder_type")          # Orca no da el tipo: no se infiere de la calibración
    FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive Standard"'
    text = send("ai_report", history=0)["text"]
    assert "- Extrusor: Direct Drive Standard\n" in text.split("## Equipo actual")[1], text


def check_audit_r11():
    """Auditoría, revisión 11 (V11-1 a V11-4). Las pruebas escriben lo que hace Orca 2.5.4 (Plater.cpp):
    MVS max(columna 0, 200) en todas y tiempo de capa 0; patrón de PA retracción al cambiar de capa y wipe a 0;
    torre de PA tiempo de capa 1."""
    name, temp, mvs, slow = "Conjure PLA Silk @K1", "nozzle_temperature", "filament_max_volumetric_speed", "slow_down_layer_time"
    wipe, retract = "filament_wipe", "filament_retract_when_changing_layer"
    send = lambda action, **kw: talk(dict(action=action, **kw))[0]
    def begin(*tests, high=False):
        FAKE.reset()
        if high:
            FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'
        cfg = FAKE.preset(name).cfg
        cfg.update({mvs: "12,16", slow: "8", wipe: "1,1", retract: "1,1"})
        send("start", level="custom", tests=list(tests), filament=name)
        return cfg
    aux = lambda cfg: (cfg[mvs], cfg[slow], cfg[wipe], cfg[retract])
    clean = ("12,16", "8", "1,1", "1,1")
    orca_test = {"mvs": {mvs: "200,200", slow: "0"}, "pa": {wipe: "0,0", retract: "0,0"}}   # PA: el patrón que pide el plugin
    # V11-1: Atrás deshace la prueba que se deja, antes de pedir guardar; con y sin guardar, en las dos variantes.
    for high in (False, True):
        for test, writes in orca_test.items():
            for confirm in (False, True):
                cfg = begin("temp", test.split("_")[0], high=high)
                send("reading", value=215)
                _orca_saves()
                send("check_saved")
                cfg.update(writes)
                screen = send("back")
                if confirm:
                    assert screen.get("save") and aux(cfg) == clean, (high, test, aux(cfg))
                    _orca_saves()
                    send("check_saved")
                send("restore")
                assert aux(cfg) == clean and cfg[temp] == "220,225", (high, test, confirm, aux(cfg), cfg[temp])
    # Restaurar con la prueba pendiente también la deshace, aunque la columna 0 pase de 200.
    FAKE.reset()
    cfg = FAKE.preset(name).cfg
    cfg.update({mvs: "250,16", slow: "8"})
    send("start", level="custom", tests=["mvs"], filament=name)
    cfg.update({mvs: "250,250", slow: "0"})
    send("restore")
    assert (cfg[mvs], cfg[slow]) == ("250,16", "8"), aux(cfg)
    # V11-2: con el paso visible y sin prueba, una edición tuya no se toca en ningún paso.
    for step in ("temp", "yolo", "mvs", "pa"):
        cfg = begin(step)
        cfg.update({temp: "235,225", mvs: "14,16", slow: "6"})
        before = dict(cfg)
        FAKE.commits = []
        send("restore")
        assert cfg == before and not FAKE.commits, (step, FAKE.commits)
    # V11-3: con otro filamento seleccionado, el informe de la sesión no lleva sus valores.
    for current in (None, "Generic PETG @K1", "variante"):          # mismo nombre con otra variante: tampoco
        begin("temp")
        send("reading", value=215)
        if current == "variante":
            FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'
        elif current:
            FAKE.current = current
        text = send("ai_report")["text"]
        assert "215 °C" in text and "240 °C" not in text and ("## " + I18N["es"]["ai_live"] in text) != bool(current), text
    # V11-4: el tipo de extrusor solo con un dato reconocido.
    for kind, want in (("Bowden", "Bowden"), ("Direct Drive", "Directo"), (None, None), ("", None), ("  ", None),
                       ("Otro", None), (ValueError("sin dato"), None)):
        begin("temp")
        send("reading", value=215)
        send("finish", name="Test", basic={})
        FAKE.extruder = kind
        FAKE.preset(name).cfg["filament_extruder_variant"] = "Single"
        FAKE.printer.cfg["printer_extruder_variant"] = "Standard"
        text = send("ai_report", history=0)["text"].split("## Equipo actual")[-1]
        line = next((x for x in text.splitlines() if x.startswith("- Extrusor:")), "")
        assert (line.startswith("- Extrusor: " + want) if want else
                not line.startswith(("- Extrusor: Directo", "- Extrusor: Bowden"))), (kind, line)


def check_audit_r13():
    """Auditoría de cierre C1 (revisión 13): C1-01 a C1-09, con los casos de sus tablas."""
    name, flow = "Conjure PLA Silk @K1", "filament_flow_ratio"
    m, w, r, sl = "filament_max_volumetric_speed", "filament_wipe", "filament_retract_when_changing_layer", "slow_down_layer_time"
    n, i0 = "nozzle_temperature", "nozzle_temperature_initial_layer"
    orig = {m: "12,16", w: "1,1", r: "1,1", sl: "8", n: "220,225", i0: "220,225"}
    orca_test = {"temp": {n: "230,230", i0: "230,230"}, "mvs": {m: "200,200", sl: "0"}, "pa": {w: "0,0", r: "0,0"}}
    edit_value = {n: "235", m: "14", w: "1"}
    send = lambda action, **kw: talk(dict(action=action, **kw))[0]
    def start(step, hi, steps=None):
        FAKE.reset()
        if hi:
            FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'
        cfg = FAKE.preset(name).cfg
        cfg.update(orig)
        send("start", level="custom", tests=steps or [step], filament=name)
        return cfg
    # C1-01: la prueba corrió y luego editaste la activa: lo de la prueba en la otra se deshace, tu edición queda.
    for step, writes in orca_test.items():
        key = next(iter(writes))
        for hi in (0, 1):
            for action in ("restore", "reading", "back"):
                if action == "back" and step == "temp":
                    continue
                cfg = start(step, hi, None if action != "back" else ["temp", step])
                if action == "back":
                    send("reading", value=215)
                    _orca_saves()
                    send("check_saved")
                cfg.update(writes)
                cols = cfg[key].split(",")
                cols[hi] = edit_value[key]
                cfg[key] = ",".join(cols)
                want = {**orig}
                want[key] = ",".join(edit_value[key] if c == hi else orig[key].split(",")[c] for c in (0, 1))
                if action == "reading":
                    reading = {"temp": 215, "mvs": 10, "pa": 0.04}[step]
                    send("reading", value=reading, **({"extra": {"picks": [reading]}} if step == "pa" else {}))
                    for k in ((n, i0) if step == "temp" else (m,) if step == "mvs" else ()):   # la lectura manda en la activa
                        cols = want[k].split(",")
                        cols[hi] = "215" if step == "temp" else ("5.8" if hi else "6")
                        want[k] = ",".join(cols)
                else:
                    send(action)
                if action == "back":
                    send("restore")
                got = {k: cfg[k] for k in orig}
                assert got == want, (step, hi, action, {k: (got[k], want[k]) for k in orig if got[k] != want[k]})
    # C1-03 y C1-04: sin prueba, una edición que coincide en parte con la prueba, u otra cantidad de columnas, queda.
    for step in ("temp", "yolo", "mvs", "pa"):
        for hi in (0, 1):
            for key, value in ((sl, "6,7"), (sl, "0"), (sl, "1"), (n, "230,225"), (w, "0,1"), (w, "1,0"), (m, "200,16")):
                if step == "pa" and value == "1":
                    continue            # lo único que escribe la torre de PA: no se distingue de ella (ponytail en ORCA_TEST_VALUES)
                cfg = start(step, hi)
                cfg[key] = value
                before = dict(cfg)
                FAKE.commits = []
                send("restore")
                assert cfg == before and not FAKE.commits, (step, hi, key, value, FAKE.commits)
    # La longitud la cambió la prueba (MVS deja el tiempo de capa en una columna): se restaura.
    FAKE.reset()
    cfg = FAKE.preset(name).cfg
    cfg.update({**orig, sl: "8,8"})
    send("start", level="custom", tests=["mvs"], filament=name)
    cfg.update({m: "200,200", sl: "0"})
    send("restore")
    assert (cfg[m], cfg[sl]) == ("12,16", "8,8"), (cfg[m], cfg[sl])
    # C1-02: 2 + 8.6 x 0.5 = 6.3; x 1 x 0.85 / 0.90 = 5.95 exacto: 6.0 en vista previa y escritura.
    FAKE.reset()
    cfg = FAKE.preset(name).cfg
    cfg[flow] = "0.90,1"
    FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'
    send("start", level="custom", tests=["mvs"], filament=name)
    preview = send("preview", value=8.6)
    send("reading", value=8.6)
    assert Decimal(preview["fields"][0][2]) == 6 and Decimal(cfg[m].split(",")[-1]) == 6, (preview, cfg[m])
    # C1-05: el informe de la sesión no afirma Directo sin conocer el tipo.
    for kind in ("Bowden", "Direct Drive", None, "", "Otro", ValueError("sin dato")):
        FAKE.reset()
        FAKE.extruder = kind
        FAKE.preset(FAKE.current).cfg["filament_extruder_variant"] = "Single"
        FAKE.printer.cfg["printer_extruder_variant"] = "Standard"
        send("start", level="custom", tests=["temp"], filament=FAKE.current)
        send("reading", value=215)
        line = next((x for x in send("ai_report")["text"].splitlines() if x.startswith("- Extrusor:")), "")
        assert ("Directo" in line) == (kind == "Direct Drive") and ("Bowden" in line) == (kind == "Bowden"), (kind, line)
    # C1-06 a C1-08: datos de la página que no son del paso, dudas fuera de la fina y marcas repetidas.
    for step, extra, key, allowed in (("pa", {"picks": [0, .005, .005]}, "pressure_advance", ".0025"),
                                      ("pa", {"picks": [.04], "doubt": "same"}, "pressure_advance", ".04"),
                                      ("flow", {"picks": [0, 5], "doubt": "same"}, flow, "1.05"),
                                      ("temp", {"picks": [217]}, n, None),
                                      ("mvs", {"step": 3}, m, "2.8")):
        FAKE.reset()
        FAKE.preset(name).cfg[flow] = "0.90,1"
        FAKE.printer.cfg["printer_extruder_variant"] = '"Direct Drive High Flow"'
        send("start", level="custom", tests=[step], filament=name)
        FAKE.commits = []
        send("reading", value={"temp": 217, "mvs": 2}.get(step, 0), extra=extra)
        assert not FAKE.commits or (allowed and Decimal(FAKE.commits[-1][1][key].split(",")[-1]) == Decimal(allowed)), (step, extra, FAKE.commits)
    # Las dudas legítimas de la fina y las marcas contiguas siguen valiendo.
    FAKE.reset()
    send("start", level="custom", tests=["pa"], filament=name)
    send("reading", value=0, extra={"picks": [0.02, 0.025]})
    assert FAKE.preset(name).cfg["pressure_advance"].split(",")[0] == "0.0225", FAKE.preset(name).cfg["pressure_advance"]
    # C1-09: la misma lectura entregada dos veces, sin guardar entre medias, se registra una vez.
    FAKE.reset()
    send("start", level="custom", tests=["flow"], filament=name)
    FAKE.commits = []
    first = send("reading", value=0, extra={"picks": [0]}, overrides={})
    again = send("reading", value=0, extra={"picks": [0]}, overrides={})
    assert len(FAKE.commits) == 1 and again["title"] == first["title"] == I18N["es"]["name_flow_pass2"] and again.get("save"), (FAKE.commits, again)


def check_audit_r14():
    """Revisión 14: la prueba corrió y luego editaste una de sus claves, cualquiera, con una o dos variantes.
    Lo demás que puso la prueba se deshace y tu edición queda."""
    name = "Conjure PLA Silk @K1"
    m, w, r, sl = "filament_max_volumetric_speed", "filament_wipe", "filament_retract_when_changing_layer", "slow_down_layer_time"
    n, i0 = "nozzle_temperature", "nozzle_temperature_initial_layer"
    orig = {m: ["12", "16"], w: ["1", "1"], r: ["1", "1"], sl: ["8"], n: ["220", "225"], i0: ["220", "225"]}
    orca_test = {"temp": {n: "230", i0: "230"}, "mvs": {m: "200", sl: "0"}}
    edit_value = {n: "215", i0: "235", m: "10", sl: "6"}
    send = lambda action, **kw: talk(dict(action=action, **kw))[0]
    for cols, step, action in itertools.product((1, 2), orca_test, ("restore", "back", "reading")):
        for edit in orca_test[step]:
            if (step, action) == ("temp", "back"):      # la temperatura siempre va primero: no hay Atrás
                continue
            FAKE.reset()
            cfg = FAKE.preset(name).cfg
            if cols == 1:
                cfg["filament_extruder_variant"] = "Single"
                FAKE.printer.cfg["printer_extruder_variant"] = "Standard"
            want = {k: v[:cols] for k, v in orig.items()}
            cfg.update({k: ",".join(v) for k, v in want.items()})
            send("start", level="custom", tests=["temp", step] if action == "back" else [step], filament=name)
            if action == "back":
                send("reading", value=215)
                _orca_saves()
                send("check_saved")
            for k, v in orca_test[step].items():
                put = [v] * len(want[k])
                if k == edit:
                    put[0] = want[k][0] = edit_value[k]
                cfg[k] = ",".join(put)
            send(action, **({"value": {"temp": 215, "mvs": 10}[step]} if action == "reading" else {}))
            if action == "back":
                send("restore")
            if action == "reading":         # la lectura manda en la columna activa de lo calibrado
                for k in {"temp": (n, i0), "mvs": (m,)}[step]:
                    want[k][0] = {"temp": "215", "mvs": "6"}[step]
            got = {k: cfg[k] for k in want}
            assert got == {k: ",".join(v) for k, v in want.items()}, (cols, step, action, edit, got, want)
    # La torre de PA solo escribe el tiempo de capa: Restaurar lo devuelve.
    FAKE.reset()
    cfg = FAKE.preset(name).cfg
    cfg[sl] = "8"
    send("start", level="custom", tests=["pa"], filament=name)
    cfg[sl] = "1"
    send("restore")
    assert cfg[sl] == "8", cfg[sl]
    # «Lo guardé» no pisa un ajuste que la sesión no escribió.
    FAKE.reset()
    cfg = FAKE.preset(name).cfg
    cfg[m] = "12,16"
    send("start", level="custom", tests=["temp", "mvs"], filament=name)
    send("reading", value=215)
    cfg[m] = "14,16"
    _orca_saves()
    FAKE.commits = []
    send("check_saved")
    assert cfg[m] == "14,16" and not FAKE.commits, FAKE.commits
    # Tras Atrás, la misma lectura no es una entrega repetida: se registra otra vez.
    FAKE.reset()
    cfg = FAKE.preset(name).cfg
    send("start", level="custom", tests=["temp", "mvs"], filament=name)
    send("reading", value=215)
    send("back")
    send("reading", value=215)
    assert cfg[n].split(",")[0] == "215", cfg[n]


def check_audit_r15():
    """Revisión 15: lo que escribió una prueba lanzada por el plugin se sabe (V15-1); mensajes anómalos (V15-2 a V15-4)."""
    name, flow = "Conjure PLA Silk @K1", "filament_flow_ratio"
    m, w, r, sl = "filament_max_volumetric_speed", "filament_wipe", "filament_retract_when_changing_layer", "slow_down_layer_time"
    n, i0 = "nozzle_temperature", "nozzle_temperature_initial_layer"
    orig = {m: ["12", "16"], w: ["1", "1"], r: ["1", "1"], sl: ["8"], n: ["220", "225"], i0: ["220", "225"]}
    orca_test = {"temp": {n: "230", i0: "230"}, "mvs": {m: "200", sl: "0"}, "pa": {w: "0", r: "0"}}
    result = {"temp": (215, {n: "215", i0: "215"}), "mvs": (10, {m: "6"}), "pa": (0.04, {})}
    host = sys.modules["orca"].host
    send = lambda action, **kw: talk(dict(action=action, **kw))[0]
    def start(cols, *tests):
        FAKE.reset()
        cfg = FAKE.preset(name).cfg
        if cols == 1:
            cfg["filament_extruder_variant"] = "Single"
            FAKE.printer.cfg["printer_extruder_variant"] = "Standard"
        cfg.update({k: ",".join(v[:cols]) for k, v in orig.items()})
        send("start", level="custom", tests=list(tests), filament=name)
        return cfg
    def tool(step, cfg, fails=None):
        def call(method, args):
            if method == fails:
                raise RuntimeError("busy")
            if method == "calibration_generate_test":
                cfg.update({k: ",".join([v] * len(cfg[k].split(","))) for k, v in orca_test[step].items()})
            return {"status": "ok"}
        return types.SimpleNamespace(call=call)
    try:
        # V15-1: devolver una clave a su valor no esconde las otras. Con plate_slice fallido la prueba ya escribió.
        for cols, step, action, resume, fails in itertools.product((1, 2), orca_test, ("restore", "back", "reading"), (0, 1),
                                                                   (None, "plate_slice")):
            for undone in orca_test[step]:
                if (step, action) == ("temp", "back"):
                    continue
                cfg = start(cols, *(["temp", step] if action == "back" else [step]))
                if action == "back":
                    send("reading", value=215)
                    _orca_saves()
                    send("check_saved")
                host.tools = tool(step, cfg, fails)
                send("launch")
                del host.tools
                assert all(set(cfg[k].split(",")) == {v} for k, v in orca_test[step].items()), (step, cfg)
                want = {k: v[:cols] for k, v in orig.items()}
                cfg[undone] = ",".join(want[undone])
                if resume:
                    send("resume")
                value, calibrated = result[step]
                send(action, **({"value": value, **({"extra": {"picks": [value]}} if step == "pa" else {})}
                                if action == "reading" else {}))
                if action == "back":
                    send("restore")
                if action == "reading":
                    want.update({k: [v, *want[k][1:]] for k, v in calibrated.items()})
                got = {k: cfg[k] for k in want}
                assert got == {k: ",".join(v) for k, v in want.items()}, (cols, step, action, resume, fails, undone, got)
        # Sin escrituras del plugin, el mismo estado final es una edición del usuario: queda.
        for launch in (False, True):
            cfg = start(1, "mvs")
            if launch:
                host.tools = tool("mvs", cfg, "calibration_generate_test")
                send("launch")
                del host.tools
            cfg[sl] = "0"
            FAKE.commits = []
            send("restore")
            assert cfg[sl] == "0" and not FAKE.commits, (launch, FAKE.commits)
        # Lo que escribió la prueba caduca al dejar el paso, registrado o con Atrás: después, el mismo valor es tuyo.
        for leave in ("reading", "back"):
            cfg = start(2, *(("temp", "mvs") if leave == "reading" else ("temp", "mvs", "pa")))
            if leave == "back":
                send("reading", value=215)
                _orca_saves()
                send("check_saved")
            step, key, value = ("temp", n, "230") if leave == "reading" else ("mvs", m, "200")
            host.tools = tool(step, cfg)
            send("launch")
            del host.tools
            send(leave, value=215)
            cfg[key] = cfg[key].split(",")[0] + "," + value
            send("restore")
            assert cfg[key].split(",")[1] == value, (leave, cfg[key])
    finally:
        if hasattr(host, "tools"):
            del host.tools
    msg_error = I18N["es"]["err_message"]
    # V15-2: una selección que no es una lista se rechaza; no pasa por lectura suelta.
    for step, value in (("pa", .003), ("flow", 2)):
        for picks in (None, 0, "0", {"0": 1}):
            cfg = start(1, step)
            cfg[flow] = "1"
            send("start", level="custom", tests=[step], filament=name)
            FAKE.commits, before = [], dict(cfg)
            assert send("preview", value=value, extra={"picks": picks})["fields"] == [], (step, picks)
            z = send("reading", value=value, extra={"picks": picks})
            assert z["screen"] == "step" and msg_error in z["notice"] and cfg == before and not FAKE.commits, (step, picks, z)
    # V15-3 y V15-4: (marcados en la gruesa, fina, respuesta) -> pantalla y flujo.
    for coarse, fine, answer, screen, want in (([0], -6, None, "doubt", "1"), ([0, 0], -6, None, "doubt", "1"),
                                               ([0], -6, "xyz", "step", "1"),
                                               ([0], -2, "same", "summary", "0.98"), ([0], -2, "unsure", "summary", "0.98"),
                                               ([0, -5], -6, "same", "summary", "0.94"),
                                               ([0], -6, "same", "summary", "0.97"), ([0], -6, "unsure", "summary", "0.97"),
                                               ([0], -6, "clear", "summary", "0.94")):
        FAKE.reset()
        cfg = FAKE.preset(name).cfg
        cfg[flow] = "1"
        send("start", level="custom", tests=["flow"], filament=name)
        send("reading", value=0, extra={"picks": coarse})
        _orca_saves()
        send("check_saved")
        FAKE.commits = []
        z = send("reading", value=fine, extra={"picks": [fine], **({"doubt": answer} if answer else {})})
        case = (coarse, fine, answer, z["screen"], cfg[flow])
        assert (z["screen"], cfg[flow], len(FAKE.commits)) == (screen, want, int(screen == "summary")), case
        if screen == "step":
            assert msg_error in z["notice"], z["notice"]
        if screen == "summary":         # solo la duda que tocaba preguntar deja el valor como aproximado
            assert (I18N["es"]["approx"] in z["rows"][0][2]) == (want == "0.97"), (case, z["rows"])
            assert (I18N["es"]["doubt_yolo"] in z["notice"]) == (want == "0.97" and answer == "unsure"), (case, z["notice"])


def check_audit_r16():
    """Revisión 16: solo es de la prueba lo que cambió al lanzarla (V16-1); un booleano no es un número (V16-2)."""
    name, flow = "Conjure PLA Silk @K1", "filament_flow_ratio"
    m, w, r, sl = "filament_max_volumetric_speed", "filament_wipe", "filament_retract_when_changing_layer", "slow_down_layer_time"
    orig = {m: ["12", "16"], w: ["1", "1"], r: ["1", "1"], sl: ["8"]}
    orca_test = {"mvs": {m: "200", sl: "0"}, "pa": {w: "0", r: "0"}}
    host = sys.modules["orca"].host
    send = lambda action, **kw: talk(dict(action=action, **kw))[0]
    def start(cols, step):
        FAKE.reset()
        cfg = FAKE.preset(name).cfg
        if cols == 1:
            cfg["filament_extruder_variant"] = "Single"
            FAKE.printer.cfg["printer_extruder_variant"] = "Standard"
        cfg.update({flow: ",".join(["1"] * cols), **{k: ",".join(v[:cols]) for k, v in orig.items()}})
        send("start", level="custom", tests=[step], filament=name)
        FAKE.commits = []
        return cfg
    def write(cfg, step, keys=None):
        cfg.update({k: ",".join([v] * len(cfg[k].split(","))) for k, v in orca_test[step].items() if k in (keys or orca_test[step])})
    def launch(cfg, step, fails=None):
        def call(method, args):
            if method == fails:
                raise RuntimeError("busy")
            if method == "calibration_generate_test":
                write(cfg, step)
            return {"status": "ok"}
        host.tools = types.SimpleNamespace(call=call)
        try:
            z = send("launch")
            if z["screen"] == "drift":
                send(**dict(z["pending"], drift="current"))
        finally:
            del host.tools
    for cols, step, resume in itertools.product((1, 2), orca_test, (0, 1)):
        for back in orca_test[step]:
            other = next(k for k in orca_test[step] if k != back)
            def restored(cfg):
                cfg[back] = ",".join(orig[back][:cols])
                if resume:
                    send("resume")
                FAKE.commits = []
                send("restore")
                return cfg[back], cfg[other]
            kept, clean = (",".join(orig[back][:cols]), ",".join([orca_test[step][other]] * len(orig[other][:cols]))), \
                          tuple(",".join(orig[k][:cols]) for k in (back, other))
            case = (cols, step, resume, back)
            # Lo que ya estaba así antes de un lanzamiento que no escribió es tuyo.
            cfg = start(cols, step)
            write(cfg, step)
            launch(cfg, step, "calibration_generate_test")
            assert restored(cfg) == kept and not FAKE.commits, (case, FAKE.commits)
            # Un reintento fallido no borra lo que se vio en el lanzamiento anterior.
            for retry in ("calibration_generate_test", "plate_slice"):
                cfg = start(cols, step)
                launch(cfg, step)
                launch(cfg, step, retry)
                assert restored(cfg) == clean, (case, retry)
            # Y tras uno que no escribió, el reintento que sí escribe cuenta.
            cfg = start(cols, step)
            launch(cfg, step, "calibration_generate_test")
            launch(cfg, step, "plate_slice")
            assert restored(cfg) == clean, case
            # Una clave que ya tenías con el valor de la prueba: el lanzamiento solo cambió la otra.
            cfg = start(cols, step)
            write(cfg, step, [other])
            launch(cfg, step)
            assert restored(cfg) == kept and not FAKE.commits, (case, FAKE.commits)
    # V16-2: ni en los marcados ni en los demás datos numéricos; el aviso es legible.
    msg_error = I18N["es"]["err_message"]
    for step, value, extra in (("flow", 0, {"picks": [False, 5]}), ("flow", 0, {"picks": [0, False]}), ("pa", 0, {"picks": [False, .005]}),
                               ("flow", 0, {"picks": [None, 5]}), ("flow", 0, {"picks": ["0"]}), ("pa", 0, {"picks": [[0]]}),
                               ("flow", False, {}), ("shrink", 0, {"model": 1, "real": True})):
        cfg = start(1, "flow" if step == "shrink" else step)
        if step == "shrink":
            send("start", level="problem", symptoms=["size"], filament=name)
            FAKE.commits = []
        before = dict(cfg)
        z = send("preview", value=value, extra=extra)
        assert z["screen"] == "preview" and z["fields"] == [], (step, value, extra, z)
        z = send("reading", value=value, extra=extra)
        assert z["screen"] == "step" and msg_error in z["notice"] and not z.get("save"), (step, value, extra, z)
        assert cfg == before and not FAKE.commits, (step, value, extra, FAKE.commits)
    cfg = start(1, "flow")
    z = send("reading", value=0, extra={"picks": [0]}, overrides={flow: True})
    assert msg_error in z["notice"] and not FAKE.commits, (z, FAKE.commits)
    # El cero numérico sigue valiendo.
    for step, picks, want in (("flow", [0, 5], "1.05"), ("flow", [0.0], "1")):
        cfg = start(1, step)
        assert send("preview", value=0, extra={"picks": picks})["fields"], (step, picks)
        send("reading", value=0, extra={"picks": picks})
        assert cfg[flow] == want, (step, picks, cfg[flow])


def check_audit_r17():
    """Revisión 17: la evidencia del lanzamiento es por columna: la que ya tenías con el valor de la prueba se queda (V17-1)."""
    name = "Conjure PLA Silk @K1"
    m, w, r, sl = "filament_max_volumetric_speed", "filament_wipe", "filament_retract_when_changing_layer", "slow_down_layer_time"
    n, i0 = "nozzle_temperature", "nozzle_temperature_initial_layer"
    orig = {m: "12,16", w: "1,1", r: "1,1", sl: "8", n: "220,225", i0: "220,225", "filament_flow_ratio": "1,1"}
    orca_test = {"temp": {n: "230,230", i0: "230,230"}, "mvs": {m: "200,200", sl: "0"}, "pa": {w: "0,0", r: "0,0"}}
    host = sys.modules["orca"].host
    send = lambda action, **kw: talk(dict(action=action, **kw))[0]
    def start(step, edit=None):
        FAKE.reset()
        cfg = FAKE.preset(name).cfg
        cfg.update(orig)
        send("start", level="custom", tests=[step], filament=name)
        cfg.update(edit or {})
        return cfg
    def launch(cfg, step, fails=None, drift="session"):
        def call(method, args):
            if method == fails:
                raise RuntimeError("busy")
            if method == "calibration_generate_test":
                cfg.update(orca_test[step])
            return {"status": "ok"}
        host.tools = types.SimpleNamespace(call=call)
        try:
            z = send("launch")
            if z["screen"] == "drift":
                send(**dict(z["pending"], drift=drift))
        finally:
            del host.tools
    gen, cut = "calibration_generate_test", "plate_slice"
    # Editas solo una clave antes de lanzar: se queda, devuelvas o no la otra a mano y con cualquier reintento.
    for step, edit in (("pa", {w: "0,1"}), ("pa", {w: "1,0"}), ("pa", {w: "0,0"}), ("pa", {r: "0,1"}), ("pa", {r: "1,0"}),
                       ("mvs", {m: "12,200"}), ("mvs", {sl: "0"}), ("temp", {n: "220,230"}), ("temp", {i0: "220,230"})):
        other = next(k for k in orca_test[step] if k not in edit)
        for undone, resume, fails, action in itertools.product((0, 1), (0, 1), ([None], [cut], [gen, None], [None, gen], [None, None]),
                                                               ("restore", "reading")):
            if action == "reading" and step != "pa":
                continue
            cfg = start(step, edit)
            for f in fails:
                launch(cfg, step, f)
            # Un reintento sin generar puede dejar el límite o la temperatura de la sesión, repuestos al preguntar.
            assert fails[-1] == gen or {k: cfg[k] for k in orca_test[step]} == orca_test[step], (step, edit, cfg)
            if undone:
                cfg[other] = orig[other]
            if resume:
                send("resume")
            send(action, **({"value": .04, "extra": {"picks": [.04]}} if action == "reading" else {}))
            got = {k: cfg[k] for k in orca_test[step]}
            assert got == {other: orig[other], **edit}, (step, edit, undone, resume, fails, action, got)
    # Tiempo de capa por variante que dejaste en un solo 0 antes de lanzar; si lo pone la prueba, vuelve el original.
    for edit, want in (("0", "0"), ("8,9", "8,9"), ("0,9", "8,9")):
        cfg = start("mvs")
        cfg[sl] = "8,9"
        send("start", level="custom", tests=["mvs"], filament=name)
        cfg[sl] = edit
        launch(cfg, "mvs")
        launch(cfg, "mvs", cut)
        send("restore")
        assert (cfg[m], cfg[sl]) == (orig[m], want), (edit, cfg[m], cfg[sl])
    # Patrón lanzado desde el menú de Orca y un intento del plugin que no escribe: se sigue deduciendo.
    cfg = start("pa")
    cfg.update(orca_test["pa"])
    launch(cfg, "pa", gen)
    send("restore")
    assert (cfg[w], cfg[r]) == ("1,1", "1,1"), (cfg[w], cfg[r])
    # Lo que ya tenías caduca al registrar: en el paso siguiente, la torre de PA (tiempo 1) se deshace.
    cfg = start("mvs")
    send("start", level="custom", tests=["mvs", "pa"], filament=name)
    cfg[sl] = "0"
    launch(cfg, "mvs")
    send("reading", value=10)
    assert cfg[sl] == "0", cfg[sl]
    _orca_saves()
    send("check_saved")
    cfg[sl] = "1"
    send("restore")
    assert cfg[sl] == "8", cfg[sl]
    # La columna que cambiaste entre dos lanzamientos ya es de la prueba.
    cfg = start("pa", {w: "0,1"})
    launch(cfg, "pa")
    cfg[w] = "1,1"
    launch(cfg, "pa")
    cfg[r] = "1,1"
    send("restore")
    assert (cfg[w], cfg[r]) == ("1,1", "1,1"), cfg[w]
    # Prueba lanzada desde el menú de Orca y después con el plugin, que repone el límite de la sesión: el tiempo de capa
    # sigue siendo de la prueba, genere o no.
    for fails in (None, gen, cut):
        cfg = start("mvs")
        cfg.update(orca_test["mvs"])
        launch(cfg, "mvs", fails)
        send("restore")
        assert (cfg[m], cfg[sl]) == (orig[m], orig[sl]), (fails, cfg[m], cfg[sl])


def check_benchy():
    """Modo Benchy: de las partes que salieron mal a las pruebas; no escribe nada."""
    src = fc.benchy_source
    assert src("Creality K1 Max")[0] == "Creality Cloud" and src("bambu lab X1 Carbon")[0] == "MakerWorld"
    assert src("Prusa MK4")[0] == "Printables" and src("Anycubic Kobra 3")[0] == "Makeronline"
    assert src("ELEGOO Centauri Carbon")[0] == "Nexprint"
    assert src("Qidi X-Plus 3") == src("") == src(None) == fc.BENCHY_OFFICIAL
    assert fc.benchy_result([]) == ([], [])
    assert fc.benchy_result(["hull", "chimney"]) == (["temp", "flow_yolo", "retraction"], ["chimney", "hull"])
    assert fc.benchy_result(["base"]) == ([], ["base"])
    assert fc.benchy_result(["bridge", "layers"]) == (["temp"], ["layers", "bridge"])     # sin repetir
    assert rejects(fc.benchy_result, ["mast"])
    assert fc.benchy_result([p for p, _ in fc.BENCHY])[1] == [p for p, _ in fc.BENCHY]     # todas mal
    for lang in I18N.values():                                                         # cada parte, sus tres textos
        for part, _ in fc.BENCHY:
            assert all(lang.get(f"benchy_{part}_{k}") for k in ("name", "look", "ok", "fix")), part

    es = I18N["es"]
    FAKE.reset()
    view, = talk({"action": "benchy", "filament": "Generic PETG @K1"})
    assert view["screen"] == "benchy" and view["filament"] == "Generic PETG @K1"
    assert view["sources"] == [list(src("Creality K1"))]                               # la impresora del fake
    assert [p[0] for p in view["parts"]] == [p for p, _ in fc.BENCHY]
    FAKE.printer.cfg["printer_model"] = "Bambu Lab P1S"
    assert talk({"action": "benchy"})[0]["sources"] == [list(src("Bambu Lab")), list(fc.BENCHY_OFFICIAL)]
    FAKE.commits = []
    res, = talk({"action": "benchy_done", "failed": ["hull", "base"], "filament": "Generic PETG @K1"})
    assert res["screen"] == "benchy_result" and FAKE.commits == [] and res["symptoms"] == ["extrusion"]
    assert res["steps"] == [es["name_flow_yolo"]] and [a[0] for a in res["advice"]] == [es["benchy_hull_name"], es["benchy_base_name"]]
    assert res["filament"] == "Generic PETG @K1" and res["failed"] == ["hull", "base"]
    assert talk({"action": "benchy_done", "failed": []})[0]["steps"] == []
    step, = talk({"action": "start", "level": "problem", "symptoms": res["symptoms"], "filament": "Generic PETG @K1"})
    assert step["title"] == es["name_flow_yolo"]                                       # "Calibrar esto"
    text = talk({"action": "ai_report", "benchy": ["hull"]})[0]["text"]
    assert es["ai_intro_benchy"] in text and es["benchy_hull_name"] in text and es["ai_old"] not in text
    talk({"action": "reset"})


def check_wizard_printed_base():
    """C1 (auditoría 2.1): la contracción cambió entre imprimir y medir: se pregunta con cuál se imprimió."""
    es, name = I18N["es"], "Conjure PLA Silk @K1"
    start = {"action": "start", "level": "problem", "symptoms": ["size"], "filament": name}
    FAKE.reset()
    assert talk(start, {"action": "reading", "value": 99})[-1]["screen"] == "summary"    # sin cambio no pregunta
    FAKE.reset()
    talk(start)
    FAKE.preset(name).cfg["filament_shrink"] = "98%"
    FAKE.commits = []
    d, = talk({"action": "reading", "value": 99})
    assert d["screen"] == "drift" and d["text"] == es["drift_q_printed"] and d["printed"] is True and FAKE.commits == []
    assert d["rows"] == [[es["k_filament_shrink"], "98 %", "100 %", ""]], d["rows"]
    talk({"action": "reading", "value": 99, "drift": "current"})
    assert FAKE.commits[-1] == (1, {"filament_shrink": "97.02%"}), FAKE.commits      # 98 x 0.99
    FAKE.reset()
    talk(start)
    FAKE.preset(name).cfg["filament_shrink"] = "98%"
    talk({"action": "reading", "value": 99, "drift": "session"})
    assert FAKE.commits[-1] == (1, {"filament_shrink": "99%"}), FAKE.commits         # se imprimió al 100 %

    # XY: la compensación del proceso cambió entre mostrar el paso (cuando se imprime el cubo) y registrar.
    holes = {"action": "start", "level": "problem", "symptoms": ["holes"], "filament": name}
    xy = {"action": "reading", "value": 9.6, "overrides": {}, "extra": {"outer": 20.3}}
    for choice, hole in (("session", "0.25 mm"), ("current", "0.3 mm")):
        FAKE.reset()
        talk(holes, {"action": "reading", "value": 99, "overrides": {}})
        FAKE.process.cfg["xy_hole_compensation"] = "0.1"
        d, = talk(xy)
        assert d["screen"] == "drift" and d["text"] == es["drift_q_printed_xy"], d
        assert d["rows"] == [[es["k_xy_hole_compensation"], "0.1 mm", "0.05 mm", ""]], d["rows"]
        FAKE.commits = []
        summary, = talk({**xy, "drift": choice})
        assert FAKE.commits == [] and summary["guide"][1][2] == hole, (choice, summary["guide"])
    FAKE.reset()                                                                       # después del paso xy ya no se vigila
    FAKE.preset(name).cfg.update(hot_plate_temp="60", hot_plate_temp_initial_layer="60")
    talk({**holes, "symptoms": ["holes", "sticks"]}, {"action": "reading", "value": 99, "overrides": {}}, xy)
    FAKE.process.cfg["xy_hole_compensation"] = "0.1"
    assert talk({"action": "reading", "value": 55, "overrides": {}, "extra": {"plate": "smooth"}})[0]["screen"] == "summary"


def check_read_guide():
    es = I18N["es"]
    guide = [es[k] for k in ("read_light", "read_nail", "read_gaps", "read_ridges")]
    for name, step in (("Generic PLA", "flow_yolo"), ("CR-PETG Transparent", "flow_pass1"), ("eSun PETG Translucent", "flow_pass2")):
        s = Session(filament=name, slot=1, level="custom", bowden=False, base={"filament_flow_ratio": "1"}, steps=[step])
        view = step_view(s, es)
        assert view["read"] == guide, step
        assert view.get("read_warn") == (None if name == "Generic PLA" else es["read_transparent"]), name
    for name in ("Polymaker PETG Clear", "Sunlu PLA Crystal", "PETG Transparente"):
        s = Session(filament=name, slot=1, level="custom", bowden=False, base={}, steps=["flow_yolo"])
        assert step_view(s, es)["read_warn"] == es["read_transparent"], name
    s = Session(filament="CR-PETG Transparent", slot=1, level="custom", bowden=False, base={}, steps=["pa"])
    view = step_view(s, es)
    assert "read" not in view and "read_warn" not in view          # solo en los bloques de flujo
    assert "uña" not in es["how_flow"] and "surcos" not in es["how_flow"]    # los criterios viven en la guía


def check_wizard_flow_picks():
    es = I18N["es"]
    FAKE.reset()
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "custom", "tests": ["pa", "mvs"]})
    step, = talk({"action": "reading", "value": 20, "overrides": {}})                # mvs va antes que pa
    assert step["title"] == es["name_pa"] and step["multi"] is True and step["ask"] == es["ask_pa"]
    _saved()
    FAKE.commits = []
    talk({"action": "reading", "value": 0.02, "overrides": {}, "extra": {"picks": [0.02, 0.025]}})
    assert FAKE.commits[0][1]["pressure_advance"].endswith("0.0225"), FAKE.commits
    FAKE.reset()
    FAKE.preset("Conjure PLA Silk @K1").cfg["filament_flow_ratio"] = "1"
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "custom", "tests": ["flow"]})
    assert step["multi"] is True and step["ask"] == es["ask_flow_pass1"]
    step, = talk({"action": "reading", "value": -15, "overrides": {}, "extra": {"picks": [-15, -5]}})
    assert step["error"] is True and step["notice"] == es["err_gap"] and step["title"] == es["name_flow_pass1"]
    step, = talk({"action": "reading", "value": -5, "overrides": {}, "extra": {"picks": [-5]}})
    assert step["title"] == es["name_flow_pass2"] and step["multi"] is True
    _saved()
    doubt, = talk({"action": "reading", "value": -6, "overrides": {}, "extra": {"picks": [-6]}})
    assert doubt.pop("pending")["extra"] == {"picks": [-6]}
    assert doubt == {"screen": "doubt", "text": es["doubt_q"].format(base="0.95", value="0.893"),
                     "same": "0.922", "clear": "0.893"}
    FAKE.commits = []
    summary, = talk({"action": "reading", "value": -6, "overrides": {}, "extra": {"picks": [-6], "doubt": "unsure"}})
    assert summary["screen"] == "summary" and FAKE.commits[0][1]["filament_flow_ratio"] == "0.922"
    assert summary["notice"].endswith(es["doubt_yolo"])
    assert summary["rows"] == [[es["k_filament_flow_ratio"], "1", f"0.922 ({es['approx']})"]], summary["rows"]
    FAKE.reset()
    FAKE.preset("Conjure PLA Silk @K1").cfg["filament_flow_ratio"] = "1"
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "custom", "tests": ["flow"]},
         {"action": "reading", "value": -5, "overrides": {}, "extra": {"picks": [-5]}})
    _saved()
    summary, = talk({"action": "reading", "value": -6, "overrides": {}, "extra": {"picks": [-6], "doubt": "clear"}})
    assert summary["rows"] == [[es["k_filament_flow_ratio"], "1", "0.893"]]           # sin duda: no es aproximado
    talk({"action": "reset"})


def check_wizard_save():
    es = I18N["es"]
    FAKE.reset()
    fil = FAKE.preset("Conjure PLA Silk @K1")
    fil.cfg.update(slow_down_layer_time="8", filament_wipe="1")
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "standard"})
    assert "save" not in step                                       # nada sin guardar: la primera prueba sigue
    fil.cfg.update(nozzle_temperature="230,230", nozzle_temperature_initial_layer="230,230")   # lo que pone la prueba
    FAKE.commits = []
    step, = talk({"action": "reading", "value": 215, "overrides": {}})
    assert step["title"] == es["name_mvs"]                          # lo que puso la propia prueba no es un descarte
    assert FAKE.commits == [(1, {"nozzle_temperature": "215,225", "nozzle_temperature_initial_layer": "220,230"})]
    assert step["save"] == {"name": "Conjure PLA Silk @K1", "new": False}   # guardar antes de la siguiente prueba
    assert all(es[k] for k in ("save_title", "save_why", "save_open", "save_click", "save_name_new", "save_name_same",
                               "btn_saved", "save_ok", "save_not_yet", "save_lost"))
    step, = talk({"action": "check_saved"})                          # todavía sin guardar
    assert step["error"] is True and step["notice"] == es["save_not_yet"] and "save" in step
    _orca_saves()
    step, = talk({"action": "check_saved"})
    assert step["error"] is False and step["notice"] == es["save_ok"] and "save" not in step

    fil.cfg.update(filament_max_volumetric_speed="200", slow_down_layer_time="0")   # prueba de flujo máximo
    FAKE.commits = []
    step, = talk({"action": "reading", "value": 20, "overrides": {}})
    assert step["title"] == es["name_pa"] and FAKE.commits[0][1]["slow_down_layer_time"] == "8"
    _discard("filament_max_volumetric_speed", None)                 # pulsó Discard en vez de guardar
    fil.cfg["filament_max_volumetric_speed"] = "200"
    fil.is_dirty = False
    FAKE.commits = []
    step, = talk({"action": "check_saved"})
    assert step["error"] is True and step["notice"] == es["save_lost"] and "save" in step
    assert "filament_max_volumetric_speed" in FAKE.commits[0][1]    # el plugin lo volvió a aplicar

    fil.is_system = True                                            # un filamento de sistema: Guardar pide un nombre nuevo
    assert talk({"action": "resume"})[0]["save"]["new"] is True
    assert talk({"action": "resume"})[0]["save"]["name"].startswith("Conjure PLA Silk @K1 - ")

    fil.cfg.update(filament_wipe="0", filament_retract_when_changing_layer="0")   # patrón de PA creado y luego cancelado
    FAKE.commits = []
    talk({"action": "restore"})
    assert FAKE.commits[0][1]["filament_wipe"] == "1"                 # lo que dejó la prueba sin leer
    assert "slow_down_layer_time" not in FAKE.commits[0][1]             # ya estaba de vuelta: no se reescribe


def check_wizard_save_guide_step():
    FAKE.reset()
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["holes"]})
    step, = talk({"action": "reading", "value": 99, "overrides": {}})   # contracción: sin prueba de Orca
    assert "save" not in step                                       # pasos sin prueba de Orca: no hay proyecto nuevo


def check_wizard_custom():
    FAKE.reset()
    start, = talk({"action": "reset"})
    es = I18N["es"]
    assert start["tests"] == [["temp", es["name_temp"]], ["mvs", es["name_mvs"]], ["pa", es["name_pa"]],
                              ["yolo", es["custom_yolo"]], ["flow", es["custom_flow"]],
                              ["retraction", es["name_retraction"]]]
    assert start["flow_label"] == es["name_flow_yolo"]                            # la casilla que agrupa las dos formas
    assert start["exclusive"] == ["flow", "yolo"]                                # la página no deja marcar ambas
    assert all(lang["custom_yolo"] and lang["custom_how"] for lang in I18N.values())
    assert es["custom_yolo"] == "YOLO (1 prueba)" and es["custom_flow"] == "2 pasadas"   # opciones bajo "Flow ratio"
    err, = talk({"action": "start", "filament": "Generic PETG @K1", "level": "custom", "tests": []})
    assert err["error"] is True and FAKE.current == "Conjure PLA Silk @K1"      # nada cambió
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "custom", "tests": ["mvs", "pa"]})
    assert step["steps"] == [es["name_mvs"], es["name_pa"]]
    talk({"action": "reset"})
    err, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "custom", "tests": ["yolo", "flow"]})
    assert err["error"] is True
    step, = talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "custom", "tests": ["yolo"]})
    assert step["steps"] == [es["name_flow_yolo"]]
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
    def marks(text):
        return sorted(name for _, name, _, _ in string.Formatter().parse(text) if name is not None)
    for lang in I18N:
        assert I18N[lang].keys() == I18N["en"].keys(), (lang, I18N[lang].keys() ^ I18N["en"].keys())
        for k, text in I18N[lang].items():
            assert text.strip() and marks(text) == marks(I18N["en"][k]), (lang, k, text)
    codes = {"es_MX": "es", "pt_BR": "pt", "pt": "pt", "en_US": "en", "de_DE": "de", "de": "de", "ru_RU": "ru",
             "zh_CN": "zh", "zh-CN": "zh", "zh": "zh",
             "zh_TW": "en", "zh_HK": "en", "fr_FR": "en", "": "en", None: "en"}   # chino tradicional: no hay textos
    assert {c: lang_of(c) for c in codes} == codes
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
    for code, lang in (("pt_BR", "pt"), ("de_DE", "de"), ("ru_RU", "ru"), ("zh_CN", "zh")):
        i18n = talk({"action": "ready"}, language=code)[0]
        assert i18n["t"] is I18N[lang] and i18n["lang"] == lang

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
    assert ok_preview == {"screen": "preview", "fields": [["pressure_advance", I18N["es"]["k_pressure_advance"], "0.04", "", 0, 2]], "formula": ""}
    assert bad_preview == {"screen": "preview", "fields": []}       # fuera de rango: sin campos
    assert FAKE.commits == [(1, {"enable_pressure_advance": "1", "pressure_advance": "0.04"})]
    assert after["title"] == I18N["es"]["name_flow_yolo"] and after["error"] is False
    assert after["notice"] == I18N["es"]["applied"].format(step=I18N["es"]["name_pa"], values="Pressure advance 0.04")

    # Se cierra la ventana a mitad: al volver se ofrece retomar.
    _, resume = talk({"action": "ready"})
    assert resume == {"screen": "resume", "text": I18N["es"]["resume"].format(filament="Generic PETG @K1", n=2, total=2)}
    posts = talk({"action": "resume"}, {"action": "back"})
    _saved()
    posts += talk({"action": "reading", "value": 0.05, "overrides": {}})
    _saved()
    posts += talk({"action": "reading", "value": -0.02, "overrides": {}})
    assert [p["title"] for p in posts[:3]] == [I18N["es"]["name_flow_yolo"], I18N["es"]["name_pa"], I18N["es"]["name_flow_yolo"]]
    summary = posts[3]
    assert summary["screen"] == "summary"
    basic = {r[0]: r for r in summary["basic"]}
    assert list(basic)[:2] == ["filament_type", "filament_vendor"] and len(basic) == 15
    assert basic["filament_type"][1:4] == [I18N["es"]["b_filament_type"], "type", "PETG"]
    assert basic["filament_vendor"][3] == "Generic" and basic["default_filament_colour"][3] == ""  # sin color
    assert basic["filament_cost"][3] == "" and basic["filament_shrink"][4:] == ["%", 50, 150]
    assert "PETG" in summary["types"] and summary["vendors"] == ["Conjure", "Generic"]
    assert [r[0] for r in summary["rows"]] == [I18N["es"]["k_enable_pressure_advance"], I18N["es"]["k_pressure_advance"],
                                               I18N["es"]["k_filament_flow_ratio"]]
    assert summary["rows"][2] == [I18N["es"]["k_filament_flow_ratio"], "1", "0.98"]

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
    assert FAKE.commits == [(1, {"nozzle_temperature": "220,215", "nozzle_temperature_initial_layer": "225,220"})]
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
    # Después de los dos intentos, _adopt también pide bloqueos: ninguno libre.
    tries, real_lock = itertools.chain([None, "bloqueado"], itertools.repeat(None)), fc.try_lock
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
    assert [r[:4] for r in start["history"]] == [[date.today().isoformat(), "PLA chico", "K1", shrink]]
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
            for lang in I18N:
                v = step_view(s, I18N[lang])
                ex = v["example"]
                assert v["how"] == I18N[lang][f"how_{s.step}"] and compute(s.step, h, {}, p)[key] in ex, (lang, ex)
                assert fmt(p["start"]) in ex and fmt(p["step"]) in ex and fmt(h) in ex
            hi = reading_range(s.step, p)[1]
            assert reading_limit(s.step, hi, p) == f"limit_{s.step}"
            assert reading_limit(s.step, hi - 1.5, p) is None                  # dentro de la sección anterior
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


def check_wizard_history():
    """El historial guarda lo que de verdad se escribió, con las lecturas que lo explican (auditoría M5)."""
    FAKE.reset()
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "problem", "symptoms": ["size"]})
    summary, = talk({"action": "reading", "value": 99, "overrides": {}})
    assert summary["screen"] == "summary"
    form = {r[0]: r[3] for r in summary["basic"]}
    assert form["filament_shrink"] == "99"
    talk({"action": "finish", "name": "PLA", "basic": {**form, "filament_shrink": "98"}})   # editada en el resumen
    entry = json.loads(Path(FAKE.storage, "history.json").read_text())[0]
    assert entry["values"]["filament_shrink"] == "98%"
    assert [r["step"] for r in entry["readings"]] == ["shrink"] and "undo" not in entry["readings"][0]
    assert entry["guide"] == {}


AI_PRINTER = ("K1", {"printer_model": "Creality K1", "nozzle_diameter": "0.4,0.4",
                     "printer_extruder_variant": '"Direct Drive Standard"'})


def check_ai_report():
    """El texto para pedir consejo a una IA: lo que se leyó, la fórmula y el resultado de cada prueba (0.2.5, fase 5)."""
    es = I18N["es"]
    s = Session(filament="PLA X", slot=1, level="custom", bowden=True, kind="PLA",
                base={"filament_flow_ratio": "0.98", "filament_shrink": "140", "nozzle_temperature": "215",
                      "nozzle_temperature_initial_layer": "225", "hot_plate_temp": "60"},
                steps=["temp", "flow_pass1", "shrink", "xy", "bed"])
    s.record(210)
    s.record(5)
    s.back()                                                     # se repitió la pasada 1
    s.record(5, {"filament_flow_ratio": "1.02"})                 # editada en la vista previa
    s.record(110)                                                # 154 %: contracción saturada a 150
    s.record(9.6, None, {"outer_x": 20.3, "outer_y": 20.3})
    s.record(55, None, {"plate": "smooth"})
    s.drift.append({"step": "shrink", "choice": "current", "keys": ["nozzle_temperature"]})
    text = fc.ai_report({"version": "2.5.4"}, AI_PRINTER, asdict(s), es)
    version = re.search(r'^# version = "([^"]+)"', Path("filament_calibrator_any.py").read_text(), re.M)[1]
    for part in (es["ai_intro"], "Creality K1", "0.4 mm", es["ai_bowden"], "Direct Drive Standard", "2.5.4",
                 f"Filament Calibrator {version}", "PLA X (PLA)",
                 f"| {es['k_filament_flow_ratio']} | 0.98 | 1.02 |",              # al empezar y ahora
                 f"1. {es['name_temp']}", es["menu_temp"], f"{es['ai_reading']}: 210 °C", "220 °C",     # prueba, lectura, fórmula
                 "0.98 × (100 + 5) / 100 = 1.029", f"{es['ai_saved']}: {es['k_filament_flow_ratio']} 1.02",
                 "+5 %", es["limit_shrink"], "110 %", es["ai_guide"], f"55 °C ({es['plate_smooth']})", "X 20.3 mm, Y 20.3 mm",
                 f"## {es['ai_undone']}", es["ai_drift_current"]):
        assert part in text, part
    assert text.count("0.98 × (100 + 5) / 100 = 1.029") == 2    # la repetida y la deshecha: la fórmula da lo calculado
    assert f"{es['ai_saved']}:" not in text.split(f"## {es['ai_undone']}")[1]   # la deshecha no tenía ediciones
    for secret in ("s3cr3t", "printhost", "print_host", "is_signed_in"):
        assert secret not in fc.ai_report({"is_signed_in": True}, ("K1", {"printhost_apikey": "s3cr3t"}), asdict(s), es)

    v = Session(filament="PLA", slot=1, level="custom", bowden=False, base={"filament_flow_ratio": "1"},
                steps=["pa", "flow_pass1", "pa"])
    v.record(0.04)
    v.record(-10)
    v.record(0.03)
    text = fc.ai_report({}, AI_PRINTER, asdict(v), es)
    assert f"{es['d_accels']} {es['empty']} ·" in text and f"{es['d_print_numbers']} {es['checked']}" in text
    assert f"{es['d_pa_step']} 0.005 ·" in text                               # con valor: valor y unidad
    assert es["ai_direct"] in text and text.count(es["ai_verify"]) == 1 and f"3. {es['name_pa']} ({es['ai_verify']})" in text

    old = fc.ai_report({}, ("", {}), {"filament": "PLA", "values": {"pressure_advance": "0.04"},
                                      "readings": [{"step": "pa", "reading": 0.04}]}, es)   # historial de 0.2.5 sin base
    assert f"| {es['k_pressure_advance']} | 0.04 |" in old and f"{es['ai_formula']}: -" in old
    assert es["ai_start"] not in old and f"{es['ai_extruder']}: -" not in old   # sin columna ni dato vacíos
    assert f"## {es['ai_undone']}" not in old and old.startswith(es["ai_intro"])

    # Historial de 0.2.4: solo valores. No se prometen pruebas que no hay (prueba en Orca, 25-12-2026).
    legacy = fc.ai_report({}, ("Creality K1C 0.4 192.168.0.186", {"printer_model": "Creality K1C"}),
                          {"filament": "CR-PETG Transparent", "values": {"hot_plate_temp": "62"}}, es)
    assert legacy.startswith(es["ai_intro_values"]) and es["ai_old"] in legacy
    assert f"| {es['k_hot_plate_temp']} | 62 °C |" in legacy and "CR-PETG Transparent\n" in legacy
    assert "192.168" not in legacy and "Creality K1C 0.4" in legacy          # la IP del nombre no sale
    live = fc.ai_report({}, AI_PRINTER, asdict(s), es, {"nozzle_temperature": "215", "filament_retraction_length": "nil",
                                                         "pressure_advance": ""})   # el perfil en Orca ahora
    tail = live.split(f"## {es['ai_live']}")[1]
    assert live.index(f"## {es['ai_live']}") > live.index(f"## {es['ai_notices']}")   # va al final
    assert f"| {es['k_nozzle_temperature']} | 215 °C |" in tail and es["printer_value"] in tail
    assert f"| {es['ai_setting']} | {es['drift_col_current']} |" in tail
    assert es["k_pressure_advance"] not in tail and f"| {es['ai_now']} |" in live    # vacío: no se lista
    assert f"## {es['ai_live']}" not in text                                         # sin datos de Orca, sin tabla
    fresh = Session(filament="PLA", slot=1, level="quick", bowden=False, base={"pressure_advance": "0.02"})
    text = fc.ai_report({}, AI_PRINTER, asdict(fresh), es)                   # exportado antes de la primera lectura
    assert text.startswith(es["ai_intro_values"]) and es["ai_no_tests"] in text and es["ai_start"] in text
    empty = fc.ai_report({}, ("", {}), {}, es)                                             # sin nada
    assert f"{es['ai_nozzle']}: -\n" in empty                                        # sin dato: sin unidad
    assert empty.startswith(es["ai_intro_values"]) and es["ai_old"] in empty and f"{es['ai_printer']}: - (-)" in empty and "OrcaSlicer -" in empty
    assert [fc._ai_reading({"step": st, "reading": r}, es) for st, r in
            (("flow_yolo", 0.03), ("flow_pass2", 0), ("flow_pass1", -10), ("pa", 0.04))] == ["+0.03", "0 %", "-10 %", "0.04"]


def check_wizard_ai_report():
    es = I18N["es"]
    FAKE.reset()
    talk({"action": "start", "filament": "Conjure PLA Silk @K1", "level": "quick"},
         {"action": "reading", "value": 0.04, "overrides": {}})
    FAKE.commits = []
    report, = talk({"action": "ai_report"})                      # a medias, en un paso
    assert report["screen"] == "ai_report" and "Creality K1" in report["text"] and "0.04" in report["text"]
    assert "OrcaSlicer 2.5.4" in report["text"]
    assert "192.168.1.9" not in report["text"] and FAKE.commits == []
    live = report["text"].split(f"## {es['ai_live']}")[1]                # lo que tiene Orca, variante activa
    assert f"| {es['k_nozzle_temperature']} | 220 °C |" in live and f"| {es['k_pressure_advance']} | 0.04 |" in live

    _saved()
    del FAKE.preset("Conjure PLA Silk @K1").cfg["pressure_advance"]          # Orca descartó la PA
    d, = talk({"action": "reading", "value": 0, "overrides": {}})
    summary, = talk({**d["pending"], "drift": "current"})
    report, = talk({"action": "ai_report"})                      # en el resumen
    assert es["ai_drift_current"] in report["text"] and es["k_pressure_advance"] in report["text"]
    form = {r[0]: r[3] for r in summary["basic"]}
    talk({"action": "finish", "name": "PLA", "basic": form})
    FAKE.commits = []
    report, = talk({"action": "ai_report", "history": 0})        # desde el historial, sin sesión
    assert es["ai_drift_current"] in report["text"] and f"1. {es['name_pa']}" in report["text"]
    assert es["ai_direct"] in report["text"]                     # el historial guarda el extruder
    assert f"| {es['k_nozzle_temperature']} | 220 °C |" in report["text"].split(f"## {es['ai_live']}")[1]
    FAKE.current = "Generic PETG @K1"                            # otro filamento activo: su perfil no es el de la entrada
    report, = talk({"action": "ai_report", "history": 0})
    assert es["ai_live"] not in report["text"]
    assert screens(talk({"action": "ai_report"})) == ["start"]  # sin sesión ni historial elegido
    assert FAKE.commits == []                                    # exportar no escribe nada


def check_wizard_restore_missing():
    """Restaurar avisa de lo que no tiene valor original, en vez de callarlo."""
    FAKE.reset()
    talk({"action": "start", "filament": "Generic PETG @K1", "level": "quick"},
         {"action": "reading", "value": 0.04, "overrides": {}})                # PETG no tenía PA en el perfil
    start, = talk({"action": "restore"})
    es = I18N["es"]
    assert start["notice"] == es["restore_missing"].format(
        keys=", ".join([es["k_enable_pressure_advance"], es["k_pressure_advance"]]))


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
        _saved()
        FAKE.commits = []
        return cfg

    cfg = to_retraction()
    base = json.loads(own_session().read_text())["base"]
    assert (base["filament_retraction_length"], base["filament_retraction_speed"], base["retraction_speed"]) == ("nil", "nil", "35")
    pv, = talk({"action": "preview", "value": 3.6})
    assert [f[0] for f in pv["fields"]] == ["filament_retraction_length", "filament_retraction_speed"]
    assert pv["fields"][1][2:4] == ["35", "mm/s"]                          # nil: se muestra el de la impresora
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

        talk({"action": "reading", "value": 0.04, "overrides": {}})
        _saved()
        talk({"action": "reading", "value": 0, "overrides": {}})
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
    check_rounding()
    check_tower()
    check_old_tower()
    check_heights()
    check_kinds()
    check_ranges()
    check_session()
    check_pa_recheck()
    check_wizard_adaptive_pa()
    check_record_and_back()
    check_limits()
    check_wizard_back()
    check_wizard_stale_edits()
    check_wizard_base()
    check_redact()
    check_diagnostic()
    check_wizard_diagnostic()
    check_drift()
    check_wizard_drift()
    check_bed()
    check_bed_floor()
    check_temp_offset()
    check_formula()
    check_wizard_bed()
    check_xy()
    check_xy_axes()
    check_wizard_xy()
    check_wizard_xy_signs()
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
    check_reading_of()
    check_wizard_flow_picks()
    check_read_guide()
    check_wizard_printed_base()
    check_audit_r3()
    check_audit_r4()
    check_audit_r6()
    check_audit_r7()
    check_audit_r8()
    check_audit_r9()
    check_audit_r10()
    check_audit_r11()
    check_audit_r13()
    check_audit_r14()
    check_audit_r15()
    check_audit_r16()
    check_audit_r17()
    check_shrink_measures()
    check_benchy()
    check_test_cleanup()
    check_wizard_save()
    check_wizard_save_guide_step()
    check_shrink()
    check_restore()
    check_i18n()
    check_wizard_start()
    check_wizard_flow()
    check_wizard_errors()
    check_review()
    check_wizard_tips()
    check_tab_icon()
    check_variants()
    check_wizard_variants()
    check_wizard_kind()
    check_wizard_auto()
    check_wizard_problem()
    check_wizard_restore()
    check_wizard_history()
    check_ai_report()
    check_wizard_ai_report()
    check_wizard_restore_missing()
    check_wizard_dock()
    check_example_limit()
    check_wizard_retraction_speed()
    check_filament_base()
    print("ok")
