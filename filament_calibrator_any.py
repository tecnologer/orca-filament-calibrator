# /// script
# requires-python = ">=3.12"
#
# [tool.orcaslicer.plugin]
# name = "Filament Calibrator"
# description = "Guided per-filament calibration wizard for OrcaSlicer."
# author = "tecnologer"
# version = "0.2.7"
# ///
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 tecnologer
"""Filament Calibrator: wizard de calibración por filamento para OrcaSlicer 2.5+.

El núcleo (pruebas, fórmulas, sesión, textos) no depende de `orca`, para poder
probarlo con `python test_filament_calibrator.py` fuera de Orca.

Glosario:
- paso (step): una prueba del wizard ("temp", "mvs", "pa", "flow_yolo", "flow_pass1", "flow_pass2",
  "retraction", "shrink", "xy", "bed"). Nivel: la lista de pasos que se corre (rápido, estándar...).
- lectura (reading): lo que el usuario lee en la pieza: un bloque, una altura, una medida.
- base: los valores del filamento al empezar la sesión; `current()` = base + lo que la sesión aplicó.
- entrada (entry): el registro completo de una lectura (parámetros, valores de antes, cálculo, lo
  guardado, ediciones). `undo` es el estado de la sesión antes de ella, para Atrás.
- calculado (computed) / guardado (saved): lo que da la fórmula / lo que se escribe tras las ediciones.
- descarte (drift): Orca ya no tiene lo que la sesión aplicó, o algo cambió fuera del wizard.
- variante: columna de un ajuste por tipo de extrusor ("220,225"); se toca solo la activa.
  flow0: el flujo de la columna 0, con el que Orca genera YOLO y MVS.
- guía (guide): un paso que solo muestra valores para el perfil de proceso (xy); no escribe nada.
- límites (LIMITS): los rangos que Orca admite para cada ajuste; aviso (limit_*): una lectura dudosa.
"""
import copy
import hashlib
import json
import math
import os
import queue
import re
import threading
import uuid
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from datetime import date
from pathlib import Path

try:
    import orca
except ImportError:  # fuera de Orca: solo el núcleo
    orca = None


# ---------------------------------------------------------------------------
# Núcleo: pruebas, niveles y fórmulas (calib.cpp calib_default_params, wiki de Orca)
# ---------------------------------------------------------------------------

LEVELS = {
    "quick": ["pa", "flow_yolo"],
    "standard": ["temp", "mvs", "pa", "flow_yolo", "retraction"],
    "thorough": ["temp", "mvs", "pa", "flow_pass1", "flow_pass2", "retraction"],
}

# Modo "Tengo un problema": síntoma -> pruebas que lo corrigen. Solo lo que se arregla en el
# perfil de filamento; agujeros, pata de elefante o enfriamiento son del perfil de proceso.
SYMPTOMS = {
    "stringing": ["temp", "retraction"],
    "extrusion": ["flow_yolo"],
    "corners": ["pa"],
    "fast": ["mvs"],
    "layers": ["temp"],
    "size": ["shrink"],
    "sticks": ["bed"],
    "holes": ["shrink", "xy"],   # la contracción escala toda la pieza: va primero
}
# Modo "Personalizado": el usuario elige entre las pruebas de Exhaustivo, más el flujo YOLO. El flujo
# va de una sola forma: YOLO, o sus dos pasadas juntas (la segunda afina la primera).
CUSTOM = {"temp": ["temp"], "mvs": ["mvs"], "pa": ["pa"], "yolo": ["flow_yolo"],
          "flow": ["flow_pass1", "flow_pass2"], "retraction": ["retraction"]}
CUSTOM_EXCLUSIVE = ("flow", "yolo")   # dos formas de medir lo mismo: solo una
CUSTOM_ORDER = [step for steps in CUSTOM.values() for step in steps]
GUIDE_STEPS = {"xy"}   # pasos que calculan valores de otro perfil: se muestran, no se escriben
STEP_ORDER = ["temp", "mvs", "pa", "flow_yolo", "retraction", "shrink", "xy", "bed"]
NO_TEST = {"shrink", "xy", "bed"}   # pasos sin prueba de Orca: se mide o se elige en la página
# Placas PEI (Orca: PrintConfig.cpp). Claves del filamento, un valor por filamento (no por variante).
PLATES = {"smooth": ("hot_plate_temp", "hot_plate_temp_initial_layer", "High Temp Plate"),
          "textured": ("textured_plate_temp", "textured_plate_temp_initial_layer", "Textured PEI Plate")}
# ponytail: mínimos fijos por material; afinar con resultados reales.
BED_FLOOR = {"PLA": 45, "PLA_SILK": 45, "PETG": 60, "PCTG": 60, "ABS_ASA": 80}
BED_FLOOR_DEFAULT = 40
BED_DROP_MAX = 20     # bajar más de esto no es ajuste fino: otra cosa está mal
BED_SUGGEST = 5
# Pieza de prueba de xy: cubo de 20 mm con un agujero de 10 mm. Claves del perfil de proceso (no se escriben).
XY_OUTER, XY_HOLE = 20, 10
XY_OUTER_RANGE, XY_HOLE_RANGE = (18, 22), (8, 12)   # fuera de esto no es compensación: se midió otra cosa
XY_KEYS = ("xy_contour_compensation", "xy_hole_compensation")
SHRINK_RATIO = (80, 120)  # medida real / modelo en %; más de un 20 % no es contracción


def _pick(chosen, table, order):
    """Opciones elegidas -> pruebas, sin repetir y en el orden en que conviene hacerlas."""
    picked = set(chosen or [])
    if not picked or not picked <= table.keys():
        raise ValueError(f"choice: {chosen!r}")
    wanted = {step for key in picked for step in table[key]}
    return [step for step in order if step in wanted]


def steps_for(symptoms):
    return _pick(symptoms, SYMPTOMS, STEP_ORDER)


def custom_steps(tests):
    if set(CUSTOM_EXCLUSIVE) <= set(tests or []):
        raise ValueError(f"choice: {tests!r}")
    return _pick(tests, CUSTOM, CUSTOM_ORDER)

# Modo Benchy: cada parte del barco y el síntoma que la arregla (None: no es del perfil de filamento, solo consejo).
BENCHY = [("chimney", "stringing"), ("hull", "extrusion"), ("corners", "corners"), ("layers", "layers"),
          ("bridge", "layers"), ("size", "size"), ("base", None)]
# Dónde descargarlo si no está en el menú de Orca: el repositorio de la marca de la impresora (printer_model
# empieza por la marca en todos los perfiles de 2.5.4), o la página oficial.
BENCHY_SOURCES = [("creality", "Creality Cloud", "https://www.crealitycloud.com"),
                  ("bambu lab", "MakerWorld", "https://makerworld.com"),
                  ("prusa", "Printables", "https://www.printables.com"),
                  ("anycubic", "Makeronline", "https://www.makeronline.com"),
                  ("elegoo", "Nexprint", "https://www.nexprint.com")]
BENCHY_OFFICIAL = ("3DBenchy.com", "https://www.3dbenchy.com")


def benchy_source(printer_model):
    model = str(printer_model or "").lower()
    return next(((name, url) for brand, name, url in BENCHY_SOURCES if model.startswith(brand)), BENCHY_OFFICIAL)


def benchy_symptoms(failed):
    parts = dict(BENCHY)
    if not set(failed) <= parts.keys():
        raise ValueError(f"part: {failed!r}")
    return list(dict.fromkeys(parts[p] for p, _ in BENCHY if p in failed and parts[p]))


def benchy_result(failed):
    """Partes marcadas como mal -> (pruebas en el orden de siempre, partes con su consejo en el orden del barco)."""
    symptoms = benchy_symptoms(failed)
    return (steps_for(symptoms) if symptoms else []), [p for p, _ in BENCHY if p in failed]


# Claves de filamento que el wizard lee como base y puede escribir.
KEYS = [
    "nozzle_temperature",
    "nozzle_temperature_initial_layer",
    "filament_max_volumetric_speed",
    "enable_pressure_advance",
    "pressure_advance",
    "filament_flow_ratio",
    "filament_retraction_length",
    "filament_retraction_speed",
    *(key for plate in PLATES.values() for key in plate[:2]),
]
# El paso de contracción también vigila filament_shrink: si cambió en Orca, no se sabe con cuál se imprimió.
# ponytail: un cambio hecho antes de empezar la sesión no se detecta; habría que guardar la base al imprimir.
REPORT_KEYS = [*KEYS, "filament_shrink"]       # todo lo que un paso calibra; la contracción vive en Basic information
DRIFT_KEYS = {"shrink": REPORT_KEYS}
# En los pasos que miden una pieza la pregunta es con qué se imprimió, según la clave que cambió (V4-4).
PRINTED_STEPS = ("shrink", "xy")
PRINTED_TEXT = {"filament_shrink": "drift_q_printed", **dict.fromkeys(XY_KEYS, "drift_q_printed_xy")}


def drift_text(step, keys, tr):
    """(texto del aviso, ¿es la pregunta de con qué se imprimió?) para las claves que cambiaron."""
    texts = dict.fromkeys(PRINTED_TEXT[k] for k in keys if k in PRINTED_TEXT) if step in PRINTED_STEPS else {}
    return " ".join(tr[t] for t in texts) or tr["drift_text"], bool(texts)


def drift_first(step, rows, xy):
    """(filas, filas xy, ¿queda la pregunta de la pieza?) a preguntar ahora. Con qué se imprimió la pieza es otra
    pregunta que qué ajustes reaplicar: si hay de las dos, primero los demás ajustes (V5-4)."""
    other = [r for r in rows if r[0] not in PRINTED_TEXT] if step in PRINTED_STEPS else []
    if other:                   # si no queda nada de la pieza, la segunda vuelta no pregunta
        return other, [], True
    return rows, xy, False


def history_id(entry):
    """Huella de una entrada del historial: identifica la que se mostró aunque cambie su posición."""
    return hashlib.sha256(json.dumps(entry).encode()).hexdigest()[:16]


def watched_keys(s):
    """Lo que se vigila contra Orca: las claves de las pruebas, las del paso y todo lo ya calibrado, hasta guardar."""
    return {*DRIFT_KEYS.get(s.step, KEYS), *s.calibrated}
# Overrides de filamento que Orca deja en nil ("usa el de la impresora"): se leen y restauran como nil.
NULLABLE = {"filament_retraction_length", "filament_retraction_speed"}
# Se muestran para editar, pero solo se escriben si el usuario los cambia.
OPTIONAL = {"filament_retraction_speed"}

HISTORY_MAX = 30  # calibraciones guardadas en el historial
HISTORY_FIELDS = ("guide", "kind", "bowden", "base", "start", "undone", "drift")   # además de valores y lecturas: para exportar
DEFAULT_CONFIG = {"show_tips": True}  # consejos abiertos por defecto; se cambia desde el wizard
RETR_BASE = 0.4  # GCode.cpp: length = start + floor(max(0, z - 0.4)) * step
MVS_MARGIN = 0.85  # 15 % de margen sobre el máximo medido (wiki: 10-20 %)
# ponytail: umbral propio, sin fuente publicada; ajustar con experiencia real. En milésimas enteras,
# para que 0.91 -> 0.94 cuente igual que 0.98 -> 1.01 (en binario no dan lo mismo).
PA_RECHECK_MILLI = 30


def dec(x):
    """Número como decimal exacto de lo que se escribió ("0.98" es 0.98, no 0.97999...)."""
    return x if isinstance(x, Decimal) else Decimal(str(x))


def dround(x, n):
    """Redondeo decimal a n cifras, mitad hacia arriba: el único redondeo de los cálculos (auditoría B1)."""
    return float(dec(x).quantize(Decimal(1).scaleb(-n), ROUND_HALF_UP))


def fmt(x):
    """Número serializado como Orca lo espera: sin ceros sobrantes."""
    return f"{x:.4f}".rstrip("0").rstrip(".")


def first_float(value, default=0.0):
    """Primer número de un valor de config (`"0.98"`, `"0.98;0.98"`, `[0.98]`...)."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    text = str(value).replace(",", ";").split(";")[0].strip().strip('"[]%')
    try:
        return float(text)
    except ValueError:
        return default


# Las KEYS guardan un valor por variante de extrusor ("220,225"): filament_extruder_variant
# nombra las columnas y printer_extruder_variant dice cuál usa la impresora. Solo se toca esa.
def _strings(raw):
    """Lista de strings de Orca (`"a";"b"`)."""
    text = str(raw or "")
    return re.findall(r'"([^"]*)"', text) or [p.strip() for p in text.split(";") if p.strip()]


def variant_index(filament_variants, printer_variants):
    """Columna de la variante activa; None si la impresora usa varias variantes distintas o ninguna conocida."""
    names, active = _strings(filament_variants), set(_strings(printer_variants))
    if len(names) <= 1:
        return 0
    if len(active) == 1 and (name := next(iter(active))) in names:
        return names.index(name)
    return None


def variant_get(raw, i):
    parts = str(raw if raw is not None else "").split(",")
    return parts[i] if i < len(parts) else parts[0]


def variant_set(raw, i, value):
    """Cambia solo la columna i; un escalar sigue siendo escalar."""
    parts = str(raw if raw is not None else "").split(",")
    if len(parts) <= 1:
        return value
    if i >= len(parts):
        raise ValueError(f"variant {i} missing in {raw!r}")
    parts[i] = value
    return ",".join(parts)


# Por tipo de filamento. temp y temp_label: diálogo de Temperatura de Orca
# (calib_dlg.cpp on_filament_type_changed). mvs/pa/retraction distintos de los
# valores por defecto de Orca son heurística propia.
# ponytail: tabla fija; afinar por material con resultados reales.
PROFILES = {
    "PLA":      {"temp": (230, 190), "temp_label": "PLA"},
    "PLA_SILK": {"temp": (230, 190), "temp_label": "PLA", "mvs": (2, 12, 0.5)},
    "PETG":     {"temp": (250, 230), "temp_label": "PETG"},
    "PCTG":     {"temp": (280, 240), "temp_label": "PCTG"},
    "ABS_ASA":  {"temp": (270, 230), "temp_label": "ABS/ASA", "mvs": (5, 25, 0.5)},
    "TPU":      {"temp": (240, 210), "temp_label": "TPU", "mvs": (1, 8, 0.5),
                 "pa_dde": (0.15, 0.01), "retraction_dde": (0, 1, 0.1)},
    "PA_CF":    {"temp": (320, 280), "temp_label": "PA-CF"},
    "PET_CF":   {"temp": (320, 280), "temp_label": "PET-CF"},
    "OTHER":    {"temp": None, "temp_label": "Custom"},
}
# Patrón superior de la prueba de flujo: "archimedeanchords" (defecto de Orca) o "monotonic",
#   p. ej. "flow_pattern": "monotonic".
# Para activar Adaptive PA en un material, añade a su perfil p. ej.
#   "pa_accelerations": "1000,5000,10000", "pa_speeds": "50,150,300"
# ponytail: vacío en todos; la lectura de varios patrones (modelo adaptativo) aún no existe.


# (prefijos de filament_type, exige "CF", clave de PROFILES); gana la primera que encaje.
KIND_RULES = [
    (("PET",), True, "PET_CF"),
    (("PA",), True, "PA_CF"),
    (("PLA",), False, "PLA"),
    (("PETG",), False, "PETG"),
    (("PCTG",), False, "PCTG"),
    (("ABS", "ASA"), False, "ABS_ASA"),
    (("TPU", "TPE", "FLEX"), False, "TPU"),
]


def filament_kind(ftype, name=""):
    """`filament_type` de Orca (+ nombre) -> clave de PROFILES."""
    t = str(ftype or "").upper().replace(" ", "")
    kind = next((k for prefixes, cf, k in KIND_RULES if t.startswith(prefixes) and ("CF" in t or not cf)), "OTHER")
    if kind == "PLA" and ("SILK" in t or "SILK" in str(name).upper()):
        return "PLA_SILK"
    return kind


def _custom_temp_range(cur):
    """Material sin rango conocido: desde la temperatura actual + 20, redondeada a 5, 40 °C de torre."""
    current = first_float(cur.get("nozzle_temperature"), 0) or 210      # 0 explícito: como sin dato
    start = min(350, 5 * math.ceil((current + 20) / 5))
    return start, start - 40


def _pa_params(prof, bowden):
    end, inc = (1.0, 0.05) if bowden else prof.get("pa_dde", (0.08, 0.005))
    out = {"test": "pressure_advance", "method": "pattern", "start": 0, "end": end, "step": inc}
    # Adaptive PA: listas "a,b,c" -> un patrón por combinación. Vacío = un solo patrón.
    for key in ("accelerations", "speeds"):
        if prof.get("pa_" + key):
            out[key] = prof["pa_" + key]
    return out


def _temp_params(prof, bowden, cur, kind):
    start, end = prof["temp"] or _custom_temp_range(cur)
    return {"test": "temperature", "start": start, "end": end}


def _mvs_params(prof, bowden, cur, kind):
    start, end, inc = prof.get("mvs", (5, 20, 0.5))
    return {"test": "max_volumetric", "start": start, "end": end, "step": inc}


def _flow_params(method):
    return lambda prof, bowden, cur, kind: {"test": "flow_ratio", "method": method,
                                            "top_surface_pattern": prof.get("flow_pattern", "archimedeanchords")}


def _retraction_params(prof, bowden, cur, kind):
    if bowden:
        return {"test": "retraction", "start": 1, "end": 6, "step": 0.2}
    start, end, inc = prof.get("retraction_dde", (0, 2, 0.1))
    return {"test": "retraction", "start": start, "end": end, "step": inc}


def _bed_params(prof, bowden, cur, kind):
    return {"plates": {pid: first_float(cur.get(keys[0]), 0) for pid, keys in PLATES.items()},
            "floor": BED_FLOOR.get(kind, BED_FLOOR_DEFAULT)}


STEP_PARAMS = {
    "temp": _temp_params,
    "mvs": _mvs_params,
    "pa": lambda prof, bowden, cur, kind: _pa_params(prof, bowden),
    "flow_yolo": _flow_params("yolo"),
    "flow_pass1": _flow_params("pass1"),
    "flow_pass2": _flow_params("pass2"),
    "retraction": _retraction_params,
    "shrink": lambda *_: {},    # se mide una pieza ya impresa: no hay prueba de Orca
    "xy": lambda *_: {},
    "bed": _bed_params,
}


def _dispatch(table, step):
    if step not in table:
        raise ValueError(f"unknown step {step}")
    return table[step]


def step_params(step, bowden, cur, kind="PLA"):
    """Argumentos de la prueba (los mismos que el diálogo y `calibration_generate_test`)."""
    return _dispatch(STEP_PARAMS, step)(PROFILES.get(kind, PROFILES["OTHER"]), bowden, cur, kind)

def _bed_range(p):
    """Con placa elegida, su rango; sin ella, el de todas las admitidas."""
    plate = p.get("plate")
    if plate is not None and plate not in PLATES:
        raise ValueError(f"plate {plate!r}")
    temps = [p["plates"][plate]] if plate else [t for t in p["plates"].values() if t > 0] or [0]
    ranges = [plate_range(t, p["floor"]) for t in temps]
    return (min(r[0] for r in ranges), max(r[1] for r in ranges))


READING_RANGES = {
    "temp": lambda p: (p["end"], p["start"]),
    "mvs": lambda p: (0, (p["end"] - p["start"] + 1) / p["step"]),  # altura donde falla; Orca corta ahí (Plater.cpp 17779)
    "pa": lambda p: (p["start"], p["end"]),
    "retraction": lambda p: tower_range(tower_from_params(p)),      # altura en mm sobre la torre
    "flow_yolo": lambda p: (-0.05, 0.05),
    "flow_pass1": lambda p: (-20, 20),
    "flow_pass2": lambda p: PASS2_RANGE,
    "shrink": lambda p: SHRINK_RATIO,
    "xy": lambda p: XY_HOLE_RANGE,                                   # diámetro medido del agujero
    "bed": _bed_range,
}


def reading_range(step, p):
    """Rango válido de la lectura que el usuario escribe."""
    return _dispatch(READING_RANGES, step)(p)

def plate_range(current, floor):
    """Temperaturas de cama válidas: hasta BED_DROP_MAX menos que la actual, sin bajar del mínimo.
    Una placa en 0 (el filamento no la admite) queda con un rango vacío: (mínimo, 0)."""
    return (max(min(floor, current), current - BED_DROP_MAX), current)   # ya en el mínimo: solo dejarla igual


def check_in(value, bounds):
    """ValueError si una medida queda fuera de su rango [mín, máx]."""
    lo, hi = bounds
    if not lo <= value <= hi:
        raise ValueError(f"{fmt(value)} fuera de rango [{lo}, {hi}]")


def xy_compensation(outer, hole, cur_contour=0, cur_hole=0):
    """Medidas de la pieza de prueba -> (contorno, agujero) para el perfil de proceso, en mm.
    Orca desplaza el borde de cada lado (PrintObjectSlice.cpp _shrink_contour_holes): el diámetro cambia el doble."""
    check_in(outer, XY_OUTER_RANGE)
    check_in(hole, XY_HOLE_RANGE)
    return (dround(dec(cur_contour) + (XY_OUTER - dec(outer)) / 2, 2) + 0.0,
            dround(dec(cur_hole) + (XY_HOLE - dec(hole)) / 2, 2) + 0.0)


def default_plate(curr_bed_type, last):
    """Placa a marcar: la del proyecto si es PEI, si no la última que eligió el usuario, si no ninguna."""
    by_orca = {keys[2]: pid for pid, keys in PLATES.items()}
    return by_orca.get(curr_bed_type) or (last if last in PLATES else None)


def _frange(start, end, inc):
    n = int(round((end - start) / inc))
    return [round(start + i * inc, 4) for i in range(n + 1)]


# Torre de retracción: ((z, longitud), ...) ordenada por z. Cada par dice desde qué altura
# se imprime esa longitud; el último marca la cima de la torre.
def tower_from_params(p):
    """La torre que Orca imprime con estos parámetros (GCode.cpp Calib_Retraction_tower:
    length = start + floor(max(0, z - 0.4)) * step; la base mide 0.4 y cada sección 1 mm)."""
    lengths = _frange(p["start"], p["end"], p["step"])
    sections = [(0 if k == 0 else round(RETR_BASE + k, 4), length) for k, length in enumerate(lengths)]
    return (*sections, (round(RETR_BASE + len(lengths), 4), lengths[-1]))


def tower_range(tower):
    return (0, tower[-1][0])


def length_at(tower, z):
    """Longitud impresa a la altura z: la de la última sección que empieza en z o por debajo."""
    return next(length for start, length in reversed(tower) if start <= z)


RETR_EDGE = 0.05   # mm: una medida tan cerca de un cambio de sección puede ser de cualquiera de las dos


def _limit_shrink(reading, p, cur):
    """El cálculo se salió de 50-150 % y se limitó: queda error residual."""
    lo, hi = LIMITS["filament_shrink"]
    return None if lo <= _shrink_raw(reading, cur, p) <= hi else "limit_shrink"


def _limit_retraction(reading, p, cur):
    tower = tower_from_params(p)
    if length_at(tower, reading) == tower[-1][1]:       # hilos hasta la cima: la longitud máxima no los quitó
        return "limit_retraction"
    near = any(abs(dec(reading) - dec(z)) <= dec(RETR_EDGE) for z, _ in tower[1:-1])
    return "limit_retraction_edge" if near else None


def _limit_mvs(reading, p, cur):
    if reading <= 0:                                    # falló desde la base: el inicio ya era demasiado
        return "limit_mvs_low"
    return "limit_mvs" if reading >= reading_range("mvs", p)[1] else None   # no falló: solo una cota inferior


def _limit_xy(reading, p, cur):
    if "outer_x" not in p:
        return None
    return "limit_xy_axes" if abs(dec(p["outer_x"]) - dec(p["outer_y"])) > dec(XY_AXES_TOLERANCE) else None


LIMIT_CHECKS = {"shrink": _limit_shrink, "retraction": _limit_retraction, "mvs": _limit_mvs, "xy": _limit_xy}


def reading_limit(step, reading, p, cur=None):
    """Clave I18N del aviso sobre esta lectura (extremo del rango, frontera, saturación); None si no hay."""
    check = LIMIT_CHECKS.get(step)
    return check(reading, p, cur or {}) if check else None


EXAMPLE_KEYS = {"retraction": "filament_retraction_length", "mvs": "filament_max_volumetric_speed"}


def example_text(step, p, tr):
    """Ejemplo resuelto con los parámetros del paso (el valor sale de compute()); '' si no aplica."""
    if step not in EXAMPLE_KEYS:
        return ""
    h = RETR_BASE + 3.2 if step == "retraction" else reading_range(step, p)[1] / 2
    v = compute(step, h, {}, p)[EXAMPLE_KEYS[step]]
    return tr[f"example_{step}"].format(start=fmt(p["start"]), step=fmt(p["step"]), h=fmt(h), v=v)


def reading_choices(step, p):
    """Valores que la pieza imprime (bloques/etiquetas); None si la lectura es continua."""
    if step == "temp":
        return _frange(p["start"], p["end"], -5)
    if step == "pa":
        return _frange(p["start"], p["end"], p["step"])
    if step == "flow_yolo":
        return _frange(-0.05, 0.05, 0.01)
    if step == "flow_pass1":
        return _frange(-20, 20, 5)
    if step == "flow_pass2":
        return _frange(*PASS2_RANGE, 1)
    return None  # mvs y retracción: altura medida


def dialog_spec(step, p, bowden, kind):
    """El diálogo de Orca tal como hay que dejarlo (etiquetas de calib_dlg.cpp, v2.5.4).
    Grupos: {"label", "radio"} o {"label", "rows": [[label, valor, unidad]]}. Claves de I18N."""
    temp_label = PROFILES.get(kind, PROFILES["OTHER"])["temp_label"]
    if step == "temp":
        return {"title": "dlg_temp", "menu": "menu_temp", "groups": [
            {"label": "d_filament_type", "radio": temp_label},
            {"label": "d_settings", "rows": [["d_start_temp", fmt(p["start"]), "°C"],
                                             ["d_end_temp", fmt(p["end"]), "°C"],
                                             ["d_temp_step", "5", "°C"]]}],
            "checks": ["d_autoscale"]}
    if step == "mvs":
        return {"title": "dlg_mvs", "menu": "menu_mvs", "groups": [
            {"label": "d_settings", "rows": [["d_start_vol", fmt(p["start"]), "mm³/s"],
                                             ["d_end_vol", fmt(p["end"]), "mm³/s"],
                                             ["d_step", fmt(p["step"]), "mm³/s"]]}]}
    if step == "pa":
        return {"title": "dlg_pa", "menu": "menu_pa", "groups": [
            {"label": "d_extruder_type", "radio": "Bowden" if bowden else "DDE"},
            {"label": "d_method", "radio": "PA Pattern"},
            {"label": "d_settings", "rows": [["d_start_pa", fmt(p["start"]), ""],
                                             ["d_end_pa", fmt(p["end"]), ""],
                                             ["d_pa_step", fmt(p["step"]), ""],
                                             ["d_print_numbers", "1", "", "check"],
                                             ["d_accels", p.get("accelerations", ""), "mm/s²"],
                                             ["d_speeds", p.get("speeds", ""), "mm/s"]]}]}
    if step.startswith("flow"):
        radio = {"flow_yolo": "YOLO (Recommended)", "flow_pass1": "Pass 1 (Coarse)",
                 "flow_pass2": "Pass 2 (Fine)"}[step]
        return {"title": "dlg_flow", "menu": "menu_flow", "groups": [
            {"label": "d_test_type", "radio": radio},
            {"label": "d_settings", "rows": [["d_top_pattern", "pat_" + p["top_surface_pattern"], "", "choice"]]}]}
    if step == "retraction":
        return {"title": "dlg_retraction", "menu": "menu_retraction", "groups": [
            {"label": "d_settings", "rows": [["d_start_retr", fmt(p["start"]), "mm"],
                                             ["d_end_retr", fmt(p["end"]), "mm"],
                                             ["d_step", fmt(p["step"]), "mm"]]}]}
    raise ValueError(f"unknown step {step}")


def _retraction(reading, cur, p):
    """Longitud de la torre + la velocidad actual para editar (nil: la de la impresora)."""
    out = {"filament_retraction_length": fmt(dround(length_at(tower_from_params(p), reading), 2))}
    speed = cur.get("filament_retraction_speed")
    speed = cur.get("retraction_speed") if speed in (None, "", "nil") else speed
    if speed not in (None, ""):
        out["filament_retraction_speed"] = speed
    return out


def keep_offset(chosen, main, initial):
    """Primera capa nueva = elegida + (primera capa actual - demás capas actuales): conserva la diferencia."""
    return chosen + (initial - main)


def _temp_values(reading, cur, p):
    """La torre mide las capas de arriba; la primera conserva la diferencia que el perfil ya tenía."""
    t = int(round(reading))
    main = first_float(cur.get("nozzle_temperature"), None)
    initial = first_float(cur.get("nozzle_temperature_initial_layer"), None)
    i = t if main is None or initial is None else keep_offset(t, main, initial)
    return {"nozzle_temperature": str(t), "nozzle_temperature_initial_layer": str(int(round(i)))}


def _flow(cur):
    return first_float(cur.get("filament_flow_ratio"), 1.0)


XY_AXES_TOLERANCE = 0.1   # mm: más diferencia entre X e Y y un solo desplazamiento no corrige los dos ejes


def xy_outer(p):
    """Ancho exterior: el promedio de X e Y si se midieron los dos (cada uno debe estar en rango)."""
    if "outer_x" not in p:
        return p.get("outer", XY_OUTER)
    x, y = p["outer_x"], p["outer_y"]
    check_in(x, XY_OUTER_RANGE)
    check_in(y, XY_OUTER_RANGE)
    return float((dec(x) + dec(y)) / 2)


def _xy_values(reading, cur, p):
    contour, hole = xy_compensation(xy_outer(p), reading, p.get("cur_contour", 0), p.get("cur_hole", 0))
    return {"xy_contour_compensation": fmt(contour), "xy_hole_compensation": fmt(hole)}


def _bed_values(reading, cur, p):
    """La capa inicial baja lo mismo (conserva su diferencia con las demás), sin pasar del mínimo del material.
    Una capa inicial en 0 (Orca: placa no admitida) se queda en 0: ya está bajo el mínimo y bajar no la mueve."""
    if p.get("plate") not in PLATES:
        raise ValueError("plate missing")      # la página no deja seguir sin elegir
    temp_key, initial_key = PLATES[p["plate"]][:2]
    t, initial = int(round(reading)), first_float(cur.get(initial_key), None)
    i = t if initial is None else max(min(p["floor"], initial), keep_offset(t, p["plates"][p["plate"]], initial))
    return {temp_key: str(t), initial_key: str(int(round(i)))}


def _shrink_raw(reading, cur, p):
    """Base × lectura / 100; con las dos medidas, base × real / modelo sin el cociente intermedio (revisión 3, R7)."""
    base = dec(first_float(cur.get("filament_shrink"), 100))
    if "real" in p:
        return base * dec(p["real"]) / dec(p["model"])
    return base * dec(reading) / 100


def _shrink_values(reading, cur, p):
    """Orca escala la pieza por 1/contracción: la nueva absorbe el error medido."""
    lo, hi = LIMITS["filament_shrink"]
    return {"filament_shrink": fmt(dround(min(hi, max(lo, _shrink_raw(reading, cur, p))), 2))}


# Orca genera YOLO y MVS con la columna 0 del flujo (Plater.cpp 17279 y 17788, v2.5.4): flow0. Al laminar
# se usa la columna de la variante activa (cur). Con una sola variante son iguales.
FLOW0_STEPS = {"flow_yolo", "mvs"}


def _per_flow0(x, cur, p):
    """x * flujo activo / flujo con el que Orca generó la prueba. Se divide al final: 0.85 / 0.90 es periódico y
    perdería una mitad exacta antes de redondear (C1-02)."""
    return x * dec(_flow(cur)) / dec(p.get("flow0", _flow(cur)))


def _flow_yolo(reading, cur, p):
    """Cada bloque imprime con print_flow_ratio = (flow0 + modificador) / flow0 sobre el flujo activo:
    flujo * (flow0 + d) / flow0 = flujo + d * flujo / flow0."""
    return {"filament_flow_ratio": fmt(dround(dec(_flow(cur)) + _per_flow0(dec(reading), cur, p), 3))}


def _mvs_values(reading, cur, p):
    return {"filament_max_volumetric_speed":
            fmt(dround(_per_flow0((dec(p["start"]) + dec(reading) * dec(p["step"])) * dec(MVS_MARGIN), cur, p), 1))}


def _flow_pass(reading, cur, p):  # multiplicativa
    return {"filament_flow_ratio": fmt(dround(dec(_flow(cur)) * (100 + dec(reading)) / 100, 3))}


# Claves que un paso lee además de las que escribe: se guardan en la lectura para explicar el cálculo.
STEP_READS = {"mvs": ("filament_flow_ratio",)}


def _n(x):
    return fmt(float(x))


def _signed(x):
    return f"+ {_n(x)}" if x >= 0 else f"− {_n(-x)}"


def _ratio_text(e):
    """' × flujo / flow0' si la prueba se generó con otra columna de flujo; '' si no."""
    flow, flow0 = _flow(e["before"]), e["extra"].get("flow0")
    return "" if flow0 in (None, flow) else f" × {_n(flow)} / {_n(flow0)}"


def _limited(raw, rounded, out, unit, note, tr):
    """'= out unit', o '= raw → out unit (por qué)' si un límite cambió el resultado (auditoría 2.3).
    `rounded`: raw redondeado como el paso; si ya da `out`, solo hubo redondeo (revisión 3, R6)."""
    if dec(rounded) == dec(out):
        return f"= {out}{unit}"
    return f"= {_n(raw)} → {out}{unit} ({tr[note]})"


def _offset_text(e, tr, main, initial, key):
    raw = float(e["reading"]) + (float(initial) - float(main))    # sin primera capa: TypeError, sin fórmula
    return f"{tr['k_' + key]}: {_n(e['reading'])} + ({_n(initial)} − {_n(main)}) {_limited(raw, int(round(raw)), e['computed'][key], ' °C', 'f_floor', tr)}"


def _formula_retraction(e, tr):
    """La sección de la torre donde cae la medida: la base va a 0 y la cima repite la última longitud."""
    p, z = e["params"], e["reading"]
    tower = tower_from_params(p)
    i = max(n for n, (z0, _) in enumerate(tower) if z0 <= z)
    where = tr["f_section"].format(z=_n(z), z0=_n(tower[i][0]))
    return (f"{_n(p['start'])} + {min(i, len(tower) - 2)} × {_n(p['step'])}"
            f" = {e['computed']['filament_retraction_length']} mm ({where})")


def _formula_shrink(e, tr):
    """Con las dos medidas, la operación que se hace (base × real / modelo); sin ellas, la lectura en % (V4-5)."""
    x = e["extra"]
    over = f"{x['real']} / {x['model']}" if "real" in x else f"{_n(e['reading'])} / 100"
    raw = _shrink_raw(e["reading"], e["before"], x)
    return (f"{_n(first_float(e['before'].get('filament_shrink'), 100))} % × {over} "
            + _limited(raw, dround(raw, 2), e["computed"]["filament_shrink"], " %", "f_cap", tr))


def _formula_temp(e, tr):
    b = e["before"]
    return _offset_text(e, tr, b["nozzle_temperature"], b["nozzle_temperature_initial_layer"], "nozzle_temperature_initial_layer")


def _formula_bed(e, tr):
    key = PLATES[e["extra"]["plate"]][1]
    return _offset_text(e, tr, e["params"]["plates"][e["extra"]["plate"]], e["before"][key], key)


def _formula_xy(e, tr):
    x, out = e["extra"], e["computed"]
    return (f"{_n(x.get('cur_contour', 0))} + ({XY_OUTER} − {_n(xy_outer(x))}) / 2 = {out['xy_contour_compensation']} mm · "
            f"{_n(x.get('cur_hole', 0))} + ({XY_HOLE} − {_n(e['reading'])}) / 2 = {out['xy_hole_compensation']} mm")


def _formula_pass(e, tr):
    return f"{_n(_flow(e['before']))} × (100 {_signed(e['reading'])}) / 100 = {e['computed']['filament_flow_ratio']}"


FORMULAS = {
    "flow_yolo": lambda e, tr: f"{_n(_flow(e['before']))} + {_n(e['reading'])}{_ratio_text(e)} = {e['computed']['filament_flow_ratio']}",
    "flow_pass1": _formula_pass,
    "flow_pass2": _formula_pass,
    "mvs": lambda e, tr: (f"({_n(e['params']['start'])} + {_n(e['reading'])} × {_n(e['params']['step'])}){_ratio_text(e)}"
                          f" × {_n(MVS_MARGIN)} = {e['computed']['filament_max_volumetric_speed']} mm³/s"),
    "retraction": _formula_retraction,
    "shrink": _formula_shrink,
    "temp": _formula_temp,
    "bed": _formula_bed,
    "xy": _formula_xy,
}


def formula_text(entry, tr):
    """La fórmula del paso con los números de la lectura; '' si el paso no tiene o la lectura es de 0.2.4."""
    fn = FORMULAS.get(entry["step"])
    try:
        return fn(entry, tr) if fn else ""
    except (KeyError, TypeError):
        return ""


PASS2_RANGE = (-9, 0)    # lo que cubre la placa fina, en %


def pass2_hint(entry, tr):
    """Tras la pasada gruesa: qué flujos probará la fina con este resultado (auditoría 5.6)."""
    if entry["step"] != "flow_pass1":
        return ""
    flow = dec(entry["computed"]["filament_flow_ratio"])
    lo, hi = (fmt(dround(flow * (100 + x) / 100, 3)) for x in PASS2_RANGE)
    return tr["pass2_range"].format(lo=lo, hi=hi)


COMPUTE = {
    "temp": _temp_values,
    "mvs": _mvs_values,
    "pa": lambda reading, cur, p: {"enable_pressure_advance": "1", "pressure_advance": fmt(dround(reading, 4))},
    "flow_yolo": _flow_yolo,
    "flow_pass1": _flow_pass,
    "flow_pass2": _flow_pass,
    "retraction": lambda reading, cur, p: _retraction(reading, cur, p),
    "xy": _xy_values,
    "bed": _bed_values,
    "shrink": _shrink_values,
}


def compute(step, reading, cur, p):
    """Lectura -> {clave: valor serializado}. Lanza ValueError si está fuera de rango."""
    fn = _dispatch(COMPUTE, step)
    lo, hi = reading_range(step, p)
    if not lo - 1e-9 <= reading <= hi + 1e-9:
        raise ValueError(f"{fmt(reading)} fuera de rango [{fmt(lo)}, {fmt(hi)}]")
    choices = reading_choices(step, p)
    if choices and "picks" not in p and not any(abs(reading - c) < 1e-6 for c in choices):   # el promedio de marcados cae entre medias
        raise ValueError(f"{fmt(reading)} no es un valor impreso")    # las pasadas promedian: caen entre bloques
    return fn(reading, cur, p)


# Pasadas de flujo: se marcan todos los bloques que empatan. En la gruesa manda el más alto (la fina baja
# de 0 a -9 %, así cubre los dos); en la fina, el promedio.
MULTI_PICK = {"flow_pass1": max, "flow_pass2": lambda xs: round(sum(xs) / len(xs), 2),
              "pa": lambda xs: dround(sum(map(dec, xs)) / len(xs), 4)}
# Lo que la página manda en `extra` para cada paso (extra() y la pregunta de duda). Otra cosa no viene de la
# pantalla del paso: se rechaza antes de calcular (C1-06, C1-07).
PAGE_EXTRA = {"picks": set(MULTI_PICK), "doubt": {"flow_pass2"}, "outer": {"xy"}, "outer_x": {"xy"}, "outer_y": {"xy"},
              "model": {"shrink"}, "real": {"shrink"}, "plate": {"bed"}}
DOUBT_ANSWERS = ("clear", "same", "unsure")     # con las dos últimas, el punto medio entre las pasadas
DOUBT_PCT = -5    # los bloques de la gruesa van de 5 en 5: desde aquí la fina cae sobre el vecino que perdió


def page_extra(step, msg, tr):
    """El `extra` del mensaje de la página, validado: solo lo que manda ese paso, marcados numéricos en una lista y una
    respuesta conocida. Un booleano no es un número, aunque para Python False == 0 (V16-2)."""
    extra = msg.get("extra") or {}
    picks, numbers = extra.get("picks", []), [msg.get("value"), *extra.values(), *(msg.get("overrides") or {}).values()]
    if (any(step not in PAGE_EXTRA.get(k, ()) for k in extra) or any(isinstance(x, bool) for x in numbers)
            or not isinstance(picks, list) or any(type(x) not in (int, float) for x in picks)
            or extra.get("doubt", "clear") not in DOUBT_ANSWERS):
        raise ValueError(tr["err_message"])
    # Una marca repetida cuenta una vez, también en el historial (C1-08, V15-3).
    return {**extra, **({"picks": sorted(set(picks))} if "picks" in extra else {})}


def _shrink_ratio(model, real):
    """Medida real / modelo en %, en decimal: 78.46 / 80 es 98.075 exacto (en float, 98.07499...)."""
    m, r = float(model), float(real)            # texto que no es número: ValueError
    if m <= 0:
        raise ValueError(f"model: {model!r}")
    return float(dec(r) * 100 / dec(m))


def reading_of(step, value, extra, p):
    """La lectura del paso: `value`, o la que sale de los bloques marcados (extra["picks"]).
    None si los marcados no son vecinos."""
    if step == "shrink" and "real" in extra:
        return _shrink_ratio(extra["model"], extra["real"])
    picks = extra.get("picks")
    if step not in MULTI_PICK or picks is None:
        return float(value)
    choices = reading_choices(step, p)
    idx = sorted({choices.index(x) for x in picks}) or [choices.index(None)]   # ValueError: no impreso o vacío
    if idx[-1] - idx[0] >= len(idx):
        return None
    return MULTI_PICK[step](picks)


def approx_keys(readings):
    """Claves cuyo valor salió del punto medio porque las pasadas no se distinguían (doubt): se marcan en el resumen."""
    return {k for e in readings if e.get("extra", {}).get("doubt") in ("same", "unsure") for k in e.get("saved", {})}


def pass2_doubt(readings, reading):
    """La gruesa tuvo un solo ganador y la fina cae sobre el bloque vecino que perdió: preguntar."""
    p1 = [len(e["extra"].get("picks", [None])) for e in readings if e["step"] == "flow_pass1"]
    return p1 == [1] and reading <= DOUBT_PCT

# Claves del filamento que cada prueba de Orca escribe al crearse (Plater.cpp, 2.5.4: calib_temp,
# calib_max_vol_speed, _calib_pa_pattern y _calib_pa_tower). Flujo y retracción no tocan el filamento.
# Tras la lectura el plugin las devuelve a su valor, para que el usuario guarde solo lo calibrado.
TEST_WRITES = {
    "temp": ("nozzle_temperature", "nozzle_temperature_initial_layer"),
    "mvs": ("filament_max_volumetric_speed", "slow_down_layer_time"),
    "pa": ("filament_retract_when_changing_layer", "filament_wipe", "slow_down_layer_time"),
}
TEST_TOUCHED = sorted({k for keys in TEST_WRITES.values() for k in keys})


def undo_column(live, snap, index, value=None, test=None, kept=()):
    """`live` con lo que puso la prueba vuelto a `snap`, y la columna activa a `value` si se da.
    Orca pone el mismo valor en todas las columnas. `test`: ese valor, si la prueba corrió (test_marks). Una columna
    con el valor de la prueba es de la prueba; con otro, del usuario, también en la activa (V6-1, V8-3, C1-01).
    `kept`: columnas que ya tenían ese valor antes de lanzarla: del usuario (V17-1)."""
    cols, old = str(snap if live is None else live).split(","), str(snap).split(",")
    if len(cols) != len(old):
        if value is None and (kept or set(cols) != {test}):   # otra cantidad de columnas que no es la prueba: del usuario (C1-04)
            return ",".join(cols)
        cols = old                  # Orca deja slow_down_layer_time en una sola columna: es de la prueba
    index *= index < len(cols)      # fuera de rango, la 0: un escalar es una sola columna
    out = [o if c == test and j not in kept else c for j, (c, o) in enumerate(zip(cols, old))]
    if value is not None:
        out[index] = value
    return ",".join(out)


def test_cleanup(step, snapshot, values, index, live, marks=None, kept=None):
    """Valores crudos que deshacen lo que la prueba de `step` puso en el filamento: el de antes de la
    calibración y, si la sesión calibró la clave, su valor. `marks` y `kept`: test_marks y Session.kept."""
    return {k: undo_column(live.get(k), snapshot[k], index, values[k] if k in values and k in KEYS else None,
                           (marks or {}).get(k), (kept or {}).get(k, ()))
            for k in TEST_WRITES.get(step, ()) if snapshot.get(k) is not None}


ORCA_TEST_VALUES = {   # lo que escribe cada prueba de Orca (Plater.cpp 2.5.4: calib_temp, calib_max_vol_speed, _calib_pa_*)
    "temp": lambda s: [dict.fromkeys(TEST_WRITES["temp"], fmt(step_params("temp", s.bowden, s.start, s.kind)["start"]))],
    "mvs": lambda s: [{"filament_max_volumetric_speed": fmt(max(first_float(variant_get(
        s.snapshot.get("filament_max_volumetric_speed"), 0)), 200.0)), "slow_down_layer_time": "0"}],
    # PA: el patrón que pide el plugin, o la torre.
    # ponytail: la torre solo escribe slow_down_layer_time = 1: una edición a 1 en el paso de PA se toma por ella.
    "pa": lambda s: [{"filament_retract_when_changing_layer": "0", "filament_wipe": "0"}, {"slow_down_layer_time": "1"}],
}


def test_marks(s, step, live):
    """Lo que pone la prueba pendiente de `step`, en todas las columnas (aunque coincida con la activa: V8-3), si
    corrió: movió todas sus claves y alguna conserva su valor. Una coincidencia suelta (230 solo en la boquilla,
    tiempo 0 sin tocar el límite) es una edición (V9-1, V10-2, C1-03); si editaste una clave después de la prueba,
    las otras o la otra columna la delatan (C1-01, R14-1). Ya registrada, el valor no es marca (V10-3).
    Si la lanzó el plugin no hace falta deducirlo: `generated` lo vio cambiar (V15-1, V16-1)."""
    def moved(k, to=None):      # alguna columna cambió (a `to`)
        return any(c != o and to in (None, c) for c, o in zip(str(live.get(k)).split(","), str(s.snapshot.get(k)).split(",")))
    def ran(marks):             # una clave que ya tenía el valor de la prueba no se mueve: no dice nada
        return (any(moved(k, v) for k, v in marks.items())
                and all(moved(k) or set(str(s.snapshot.get(k)).split(",")) == {v} for k, v in marks.items()))
    # ponytail: editar a mano todas las claves de una prueba, una con su valor, se toma por ella; y si después de MVS
    # devolviste el límite a mano al original, el tiempo 0 se toma por tuyo. Preguntar si importara.
    return {k: v for marks in (ORCA_TEST_VALUES[step](s) if step in ORCA_TEST_VALUES else [])
            if ran(marks) for k, v in marks.items()} | s.generated


def saw_launch(s, before, after):
    """Apunta lo que cambió en el filamento al lanzar el plugin la prueba del paso, aunque falle: pudo escribir antes de
    laminar. Lo que ya estaba así es del usuario, por clave (V16-1) y por columna (V17-1); lo visto en otro lanzamiento
    del paso sigue valiendo."""
    marks = test_marks(s, s.step, after)
    changed = {k: v for k, v in marks.items() if after[k] != before[k]}
    for k in marks if changed else ():      # sin escrituras no se sabe nada nuevo
        old, new = str(before[k]).split(","), str(after[k]).split(",")
        kept = s.kept.get(k, () if k in s.generated else range(len(new)))
        s.kept[k] = [j for j in kept if len(old) == len(new) and old[j] == new[j]]
    s.generated.update(changed)


def restore_raw(s, live, index):
    """Lo que Restaurar escribe en crudo: lo que puso la prueba pendiente (las registradas y las dejadas con Atrás
    ya se deshicieron: V10-1, V11-1) y la columna activa de lo calibrado. Nada más (V9-2, V11-2)."""
    marks = test_marks(s, s.step, live)
    return {k: u for k, v in s.snapshot.items() if v is not None and (u := undo_column(
        live[k], v, index, variant_get(v, index) if k in s.values else None, marks.get(k), s.kept.get(k, ()))) != live[k]}


def reading_key(msg):
    """Lo que el usuario mandó en una lectura: dos entregas del mismo mensaje dan lo mismo."""
    return json.dumps([msg.get(k) for k in ("value", "extra", "overrides")])


UNDO_FIELDS = ("values", "calibrated", "guide", "steps", "idx", "pa_rechecked", "pa_flow", "launched")  # lo que Atrás restaura


@dataclass
class Session:
    filament: str
    slot: int
    level: str
    bowden: bool
    base: dict
    kind: str = "PLA"
    steps: list = field(default_factory=list)
    idx: int = 0
    values: dict = field(default_factory=dict)  # últimos valores calculados
    readings: list = field(default_factory=list)
    pa_rechecked: bool = False
    pa_flow: float | None = None    # flujo con el que se midió la PA
    calibrated: dict = field(default_factory=dict)  # clave -> [valor, paso]: lo que dieron las pruebas
    guide: dict = field(default_factory=dict)       # pasos de guía: valores que no se escriben
    undone: list = field(default_factory=list)      # lecturas deshechas con Atrás (sin su "undo")
    drift: list = field(default_factory=list)       # elecciones ante valores descartados: {step, choice, keys}
    snapshot: dict = field(default_factory=dict)    # TEST_TOUCHED crudos al empezar: para deshacer lo que pone cada prueba
    unsaved: bool = False                           # el filamento tiene cambios sin guardar: guardar antes de otra prueba
    repeat: str = ""                                # reading_key de la última lectura registrada (C1-09)
    launched: dict = field(default_factory=dict)    # paso -> columna 0 del flujo cuando el plugin generó su prueba
    generated: dict = field(default_factory=dict)   # clave -> lo que puso la prueba del paso, vista cambiar al lanzarla el plugin (V15-1)
    kept: dict = field(default_factory=dict)        # clave -> columnas que ya tenían ese valor antes de lanzarla (V17-1)
    xy_base: dict = field(default_factory=dict)     # compensación XY del proceso al mostrar el paso xy
    start: dict = field(default_factory=dict)       # la base al empezar: elegir "current" cambia `base`, no esto
    copy: str = ""                                  # otro nombre que el usuario confirmó (la copia de un preset de sistema)
    origin: str = ""                                # impresora y variante al empezar: la columna depende de ellas
    look: int | None = None                         # lectura ya hecha que se está viendo con Atrás; None: el paso en curso

    def __post_init__(self):
        if not self.steps:
            self.steps = list(LEVELS[self.level])
        if not self.start:      # sesión nueva, o de antes de 0.2.6: lo mejor que se sabe
            self.start = dict(self.base)

    @property
    def done(self):
        return self.idx >= len(self.steps)

    @property
    def step(self):
        return None if self.done else self.steps[self.idx]

    def current(self):
        return {**self.base, **self.values}

    def params(self):
        return step_params(self.step, self.bowden, self.current(), self.kind)

    def entry(self, reading, overrides=None, extra=None):
        """La lectura del paso actual con todo lo que explica su resultado; no cambia la sesión (sirve a la vista previa)."""
        step, cur, params = self.step, self.current(), self.params()
        computed = compute(step, reading, cur, {**params, **(extra or {})})
        edits = {} if step in GUIDE_STEPS else dict(overrides or {})   # la guía se copia a mano: no se edita
        saved = {k: v for k, v in apply_overrides(computed, edits).items() if k not in OPTIONAL or v != computed[k]}
        return {"step": step, "reading": reading, "extra": dict(extra or {}), "params": params,
                "before": {k: cur.get(k) for k in (*computed, *STEP_READS.get(step, ()))}, "computed": computed,
                "saved": saved, "overrides": edits}

    def record(self, reading, overrides=None, extra=None):
        """Aplica la lectura al paso actual (con los valores que el usuario editó), avanza
        y devuelve los valores a escribir. `extra`: datos del paso además de la lectura (p. ej. la placa).
        Guarda en `readings` todo lo que hace falta para explicar el resultado y para deshacerlo."""
        return self._commit(self.entry(reading, overrides, extra))

    def _commit(self, entry):
        step, cur, undo, result = self.step, self.current(), self._snapshot(), entry["saved"]
        validate(result)
        self.readings.append({**entry, "undo": undo})
        self.idx += 1
        if step in GUIDE_STEPS:     # solo se muestra al final; no toca el perfil
            self.guide.update(result)
            return {}
        if step == "pa":
            self.pa_flow = _flow(cur)
        elif step.startswith("flow"):
            self._recheck_pa(first_float(result["filament_flow_ratio"]))
        self.values.update(result)
        self.calibrated.update({k: [v, step] for k, v in result.items()})
        return result

    def _snapshot(self):
        return copy.deepcopy({k: getattr(self, k) for k in UNDO_FIELDS})

    def back(self):
        """Deshace el último paso. Devuelve lo que hay que reescribir en Orca: lo que ese paso
        escribió vuelve al valor de antes (de la sesión o de la base; sin valor conocido se deja)."""
        if not (self.readings and "undo" in self.readings[-1]):
            self.idx = max(0, self.idx - 1)     # sesión de 0.2.4: sin datos para deshacer
            return {}
        entry = self.readings.pop()
        for k, v in entry.pop("undo").items():
            setattr(self, k, v)
        self.undone.append({**entry, "at": self.idx})
        cur = self.current()
        written = {} if entry["step"] in GUIDE_STEPS else entry["saved"]
        return {k: cur[k] for k in written if cur.get(k) not in (None, "")}

    def prior(self):
        """La última lectura deshecha de este mismo paso, si lo que ajusta sigue como al hacerla o ya tiene su resultado.
        Una corregida no vuelve; la PA repetida no toma la de la primera vez."""
        if self.done:
            return None
        cur, first = self.current(), self.steps.index(self.step)    # `at` falta en lo deshecho por versiones anteriores
        return next((e for e in reversed(self.undone) if e["step"] == self.step and not e.get("revised")
                     and e.get("at", first) == self.idx
                     and all(same_value(cur.get(k), v) or same_value(cur.get(k), e["before"].get(k))
                             for k, v in e["saved"].items())), None)

    def own_results(self, live):
        """[(clave, valor de la sesión, valor en Orca)]: Orca tiene el resultado de una prueba deshecha, no un cambio ajeno."""
        done = {}
        for e in self.undone:
            if not e.get("revised") and e["step"] not in GUIDE_STEPS:
                for k, v in e["saved"].items():
                    done.setdefault(k, []).append(v)
        cur = self.current()
        return [(k, cur.get(k), live.get(k)) for k, vals in done.items() if k not in self.values
                and not same_value(cur.get(k), live.get(k)) and any(same_value(v, live.get(k)) for v in vals)]

    def redo(self, every=True):
        """Recupera lo deshecho desde el paso en curso (o solo ese paso). Devuelve las lecturas recuperadas."""
        out = []
        while (entry := self.prior()) and (every or not out):
            self.undone.remove(entry)
            entry = {k: v for k, v in entry.items() if k != "at"}
            if entry["step"] not in GUIDE_STEPS:    # Orca ya tenía el resultado: el original es el de antes de la prueba
                self.base.update({k: entry["before"][k] for k in entry["saved"]
                                  if k not in self.values and entry["before"].get(k) is not None})
            # La PA se midió con el flujo que había antes de la prueba de flujo que la siguió.
            flow = next((e["before"] for e in reversed(self.undone) if e["step"].startswith("flow") and not e.get("revised")
                         and e["step"] == next((x for x in self.steps[self.idx:] if x.startswith("flow")), None)), None)
            self._commit(entry)
            if entry["step"] == "pa" and flow:
                self.pa_flow = _flow(flow)
            out.append(entry)
        return out

    @property
    def pos(self):
        """El paso en pantalla: el que se revisa o el que está en curso."""
        return self.idx if self.look is None else self.look

    def can_look(self, i):
        """Si la lectura `i` se puede volver a ver (una sesión de 0.2.4 no guardó cómo se hizo)."""
        return 0 <= i < min(self.idx, len(self.readings)) and "undo" in self.readings[i]

    def at(self, i):
        """Copia de la sesión como estaba al hacer la lectura `i`: con qué se imprimió, aunque después se corrigiera otra."""
        entry = self.readings[i]
        past = copy.deepcopy(self)
        for k, v in copy.deepcopy(entry["undo"]).items():
            setattr(past, k, v)
        past.values.update({k: v for k, v in entry["before"].items() if v is not None})
        past.steps, past.idx, past.look, past.readings = list(self.steps), i, None, past.readings[:i]
        extra = entry["extra"]
        if "flow0" in extra:
            past.launched[entry["step"]] = extra["flow0"]
        if "cur_contour" in extra:
            past.xy_base = {"xy_contour_compensation": extra["cur_contour"], "xy_hole_compensation": extra["cur_hole"]}
        return past

    def revise(self, i, reading, overrides=None, extra=None):
        """Corrige la lectura `i` sin tocar las demás: cada una se midió sobre su propia impresión. Devuelve lo que hay
        que escribir; un valor que ajustó una prueba posterior se queda con el de esa prueba."""
        old, past = self.readings[i], self.at(i)
        entry = past.entry(reading, overrides, extra)
        new, step = entry["saved"], entry["step"]
        validate(new)
        if all(entry[k] == old[k] for k in ("reading", "extra", "saved", "overrides")):
            return {}
        self.undone.append({**{k: v for k, v in old.items() if k != "undo"}, "revised": True})
        self.readings[i] = {**entry, "undo": old["undo"]}
        # Lo que la lectura vieja escribió y la nueva no (otra placa, velocidad opcional) vuelve a lo de antes.
        cur = past.current()
        change = {**{k: cur[k] for k in old["saved"] if cur.get(k) not in (None, "")}, **new}
        live = dict(self.values)

        def amend(state):
            if step in GUIDE_STEPS:
                state["guide"].update(change)
                return
            state["values"].update(change)
            for k in change:
                mark = [new[k], step] if k in new else old["undo"]["calibrated"].get(k)
                if mark:
                    state["calibrated"][k] = mark
                else:
                    state["calibrated"].pop(k, None)
        for later in self.readings[i + 1:]:     # repetir una prueba posterior vuelve a este valor, no al corregido
            amend(later["undo"])
            change = {k: v for k, v in change.items() if k not in later["saved"]}
        amend(vars(self))
        if step in GUIDE_STEPS:
            return {}
        written = {k: v for k, v in change.items() if not same_value(v, live.get(k))}
        if "filament_flow_ratio" in written and step.startswith("flow"):
            if self.step == "pa" and "pa" in self.steps[:self.idx]:     # la repetición pendiente se decide otra vez
                del self.steps[self.idx]
                self.pa_rechecked = False
            self._recheck_pa(first_float(written["filament_flow_ratio"]))
        return written

    def _recheck_pa(self, flow):
        """Un cambio grande de flujo mueve la PA: se repite una vez, al terminar el flujo, si la PA ya se calibró
        en esta sesión. Se compara el flujo final con el de la PA (sesión vieja sin él: el de la base)."""
        if any(x.startswith("flow") for x in self.steps[self.idx:]):
            return                                  # falta la pasada fina: decide al final
        measured = self.pa_flow if self.pa_flow is not None else _flow(self.base)
        if (self.level in ("standard", "thorough", "custom") and "pa" in self.steps[:self.idx]
                and not self.pa_rechecked and abs(round(flow * 1000) - round(measured * 1000)) >= PA_RECHECK_MILLI):
            self.steps.insert(self.idx, "pa")   # idx ya apunta al paso siguiente
            self.pa_rechecked = True

    def to_json(self):
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text):
        data = json.loads(text)
        data.pop("tower", None)   # 0.2.4 y anteriores: torre leída del G-code, que Orca 2.5.4 no deja leer
        return cls(**data)


# Identidad de esta instancia de Orca. No sirve el pid: en Flatpak cada instancia tiene su propio
# espacio de pids y todas se ven como el mismo número.
INSTANCE = uuid.uuid4().hex[:12]
_LOCKS = {}   # archivo de bloqueo -> abierto: el bloqueo dura lo que dure la instancia


def try_lock(path):
    """Bloquea `path` sin esperar y lo deja abierto. None si otro proceso lo tiene. El sistema suelta el
    bloqueo cuando el proceso termina, aunque sea por un cierre inesperado."""
    f = open(path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not os.path.samestat(os.fstat(f.fileno()), os.stat(path)):
            raise FileNotFoundError(path)      # otra instancia lo borró mientras se bloqueaba
        return f
    except OSError:
        f.close()
        return None


# ---------------------------------------------------------------------------
# Textos, un bloque por idioma
# ---------------------------------------------------------------------------

I18N = {
    "es": {
        "title": "Calibrador de filamento",
        "purpose_title": "Qué corrige",
        "show_tips": "Mostrar consejos",
        "btn_dock": "Abrir junto a Prepare",
        "btn_dock_tip": "Abre estas instrucciones en un panel junto a la vista 3D de la pestaña Prepare, para verlas mientras usas el diálogo de calibración. Ve a Prepare para verlo.",
        "docked": "Abierto junto a la vista 3D de Prepare: así lo tienes a la vista mientras usas el diálogo de calibración. Puedes moverlo o sacarlo flotando.",
        "how_title": "Cómo elegir el mejor valor",
        "purpose_temp": "Busca la temperatura de boquilla a la que este filamento funde y se une bien entre capas. Demasiado fría: capas débiles, puentes que se caen y subextrusión. Demasiado caliente: hilos, goteo, voladizos caídos y detalles blandos; si pasa el límite del material, el plástico se degrada, la pieza queda frágil y libera más gases durante la extrusión.",
        "purpose_mvs": "Mide cuánto plástico (mm³/s) puede fundir el hotend a esta temperatura. Orca limita la velocidad de impresión a ese valor para que a velocidades altas no haya subextrusión ni capas débiles.",
        "purpose_pa": "Compensa la presión que se acumula en la boquilla al acelerar y frenar. Sin ajustar, las esquinas salen abultadas, aparecen huecos después de cada esquina y el ancho de línea varía con la velocidad.",
        "purpose_flow": "Ajusta cuánto plástico sale realmente frente a lo que Orca calcula (el diámetro y la densidad varían entre marcas y bobinas). Con flujo alto la superficie superior queda rugosa y las piezas salen grandes; con flujo bajo quedan huecos entre líneas y paredes débiles.",
        "purpose_retraction": "Encuentra la retracción mínima que evita hilos y goteo en los desplazamientos. Más de la necesaria hace la impresión más lenta y puede causar atascos; menos deja hilos entre partes.",
        "how_temp": "Cada bloque de la torre se imprimió a una temperatura (de abajo hacia arriba baja de 5 en 5 °C). Elige el bloque con puentes limpios, voladizo sin caerse, superficie uniforme y sin hilos. Si varios se ven bien, elige el del medio. Opcional: intenta romper la torre con las manos; si se parte fácil en un bloque, esa temperatura es demasiado fría.",
        "how_mvs": "Usa un vernier o una regla y mide desde la cama hasta la altura donde la pared empieza a fallar: aparecen huecos, la superficie se vuelve mate o rugosa, o las capas se separan. Escribe esa altura; el plugin calcula el flujo y le resta un 15 % de margen.",
        "how_pa": "Cada patrón tiene su valor impreso al lado. Elige el que tenga la punta de la esquina más definida y el ancho de línea más parejo: sin bulto en la punta ni hueco justo después. Míralo con luz rasante. Si varios se ven igual, márcalos todos: se usa el promedio.",
        "how_flow": "Cada bloque tiene impreso su modificador. Elige el de superficie superior más lisa, con la guía junto a los bloques. En las pasadas, si varios empatan, márcalos todos.",
        "read_light": "Luz de lado: pon la pieza junto a una lámpara e inclínala; la luz rasante marca cada línea.",
        "read_nail": "Pasa la uña por encima: en el mejor bloque se desliza sin saltos.",
        "read_gaps": "Huecos o surcos entre líneas: falta material.",
        "read_ridges": "Crestas o bordes levantados entre líneas: sobra material.",
        "read_transparent": "Tu filamento parece transparente: la superficie cuesta más de leer y es normal que varios bloques empaten. Confía más en la uña que en la vista.",
        "how_retraction": "Usa un vernier o una regla y mide desde la cama hasta la altura donde ya no aparecen hilos. Cada milímetro de torre sube la retracción un paso; el plugin calcula la longitud. Si la medida cae justo en un cambio de sección, ajusta el valor en «Se guardará». La torre de Orca no cambia la velocidad: modifícala solo si ya sabes qué valor usar.",
        "example_retraction": "Ejemplo: con inicio {start} mm y paso {step} mm, si mides {h} mm se guarda {v} mm.",
        "example_mvs": "Ejemplo: con inicio {start} mm³/s y paso {step} mm³/s, si mides {h} mm se guarda {v} mm³/s (ya con el margen).",
        "limit_retraction": "Los hilos siguieron hasta la cima: la longitud máxima no los quitó, así que no es una solución. Seca el filamento, baja la temperatura o revisa que la boquilla no gotee antes de alargar la retracción.",
        "limit_mvs": "La impresora no falló dentro del rango: solo sabes que el máximo es al menos este valor. Repite con un rango más alto si lo necesitas.",
        "pass2_range": "La pasada fina probará de {lo} a {hi}: si crees que el mejor flujo queda fuera, elige otro bloque.",
        "limit_mvs_low": "Falló desde la base: el inicio del rango ya era demasiado. Revisa la alimentación del filamento o repite con un inicio más bajo; este valor no es fiable.",
        "limit_retraction_edge": "Tu medida cae a menos de 0.05 mm de un cambio de sección: puede corresponder a cualquiera de las dos longitudes vecinas. Mira bien la torre en ese punto y corrige el valor en «Se guardará» si hace falta.",
        "limit_shrink": "El cálculo se salió del rango de Orca (50–150 %) y se limitó: la pieza seguirá con algo de error. Revisa la medida o la compensación XY.",
        "pa_adaptive": "Este filamento tiene activado el Pressure Advance adaptativo: Orca usa su modelo e ignora el valor fijo que calibres aquí. Desactívalo en el filamento si quieres usar este valor.",
        "menu_temp": "Temperatura",
        "menu_mvs": "Flujo máximo (Max flowrate)",
        "menu_pa": "Pressure advance",
        "menu_flow": "Flow ratio",
        "menu_retraction": "Retracción",
        "dlg_temp": "Calibración de temperatura",
        "dlg_mvs": "Prueba de velocidad volumétrica máxima",
        "dlg_pa": "Calibración PA",
        "dlg_flow": "Calibración de flow ratio",
        "dlg_retraction": "Retracción",
        "dlg_ok": "OK",
        "d_filament_type": "Tipo de filamento",
        "d_settings": "Ajustes",
        "d_start_temp": "Temp. inicial",
        "d_end_temp": "Temp. final",
        "d_temp_step": "Paso de temp.",
        "d_autoscale": "Autoescalar para la boquilla",
        "d_start_vol": "Velocidad volumétrica inicial",
        "d_end_vol": "Velocidad volumétrica final",
        "d_step": "Paso",
        "d_extruder_type": "Tipo de extrusor",
        "d_method": "Método",
        "d_start_pa": "PA inicial",
        "d_end_pa": "PA final",
        "d_pa_step": "Paso de PA",
        "d_print_numbers": "Imprimir números",
        "d_top_pattern": "Patrón de superficie superior",
        "pat_archimedeanchords": "Archimedean Chords",
        "pat_monotonic": "Monotonic",
        "d_accels": "Aceleraciones",
        "d_speeds": "Velocidades",
        "empty": "vacío",
        "empty_hint": "Los campos vacíos se dejan vacíos en Orca.",
        "d_test_type": "Tipo de prueba",
        "d_start_retr": "Retracción inicial",
        "d_end_retr": "Retracción final",
        "i_dialog": "Deja el diálogo «{dialog}» así:",
        "i_ok": "Pulsa OK: Orca crea un proyecto nuevo con la pieza de prueba.",
        "i_print": "Lamina e imprime la prueba.",
        "edit_hint": "Puedes ajustar los valores antes de continuar.",
        "i_measure": "Revisa la pieza y marca el resultado abajo.",
        "selected": "seleccionado",
        "checked": "activado",
        "name_temp": "Temperatura",
        "name_mvs": "Flujo máximo",
        "name_pa": "Pressure advance",
        "name_flow_yolo": "Flow ratio",
        "name_flow_pass1": "Flow ratio 1",
        "name_flow_pass2": "Flow ratio 2",
        "name_retraction": "Retracción",
        "i_open": "En Orca abre Calibración → {menu}.",
        "range": "Entre {min} y {max}",
        "err_empty": "Escribe un número.",
        "err_pick": "Elige un valor.",
        "err_message": "La página mandó datos que no son de este paso. No cambié nada: vuelve a intentarlo.",
        "err_range": "Debe estar entre {min} y {max}.",
        "confirm_reset": "¿Cancelar la calibración? Los valores que ya aplicó siguen en el filamento, sin guardar. Puedes restaurar los originales.",
        "btn_cancel": "Cancelar",
        "working": "Procesando…",
        "choose_brand": "Marca:",
        "choose_filament": "Filamento:",
        "choose_level": "Intensidad:",
        "filament_kind": "Tipo detectado: {kind}",
        "level_quick": "Rápido (~2 impresiones): PA + Flujo",
        "level_standard": "Estándar (~5-6): Temp, MVS, PA, Flujo, Retracción",
        "level_thorough": "Exhaustivo (~7-8): Estándar con flujo en 2 pasadas",
        "resume": "Hay una sesión sin terminar para {filament} (paso {n} de {total}).",
        "btn_resume": "Continuar",
        "btn_new": "Empezar de nuevo",
        "printed_title": "¿Con cuál imprimiste la pieza?",
        "printed_col": "De la calibración",
        "printed_use_session": "Con el de la calibración",
        "printed_use_current": "Con el actual",
        "drift_title": "Valores descartados",
        "drift_title_start": "Ajustes cambiados",
        "drift_start": "Estos ajustes cambiaron en Orca desde que empezó la calibración, y ninguna prueba los ha calibrado todavía. ¿Con cuáles quieres seguir?",
        "drift_col_start": "Al empezar",
        "drift_use_start": "Volver a los del principio",
        "target_title": "¿Es el filamento de la calibración?",
        "origin_title": "¿En qué impresora y variante?",
        "origin_q": "Esta calibración se empezó con una versión anterior del plugin, que no guardaba la impresora ni la variante del extrusor. Ahora está activa «{now}». No escribí nada. Si la calibración es de «{now}», sigue; si no, cambia la impresora o la variante en Orca.",
        "origin_yes": "Es de «{now}»: seguir",
        "target_cancel": "No escribir nada",
        "reapply_q": "Esta calibración se hizo con «{origin}» y ahora está activa «{now}». Si la aplicas, se escribe en «{filament}» para «{now}»: {values}. Todavía no escribí nada.",
        "reapply_q_old": "Esta calibración es de una versión anterior que no guardaba la impresora ni la variante. Si la aplicas, se escribe en «{filament}» para «{now}»: {values}. Todavía no escribí nada.",
        "reapply_yes": "Aplicar en «{now}»",
        "err_history_missing": "El filamento «{filament}» de esa calibración ya no está en Orca. No cambié nada.",
        "err_history_changed": "Esa calibración cambió o se borró del historial desde que la elegiste. No cambié nada: vuelve a elegirla.",
        "target_q": "En Orca está activo «{active}», pero esta calibración escribe en «{filament}». No escribí nada. Si «{active}» es la copia que acabas de guardar de «{filament}», sigue en ella; si no, elige «{filament}» en Orca.",
        "target_yes": "Es mi copia: seguir en «{active}»",
        "target_no": "No: elegiré «{filament}»",
        "err_other_origin": "Desde que empezó la calibración cambió la impresora o la variante del extrusor: ahora es «{now}» y la calibración es de «{origin}». No escribí nada: vuelve a «{origin}» en Orca y vuelve a intentarlo.",
        "drift_q_printed": "La contracción de tu perfil cambió desde que empezaste. El cálculo depende de con cuál se imprimió la pieza: elige esa.",
        "drift_q_printed_xy": "La compensación X-Y de tu perfil de proceso cambió desde que se mostró este paso. El cálculo depende de con cuál se imprimió el cubo: elige esa.",
        "drift_text": "Los valores de los pasos anteriores no están en tu perfil actual; probablemente se descartaron al crear la prueba (Orca pregunta si conservar los cambios sin guardar). ¿Cuáles quieres usar para seguir?",
        "drift_col_current": "Actual en Orca",
        "drift_col_session": "Calibrado",
        "drift_use_session": "Usar los de la calibración",
        "drift_use_current": "Seguir con los actuales",
        "drift_kept": "Si sigues con los actuales, los valores calibrados quedan guardados y puedes aplicarlos al terminar; solo se pierden si inicias una calibración nueva desde cero.",
        "unused_title": "Valores calibrados que no estás usando",
        "use_calibrated": "Usar los de la calibración",
        "btn_diag": "Copiar diagnóstico",
        "diag_copied": "Diagnóstico copiado. Pégalo en tu reporte; no incluye hosts de impresión ni credenciales.",
        "diag_manual": "No se pudo copiar solo. Selecciona el texto y cópialo (Ctrl+C):",
        "btn_ai": "Copiar para pedir ayuda a una IA",
        "ai_edit": "Revisa o cambia el texto antes de copiarlo. No incluye hosts de impresión, cuentas ni rutas.",
        "ai_notes": "¿Qué ves en tus impresiones?",
        "url_copied": "Dirección copiada.",
        "btn_copy": "Copiar",
        "ai_copied": "Copiado. Pégalo en la IA que uses (Claude, ChatGPT…) y cuéntale qué ves en tus impresiones.",
        "ai_intro": "Estoy calibrando un filamento en OrcaSlicer con el plugin Filament Calibrator. Abajo están mi equipo, cada prueba con el rango que imprimí, lo que leí, la fórmula y el resultado. Los resultados no me convencen: ¿qué puede estar mal y qué probarías?",
        "ai_intro_values": "Estoy calibrando un filamento en OrcaSlicer con el plugin Filament Calibrator. Abajo están mi equipo y los valores del filamento. Los resultados no me convencen: ¿qué puede estar mal y qué probarías?",
        "ai_no_tests": "Todavía no registré ninguna prueba en esta calibración.",
        "ai_old": "Esta calibración la guardó una versión anterior del plugin: solo quedan los valores finales, sin las pruebas ni las lecturas.",
        "ai_value": "Valor guardado",
        "ai_equipment": "Equipo",
        "ai_equipment_now": "Equipo actual",
        "ai_origin": "Calibración hecha con",
        "ai_origin_none": "No se guardó: la calibración es de una versión anterior del plugin.",
        "ai_printer": "Impresora",
        "ai_nozzle": "Boquilla",
        "ai_extruder": "Extrusor",
        "ai_bowden": "Bowden",
        "ai_direct": "Directo",
        "ai_filament": "Filamento",
        "ai_setting": "Ajuste",
        "ai_start": "Al empezar",
        "ai_now": "Después de las pruebas",
        "ai_live": "Valores actuales del filamento en Orca",
        "ai_tests": "Pruebas, en orden",
        "ai_test": "Prueba de Orca",
        "ai_reading": "Lo que leí",
        "ai_formula": "Fórmula",
        "ai_result": "Resultado",
        "ai_saved": "Guardado (editado a mano)",
        "ai_guide": "Solo se mostró para el perfil de proceso; no se guardó.",
        "ai_outer": "exterior",
        "ai_measures": "modelo → pieza",
        "approx": "aproximado",
        "f_floor": "mínimo del material",
        "f_cap": "límite de Orca: 50–150 %",
        "f_section": "a {z} mm: tramo desde {z0} mm",
        "ai_picks": "bloques marcados",
        "ai_doubt_same": "casi iguales a la pasada 1: punto medio",
        "ai_doubt_unsure": "no estaba seguro: punto medio",
        "ai_verify": "PA de verificación tras cambiar el flujo",
        "ai_undone": "Lecturas corregidas o repetidas",
        "ai_notices": "Valores descartados por Orca",
        "ai_drift_session": "volví a aplicar los valores calibrados",
        "ai_drift_current": "seguí con los valores de Orca",
        "ai_at_finish": "Al guardar",
        "btn_start": "Empezar",
        "btn_next": "Siguiente",
        "btn_back": "Atrás",
        "pa_again": "Esta prueba se repite a propósito: el Flow ratio pasó de {was} a {now} desde que la hiciste, y el Pressure advance depende de él.",
        "review_note": "Ya hiciste esta prueba: esto es lo que pusiste. Mirarlo no cambia nada. Si corriges algo, se actualizan los valores de esta prueba y las demás se quedan como están.",
        "btn_repeat": "Repetir desde esta prueba",
        "undone_note": "Ya habías hecho estas pruebas y se deshicieron. Puedes recuperar los resultados sin volver a imprimir:",
        "btn_redo": "Recuperar mis resultados",
        "redone": "Recuperado: {steps}.",
        "confirm_repeat": "¿Repetir desde esta prueba? Se deshacen sus valores y los de las pruebas siguientes, también en el filamento.",
        "review_updated": "Corregiste {step}: {values}.",
        "review_same": "Corregiste {step}. El filamento no cambia: ya tiene ese valor o el de una prueba posterior.",
        "btn_launch": "Generar prueba automáticamente",
        "btn_finish": "Aplicar perfil",
        "step_of": "Paso {n} de {total}",
        "keep_changes": "Si Orca pregunta «Some presets are modified», pulsa Discard (Descartar). Tu filamento ya está guardado: así solo se borran los ajustes de la prueba anterior.",
        "save_title": "Antes de la siguiente prueba, guarda el filamento",
        "save_why": "Al crear la prueba, Orca pregunta qué hacer con los cambios sin guardar. Si el filamento ya está guardado, no se pierde nada de lo calibrado.",
        "save_open": "En la barra lateral, pasa el ratón sobre el filamento y pulsa el icono del lápiz («Click to edit preset»). Se abre la configuración del filamento.",
        "save_click": "Arriba, junto al nombre del filamento, pulsa el icono de guardar (el disquete). Se abre la ventana «Save preset».",
        "save_name_new": "Este filamento viene con Orca y no se puede sobrescribir, por eso pide un nombre. Borra el que propone, escribe {name} y pulsa OK.",
        "save_name_same": "Deja el nombre como está ({name}) y pulsa OK. Si Orca pregunta si quieres reemplazarlo, di que sí.",
        "btn_saved": "Ya lo guardé",
        "save_ok": "Filamento guardado. Ya puedes crear la siguiente prueba.",
        "save_not_yet": "Orca todavía tiene cambios sin guardar en el filamento. Sigue los pasos de arriba y vuelve a pulsar «Ya lo guardé».",
        "save_lost": "Los valores calibrados se habían perdido (quizá se pulsó Discard antes de guardar). Los volví a aplicar: guarda el filamento ahora.",
        "auto_ready": "Prueba generada y laminada. Revisa la placa y pulsa Imprimir.",
        "auto_failed": "No se pudo generar automáticamente; hazlo desde el menú.",
        "applied": "{step} aplicado: {values}",
        "will_save": "Se guardará:",
        "k_nozzle_temperature": "Temp. boquilla",
        "k_nozzle_temperature_initial_layer": "Temp. primera capa",
        "k_filament_max_volumetric_speed": "Vel. volumétrica máx.",
        "k_enable_pressure_advance": "Pressure advance activado",
        "k_pressure_advance": "Pressure advance",
        "k_filament_flow_ratio": "Flow ratio",
        "k_filament_retraction_length": "Retracción",
        "k_filament_retraction_speed": "Velocidad de retracción",
        "printer_value": "valor de la impresora",
        "k_filament_cost": "Precio/kg",
        "k_default_filament_colour": "Color",
        "summary": "Resumen de la calibración",
        "col_key": "Ajuste",
        "col_old": "Antes",
        "col_new": "Ahora",
        "name_label": "Nombre del perfil",
        "basic_info": "Información básica",
        "b_filament_type": "Tipo",
        "b_filament_vendor": "Marca",
        "b_filament_soluble": "Material soluble",
        "b_filament_is_support": "Material de soporte",
        "b_filament_change_length": "Longitud de ramming",
        "b_default_filament_colour": "Color por defecto",
        "b_filament_diameter": "Diámetro",
        "b_filament_density": "Densidad",
        "b_filament_shrink": "Contracción (XY)",
        "b_filament_shrinkage_compensation_z": "Contracción (Z)",
        "b_filament_cost": "Precio",
        "b_temperature_vitrification": "Temperatura de ablandamiento",
        "b_idle_temperature": "Temperatura en reposo",
        "b_nozzle_temperature_range_low": "Temp. de boquilla recomendada (mín.)",
        "b_nozzle_temperature_range_high": "Temp. de boquilla recomendada (máx.)",
        "vendor_hint": "Elige una marca o escribe una nueva.",
        "basic_hint": "Se guarda solo lo que cambies.",
        "pick": "Elegir…",
        "clear": "Quitar",
        "save_manual": "Valores aplicados, pero todavía no están guardados. En Orca pulsa Guardar en la sección Filamento y guárdalo como «{name}»; si antes cambias de filamento o cierras Orca, se pierden.",
        "saved": "Perfil guardado como {name}.",
        "error": "Error: {msg}",
        "variant_unknown": "No se pudo saber qué variante de extrusor usa la impresora (¿boquillas distintas?). Edita el preset en Orca.",
        "suffix": "calibrado",
        "ask_temp": "Temperatura del mejor bloque (°C):",
        "ask_mvs": "Altura (mm) donde la superficie pierde calidad o falla:",
        "ask_pa": "¿Qué patrones tienen las esquinas más nítidas? Si varios se ven igual, márcalos todos.",
        "ask_flow_yolo": "Modificador del bloque más liso; si dos empatan, el de menor valor:",
        "err_gap": "Marcaste bloques separados. Revísalos de nuevo: si dos empatan, los de en medio también deberían verse igual.",
        "doubt_q": "En la pasada 1 elegiste {base}, y no el bloque de al lado, más bajo. Ahora elegiste {value}, que queda cerca de ese bloque. ¿Se veían casi iguales?",
        "btn_doubt_same": "Sí, casi iguales: usar {v} (punto medio)",
        "btn_doubt_clear": "No, este es claramente mejor: usar {v}",
        "btn_doubt_unsure": "No estoy seguro: usar {v}",
        "doubt_yolo": "Como no estabas seguro, se usó el punto medio. Si tus piezas no te convencen, haz después la prueba YOLO (nivel Personalizado) para afinarlo.",
        "ask_flow_pass1": "¿Cuáles se ven y se sienten mejor? Si no notas diferencia, marca todos los que empaten.",
        "ask_flow_pass2": "¿Cuáles se ven y se sienten mejor? Si no notas diferencia, marca todos los que empaten.",
        "ask_retraction": "Altura (mm) donde empieza la primera sección sin hilos:",
        "level_problem": "Tengo un problema: corrige solo lo que falla",
        "level_benchy": "Verificar con un Benchy: revisa un perfil con una pieza conocida",
        "benchy_title": "Verificar con un Benchy",
        "benchy_get_title": "1. Consigue el Benchy",
        "benchy_get": "Orca ya lo trae: clic derecho en una zona vacía de la placa → Añadir Modelos Prácticos → 3DBenchy.",
        "benchy_alt": "Si no lo encuentras en el menú, descárgalo y busca «Benchy»:",
        "benchy_print_title": "2. Imprímelo",
        "benchy_print": "Con tu impresora, este filamento y tu proceso de siempre, sin tocar velocidades. Si ya imprimiste un Benchy con este perfil, sáltate este paso.",
        "benchy_check_title": "3. Revisa cada parte",
        "benchy_ok_label": "Bien",
        "benchy_bad_label": "Mal",
        "benchy_unsure_label": "No sé",
        "benchy_unsure_help": "«No sé» o sin marcar cuenta como bien.",
        "btn_benchy_done": "Ver resultado",
        "benchy_result_title": "Resultado del Benchy",
        "benchy_all_ok": "Tu perfil está listo: ninguna parte salió mal.",
        "benchy_tests": "Pruebas que lo corrigen: {steps}.",
        "benchy_no_tests": "Nada de esto se corrige con una prueba de filamento: sigue los consejos.",
        "btn_benchy_calibrate": "Calibrar esto",
        "ai_intro_benchy": "Imprimí un 3DBenchy con este filamento y algunas partes salieron mal. ¿Qué me recomiendas ajustar?",
        "ai_benchy": "Partes del Benchy que salieron mal",
        "benchy_chimney_name": "Chimenea",
        "benchy_chimney_look": "Entre la chimenea y la cabina, ¿hay hilos o pelos?",
        "benchy_chimney_ok": "Bien: el espacio está limpio, sin hilos.",
        "benchy_chimney_fix": "Hilos: la boquilla gotea al moverse de una pieza a otra. Se corrige con la temperatura y la retracción.",
        "benchy_hull_name": "Casco (laterales)",
        "benchy_hull_look": "¿Los laterales tienen surcos, huecos o rebabas, o se sienten ásperos?",
        "benchy_hull_ok": "Bien: paredes parejas y lisas al tacto.",
        "benchy_hull_fix": "Falta o sobra material. Se corrige con el flow ratio.",
        "benchy_corners_name": "Esquinas de la cabina y ventanas",
        "benchy_corners_look": "¿Las esquinas salen abultadas o redondeadas, o hay marcas justo después de cada esquina?",
        "benchy_corners_ok": "Bien: esquinas rectas y definidas.",
        "benchy_corners_fix": "La presión en la boquilla no sigue los cambios de velocidad. Se corrige con el pressure advance.",
        "benchy_layers_name": "Capas del casco",
        "benchy_layers_look": "Aprieta el casco con los dedos: ¿hay grietas o capas que se despegan?",
        "benchy_layers_ok": "Bien: las capas no se separan.",
        "benchy_layers_fix": "Las capas no se unen bien; suele ser una temperatura baja. Se corrige con la torre de temperatura.",
        "benchy_bridge_name": "Techo de la cabina y proa",
        "benchy_bridge_look": "Bajo el techo de la cabina (puente), ¿cuelgan hilos? ¿La proa (voladizo) sale enroscada o caída?",
        "benchy_bridge_ok": "Bien: el techo es plano por debajo y la proa sale limpia.",
        "benchy_bridge_fix": "Puentes y voladizos dependen sobre todo del ventilador de capa, que el plugin no calibra: súbelo si puedes. La temperatura también influye, y esa sí se prueba.",
        "benchy_size_name": "Medidas",
        "benchy_size_look": "Con un calibrador: largo 60 mm, ancho 31 mm y alto 48 mm. ¿Alguna no coincide?",
        "benchy_size_ok": "Bien: las tres coinciden; unas décimas de diferencia son normales.",
        "benchy_size_fix": "La pieza sale más grande o más chica. Se corrige con la contracción del filamento.",
        "benchy_base_name": "Base y primera capa",
        "benchy_base_look": "¿La base se ensancha hacia fuera (pata de elefante) o tiene esquinas levantadas?",
        "benchy_base_ok": "Bien: base recta y pegada a la cama.",
        "benchy_base_fix": "Es de la cama y la primera capa, no del filamento: revisa la altura de la primera capa (Z offset), la limpieza de la placa y la adhesión. El plugin no lo prueba.",
        "choose_symptoms": "¿Qué falla en tus impresiones? Puedes elegir varios.",
        "sym_stringing": "Hilos o goteo entre partes",
        "sym_extrusion": "Huecos entre líneas o superficie superior rugosa (sobre o subextrusión)",
        "sym_corners": "Esquinas abultadas o redondeadas, o un hueco justo después de cada esquina",
        "sym_fast": "Subextrusión solo en las partes rápidas",
        "sym_layers": "Capas que se separan o piezas que se rompen fácil",
        "sym_size": "La pieza sale más grande o más chica que el modelo",
        "sym_sticks": "La pieza queda demasiado pegada a la placa PEI y cuesta despegarla",
        "sym_holes": "Los agujeros salen más chicos o las piezas no encajan entre sí",
        "err_symptom": "Elige al menos un problema.",
        "level_custom": "Personalizado: elige qué pruebas correr",
        "choose_tests": "¿Qué pruebas quieres correr? Van en el orden de siempre.",
        "custom_how": "Cómo medirlo",
        "custom_yolo": "YOLO (1 prueba)",
        "custom_flow": "2 pasadas",
        "err_custom": "Elige al menos una prueba.",
        "name_shrink": "Tamaño de la pieza",
        "purpose_shrink": "Algunos materiales se encogen al enfriarse y las piezas salen más chicas (o más grandes) que el modelo. La contracción (XY) del filamento hace que Orca escale la pieza para compensarlo.",
        "how_shrink": "Usa una pieza con un lado largo y recto: 50 mm o más; cuanto más largo, más precisa la corrección. Mide ese lado con un vernier en varios puntos y usa el promedio. Si el error está solo en los agujeros o en la primera capa, no es contracción: eso se ajusta en el perfil de proceso.",
        "i_measure_part": "Esta corrección no necesita una prueba de calibración: basta con medir una pieza que ya imprimiste con este filamento.",
        "ask_expected": "Medida en el modelo (mm):",
        "ask_shrink": "Medida real de la pieza (mm):",
        "name_bed": "Temperatura de la cama",
        "purpose_bed": "Una cama demasiado caliente hace que algunas piezas se peguen tanto a la placa PEI que cuesta despegarlas o se dañan al quitarlas. Bajar un poco la temperatura de la cama de este filamento lo corrige sin perder adherencia.",
        "how_bed": "Antes de bajarla: deja enfriar la placa por completo antes de despegar la pieza; el PEI la suelta solo al enfriarse. Con PETG o TPU sobre PEI lisa, bajar la temperatura no basta: se pegan tanto que pueden arrancar trozos del PEI; usa una capa de pegamento en barra como separador o la placa texturizada. Si la primera capa sale aplastada (muy brillante o con rebabas), el problema es el Z offset, no la temperatura. Elige la placa que usas y baja de 5 en 5 °C; la capa inicial baja lo mismo.",
        "ask_bed": "Nueva temperatura de la cama (°C):",
        "plate_legend": "¿Qué placa usas?",
        "plate_smooth": "PEI lisa (Smooth High Temp Plate)",
        "plate_textured": "PEI texturizada (Textured PEI Plate)",
        "plate_current": "Temperatura actual: {t} °C",
        "plate_unsupported": "Este filamento no admite esa placa (su temperatura es 0). Elige la otra.",
        "plate_at_floor": "Ya está en el mínimo para este material: no conviene bajarla más. Déjala como está y revisa el Z offset (primera capa aplastada) o usa un separador, como pegamento en barra.",
        "err_plate": "Elige la placa que usas.",
        "name_xy": "Agujeros y contornos",
        "purpose_xy": "Aunque el tamaño general esté bien, los agujeros suelen salir más chicos y los contornos un poco más grandes, y las piezas no encajan. Orca lo corrige con la compensación X-Y de huecos y de contornos, que están en el perfil de proceso: este paso calcula los valores y te dice dónde ponerlos; no cambia ningún perfil.",
        "how_xy": "Arma la pieza en Orca, sin descargar nada: clic derecho en una zona vacía de la placa → Añadir Primitivo → Cubo, y ponle 20 × 20 × 5 mm. Luego clic derecho sobre el cubo → Añadir pieza negativa → Cilindro, de 10 × 10 mm y más alto que 5 mm, centrado para que atraviese el cubo. Lamínala con tu perfil de siempre e imprímela. Mide con un vernier el ancho exterior en X y en Y y promédialos; mide el agujero en dos direcciones y promédialas.",
        "ask_xy": "Diámetro medido del agujero (modelo: 10 mm):",
        "xy_outer_x": "Ancho exterior medido en X (modelo: 20 mm):",
        "xy_outer_y": "Ancho exterior medido en Y (modelo: 20 mm):",
        "limit_xy_axes": "X e Y difieren más de 0.1 mm: se usa el promedio, pero un solo ajuste no corrige los dos ejes. Revisa la tensión de las correas o la rectitud de la impresora antes de compensar.",
        "xy_current": "Valores actuales en tu perfil de proceso: contornos {contour} mm, agujeros {hole} mm. El resultado ya los suma.",
        "xy_result": "Valores para tu perfil de proceso (no se guardan)",
        "xy_where": "Ponlos en la pestaña del proceso → Calidad → Precisión → «Compensación de contornos en X-Y» y «Compensación en X-Y de huecos», y guarda el perfil de proceso.",
        "guide_title": "Valores para tu perfil de proceso",
        "xy_not_saved": "El asistente no cambia el perfil de proceso; restaurar tampoco los toca.",
        "err_ratio": "Las medidas difieren más de un 20 %; revísalas.",
        "k_filament_shrink": "Contracción (XY)",
        "k_hot_plate_temp": "Cama PEI lisa",
        "k_hot_plate_temp_initial_layer": "Cama PEI lisa (capa inicial)",
        "k_textured_plate_temp": "Cama PEI texturizada",
        "k_textured_plate_temp_initial_layer": "Cama PEI texturizada (capa inicial)",
        "k_xy_contour_compensation": "Compensación de contornos en X-Y",
        "k_xy_hole_compensation": "Compensación en X-Y de huecos",
        "btn_keep": "Terminar sin restaurar",
        "btn_restore": "Restaurar valores originales",
        "restored": "Valores originales restaurados: {values}",
        "restore_missing": "Sin valor original, no se pudieron restaurar: {keys}. Revísalos en el perfil.",
        "history": "Calibraciones anteriores",
        "btn_reapply": "Aplicar de nuevo",
    },
    "en": {
        "title": "Filament calibrator",
        "purpose_title": "What this corrects",
        "show_tips": "Show tips",
        "btn_dock": "Open next to Prepare",
        "btn_dock_tip": "Opens these instructions in a panel next to the 3D view in the Prepare tab, so you can see them while using the calibration dialog. Switch to Prepare to see it.",
        "docked": "Opened next to the 3D view in Prepare, so it stays in sight while you use the calibration dialog. You can move it or float it.",
        "how_title": "How to pick the best value",
        "purpose_temp": "Finds the nozzle temperature at which this filament melts and bonds well between layers. Too cold: weak layers, sagging bridges and under-extrusion. Too hot: stringing, oozing, drooping overhangs and soft details; past the material's limit the plastic degrades, parts turn brittle and it releases more fumes during extrusion.",
        "purpose_mvs": "Measures how much plastic (mm³/s) the hotend can melt at this temperature. Orca caps print speed to that value so fast prints do not under-extrude or end up with weak layers.",
        "purpose_pa": "Compensates the pressure that builds up in the nozzle when the toolhead speeds up and slows down. Untuned, corners bulge, gaps appear right after each corner and line width changes with speed.",
        "purpose_flow": "Adjusts how much plastic actually comes out versus what Orca calculates (diameter and density vary between brands and spools). Too much flow gives a rough top surface and oversized parts; too little leaves gaps between lines and weak walls.",
        "purpose_retraction": "Finds the shortest retraction that stops stringing and oozing during travel moves. More than needed slows the print and can cause jams; less leaves strings between parts.",
        "how_temp": "Each block of the tower was printed at one temperature (going up it drops by 5 °C). Pick the block with clean bridges, overhangs that do not droop, an even surface and no strings. If several look good, pick the middle one. Optional: try to snap the tower by hand; if it breaks easily at a block, that temperature is too cold.",
        "how_mvs": "Use calipers or a ruler and measure from the bed up to the height where the wall starts to fail: gaps appear, the surface turns matte or rough, or layers split. Enter that height; the plugin works out the flow and takes 15% off as a safety margin.",
        "how_pa": "Each pattern has its value printed next to it. Pick the one with the sharpest corner tip and the most even line width: no bulge at the tip and no gap right after it. Look at it under raking light. If several look the same, tick them all: their average is used.",
        "how_flow": "Each block has its modifier printed on it. Pick the one with the smoothest top surface, using the guide next to the blocks. In the passes, if several tie, tick them all.",
        "read_light": "Light from the side: hold the part next to a lamp and tilt it; grazing light shows every line.",
        "read_nail": "Run a fingernail over it: on the best block it glides without bumps.",
        "read_gaps": "Gaps or grooves between lines: too little material.",
        "read_ridges": "Ridges or raised edges between lines: too much material.",
        "read_transparent": "Your filament looks transparent: the surface is harder to read and it is normal for several blocks to tie. Trust your fingernail more than your eyes.",
        "how_retraction": "Use calipers or a ruler and measure from the bed up to the height where strings stop appearing. Each millimetre of tower adds one retraction step; the plugin works out the length. If the measurement lands right on a section change, adjust the value under \u201cWill save\u201d. Orca's tower does not vary the speed: change it only if you already know which value to use.",
        "example_retraction": "Example: with start {start} mm and step {step} mm, measuring {h} mm saves {v} mm.",
        "example_mvs": "Example: with start {start} mm³/s and step {step} mm³/s, measuring {h} mm saves {v} mm³/s (margin included).",
        "limit_retraction": "Strings went all the way to the top: the longest length did not remove them, so it is not a fix. Dry the filament, lower the temperature or check that the nozzle is not oozing before making the retraction longer.",
        "limit_mvs": "The printer did not fail within the range: you only know the maximum is at least this value. Repeat with a higher range if you need it.",
        "pass2_range": "The fine pass will test {lo} to {hi}: if you think the best flow is outside that, pick another block.",
        "limit_mvs_low": "It failed from the base: the start of the range was already too much. Check the filament feed or repeat with a lower start; this value is not reliable.",
        "limit_retraction_edge": "Your measurement is within 0.05 mm of a section change: it could belong to either neighbouring length. Look closely at the tower there and fix the value under “Will save” if needed.",
        "limit_shrink": "The result fell outside Orca's range (50–150%) and was capped: the part will keep some error. Check the measurement or the XY compensation.",
        "pa_adaptive": "This filament has adaptive Pressure Advance on: Orca uses its model and ignores the fixed value you calibrate here. Turn it off in the filament if you want to use this value.",
        "menu_temp": "Temperature",
        "menu_mvs": "Max flowrate",
        "menu_pa": "Pressure advance",
        "menu_flow": "Flow ratio",
        "menu_retraction": "Retraction",
        "dlg_temp": "Temperature calibration",
        "dlg_mvs": "Max volumetric speed test",
        "dlg_pa": "PA Calibration",
        "dlg_flow": "Flow Ratio Calibration",
        "dlg_retraction": "Retraction",
        "dlg_ok": "OK",
        "d_filament_type": "Filament type",
        "d_settings": "Settings",
        "d_start_temp": "Start temp",
        "d_end_temp": "End temp",
        "d_temp_step": "Temp step",
        "d_autoscale": "Auto-scale for nozzle",
        "d_start_vol": "Start volumetric speed",
        "d_end_vol": "End volumetric speed",
        "d_step": "Step",
        "d_extruder_type": "Extruder type",
        "d_method": "Method",
        "d_start_pa": "Start PA",
        "d_end_pa": "End PA",
        "d_pa_step": "PA step",
        "d_print_numbers": "Print numbers",
        "d_top_pattern": "Top Surface Pattern",
        "pat_archimedeanchords": "Archimedean Chords",
        "pat_monotonic": "Monotonic",
        "d_accels": "Accelerations",
        "d_speeds": "Speeds",
        "empty": "empty",
        "empty_hint": "Leave empty fields empty in Orca.",
        "d_test_type": "Calibration Test Type",
        "d_start_retr": "Start retraction length",
        "d_end_retr": "End retraction length",
        "i_dialog": "Set the \u201c{dialog}\u201d dialog like this:",
        "i_ok": "Press OK: Orca creates a new project with the test print.",
        "i_print": "Slice and print the test.",
        "edit_hint": "You can adjust the values before continuing.",
        "i_measure": "Inspect the print and pick the result below.",
        "selected": "selected",
        "checked": "checked",
        "name_temp": "Temperature",
        "name_mvs": "Max flow",
        "name_pa": "Pressure advance",
        "name_flow_yolo": "Flow ratio",
        "name_flow_pass1": "Flow ratio 1",
        "name_flow_pass2": "Flow ratio 2",
        "name_retraction": "Retraction",
        "i_open": "In Orca open Calibration → {menu}.",
        "range": "Between {min} and {max}",
        "err_empty": "Enter a number.",
        "err_pick": "Pick a value.",
        "err_message": "The page sent data that is not for this step. I changed nothing: try again.",
        "err_range": "Must be between {min} and {max}.",
        "confirm_reset": "Cancel the calibration? The values it already applied stay in the filament, unsaved. You can restore the original ones.",
        "btn_cancel": "Cancel",
        "working": "Working…",
        "choose_brand": "Brand:",
        "choose_filament": "Filament:",
        "choose_level": "How thorough:",
        "filament_kind": "Detected type: {kind}",
        "level_quick": "Quick (~2 prints): PA + Flow",
        "level_standard": "Standard (~5-6): Temp, MVS, PA, Flow, Retraction",
        "level_thorough": "Thorough (~7-8): Standard with 2-pass flow",
        "resume": "There is an unfinished session for {filament} (step {n} of {total}).",
        "btn_resume": "Resume",
        "btn_new": "Start over",
        "printed_title": "Which one did you print with?",
        "printed_col": "From the calibration",
        "printed_use_session": "With the calibration's one",
        "printed_use_current": "With the current one",
        "drift_title": "Discarded values",
        "drift_title_start": "Changed settings",
        "drift_start": "These settings changed in Orca since the calibration started, and no test has calibrated them yet. Which ones do you want to continue with?",
        "drift_col_start": "At start",
        "drift_use_start": "Go back to the starting values",
        "target_title": "Is this the calibration's filament?",
        "origin_title": "Which printer and variant?",
        "origin_q": "This calibration was started with an older version of the plugin, which did not store the printer or the extruder variant. «{now}» is active now. Nothing was written. If the calibration is for «{now}», continue; if not, change the printer or the variant in Orca.",
        "origin_yes": "It is for «{now}»: continue",
        "target_cancel": "Do not write anything",
        "reapply_q": "This calibration was made with «{origin}» and «{now}» is active now. If you apply it, this is written to «{filament}» for «{now}»: {values}. Nothing was written yet.",
        "reapply_q_old": "This calibration is from an older version that did not store the printer or the variant. If you apply it, this is written to «{filament}» for «{now}»: {values}. Nothing was written yet.",
        "reapply_yes": "Apply to «{now}»",
        "err_history_missing": "The filament «{filament}» of that calibration is no longer in Orca. Nothing was changed.",
        "err_history_changed": "That calibration changed or was removed from the history since you picked it. Nothing was changed: pick it again.",
        "target_q": "Orca has «{active}» active, but this calibration writes to «{filament}». Nothing was written. If «{active}» is the copy you just saved of «{filament}», continue with it; if not, select «{filament}» in Orca.",
        "target_yes": "It is my copy: continue with «{active}»",
        "target_no": "No: I will select «{filament}»",
        "err_other_origin": "The printer or the extruder variant changed since the calibration started: it is now «{now}» and the calibration is for «{origin}». Nothing was written: switch back to «{origin}» in Orca and try again.",
        "drift_q_printed": "The shrinkage in your profile changed since you started. The result depends on which one the part was printed with: pick that one.",
        "drift_q_printed_xy": "The X-Y compensation in your process profile changed since this step was shown. The result depends on which one the cube was printed with: pick that one.",
        "drift_text": "The values from earlier steps are not in your current profile; they were probably discarded when the test was created (Orca asks whether to keep unsaved changes). Which ones do you want to continue with?",
        "drift_col_current": "Current in Orca",
        "drift_col_session": "Calibrated",
        "drift_use_session": "Use the calibrated values",
        "drift_use_current": "Keep the current values",
        "drift_kept": "If you keep the current values, the calibrated ones stay saved and you can apply them at the end; they are only lost if you start a new calibration from scratch.",
        "unused_title": "Calibrated values you are not using",
        "use_calibrated": "Use the calibrated values",
        "btn_diag": "Copy diagnostics",
        "diag_copied": "Diagnostics copied. Paste them into your report; they include no print hosts or credentials.",
        "diag_manual": "Could not copy automatically. Select the text and copy it (Ctrl+C):",
        "btn_ai": "Copy to ask an AI for help",
        "ai_edit": "Review or change the text before copying it. It includes no print hosts, accounts or paths.",
        "ai_notes": "What do you see in your prints?",
        "url_copied": "Address copied.",
        "btn_copy": "Copy",
        "ai_copied": "Copied. Paste it into the AI you use (Claude, ChatGPT…) and tell it what you see in your prints.",
        "ai_intro": "I'm calibrating a filament in OrcaSlicer with the Filament Calibrator plugin. Below are my setup and each test with the range I printed, what I read, the formula and the result. I'm not happy with the results: what could be wrong and what would you try?",
        "ai_intro_values": "I'm calibrating a filament in OrcaSlicer with the Filament Calibrator plugin. Below are my setup and the filament values. I'm not happy with the results: what could be wrong and what would you try?",
        "ai_no_tests": "I have not recorded any test in this calibration yet.",
        "ai_old": "An older version of the plugin saved this calibration: only the final values are left, without the tests or readings.",
        "ai_value": "Saved value",
        "ai_equipment": "Setup",
        "ai_equipment_now": "Current setup",
        "ai_origin": "Calibrated with",
        "ai_origin_none": "Not saved: an earlier version of the plugin saved this calibration.",
        "ai_printer": "Printer",
        "ai_nozzle": "Nozzle",
        "ai_extruder": "Extruder",
        "ai_bowden": "Bowden",
        "ai_direct": "Direct drive",
        "ai_filament": "Filament",
        "ai_setting": "Setting",
        "ai_start": "At start",
        "ai_now": "After the tests",
        "ai_live": "Current filament values in Orca",
        "ai_tests": "Tests, in order",
        "ai_test": "Orca test",
        "ai_reading": "What I read",
        "ai_formula": "Formula",
        "ai_result": "Result",
        "ai_saved": "Saved (edited by hand)",
        "ai_guide": "Only shown for the process profile; not saved.",
        "ai_outer": "outer",
        "ai_measures": "model → part",
        "approx": "approximate",
        "f_floor": "material minimum",
        "f_cap": "Orca's limit: 50–150%",
        "f_section": "at {z} mm: section from {z0} mm",
        "ai_picks": "blocks ticked",
        "ai_doubt_same": "almost the same as pass 1: midpoint",
        "ai_doubt_unsure": "not sure: midpoint",
        "ai_verify": "PA check after the flow change",
        "ai_undone": "Readings corrected or repeated",
        "ai_notices": "Values Orca discarded",
        "ai_drift_session": "I re-applied the calibrated values",
        "ai_drift_current": "I kept Orca's values",
        "ai_at_finish": "When saving",
        "btn_start": "Start",
        "btn_next": "Next",
        "btn_back": "Back",
        "pa_again": "This test is repeated on purpose: the flow ratio went from {was} to {now} since you ran it, and pressure advance depends on the flow.",
        "review_note": "You already did this test: this is what you entered. Looking changes nothing. If you correct something, the values of this test are updated and the other tests stay as they are.",
        "btn_repeat": "Repeat from this test",
        "undone_note": "You had already done these tests and they were undone. You can recover the results without printing again:",
        "btn_redo": "Recover my results",
        "redone": "Recovered: {steps}.",
        "confirm_repeat": "Repeat from this test? Its values and those of the tests after it are undone, also in the filament.",
        "review_updated": "You corrected {step}: {values}.",
        "review_same": "You corrected {step}. The filament does not change: it already has that value, or the one from a later test.",
        "btn_launch": "Generate test automatically",
        "btn_finish": "Apply profile",
        "step_of": "Step {n} of {total}",
        "keep_changes": "If Orca asks \"Some presets are modified\", press Discard. Your filament is already saved, so this only clears the settings of the previous test.",
        "save_title": "Save the filament before the next test",
        "save_why": "When it creates the test, Orca asks what to do with unsaved changes. If the filament is already saved, nothing you calibrated is lost.",
        "save_open": "In the sidebar, hover over the filament and click the pencil icon (\"Click to edit preset\"). The filament settings open.",
        "save_click": "At the top, next to the filament name, click the save icon (the floppy disk). The \"Save preset\" window opens.",
        "save_name_new": "This filament comes with Orca and cannot be overwritten, so Orca asks for a name. Delete the one it suggests, type {name} and press OK.",
        "save_name_same": "Leave the name as it is ({name}) and press OK. If Orca asks whether to replace it, say yes.",
        "btn_saved": "I saved it",
        "save_ok": "Filament saved. You can create the next test now.",
        "save_not_yet": "Orca still has unsaved changes in the filament. Follow the steps above and press \"I saved it\" again.",
        "save_lost": "The calibrated values had been lost (maybe Discard was pressed before saving). I applied them again: save the filament now.",
        "auto_ready": "Test generated and sliced. Check the plate and press Print.",
        "auto_failed": "Could not generate it automatically; use the menu.",
        "applied": "{step} applied: {values}",
        "will_save": "Will save:",
        "k_nozzle_temperature": "Nozzle temp",
        "k_nozzle_temperature_initial_layer": "First layer temp",
        "k_filament_max_volumetric_speed": "Max volumetric speed",
        "k_enable_pressure_advance": "Pressure advance enabled",
        "k_pressure_advance": "Pressure advance",
        "k_filament_flow_ratio": "Flow ratio",
        "k_filament_retraction_length": "Retraction",
        "k_filament_retraction_speed": "Retraction speed",
        "printer_value": "printer value",
        "k_filament_cost": "Price/kg",
        "k_default_filament_colour": "Color",
        "summary": "Calibration summary",
        "col_key": "Setting",
        "col_old": "Before",
        "col_new": "Now",
        "name_label": "Profile name",
        "basic_info": "Basic information",
        "b_filament_type": "Type",
        "b_filament_vendor": "Vendor",
        "b_filament_soluble": "Soluble material",
        "b_filament_is_support": "Support material",
        "b_filament_change_length": "Filament ramming length",
        "b_default_filament_colour": "Default color",
        "b_filament_diameter": "Diameter",
        "b_filament_density": "Density",
        "b_filament_shrink": "Shrinkage (XY)",
        "b_filament_shrinkage_compensation_z": "Shrinkage (Z)",
        "b_filament_cost": "Price",
        "b_temperature_vitrification": "Softening temperature",
        "b_idle_temperature": "Idle temperature",
        "b_nozzle_temperature_range_low": "Recommended nozzle temp. (min)",
        "b_nozzle_temperature_range_high": "Recommended nozzle temp. (max)",
        "vendor_hint": "Pick a vendor or type a new one.",
        "basic_hint": "Only what you change is saved.",
        "pick": "Pick…",
        "clear": "Clear",
        "save_manual": "Values applied, but not saved yet. In Orca press Save in the Filament section and save it as \u201c{name}\u201d; if you switch filaments or close Orca first, they are lost.",
        "saved": "Profile saved as {name}.",
        "error": "Error: {msg}",
        "variant_unknown": "Couldn't tell which extruder variant the printer uses (different nozzles?). Edit the preset in Orca.",
        "suffix": "calibrated",
        "ask_temp": "Temperature of the best block (°C):",
        "ask_mvs": "Height (mm) where the surface degrades or fails:",
        "ask_pa": "Which patterns have the sharpest corners? If several look the same, tick them all.",
        "ask_flow_yolo": "Modifier of the smoothest block; if two tie, the lower one:",
        "err_gap": "You ticked blocks that are not next to each other. Check them again: if two tie, the ones in between should look the same too.",
        "doubt_q": "In pass 1 you picked {base}, not the lower block next to it. Now you picked {value}, which is close to that block. Did they look almost the same?",
        "btn_doubt_same": "Yes, almost the same: use {v} (midpoint)",
        "btn_doubt_clear": "No, this one is clearly better: use {v}",
        "btn_doubt_unsure": "I'm not sure: use {v}",
        "doubt_yolo": "Since you were not sure, the midpoint was used. If your prints do not convince you, run the YOLO test later (Custom level) to fine-tune it.",
        "ask_flow_pass1": "Which ones look and feel best? If you see no difference, tick all that tie.",
        "ask_flow_pass2": "Which ones look and feel best? If you see no difference, tick all that tie.",
        "ask_retraction": "Height (mm) where the first stringing-free section starts:",
        "level_problem": "I have a problem: fix only what fails",
        "level_benchy": "Check with a Benchy: review a profile with a known part",
        "benchy_title": "Check with a Benchy",
        "benchy_get_title": "1. Get the Benchy",
        "benchy_get": "Orca already includes it: right-click an empty spot on the plate → Add Handy models → 3DBenchy.",
        "benchy_alt": "If it is not in the menu, download it and search for “Benchy”:",
        "benchy_print_title": "2. Print it",
        "benchy_print": "With your printer, this filament and your usual process, without changing speeds. If you already printed a Benchy with this profile, skip this step.",
        "benchy_check_title": "3. Check each part",
        "benchy_ok_label": "Good",
        "benchy_bad_label": "Bad",
        "benchy_unsure_label": "Not sure",
        "benchy_unsure_help": "“Not sure” or no answer counts as good.",
        "btn_benchy_done": "See result",
        "benchy_result_title": "Benchy result",
        "benchy_all_ok": "Your profile is ready: no part came out bad.",
        "benchy_tests": "Tests that fix it: {steps}.",
        "benchy_no_tests": "None of this is fixed by a filament test: follow the advice.",
        "btn_benchy_calibrate": "Calibrate this",
        "ai_intro_benchy": "I printed a 3DBenchy with this filament and some parts came out bad. What do you recommend adjusting?",
        "ai_benchy": "Benchy parts that came out bad",
        "benchy_chimney_name": "Chimney",
        "benchy_chimney_look": "Between the chimney and the cabin, are there strings or hairs?",
        "benchy_chimney_ok": "Good: the gap is clean, no strings.",
        "benchy_chimney_fix": "Stringing: the nozzle oozes while moving between parts. Fixed with temperature and retraction.",
        "benchy_hull_name": "Hull (sides)",
        "benchy_hull_look": "Do the sides have grooves, gaps or blobs, or do they feel rough?",
        "benchy_hull_ok": "Good: even walls, smooth to the touch.",
        "benchy_hull_fix": "Too little or too much material. Fixed with the flow ratio.",
        "benchy_corners_name": "Cabin and window corners",
        "benchy_corners_look": "Do the corners bulge or come out rounded, or are there marks right after each corner?",
        "benchy_corners_ok": "Good: sharp, square corners.",
        "benchy_corners_fix": "Nozzle pressure does not follow speed changes. Fixed with pressure advance.",
        "benchy_layers_name": "Hull layers",
        "benchy_layers_look": "Squeeze the hull with your fingers: are there cracks or layers coming apart?",
        "benchy_layers_ok": "Good: the layers do not separate.",
        "benchy_layers_fix": "The layers do not bond well; usually the temperature is too low. Fixed with the temperature tower.",
        "benchy_bridge_name": "Cabin roof and bow",
        "benchy_bridge_look": "Under the cabin roof (bridge), are strings hanging? Does the bow (overhang) curl up or droop?",
        "benchy_bridge_ok": "Good: the roof is flat underneath and the bow is clean.",
        "benchy_bridge_fix": "Bridges and overhangs depend mostly on the part cooling fan, which the plugin does not calibrate: raise it if you can. Temperature also plays a part, and that one is tested.",
        "benchy_size_name": "Dimensions",
        "benchy_size_look": "With calipers: length 60 mm, width 31 mm and height 48 mm. Is any of them off?",
        "benchy_size_ok": "Good: all three match; a few tenths off is normal.",
        "benchy_size_fix": "The part comes out larger or smaller. Fixed with the filament shrinkage.",
        "benchy_base_name": "Base and first layer",
        "benchy_base_look": "Does the base flare out (elephant's foot) or have lifted corners?",
        "benchy_base_ok": "Good: straight base, stuck to the bed.",
        "benchy_base_fix": "This is the bed and first layer, not the filament: check the first layer height (Z offset), plate cleanliness and adhesion. The plugin does not test it.",
        "choose_symptoms": "What goes wrong in your prints? You can pick several.",
        "sym_stringing": "Strings or oozing between parts",
        "sym_extrusion": "Gaps between lines or a rough top surface (over- or under-extrusion)",
        "sym_corners": "Bulging or rounded corners, or a gap right after each corner",
        "sym_fast": "Under-extrusion only in the fast sections",
        "sym_layers": "Layers splitting or parts that break easily",
        "sym_size": "The part comes out bigger or smaller than the model",
        "sym_sticks": "The part sticks too hard to the PEI plate and is hard to remove",
        "sym_holes": "Holes come out too small or parts do not fit together",
        "err_symptom": "Pick at least one problem.",
        "level_custom": "Custom: pick which tests to run",
        "choose_tests": "Which tests do you want to run? They run in the usual order.",
        "custom_how": "How to measure it",
        "custom_yolo": "YOLO (1 test)",
        "custom_flow": "2 passes",
        "err_custom": "Pick at least one test.",
        "name_shrink": "Part size",
        "purpose_shrink": "Some materials shrink as they cool, so parts come out smaller (or bigger) than the model. The filament's Shrinkage (XY) makes Orca scale the part to make up for it.",
        "how_shrink": "Use a part with a long, straight side: 50 mm or more; the longer, the more precise the fix. Measure that side with calipers at several points and use the average. If only the holes or the first layer are off, it is not shrinkage: that is tuned in the process profile.",
        "i_measure_part": "This fix needs no calibration test: measuring a part you already printed with this filament is enough.",
        "ask_expected": "Size in the model (mm):",
        "ask_shrink": "Measured size of the part (mm):",
        "name_bed": "Bed temperature",
        "purpose_bed": "A bed that is too hot makes some parts stick so hard to the PEI plate that they are hard to remove or get damaged coming off. Lowering this filament's bed temperature a little fixes it without losing adhesion.",
        "how_bed": "Before lowering it: let the plate cool down completely before removing the part; PEI releases it by itself once cool. With PETG or TPU on smooth PEI, lowering the temperature is not enough: they bond so hard they can tear pieces off the PEI; use a layer of glue stick as a release agent or the textured plate. If the first layer comes out squished (very shiny or with ridges), the problem is the Z offset, not the temperature. Pick the plate you use and go down 5 °C at a time; the first layer drops by the same amount.",
        "ask_bed": "New bed temperature (°C):",
        "plate_legend": "Which plate do you use?",
        "plate_smooth": "Smooth PEI (Smooth High Temp Plate)",
        "plate_textured": "Textured PEI (Textured PEI Plate)",
        "plate_current": "Current temperature: {t} °C",
        "plate_unsupported": "This filament does not support that plate (its temperature is 0). Pick the other one.",
        "plate_at_floor": "It is already at the minimum for this material: lowering it further is not advisable. Leave it as is and check the Z offset (squashed first layer) or use a release agent such as glue stick.",
        "err_plate": "Pick the plate you use.",
        "name_xy": "Holes and contours",
        "purpose_xy": "Even when the overall size is right, holes tend to come out smaller and contours slightly bigger, so parts do not fit. Orca fixes this with X-Y hole and contour compensation, which live in the process profile: this step works out the values and tells you where to enter them; it does not change any profile.",
        "how_xy": "Build the part in Orca, nothing to download: right-click an empty spot on the plate → Add Primitive → Cube, and set it to 20 × 20 × 5 mm. Then right-click the cube → Add Negative Part → Cylinder, 10 × 10 mm and taller than 5 mm, centred so it goes through the cube. Slice it with your usual profile and print it. With calipers, measure the outer width in X and in Y and average them; measure the hole in two directions and average them.",
        "ask_xy": "Measured hole diameter (model: 10 mm):",
        "xy_outer_x": "Measured outer width in X (model: 20 mm):",
        "xy_outer_y": "Measured outer width in Y (model: 20 mm):",
        "limit_xy_axes": "X and Y differ by more than 0.1 mm: the average is used, but one setting cannot fix both axes. Check belt tension or the printer's squareness before compensating.",
        "xy_current": "Current values in your process profile: contours {contour} mm, holes {hole} mm. The result already adds them.",
        "xy_result": "Values for your process profile (not saved)",
        "xy_where": "Enter them in the process tab → Quality → Precision → “X-Y contour compensation” and “X-Y hole compensation”, then save the process profile.",
        "guide_title": "Values for your process profile",
        "xy_not_saved": "The wizard does not change the process profile; restoring does not touch them either.",
        "err_ratio": "The sizes differ by more than 20%; check them.",
        "k_filament_shrink": "Shrinkage (XY)",
        "k_hot_plate_temp": "Smooth PEI bed",
        "k_hot_plate_temp_initial_layer": "Smooth PEI bed (first layer)",
        "k_textured_plate_temp": "Textured PEI bed",
        "k_textured_plate_temp_initial_layer": "Textured PEI bed (first layer)",
        "k_xy_contour_compensation": "X-Y contour compensation",
        "k_xy_hole_compensation": "X-Y hole compensation",
        "btn_keep": "End without restoring",
        "btn_restore": "Restore original values",
        "restored": "Original values restored: {values}",
        "restore_missing": "No original value, so these could not be restored: {keys}. Check them in the profile.",
        "history": "Past calibrations",
        "btn_reapply": "Apply again",
    },
    "pt": {
        "title": "Calibrador de filamento",
        "purpose_title": "O que isto corrige",
        "show_tips": "Mostrar dicas",
        "btn_dock": "Abrir ao lado de Prepare",
        "btn_dock_tip": "Abre estas instruções em um painel ao lado da vista 3D da aba Prepare, para vê-las enquanto usa o diálogo de calibração. Vá para Prepare para vê-lo.",
        "docked": "Aberto ao lado da vista 3D em Prepare, para ficar à vista enquanto você usa o diálogo de calibração. Você pode movê-lo ou deixá-lo flutuante.",
        "how_title": "Como escolher o melhor valor",
        "purpose_temp": "Encontra a temperatura do bico em que este filamento derrete e adere bem entre camadas. Fria demais: camadas fracas, pontes que caem e subextrusão. Quente demais: fios, vazamento, saliências caídas e detalhes moles; acima do limite do material o plástico se degrada, a peça fica quebradiça e libera mais gases durante a extrusão.",
        "purpose_mvs": "Mede quanto plástico (mm³/s) o hotend consegue derreter nesta temperatura. O Orca limita a velocidade de impressão a esse valor para que impressões rápidas não tenham subextrusão nem camadas fracas.",
        "purpose_pa": "Compensa a pressão que se acumula no bico quando o cabeçote acelera e freia. Sem ajuste, os cantos ficam estufados, aparecem falhas logo depois de cada canto e a largura da linha muda com a velocidade.",
        "purpose_flow": "Ajusta quanto plástico realmente sai em relação ao que o Orca calcula (diâmetro e densidade variam entre marcas e carretéis). Com fluxo alto a superfície superior fica áspera e as peças saem grandes; com fluxo baixo ficam falhas entre linhas e paredes fracas.",
        "purpose_retraction": "Encontra a menor retração que evita fios e vazamento nos deslocamentos. Mais que o necessário deixa a impressão mais lenta e pode causar entupimentos; menos deixa fios entre as partes.",
        "how_temp": "Cada bloco da torre foi impresso em uma temperatura (de baixo para cima cai de 5 em 5 °C). Escolha o bloco com pontes limpas, saliência sem cair, superfície uniforme e sem fios. Se vários parecerem bons, escolha o do meio. Opcional: tente quebrar a torre com as mãos; se ela parte fácil em um bloco, essa temperatura está fria demais.",
        "how_mvs": "Use um paquímetro ou uma régua e meça da mesa até a altura em que a parede começa a falhar: aparecem falhas, a superfície fica fosca ou áspera, ou as camadas se separam. Digite essa altura; o plugin calcula o fluxo e desconta 15 % de margem.",
        "how_pa": "Cada padrão tem seu valor impresso ao lado. Escolha o que tem a ponta do canto mais definida e a largura de linha mais uniforme: sem calombo na ponta nem falha logo depois. Olhe com luz rasante. Se vários parecem iguais, marque todos: usa-se a média.",
        "how_flow": "Cada bloco tem seu modificador impresso. Escolha o de superfície superior mais lisa, com o guia junto aos blocos. Nas passadas, se vários empatarem, marque todos.",
        "read_light": "Luz de lado: coloque a peça perto de uma lâmpada e incline; a luz rasante marca cada linha.",
        "read_nail": "Passe a unha por cima: no melhor bloco ela desliza sem saltos.",
        "read_gaps": "Falhas ou sulcos entre linhas: falta material.",
        "read_ridges": "Cristas ou bordas levantadas entre linhas: sobra material.",
        "read_transparent": "Seu filamento parece transparente: a superfície é mais difícil de ler e é normal vários blocos empatarem. Confie mais na unha do que na vista.",
        "how_retraction": "Use um paquímetro ou uma régua e meça da mesa até a altura em que os fios param de aparecer. Cada milímetro da torre aumenta a retração em um passo; o plugin calcula o comprimento. Se a medida cair bem numa troca de seção, ajuste o valor em \u201cSerá salvo\u201d. A torre do Orca não varia a velocidade: altere-a só se você já souber qual valor usar.",
        "example_retraction": "Exemplo: com início {start} mm e passo {step} mm, se você medir {h} mm, o valor salvo é {v} mm.",
        "example_mvs": "Exemplo: com início {start} mm³/s e passo {step} mm³/s, se você medir {h} mm, o valor salvo é {v} mm³/s (já com a margem).",
        "limit_retraction": "Os fios continuaram até o topo: o maior comprimento não os eliminou, então não é uma solução. Seque o filamento, baixe a temperatura ou verifique se o bico não está pingando antes de aumentar a retração.",
        "limit_mvs": "A impressora não falhou dentro da faixa: você só sabe que o máximo é pelo menos este valor. Repita com uma faixa mais alta se precisar.",
        "pass2_range": "A passada fina testará de {lo} a {hi}: se achar que o melhor fluxo fica fora, escolha outro bloco.",
        "limit_mvs_low": "Falhou desde a base: o início da faixa já era demais. Confira a alimentação do filamento ou repita com um início mais baixo; este valor não é confiável.",
        "limit_retraction_edge": "Sua medida está a menos de 0,05 mm de uma mudança de seção: pode corresponder a qualquer um dos dois comprimentos vizinhos. Olhe bem a torre nesse ponto e corrija o valor em “Será salvo” se precisar.",
        "limit_shrink": "O resultado saiu da faixa do Orca (50–150 %) e foi limitado: a peça continuará com algum erro. Confira a medida ou a compensação XY.",
        "pa_adaptive": "Este filamento tem o Pressure Advance adaptativo ativado: o Orca usa o modelo dele e ignora o valor fixo calibrado aqui. Desative-o no filamento se quiser usar este valor.",
        "menu_temp": "Temperatura",
        "menu_mvs": "Fluxo máximo (Max flowrate)",
        "menu_pa": "Pressure advance",
        "menu_flow": "Flow ratio",
        "menu_retraction": "Retração",
        "dlg_temp": "Calibração de temperatura",
        "dlg_mvs": "Teste de velocidade volumétrica máxima",
        "dlg_pa": "Calibração de PA",
        "dlg_flow": "Calibração de flow ratio",
        "dlg_retraction": "Retração",
        "dlg_ok": "OK",
        "d_filament_type": "Tipo de filamento",
        "d_settings": "Configurações",
        "d_start_temp": "Temp. inicial",
        "d_end_temp": "Temp. final",
        "d_temp_step": "Passo de temp.",
        "d_autoscale": "Escala automática para o bico",
        "d_start_vol": "Velocidade volumétrica inicial",
        "d_end_vol": "Velocidade volumétrica final",
        "d_step": "Passo",
        "d_extruder_type": "Tipo de extrusora",
        "d_method": "Método",
        "d_start_pa": "PA inicial",
        "d_end_pa": "PA final",
        "d_pa_step": "Passo de PA",
        "d_print_numbers": "Imprimir números",
        "d_top_pattern": "Padrão da superfície superior",
        "pat_archimedeanchords": "Archimedean Chords",
        "pat_monotonic": "Monotonic",
        "d_accels": "Acelerações",
        "d_speeds": "Velocidades",
        "empty": "vazio",
        "empty_hint": "Os campos vazios ficam vazios no Orca.",
        "d_test_type": "Tipo de teste",
        "d_start_retr": "Retração inicial",
        "d_end_retr": "Retração final",
        "i_dialog": "Deixe o diálogo \u201c{dialog}\u201d assim:",
        "i_ok": "Clique em OK: o Orca cria um projeto novo com a peça de teste.",
        "i_print": "Fatie e imprima o teste.",
        "edit_hint": "Você pode ajustar os valores antes de continuar.",
        "i_measure": "Examine a peça e marque o resultado abaixo.",
        "selected": "selecionado",
        "checked": "marcado",
        "name_temp": "Temperatura",
        "name_mvs": "Fluxo máximo",
        "name_pa": "Pressure advance",
        "name_flow_yolo": "Flow ratio",
        "name_flow_pass1": "Flow ratio 1",
        "name_flow_pass2": "Flow ratio 2",
        "name_retraction": "Retração",
        "i_open": "No Orca abra Calibração → {menu}.",
        "range": "Entre {min} e {max}",
        "err_empty": "Digite um número.",
        "err_pick": "Escolha um valor.",
        "err_message": "A página enviou dados que não são deste passo. Não mudei nada: tente de novo.",
        "err_range": "Deve estar entre {min} e {max}.",
        "confirm_reset": "Cancelar a calibração? Os valores que ela já aplicou continuam no filamento, sem salvar. Você pode restaurar os originais.",
        "btn_cancel": "Cancelar",
        "working": "Processando…",
        "choose_brand": "Marca:",
        "choose_filament": "Filamento:",
        "choose_level": "Intensidade:",
        "filament_kind": "Tipo detectado: {kind}",
        "level_quick": "Rápido (~2 impressões): PA + Fluxo",
        "level_standard": "Padrão (~5-6): Temp, MVS, PA, Fluxo, Retração",
        "level_thorough": "Completo (~7-8): Padrão com fluxo em 2 passadas",
        "resume": "Há uma sessão inacabada para {filament} (passo {n} de {total}).",
        "btn_resume": "Continuar",
        "btn_new": "Começar de novo",
        "printed_title": "Com qual você imprimiu a peça?",
        "printed_col": "Da calibração",
        "printed_use_session": "Com o da calibração",
        "printed_use_current": "Com o atual",
        "drift_title": "Valores descartados",
        "drift_title_start": "Ajustes alterados",
        "drift_start": "Estes ajustes mudaram no Orca desde que a calibração começou, e nenhum teste os calibrou ainda. Com quais você quer continuar?",
        "drift_col_start": "No início",
        "drift_use_start": "Voltar aos do início",
        "target_title": "É o filamento da calibração?",
        "origin_title": "Em qual impressora e variante?",
        "origin_q": "Esta calibração foi iniciada com uma versão anterior do plugin, que não guardava a impressora nem a variante do extrusor. Agora está ativa «{now}». Nada foi escrito. Se a calibração é de «{now}», continue; se não, mude a impressora ou a variante no Orca.",
        "origin_yes": "É de «{now}»: continuar",
        "target_cancel": "Não escrever nada",
        "reapply_q": "Esta calibração foi feita com «{origin}» e agora está ativa «{now}». Se você aplicá-la, isto é escrito em «{filament}» para «{now}»: {values}. Nada foi escrito ainda.",
        "reapply_q_old": "Esta calibração é de uma versão anterior que não guardava a impressora nem a variante. Se você aplicá-la, isto é escrito em «{filament}» para «{now}»: {values}. Nada foi escrito ainda.",
        "reapply_yes": "Aplicar em «{now}»",
        "err_history_missing": "O filamento «{filament}» dessa calibração não está mais no Orca. Nada foi alterado.",
        "err_history_changed": "Essa calibração mudou ou foi removida do histórico desde que você a escolheu. Nada foi alterado: escolha-a de novo.",
        "target_q": "No Orca está ativo «{active}», mas esta calibração escreve em «{filament}». Nada foi escrito. Se «{active}» é a cópia que você acabou de salvar de «{filament}», continue nela; se não, escolha «{filament}» no Orca.",
        "target_yes": "É minha cópia: continuar em «{active}»",
        "target_no": "Não: vou escolher «{filament}»",
        "err_other_origin": "Desde que a calibração começou, a impressora ou a variante do extrusor mudou: agora é «{now}» e a calibração é de «{origin}». Nada foi escrito: volte para «{origin}» no Orca e tente de novo.",
        "drift_q_printed": "A contração do seu perfil mudou desde que você começou. O cálculo depende de com qual a peça foi impressa: escolha essa.",
        "drift_q_printed_xy": "A compensação XY do seu perfil de processo mudou desde que esta etapa foi mostrada. O cálculo depende de com qual o cubo foi impresso: escolha essa.",
        "drift_text": "Os valores das etapas anteriores não estão no seu perfil atual; provavelmente foram descartados ao criar o teste (o Orca pergunta se deve manter as alterações não salvas). Quais você quer usar para continuar?",
        "drift_col_current": "Atual no Orca",
        "drift_col_session": "Calibrado",
        "drift_use_session": "Usar os da calibração",
        "drift_use_current": "Continuar com os atuais",
        "drift_kept": "Se continuar com os atuais, os valores calibrados ficam guardados e você pode aplicá-los no final; só se perdem se você iniciar uma nova calibração do zero.",
        "unused_title": "Valores calibrados que você não está usando",
        "use_calibrated": "Usar os da calibração",
        "btn_diag": "Copiar diagnóstico",
        "diag_copied": "Diagnóstico copiado. Cole no seu relatório de erro; não inclui hosts de impressão nem credenciais.",
        "diag_manual": "Não foi possível copiar sozinho. Selecione o texto e copie (Ctrl+C):",
        "btn_ai": "Copiar para pedir ajuda a uma IA",
        "ai_edit": "Revise ou altere o texto antes de copiar. Não inclui hosts de impressão, contas nem caminhos.",
        "ai_notes": "O que você vê nas suas impressões?",
        "url_copied": "Endereço copiado.",
        "btn_copy": "Copiar",
        "ai_copied": "Copiado. Cole na IA que você usa (Claude, ChatGPT…) e conte o que você vê nas suas impressões.",
        "ai_intro": "Estou calibrando um filamento no OrcaSlicer com o plugin Filament Calibrator. Abaixo estão meu equipamento e cada teste com a faixa que imprimi, o que li, a fórmula e o resultado. Os resultados não me convencem: o que pode estar errado e o que você testaria?",
        "ai_intro_values": "Estou calibrando um filamento no OrcaSlicer com o plugin Filament Calibrator. Abaixo estão meu equipamento e os valores do filamento. Os resultados não me convencem: o que pode estar errado e o que você testaria?",
        "ai_no_tests": "Ainda não registrei nenhum teste nesta calibração.",
        "ai_old": "Uma versão anterior do plugin salvou esta calibração: só restam os valores finais, sem os testes nem as leituras.",
        "ai_value": "Valor salvo",
        "ai_equipment": "Equipamento",
        "ai_equipment_now": "Equipamento atual",
        "ai_origin": "Calibração feita com",
        "ai_origin_none": "Não foi salvo: a calibração é de uma versão anterior do plugin.",
        "ai_printer": "Impressora",
        "ai_nozzle": "Bico",
        "ai_extruder": "Extrusora",
        "ai_bowden": "Bowden",
        "ai_direct": "Direta",
        "ai_filament": "Filamento",
        "ai_setting": "Ajuste",
        "ai_start": "No início",
        "ai_now": "Depois dos testes",
        "ai_live": "Valores atuais do filamento no Orca",
        "ai_tests": "Testes, em ordem",
        "ai_test": "Teste do Orca",
        "ai_reading": "O que li",
        "ai_formula": "Fórmula",
        "ai_result": "Resultado",
        "ai_saved": "Salvo (editado à mão)",
        "ai_guide": "Só foi mostrado para o perfil de processo; não foi salvo.",
        "ai_outer": "externo",
        "ai_measures": "modelo → peça",
        "approx": "aproximado",
        "f_floor": "mínimo do material",
        "f_cap": "limite do Orca: 50–150 %",
        "f_section": "a {z} mm: trecho desde {z0} mm",
        "ai_picks": "blocos marcados",
        "ai_doubt_same": "quase iguais à passada 1: ponto médio",
        "ai_doubt_unsure": "sem certeza: ponto médio",
        "ai_verify": "PA de verificação após mudar o fluxo",
        "ai_undone": "Leituras corrigidas ou repetidas",
        "ai_notices": "Valores descartados pelo Orca",
        "ai_drift_session": "reapliquei os valores calibrados",
        "ai_drift_current": "continuei com os valores do Orca",
        "ai_at_finish": "Ao salvar",
        "btn_start": "Começar",
        "btn_next": "Próximo",
        "btn_back": "Voltar",
        "pa_again": "Este teste se repete de propósito: o fluxo passou de {was} para {now} desde que você o fez, e o avanço de pressão depende do fluxo.",
        "review_note": "Você já fez este teste: isto é o que você informou. Olhar não muda nada. Se corrigir algo, os valores deste teste são atualizados e os outros testes ficam como estão.",
        "btn_repeat": "Repetir a partir deste teste",
        "undone_note": "Você já tinha feito estes testes e eles foram desfeitos. Você pode recuperar os resultados sem imprimir de novo:",
        "btn_redo": "Recuperar meus resultados",
        "redone": "Recuperado: {steps}.",
        "confirm_repeat": "Repetir a partir deste teste? Os valores dele e dos testes seguintes são desfeitos, também no filamento.",
        "review_updated": "Você corrigiu {step}: {values}.",
        "review_same": "Você corrigiu {step}. O filamento não muda: já tem esse valor ou o de um teste posterior.",
        "btn_launch": "Gerar teste automaticamente",
        "btn_finish": "Aplicar perfil",
        "step_of": "Passo {n} de {total}",
        "keep_changes": "Se o Orca perguntar “Some presets are modified”, clique em Discard (Descartar). Seu filamento já está salvo: assim só se apagam os ajustes do teste anterior.",
        "save_title": "Antes do próximo teste, salve o filamento",
        "save_why": "Ao criar o teste, o Orca pergunta o que fazer com as alterações não salvas. Se o filamento já estiver salvo, nada do que foi calibrado se perde.",
        "save_open": "Na barra lateral, passe o mouse sobre o filamento e clique no ícone do lápis (“Click to edit preset”). Abrem-se as configurações do filamento.",
        "save_click": "No topo, ao lado do nome do filamento, clique no ícone de salvar (o disquete). Abre-se a janela “Save preset”.",
        "save_name_new": "Este filamento vem com o Orca e não pode ser sobrescrito, por isso ele pede um nome. Apague o que ele sugere, digite {name} e clique em OK.",
        "save_name_same": "Deixe o nome como está ({name}) e clique em OK. Se o Orca perguntar se quer substituí-lo, diga que sim.",
        "btn_saved": "Já salvei",
        "save_ok": "Filamento salvo. Já pode criar o próximo teste.",
        "save_not_yet": "O Orca ainda tem alterações não salvas no filamento. Siga os passos acima e clique de novo em “Já salvei”.",
        "save_lost": "Os valores calibrados tinham se perdido (talvez Discard tenha sido clicado antes de salvar). Apliquei-os de novo: salve o filamento agora.",
        "auto_ready": "Teste gerado e fatiado. Confira a placa e clique em Imprimir.",
        "auto_failed": "Não foi possível gerar automaticamente; use o menu.",
        "applied": "{step} aplicado: {values}",
        "will_save": "Será salvo:",
        "k_nozzle_temperature": "Temp. do bico",
        "k_nozzle_temperature_initial_layer": "Temp. da primeira camada",
        "k_filament_max_volumetric_speed": "Vel. volumétrica máx.",
        "k_enable_pressure_advance": "Pressure advance ativado",
        "k_pressure_advance": "Pressure advance",
        "k_filament_flow_ratio": "Flow ratio",
        "k_filament_retraction_length": "Retração",
        "k_filament_retraction_speed": "Velocidade de retração",
        "printer_value": "valor da impressora",
        "k_filament_cost": "Preço/kg",
        "k_default_filament_colour": "Cor",
        "summary": "Resumo da calibração",
        "col_key": "Ajuste",
        "col_old": "Antes",
        "col_new": "Agora",
        "name_label": "Nome do perfil",
        "basic_info": "Informações básicas",
        "b_filament_type": "Tipo",
        "b_filament_vendor": "Fabricante",
        "b_filament_soluble": "Material solúvel",
        "b_filament_is_support": "Material de suporte",
        "b_filament_change_length": "Comprimento de ramming",
        "b_default_filament_colour": "Cor padrão",
        "b_filament_diameter": "Diâmetro",
        "b_filament_density": "Densidade",
        "b_filament_shrink": "Contração (XY)",
        "b_filament_shrinkage_compensation_z": "Contração (Z)",
        "b_filament_cost": "Preço",
        "b_temperature_vitrification": "Temperatura de amolecimento",
        "b_idle_temperature": "Temperatura em espera",
        "b_nozzle_temperature_range_low": "Temp. do bico recomendada (mín.)",
        "b_nozzle_temperature_range_high": "Temp. do bico recomendada (máx.)",
        "vendor_hint": "Escolha um fabricante ou digite um novo.",
        "basic_hint": "Só é salvo o que você alterar.",
        "pick": "Escolher…",
        "clear": "Remover",
        "save_manual": "Valores aplicados, mas ainda não salvos. No Orca clique em Salvar na seção Filamento e salve como \u201c{name}\u201d; se antes você trocar de filamento ou fechar o Orca, eles se perdem.",
        "saved": "Perfil salvo como {name}.",
        "error": "Erro: {msg}",
        "variant_unknown": "Não foi possível saber qual variante de extrusora a impressora usa (bicos diferentes?). Edite o preset no Orca.",
        "suffix": "calibrado",
        "ask_temp": "Temperatura do melhor bloco (°C):",
        "ask_mvs": "Altura (mm) em que a superfície perde qualidade ou falha:",
        "ask_pa": "Quais padrões têm os cantos mais nítidos? Se vários parecem iguais, marque todos.",
        "ask_flow_yolo": "Modificador do bloco mais liso; se dois empatarem, o de menor valor:",
        "err_gap": "Você marcou blocos separados. Confira de novo: se dois empatam, os do meio também deveriam parecer iguais.",
        "doubt_q": "Na passada 1 você escolheu {base}, e não o bloco ao lado, mais baixo. Agora escolheu {value}, que fica perto desse bloco. Pareciam quase iguais?",
        "btn_doubt_same": "Sim, quase iguais: usar {v} (ponto médio)",
        "btn_doubt_clear": "Não, este é claramente melhor: usar {v}",
        "btn_doubt_unsure": "Não tenho certeza: usar {v}",
        "doubt_yolo": "Como você não tinha certeza, foi usado o ponto médio. Se suas peças não convencerem, faça depois o teste YOLO (nível Personalizado) para ajustar.",
        "ask_flow_pass1": "Quais parecem e se sentem melhores? Se não notar diferença, marque todos que empatarem.",
        "ask_flow_pass2": "Quais parecem e se sentem melhores? Se não notar diferença, marque todos que empatarem.",
        "ask_retraction": "Altura (mm) onde começa a primeira seção sem fios:",
        "level_problem": "Tenho um problema: corrigir só o que falha",
        "level_benchy": "Verificar com um Benchy: revise um perfil com uma peça conhecida",
        "benchy_title": "Verificar com um Benchy",
        "benchy_get_title": "1. Pegue o Benchy",
        "benchy_get": "O Orca já traz: clique com o botão direito numa área vazia da placa → Adicionar Modelos Úteis → 3DBenchy.",
        "benchy_alt": "Se não encontrar no menu, baixe e procure por “Benchy”:",
        "benchy_print_title": "2. Imprima",
        "benchy_print": "Com sua impressora, este filamento e seu processo de sempre, sem mexer nas velocidades. Se você já imprimiu um Benchy com este perfil, pule esta etapa.",
        "benchy_check_title": "3. Revise cada parte",
        "benchy_ok_label": "Bem",
        "benchy_bad_label": "Mal",
        "benchy_unsure_label": "Não sei",
        "benchy_unsure_help": "“Não sei” ou sem marcar conta como bem.",
        "btn_benchy_done": "Ver resultado",
        "benchy_result_title": "Resultado do Benchy",
        "benchy_all_ok": "Seu perfil está pronto: nenhuma parte saiu mal.",
        "benchy_tests": "Testes que corrigem: {steps}.",
        "benchy_no_tests": "Nada disso se corrige com um teste de filamento: siga as dicas.",
        "btn_benchy_calibrate": "Calibrar isto",
        "ai_intro_benchy": "Imprimi um 3DBenchy com este filamento e algumas partes saíram mal. O que você recomenda ajustar?",
        "ai_benchy": "Partes do Benchy que saíram mal",
        "benchy_chimney_name": "Chaminé",
        "benchy_chimney_look": "Entre a chaminé e a cabine, há fios ou fiapos?",
        "benchy_chimney_ok": "Bem: o espaço está limpo, sem fios.",
        "benchy_chimney_fix": "Fios: o bico escorre ao se mover de uma parte a outra. Corrige-se com a temperatura e a retração.",
        "benchy_hull_name": "Casco (laterais)",
        "benchy_hull_look": "As laterais têm sulcos, falhas ou rebarbas, ou estão ásperas?",
        "benchy_hull_ok": "Bem: paredes uniformes e lisas ao toque.",
        "benchy_hull_fix": "Falta ou sobra material. Corrige-se com o flow ratio.",
        "benchy_corners_name": "Cantos da cabine e janelas",
        "benchy_corners_look": "Os cantos saem estufados ou arredondados, ou há marcas logo depois de cada canto?",
        "benchy_corners_ok": "Bem: cantos retos e definidos.",
        "benchy_corners_fix": "A pressão no bico não acompanha as mudanças de velocidade. Corrige-se com o pressure advance.",
        "benchy_layers_name": "Camadas do casco",
        "benchy_layers_look": "Aperte o casco com os dedos: há rachaduras ou camadas se soltando?",
        "benchy_layers_ok": "Bem: as camadas não se separam.",
        "benchy_layers_fix": "As camadas não se unem bem; costuma ser temperatura baixa. Corrige-se com a torre de temperatura.",
        "benchy_bridge_name": "Teto da cabine e proa",
        "benchy_bridge_look": "Sob o teto da cabine (ponte), há fios pendurados? A proa (balanço) sai enrolada ou caída?",
        "benchy_bridge_ok": "Bem: o teto é plano por baixo e a proa sai limpa.",
        "benchy_bridge_fix": "Pontes e balanços dependem sobretudo do ventilador de camada, que o plugin não calibra: aumente se puder. A temperatura também influi, e essa é testada.",
        "benchy_size_name": "Medidas",
        "benchy_size_look": "Com um paquímetro: comprimento 60 mm, largura 31 mm e altura 48 mm. Alguma não confere?",
        "benchy_size_ok": "Bem: as três conferem; alguns décimos de diferença são normais.",
        "benchy_size_fix": "A peça sai maior ou menor. Corrige-se com a contração do filamento.",
        "benchy_base_name": "Base e primeira camada",
        "benchy_base_look": "A base se alarga para fora (pé de elefante) ou tem cantos levantados?",
        "benchy_base_ok": "Bem: base reta e grudada na mesa.",
        "benchy_base_fix": "É da mesa e da primeira camada, não do filamento: revise a altura da primeira camada (Z offset), a limpeza da placa e a adesão. O plugin não testa isso.",
        "choose_symptoms": "O que dá errado nas suas impressões? Você pode escolher vários.",
        "sym_stringing": "Fios ou vazamento entre as partes",
        "sym_extrusion": "Falhas entre linhas ou superfície superior áspera (sobre ou subextrusão)",
        "sym_corners": "Cantos estufados ou arredondados, ou uma falha logo depois de cada canto",
        "sym_fast": "Subextrusão só nas partes rápidas",
        "sym_layers": "Camadas que se separam ou peças que quebram fácil",
        "sym_size": "A peça sai maior ou menor que o modelo",
        "sym_sticks": "A peça fica grudada demais na placa PEI e é difícil de soltar",
        "sym_holes": "Os furos saem menores ou as peças não se encaixam",
        "err_symptom": "Escolha pelo menos um problema.",
        "level_custom": "Personalizado: escolha quais testes rodar",
        "choose_tests": "Quais testes você quer rodar? Eles seguem a ordem de sempre.",
        "custom_how": "Como medir",
        "custom_yolo": "YOLO (1 teste)",
        "custom_flow": "2 passadas",
        "err_custom": "Escolha pelo menos um teste.",
        "name_shrink": "Tamanho da peça",
        "purpose_shrink": "Alguns materiais encolhem ao esfriar e as peças saem menores (ou maiores) que o modelo. A contração (XY) do filamento faz o Orca escalar a peça para compensar.",
        "how_shrink": "Use uma peça com um lado longo e reto: 50 mm ou mais; quanto mais longo, mais precisa a correção. Meça esse lado com um paquímetro em vários pontos e use a média. Se o erro estiver só nos furos ou na primeira camada, não é contração: isso se ajusta no perfil de processo.",
        "i_measure_part": "Esta correção não precisa de teste de calibração: basta medir uma peça que você já imprimiu com este filamento.",
        "ask_expected": "Medida no modelo (mm):",
        "ask_shrink": "Medida real da peça (mm):",
        "name_bed": "Temperatura da mesa",
        "purpose_bed": "Uma mesa quente demais faz algumas peças grudarem tanto na placa PEI que fica difícil soltá-las ou elas se danificam ao sair. Baixar um pouco a temperatura da mesa deste filamento resolve sem perder aderência.",
        "how_bed": "Antes de baixar: deixe a placa esfriar por completo antes de soltar a peça; o PEI a solta sozinho ao esfriar. Com PETG ou TPU sobre PEI lisa, baixar a temperatura não basta: grudam tanto que podem arrancar pedaços do PEI; use uma camada de cola bastão como separador ou a placa texturizada. Se a primeira camada sair esmagada (muito brilhante ou com rebarbas), o problema é o Z offset, não a temperatura. Escolha a placa que você usa e baixe de 5 em 5 °C; a camada inicial baixa o mesmo.",
        "ask_bed": "Nova temperatura da mesa (°C):",
        "plate_legend": "Qual placa você usa?",
        "plate_smooth": "PEI lisa (Smooth High Temp Plate)",
        "plate_textured": "PEI texturizada (Textured PEI Plate)",
        "plate_current": "Temperatura atual: {t} °C",
        "plate_unsupported": "Este filamento não aceita essa placa (a temperatura dela é 0). Escolha a outra.",
        "plate_at_floor": "Já está no mínimo para este material: não convém baixar mais. Deixe como está e confira o Z offset (primeira camada esmagada) ou use um separador, como cola em bastão.",
        "err_plate": "Escolha a placa que você usa.",
        "name_xy": "Furos e contornos",
        "purpose_xy": "Mesmo com o tamanho geral certo, os furos costumam sair menores e os contornos um pouco maiores, e as peças não se encaixam. O Orca corrige isso com a compensação XY de furos e de contornos, que ficam no perfil de processo: esta etapa calcula os valores e diz onde colocá-los; não altera nenhum perfil.",
        "how_xy": "Monte a peça no Orca, sem baixar nada: clique direito num espaço vazio da placa → Adicionar Primitivo → Cubo, e defina 20 × 20 × 5 mm. Depois clique direito no cubo → Adicionar Peça Negativa → Cilindro, de 10 × 10 mm e mais alto que 5 mm, centralizado para atravessar o cubo. Fatie com o seu perfil de sempre e imprima. Com um paquímetro, meça a largura externa em X e em Y e tire a média; meça o furo em duas direções e tire a média.",
        "ask_xy": "Diâmetro medido do furo (modelo: 10 mm):",
        "xy_outer_x": "Largura externa medida em X (modelo: 20 mm):",
        "xy_outer_y": "Largura externa medida em Y (modelo: 20 mm):",
        "limit_xy_axes": "X e Y diferem mais de 0,1 mm: usa-se a média, mas um único ajuste não corrige os dois eixos. Confira a tensão das correias ou o esquadro da impressora antes de compensar.",
        "xy_current": "Valores atuais no seu perfil de processo: contornos {contour} mm, furos {hole} mm. O resultado já os soma.",
        "xy_result": "Valores para o seu perfil de processo (não são salvos)",
        "xy_where": "Coloque-os na aba do processo → Qualidade → Precisão → “Compensação de contornos XY” e “Compensação de furos XY”, e salve o perfil de processo.",
        "guide_title": "Valores para o seu perfil de processo",
        "xy_not_saved": "O assistente não altera o perfil de processo; restaurar também não mexe neles.",
        "err_ratio": "As medidas diferem mais de 20 %; confira-as.",
        "k_filament_shrink": "Contração (XY)",
        "k_hot_plate_temp": "Mesa PEI lisa",
        "k_hot_plate_temp_initial_layer": "Mesa PEI lisa (camada inicial)",
        "k_textured_plate_temp": "Mesa PEI texturizada",
        "k_textured_plate_temp_initial_layer": "Mesa PEI texturizada (camada inicial)",
        "k_xy_contour_compensation": "Compensação de contornos XY",
        "k_xy_hole_compensation": "Compensação de furos XY",
        "btn_keep": "Encerrar sem restaurar",
        "btn_restore": "Restaurar valores originais",
        "restored": "Valores originais restaurados: {values}",
        "restore_missing": "Sem valor original, não foi possível restaurar: {keys}. Confira no perfil.",
        "history": "Calibrações anteriores",
        "btn_reapply": "Aplicar de novo",
    },
    "de": {
        "title": "Filament-Kalibrierung",
        "purpose_title": "Was dies korrigiert",
        "show_tips": "Tipps anzeigen",
        "btn_dock": "Neben „Vorbereiten“ öffnen",
        "btn_dock_tip": "Öffnet diese Anleitung in einem Fenster neben der 3D-Ansicht im Tab „Vorbereiten“, damit Sie sie beim Ausfüllen des Kalibrierungsdialogs sehen. Wechseln Sie zu „Vorbereiten“, um sie zu sehen.",
        "docked": "Neben der 3D-Ansicht in „Vorbereiten“ geöffnet, damit die Anleitung sichtbar bleibt, während Sie den Kalibrierungsdialog verwenden. Sie können das Fenster verschieben oder abdocken.",
        "how_title": "So wählen Sie den besten Wert",
        "purpose_temp": "Ermittelt die Düsentemperatur, bei der dieses Filament gut schmilzt und die Schichten gut haften. Zu kalt: schwache Schichten, durchhängende Brücken und Unterextrusion. Zu heiß: Fäden, Nachtropfen, hängende Überhänge und unscharfe Details; oberhalb der Materialgrenze zersetzt sich der Kunststoff, die Teile werden spröde und beim Extrudieren entstehen mehr Dämpfe.",
        "purpose_mvs": "Misst, wie viel Kunststoff (mm³/s) das Hotend bei dieser Temperatur schmelzen kann. Orca begrenzt die Druckgeschwindigkeit auf diesen Wert, damit schnelle Drucke nicht unterextrudieren und keine schwachen Schichten bekommen.",
        "purpose_pa": "Gleicht den Druck aus, der sich in der Düse aufbaut, wenn der Druckkopf beschleunigt und bremst. Ohne Abstimmung wölben sich die Ecken, direkt nach jeder Ecke entstehen Lücken und die Linienbreite ändert sich mit der Geschwindigkeit.",
        "purpose_flow": "Passt an, wie viel Kunststoff tatsächlich austritt, im Vergleich zu dem, was Orca berechnet (Durchmesser und Dichte schwanken je nach Marke und Spule). Zu viel Fluss ergibt eine raue Oberseite und zu große Teile; zu wenig lässt Lücken zwischen den Linien und schwache Wände.",
        "purpose_retraction": "Ermittelt den kürzesten Rückzug, der Fäden und Nachtropfen bei Leerfahrten verhindert. Mehr als nötig verlangsamt den Druck und kann Verstopfungen verursachen; weniger hinterlässt Fäden zwischen den Teilen.",
        "how_temp": "Jeder Block des Turms wurde mit einer eigenen Temperatur gedruckt (nach oben sinkt sie um jeweils 5 °C). Wählen Sie den Block mit sauberen Brücken, Überhängen, die nicht durchhängen, gleichmäßiger Oberfläche und ohne Fäden. Wenn mehrere gut aussehen, nehmen Sie den mittleren. Optional: Versuchen Sie, den Turm von Hand zu brechen; bricht er an einem Block leicht, ist diese Temperatur zu niedrig.",
        "how_mvs": "Messen Sie mit Messschieber oder Lineal vom Druckbett bis zu der Höhe, ab der die Wand fehlerhaft wird: Es entstehen Lücken, die Oberfläche wird matt oder rau oder die Schichten trennen sich. Geben Sie diese Höhe ein; das Plugin berechnet den Fluss und zieht 15% als Sicherheitsreserve ab.",
        "how_pa": "Neben jedem Muster ist sein Wert aufgedruckt. Wählen Sie das mit der schärfsten Ecke und der gleichmäßigsten Linienbreite: keine Wölbung an der Spitze und keine Lücke direkt danach. Betrachten Sie es im Streiflicht. Wenn mehrere gleich aussehen, markieren Sie alle: Es wird der Mittelwert verwendet.",
        "how_flow": "Auf jedem Block ist sein Korrekturwert aufgedruckt. Wählen Sie den mit der glattesten Oberseite; die Hinweise neben den Blöcken helfen dabei. Wenn in den Durchgängen mehrere gleich gut sind, markieren Sie alle.",
        "read_light": "Licht von der Seite: Halten Sie das Teil neben eine Lampe und neigen Sie es; im Streiflicht sieht man jede Linie.",
        "read_nail": "Fahren Sie mit dem Fingernagel darüber: Beim besten Block gleitet er ohne Holpern.",
        "read_gaps": "Lücken oder Rillen zwischen den Linien: zu wenig Material.",
        "read_ridges": "Grate oder erhöhte Kanten zwischen den Linien: zu viel Material.",
        "read_transparent": "Ihr Filament scheint transparent zu sein: Die Oberfläche ist schwerer zu beurteilen, und es ist normal, dass mehrere Blöcke gleich gut wirken. Vertrauen Sie dem Fingernagel mehr als den Augen.",
        "how_retraction": "Messen Sie mit Messschieber oder Lineal vom Druckbett bis zu der Höhe, ab der keine Fäden mehr auftreten. Jeder Millimeter des Turms erhöht den Rückzug um einen Schritt; das Plugin berechnet die Länge. Liegt die Messung genau auf einem Abschnittswechsel, passen Sie den Wert unter „Wird gespeichert“ an. Orcas Turm variiert die Geschwindigkeit nicht: Ändern Sie sie nur, wenn Sie den passenden Wert schon kennen.",
        "example_retraction": "Beispiel: Bei Start {start} mm und Schritt {step} mm ergibt eine Messung von {h} mm den Wert {v} mm.",
        "example_mvs": "Beispiel: Bei Start {start} mm³/s und Schritt {step} mm³/s ergibt eine Messung von {h} mm den Wert {v} mm³/s (Reserve inbegriffen).",
        "limit_retraction": "Die Fäden reichen bis ganz nach oben: Auch die größte Länge hat sie nicht beseitigt, sie ist also keine Lösung. Trocknen Sie das Filament, senken Sie die Temperatur oder prüfen Sie, ob die Düse nachtropft, bevor Sie den Rückzug verlängern.",
        "limit_mvs": "Der Drucker hat im getesteten Bereich nicht versagt: Sie wissen nur, dass das Maximum mindestens bei diesem Wert liegt. Wiederholen Sie den Test bei Bedarf mit einem höheren Bereich.",
        "pass2_range": "Der feine Durchgang testet {lo} bis {hi}: Wenn Sie den besten Fluss außerhalb vermuten, wählen Sie einen anderen Block.",
        "limit_mvs_low": "Der Druck war schon ab dem Boden fehlerhaft: Bereits der Anfang des Bereichs war zu viel. Prüfen Sie die Filamentzufuhr oder wiederholen Sie den Test mit einem niedrigeren Start; dieser Wert ist nicht zuverlässig.",
        "limit_retraction_edge": "Ihre Messung liegt höchstens 0.05 mm von einem Abschnittswechsel entfernt: Sie könnte zu jeder der beiden benachbarten Längen gehören. Sehen Sie sich den Turm dort genau an und korrigieren Sie bei Bedarf den Wert unter „Wird gespeichert“.",
        "limit_shrink": "Das Ergebnis lag außerhalb von Orcas Bereich (50–150%) und wurde begrenzt: Eine Abweichung am Teil bleibt bestehen. Prüfen Sie die Messung oder die XY-Kompensation.",
        "pa_adaptive": "Bei diesem Filament ist das adaptive Pressure Advance aktiv: Orca verwendet sein Modell und ignoriert den festen Wert, den Sie hier kalibrieren. Schalten Sie es im Filament aus, wenn Sie diesen Wert verwenden möchten.",
        "menu_temp": "Temperatur",
        "menu_mvs": "Maximale Durchflussrate",
        "menu_pa": "Pressure Advance",
        "menu_flow": "Flussverhältnis",
        "menu_retraction": "Rückzug",
        "dlg_temp": "Temperatur Test",
        "dlg_mvs": "Test zur maximalen Volumengeschwindigkeit",
        "dlg_pa": "PA Kalibrierung",
        "dlg_flow": "Flussratenkalibrierung",
        "dlg_retraction": "Rückzug",
        "dlg_ok": "OK",
        "d_filament_type": "Filamenttyp",
        "d_settings": "Einstellungen",
        "d_start_temp": "Starttemperatur",
        "d_end_temp": "Endtemperatur",
        "d_temp_step": "Temp Schrittweite",
        "d_autoscale": "Automatisch an Düse skalieren",
        "d_start_vol": "Start-Volumengeschwindigkeit",
        "d_end_vol": "End-Volumengeschwindigkeit",
        "d_step": "Schritt",
        "d_extruder_type": "Extruder Typ",
        "d_method": "Methode",
        "d_start_pa": "Start PA",
        "d_end_pa": "Ende PA",
        "d_pa_step": "PA Schritte",
        "d_print_numbers": "Anzahl der Drucke",
        "d_top_pattern": "Oberflächenmuster",
        "pat_archimedeanchords": "Archimedische Akkorde",
        "pat_monotonic": "Monotonisch",
        "d_accels": "Beschleunigungen",
        "d_speeds": "Geschwindigkeiten",
        "empty": "leer",
        "empty_hint": "Lassen Sie leere Felder in Orca leer.",
        "d_test_type": "Kalibrierungstesttyp",
        "d_start_retr": "Start Rückzugslänge",
        "d_end_retr": "Ende Rückzugslänge",
        "i_dialog": "Stellen Sie den Dialog „{dialog}“ so ein:",
        "i_ok": "Drücken Sie OK: Orca erstellt ein neues Projekt mit dem Testdruck.",
        "i_print": "Slicen und drucken Sie den Test.",
        "edit_hint": "Sie können die Werte anpassen, bevor Sie fortfahren.",
        "i_measure": "Prüfen Sie den Druck und wählen Sie unten das Ergebnis.",
        "selected": "ausgewählt",
        "checked": "aktiviert",
        "name_temp": "Temperatur",
        "name_mvs": "Maximaler Fluss",
        "name_pa": "Pressure Advance",
        "name_flow_yolo": "Flussverhältnis",
        "name_flow_pass1": "Flussverhältnis 1",
        "name_flow_pass2": "Flussverhältnis 2",
        "name_retraction": "Rückzug",
        "i_open": "Öffnen Sie in Orca Kalibrierung → {menu}.",
        "range": "Zwischen {min} und {max}",
        "err_empty": "Geben Sie eine Zahl ein.",
        "err_pick": "Wählen Sie einen Wert.",
        "err_message": "Die Seite hat Daten gesendet, die nicht zu diesem Schritt gehören. Es wurde nichts geändert: Versuchen Sie es erneut.",
        "err_range": "Muss zwischen {min} und {max} liegen.",
        "confirm_reset": "Kalibrierung abbrechen? Die bereits angewendeten Werte bleiben ungespeichert im Filament. Sie können die ursprünglichen wiederherstellen.",
        "btn_cancel": "Abbrechen",
        "working": "Wird ausgeführt…",
        "choose_brand": "Marke:",
        "choose_filament": "Filament:",
        "choose_level": "Wie gründlich:",
        "filament_kind": "Erkannter Typ: {kind}",
        "level_quick": "Schnell (~2 Drucke): PA + Fluss",
        "level_standard": "Standard (~5-6): Temperatur, max. Fluss, PA, Fluss, Rückzug",
        "level_thorough": "Gründlich (~7-8): Standard mit Fluss in 2 Durchgängen",
        "resume": "Es gibt eine unvollendete Sitzung für {filament} (Schritt {n} von {total}).",
        "btn_resume": "Fortsetzen",
        "btn_new": "Neu beginnen",
        "printed_title": "Mit welchem Wert haben Sie gedruckt?",
        "printed_col": "Aus der Kalibrierung",
        "printed_use_session": "Mit dem aus der Kalibrierung",
        "printed_use_current": "Mit dem aktuellen",
        "drift_title": "Verworfene Werte",
        "drift_title_start": "Geänderte Einstellungen",
        "drift_start": "Diese Einstellungen haben sich in Orca geändert, seit die Kalibrierung begonnen hat, und noch kein Test hat sie kalibriert. Mit welchen möchten Sie fortfahren?",
        "drift_col_start": "Zu Beginn",
        "drift_use_start": "Zu den Anfangswerten zurück",
        "pa_again": "Dieser Test wird absichtlich wiederholt: Das Flussverhältnis hat sich seit dem letzten Mal von {was} auf {now} geändert, und Pressure Advance hängt davon ab.",
        "review_note": "Diesen Test haben Sie schon gemacht: Das haben Sie eingegeben. Ansehen ändert nichts. Wenn Sie etwas korrigieren, werden die Werte dieses Tests aktualisiert; die anderen Tests bleiben, wie sie sind.",
        "btn_repeat": "Ab diesem Test wiederholen",
        "undone_note": "Diese Tests hatten Sie schon gemacht, und sie wurden rückgängig gemacht. Sie können die Ergebnisse ohne erneutes Drucken wiederherstellen:",
        "btn_redo": "Meine Ergebnisse wiederherstellen",
        "redone": "Wiederhergestellt: {steps}.",
        "confirm_repeat": "Ab diesem Test wiederholen? Seine Werte und die der folgenden Tests werden rückgängig gemacht, auch im Filament.",
        "review_updated": "{step} korrigiert: {values}.",
        "review_same": "{step} korrigiert. Das Filament ändert sich nicht: Es hat bereits diesen Wert oder den eines späteren Tests.",
        "target_title": "Ist das das Filament der Kalibrierung?",
        "origin_title": "Welcher Drucker und welche Variante?",
        "origin_q": "Diese Kalibrierung wurde mit einer älteren Version des Plugins begonnen, die weder den Drucker noch die Extrudervariante gespeichert hat. Jetzt ist „{now}“ aktiv. Es wurde nichts geschrieben. Wenn die Kalibrierung für „{now}“ ist, fahren Sie fort; wenn nicht, wechseln Sie in Orca den Drucker oder die Variante.",
        "origin_yes": "Sie ist für „{now}“: fortfahren",
        "target_cancel": "Nichts schreiben",
        "reapply_q": "Diese Kalibrierung wurde mit „{origin}“ erstellt, und jetzt ist „{now}“ aktiv. Wenn Sie sie anwenden, wird dies in „{filament}“ für „{now}“ geschrieben: {values}. Bisher wurde nichts geschrieben.",
        "reapply_q_old": "Diese Kalibrierung stammt aus einer älteren Version, die weder den Drucker noch die Variante gespeichert hat. Wenn Sie sie anwenden, wird dies in „{filament}“ für „{now}“ geschrieben: {values}. Bisher wurde nichts geschrieben.",
        "reapply_yes": "Auf „{now}“ anwenden",
        "err_history_missing": "Das Filament „{filament}“ dieser Kalibrierung ist nicht mehr in Orca vorhanden. Es wurde nichts geändert.",
        "err_history_changed": "Diese Kalibrierung wurde seit Ihrer Auswahl geändert oder aus dem Verlauf entfernt. Es wurde nichts geändert: Wählen Sie sie erneut aus.",
        "target_q": "In Orca ist „{active}“ aktiv, aber diese Kalibrierung schreibt in „{filament}“. Es wurde nichts geschrieben. Wenn „{active}“ die Kopie ist, die Sie gerade von „{filament}“ gespeichert haben, fahren Sie damit fort; wenn nicht, wählen Sie „{filament}“ in Orca aus.",
        "target_yes": "Es ist meine Kopie: mit „{active}“ fortfahren",
        "target_no": "Nein: Ich wähle „{filament}“ aus",
        "err_other_origin": "Der Drucker oder die Extrudervariante hat sich seit Beginn der Kalibrierung geändert: Jetzt ist es „{now}“, und die Kalibrierung ist für „{origin}“. Es wurde nichts geschrieben: Wechseln Sie in Orca zurück zu „{origin}“ und versuchen Sie es erneut.",
        "drift_q_printed": "Die Schrumpfung in Ihrem Profil hat sich seit dem Start geändert. Das Ergebnis hängt davon ab, mit welchem Wert das Teil gedruckt wurde: Wählen Sie diesen.",
        "drift_q_printed_xy": "Die X-Y-Kompensation in Ihrem Prozessprofil hat sich geändert, seit dieser Schritt angezeigt wurde. Das Ergebnis hängt davon ab, mit welchem Wert der Würfel gedruckt wurde: Wählen Sie diesen.",
        "drift_text": "Die Werte aus früheren Schritten sind nicht in Ihrem aktuellen Profil; wahrscheinlich wurden sie beim Erstellen des Tests verworfen (Orca fragt, ob ungespeicherte Änderungen behalten werden sollen). Mit welchen möchten Sie fortfahren?",
        "drift_col_current": "Aktuell in Orca",
        "drift_col_session": "Kalibriert",
        "drift_use_session": "Kalibrierte Werte verwenden",
        "drift_use_current": "Aktuelle Werte behalten",
        "drift_kept": "Wenn Sie die aktuellen Werte behalten, bleiben die kalibrierten gespeichert und können am Ende angewendet werden; sie gehen nur verloren, wenn Sie eine neue Kalibrierung von Grund auf beginnen.",
        "unused_title": "Kalibrierte Werte, die Sie nicht verwenden",
        "use_calibrated": "Kalibrierte Werte verwenden",
        "btn_diag": "Diagnose kopieren",
        "diag_copied": "Diagnose kopiert. Fügen Sie sie in Ihre Meldung ein; sie enthält weder Druckeradressen noch Zugangsdaten.",
        "diag_manual": "Automatisches Kopieren nicht möglich. Markieren Sie den Text und kopieren Sie ihn (Strg+C):",
        "btn_ai": "Kopieren, um eine KI um Hilfe zu bitten",
        "ai_edit": "Prüfen oder ändern Sie den Text vor dem Kopieren. Er enthält weder Druckeradressen noch Konten oder Pfade.",
        "ai_notes": "Was sehen Sie an Ihren Drucken?",
        "url_copied": "Adresse kopiert.",
        "btn_copy": "Kopieren",
        "ai_copied": "Kopiert. Fügen Sie den Text in die KI ein, die Sie verwenden (Claude, ChatGPT…), und beschreiben Sie, was Sie an Ihren Drucken sehen.",
        "ai_intro": "Ich kalibriere ein Filament in OrcaSlicer mit dem Plugin Filament Calibrator. Unten stehen meine Ausstattung und jeder Test mit dem gedruckten Bereich, meiner Ablesung, der Formel und dem Ergebnis. Ich bin mit den Ergebnissen nicht zufrieden: Was könnte falsch sein und was würdest du versuchen?",
        "ai_intro_values": "Ich kalibriere ein Filament in OrcaSlicer mit dem Plugin Filament Calibrator. Unten stehen meine Ausstattung und die Filamentwerte. Ich bin mit den Ergebnissen nicht zufrieden: Was könnte falsch sein und was würdest du versuchen?",
        "ai_no_tests": "In dieser Kalibrierung habe ich noch keinen Test eingetragen.",
        "ai_old": "Eine ältere Version des Plugins hat diese Kalibrierung gespeichert: Es sind nur die Endwerte vorhanden, ohne Tests und Ablesungen.",
        "ai_value": "Gespeicherter Wert",
        "ai_equipment": "Ausstattung",
        "ai_equipment_now": "Aktuelle Ausstattung",
        "ai_origin": "Kalibriert mit",
        "ai_origin_none": "Nicht gespeichert: Eine ältere Version des Plugins hat diese Kalibrierung gespeichert.",
        "ai_printer": "Drucker",
        "ai_nozzle": "Düse",
        "ai_extruder": "Extruder",
        "ai_bowden": "Bowden",
        "ai_direct": "Direktantrieb",
        "ai_filament": "Filament",
        "ai_setting": "Einstellung",
        "ai_start": "Zu Beginn",
        "ai_now": "Nach den Tests",
        "ai_live": "Aktuelle Filamentwerte in Orca",
        "ai_tests": "Tests in ihrer Reihenfolge",
        "ai_test": "Orca-Test",
        "ai_reading": "Meine Ablesung",
        "ai_formula": "Formel",
        "ai_result": "Ergebnis",
        "ai_saved": "Gespeichert (von Hand geändert)",
        "ai_guide": "Nur für das Prozessprofil angezeigt; nicht gespeichert.",
        "ai_outer": "außen",
        "ai_measures": "Modell → Teil",
        "approx": "ungefähr",
        "f_floor": "Materialminimum",
        "f_cap": "Orcas Grenze: 50–150%",
        "f_section": "bei {z} mm: Abschnitt ab {z0} mm",
        "ai_picks": "markierte Blöcke",
        "ai_doubt_same": "fast gleich wie Durchgang 1: Mittelwert",
        "ai_doubt_unsure": "nicht sicher: Mittelwert",
        "ai_verify": "PA-Kontrolle nach der Flussänderung",
        "ai_undone": "Korrigierte oder wiederholte Ablesungen",
        "ai_notices": "Von Orca verworfene Werte",
        "ai_drift_session": "Ich habe die kalibrierten Werte erneut angewendet",
        "ai_drift_current": "Ich habe Orcas Werte behalten",
        "ai_at_finish": "Beim Speichern",
        "btn_start": "Starten",
        "btn_next": "Weiter",
        "btn_back": "Zurück",
        "btn_launch": "Test automatisch erstellen",
        "btn_finish": "Profil anwenden",
        "step_of": "Schritt {n} von {total}",
        "keep_changes": "Wenn Orca „Einige Profileinstellungen wurden geändert“ meldet, drücken Sie „Verwerfen“. Ihr Filament ist bereits gespeichert, daher werden nur die Einstellungen des vorherigen Tests gelöscht.",
        "save_title": "Filament vor dem nächsten Test speichern",
        "save_why": "Beim Erstellen des Tests fragt Orca, was mit ungespeicherten Änderungen geschehen soll. Wenn das Filament bereits gespeichert ist, geht nichts Kalibriertes verloren.",
        "save_open": "Bewegen Sie in der Seitenleiste den Mauszeiger über das Filament und klicken Sie auf das Stiftsymbol („Klicken Sie hier, um das Profil zu bearbeiten“). Die Filamenteinstellungen öffnen sich.",
        "save_click": "Klicken Sie oben neben dem Filamentnamen auf das Speichersymbol (die Diskette). Das Fenster „Profil speichern“ öffnet sich.",
        "save_name_new": "Dieses Filament gehört zu Orca und kann nicht überschrieben werden, daher fragt Orca nach einem Namen. Löschen Sie den vorgeschlagenen, geben Sie {name} ein und drücken Sie OK.",
        "save_name_same": "Lassen Sie den Namen unverändert ({name}) und drücken Sie OK. Wenn Orca fragt, ob das Profil ersetzt werden soll, bestätigen Sie mit Ja.",
        "btn_saved": "Ich habe gespeichert",
        "save_ok": "Filament gespeichert. Sie können jetzt den nächsten Test erstellen.",
        "save_not_yet": "In Orca hat das Filament noch ungespeicherte Änderungen. Folgen Sie den Schritten oben und drücken Sie erneut „Ich habe gespeichert“.",
        "save_lost": "Die kalibrierten Werte waren verloren gegangen (vielleicht wurde vor dem Speichern „Verwerfen“ gedrückt). Sie wurden erneut angewendet: Speichern Sie das Filament jetzt.",
        "auto_ready": "Test erstellt und gesliced. Prüfen Sie die Druckplatte und starten Sie den Druck.",
        "auto_failed": "Der Test konnte nicht automatisch erstellt werden; verwenden Sie das Menü.",
        "applied": "{step} angewendet: {values}",
        "will_save": "Wird gespeichert:",
        "k_nozzle_temperature": "Düsentemperatur",
        "k_nozzle_temperature_initial_layer": "Düsentemperatur (erste Schicht)",
        "k_filament_max_volumetric_speed": "Maximale Volumengeschwindigkeit",
        "k_enable_pressure_advance": "Pressure Advance aktiviert",
        "k_pressure_advance": "Pressure Advance",
        "k_filament_flow_ratio": "Flussverhältnis",
        "k_filament_retraction_length": "Rückzug",
        "k_filament_retraction_speed": "Rückzugsgeschwindigkeit",
        "printer_value": "Wert des Druckers",
        "k_filament_cost": "Preis/kg",
        "k_default_filament_colour": "Farbe",
        "summary": "Zusammenfassung der Kalibrierung",
        "col_key": "Einstellung",
        "col_old": "Vorher",
        "col_new": "Jetzt",
        "name_label": "Profilname",
        "basic_info": "Grundlegende Informationen",
        "b_filament_type": "Typ",
        "b_filament_vendor": "Hersteller",
        "b_filament_soluble": "Lösliches Material",
        "b_filament_is_support": "Stützmaterial",
        "b_filament_change_length": "Filament-Ramming-Länge",
        "b_default_filament_colour": "Standardfarbe",
        "b_filament_diameter": "Durchmesser",
        "b_filament_density": "Dichte",
        "b_filament_shrink": "Schrumpfung (XY)",
        "b_filament_shrinkage_compensation_z": "Schrumpfung (Z)",
        "b_filament_cost": "Preis",
        "b_temperature_vitrification": "Erweichungstemperatur",
        "b_idle_temperature": "Leerlauftemperatur",
        "b_nozzle_temperature_range_low": "Empfohlene Düsentemperatur (min.)",
        "b_nozzle_temperature_range_high": "Empfohlene Düsentemperatur (max.)",
        "vendor_hint": "Wählen Sie einen Hersteller oder geben Sie einen neuen ein.",
        "basic_hint": "Nur was Sie ändern, wird gespeichert.",
        "pick": "Auswählen…",
        "clear": "Löschen",
        "save_manual": "Die Werte sind angewendet, aber noch nicht gespeichert. Drücken Sie in Orca im Bereich Filament auf „Speichern“ und speichern Sie es als „{name}“; wenn Sie vorher das Filament wechseln oder Orca schließen, gehen sie verloren.",
        "saved": "Profil als {name} gespeichert.",
        "error": "Fehler: {msg}",
        "variant_unknown": "Es ließ sich nicht erkennen, welche Extrudervariante der Drucker verwendet (verschiedene Düsen?). Bearbeiten Sie das Profil in Orca.",
        "suffix": "kalibriert",
        "ask_temp": "Temperatur des besten Blocks (°C):",
        "ask_mvs": "Höhe (mm), ab der die Oberfläche schlechter oder fehlerhaft wird:",
        "ask_pa": "Welche Muster haben die schärfsten Ecken? Wenn mehrere gleich aussehen, markieren Sie alle.",
        "ask_flow_yolo": "Korrekturwert des glattesten Blocks; bei zwei gleich guten der niedrigere:",
        "err_gap": "Sie haben Blöcke markiert, die nicht nebeneinander liegen. Prüfen Sie sie noch einmal: Wenn zwei gleich gut sind, sollten die dazwischen auch gleich aussehen.",
        "doubt_q": "In Durchgang 1 haben Sie {base} gewählt und nicht den niedrigeren Block daneben. Jetzt haben Sie {value} gewählt, was nahe an jenem Block liegt. Sahen beide fast gleich aus?",
        "btn_doubt_same": "Ja, fast gleich: {v} verwenden (Mittelwert)",
        "btn_doubt_clear": "Nein, dieser ist deutlich besser: {v} verwenden",
        "btn_doubt_unsure": "Ich bin nicht sicher: {v} verwenden",
        "doubt_yolo": "Da Sie nicht sicher waren, wurde der Mittelwert verwendet. Wenn Ihre Drucke Sie nicht überzeugen, führen Sie später den YOLO-Test aus (Stufe „Benutzerdefiniert“), um ihn fein abzustimmen.",
        "ask_flow_pass1": "Welche sehen am besten aus und fühlen sich am besten an? Wenn Sie keinen Unterschied erkennen, markieren Sie alle gleich guten.",
        "ask_flow_pass2": "Welche sehen am besten aus und fühlen sich am besten an? Wenn Sie keinen Unterschied erkennen, markieren Sie alle gleich guten.",
        "ask_retraction": "Höhe (mm), ab der der erste Abschnitt ohne Fäden beginnt:",
        "level_problem": "Ich habe ein Problem: nur beheben, was nicht stimmt",
        "level_benchy": "Mit einem Benchy prüfen: ein Profil mit einem bekannten Teil kontrollieren",
        "benchy_title": "Mit einem Benchy prüfen",
        "benchy_get_title": "1. Benchy holen",
        "benchy_get": "Orca enthält es bereits: Rechtsklick auf eine freie Stelle der Druckplatte → Modelle hinzufügen → 3DBenchy.",
        "benchy_alt": "Wenn es nicht im Menü steht, laden Sie es herunter und suchen Sie nach „Benchy“:",
        "benchy_print_title": "2. Drucken",
        "benchy_print": "Mit Ihrem Drucker, diesem Filament und Ihrem üblichen Prozess, ohne die Geschwindigkeiten zu ändern. Wenn Sie mit diesem Profil schon ein Benchy gedruckt haben, überspringen Sie diesen Schritt.",
        "benchy_check_title": "3. Jeden Bereich prüfen",
        "benchy_ok_label": "Gut",
        "benchy_bad_label": "Schlecht",
        "benchy_unsure_label": "Nicht sicher",
        "benchy_unsure_help": "„Nicht sicher“ oder keine Antwort zählt als gut.",
        "btn_benchy_done": "Ergebnis anzeigen",
        "benchy_result_title": "Benchy-Ergebnis",
        "benchy_all_ok": "Ihr Profil ist fertig: Kein Bereich ist schlecht geworden.",
        "benchy_tests": "Tests, die das beheben: {steps}.",
        "benchy_no_tests": "Nichts davon lässt sich mit einem Filamenttest beheben: Folgen Sie den Hinweisen.",
        "btn_benchy_calibrate": "Das kalibrieren",
        "ai_intro_benchy": "Ich habe mit diesem Filament ein 3DBenchy gedruckt, und einige Bereiche sind schlecht geworden. Welche Anpassungen empfiehlst du?",
        "ai_benchy": "Schlecht gewordene Bereiche des Benchy",
        "benchy_chimney_name": "Schornstein",
        "benchy_chimney_look": "Gibt es zwischen Schornstein und Kabine Fäden oder Härchen?",
        "benchy_chimney_ok": "Gut: Der Zwischenraum ist sauber, ohne Fäden.",
        "benchy_chimney_fix": "Fadenbildung: Die Düse tropft beim Fahren zwischen den Teilen nach. Wird mit Temperatur und Rückzug behoben.",
        "benchy_hull_name": "Rumpf (Seiten)",
        "benchy_hull_look": "Haben die Seiten Rillen, Lücken oder Klümpchen oder fühlen sie sich rau an?",
        "benchy_hull_ok": "Gut: gleichmäßige Wände, die sich glatt anfühlen.",
        "benchy_hull_fix": "Zu wenig oder zu viel Material. Wird mit dem Flussverhältnis behoben.",
        "benchy_corners_name": "Ecken von Kabine und Fenstern",
        "benchy_corners_look": "Wölben sich die Ecken, sind sie abgerundet oder gibt es direkt nach jeder Ecke Spuren?",
        "benchy_corners_ok": "Gut: scharfe, rechtwinklige Ecken.",
        "benchy_corners_fix": "Der Druck in der Düse folgt den Geschwindigkeitsänderungen nicht. Wird mit Pressure Advance behoben.",
        "benchy_layers_name": "Schichten des Rumpfs",
        "benchy_layers_look": "Drücken Sie den Rumpf mit den Fingern zusammen: Gibt es Risse oder lösen sich Schichten?",
        "benchy_layers_ok": "Gut: Die Schichten trennen sich nicht.",
        "benchy_layers_fix": "Die Schichten haften nicht gut; meist ist die Temperatur zu niedrig. Wird mit dem Temperaturturm behoben.",
        "benchy_bridge_name": "Kabinendach und Bug",
        "benchy_bridge_look": "Hängen unter dem Kabinendach (Brücke) Fäden herunter? Biegt sich der Bug (Überhang) hoch oder hängt er durch?",
        "benchy_bridge_ok": "Gut: Das Dach ist unten eben und der Bug sauber.",
        "benchy_bridge_fix": "Brücken und Überhänge hängen vor allem vom Bauteillüfter ab, den das Plugin nicht kalibriert: Erhöhen Sie ihn, wenn möglich. Auch die Temperatur spielt eine Rolle, und die wird getestet.",
        "benchy_size_name": "Maße",
        "benchy_size_look": "Mit dem Messschieber: Länge 60 mm, Breite 31 mm und Höhe 48 mm. Weicht eines der Maße ab?",
        "benchy_size_ok": "Gut: Alle drei stimmen; einige Zehntel Abweichung sind normal.",
        "benchy_size_fix": "Das Teil wird größer oder kleiner. Wird mit der Schrumpfung des Filaments behoben.",
        "benchy_base_name": "Boden und erste Schicht",
        "benchy_base_look": "Wird der Boden nach außen breiter (Elefantenfuß) oder haben sich Ecken abgehoben?",
        "benchy_base_ok": "Gut: gerader Boden, der am Druckbett haftet.",
        "benchy_base_fix": "Das liegt am Druckbett und an der ersten Schicht, nicht am Filament: Prüfen Sie die Höhe der ersten Schicht (Z-Versatz), die Sauberkeit der Platte und die Haftung. Das Plugin testet das nicht.",
        "choose_symptoms": "Was stimmt bei Ihren Drucken nicht? Sie können mehreres auswählen.",
        "sym_stringing": "Fäden oder Nachtropfen zwischen den Teilen",
        "sym_extrusion": "Lücken zwischen den Linien oder raue Oberseite (Über- oder Unterextrusion)",
        "sym_corners": "Gewölbte oder abgerundete Ecken oder eine Lücke direkt nach jeder Ecke",
        "sym_fast": "Unterextrusion nur in den schnellen Bereichen",
        "sym_layers": "Schichten, die sich trennen, oder Teile, die leicht brechen",
        "sym_size": "Das Teil wird größer oder kleiner als das Modell",
        "sym_sticks": "Das Teil haftet zu stark an der PEI-Platte und lässt sich schwer lösen",
        "sym_holes": "Löcher werden zu klein oder Teile passen nicht zusammen",
        "err_symptom": "Wählen Sie mindestens ein Problem.",
        "level_custom": "Benutzerdefiniert: Tests selbst auswählen",
        "choose_tests": "Welche Tests möchten Sie ausführen? Sie laufen in der üblichen Reihenfolge.",
        "custom_how": "Wie gemessen wird",
        "custom_yolo": "YOLO (1 Test)",
        "custom_flow": "2 Durchgänge",
        "err_custom": "Wählen Sie mindestens einen Test.",
        "name_shrink": "Teilegröße",
        "purpose_shrink": "Manche Materialien schrumpfen beim Abkühlen, daher werden Teile kleiner (oder größer) als das Modell. Mit der Schrumpfung (XY) des Filaments skaliert Orca das Teil, um das auszugleichen.",
        "how_shrink": "Nehmen Sie ein Teil mit einer langen, geraden Seite: 50 mm oder mehr; je länger, desto genauer die Korrektur. Messen Sie diese Seite mit dem Messschieber an mehreren Stellen und verwenden Sie den Mittelwert. Wenn nur die Löcher oder die erste Schicht nicht stimmen, ist es keine Schrumpfung: Das wird im Prozessprofil eingestellt.",
        "i_measure_part": "Diese Korrektur braucht keinen Kalibrierungstest: Es genügt, ein Teil zu messen, das Sie bereits mit diesem Filament gedruckt haben.",
        "ask_expected": "Maß im Modell (mm):",
        "ask_shrink": "Gemessenes Maß des Teils (mm):",
        "name_bed": "Druckbetttemperatur",
        "purpose_bed": "Bei einem zu heißen Druckbett haften manche Teile so stark an der PEI-Platte, dass sie sich schwer lösen lassen oder dabei beschädigt werden. Eine etwas niedrigere Druckbetttemperatur für dieses Filament behebt das, ohne dass die Haftung verloren geht.",
        "how_bed": "Vor dem Senken: Lassen Sie die Platte vollständig abkühlen, bevor Sie das Teil abnehmen; PEI gibt es nach dem Abkühlen von selbst frei. Bei PETG oder TPU auf glattem PEI reicht eine niedrigere Temperatur nicht aus: Sie haften so stark, dass sie Stücke aus dem PEI reißen können; verwenden Sie eine Schicht Klebestift als Trennmittel oder die texturierte Platte. Wenn die erste Schicht gequetscht wirkt (stark glänzend oder mit Graten), liegt es am Z-Versatz, nicht an der Temperatur. Wählen Sie Ihre Platte und senken Sie um jeweils 5 °C; die erste Schicht sinkt um denselben Betrag.",
        "ask_bed": "Neue Druckbetttemperatur (°C):",
        "plate_legend": "Welche Platte verwenden Sie?",
        "plate_smooth": "Glattes PEI (Glatte Hochtemperatur-Druckplatte)",
        "plate_textured": "Texturiertes PEI (Texturierte PEI-Platte)",
        "plate_current": "Aktuelle Temperatur: {t} °C",
        "plate_unsupported": "Dieses Filament unterstützt diese Platte nicht (ihre Temperatur ist 0). Wählen Sie die andere.",
        "plate_at_floor": "Das Minimum für dieses Material ist bereits erreicht: Weiteres Senken ist nicht ratsam. Lassen Sie den Wert und prüfen Sie den Z-Versatz (gequetschte erste Schicht) oder verwenden Sie ein Trennmittel wie einen Klebestift.",
        "err_plate": "Wählen Sie die Platte, die Sie verwenden.",
        "name_xy": "Löcher und Konturen",
        "purpose_xy": "Auch wenn die Gesamtgröße stimmt, werden Löcher oft kleiner und Konturen etwas größer, sodass Teile nicht passen. Orca behebt das mit der X-Y-Loch- und Konturkompensation im Prozessprofil: Dieser Schritt berechnet die Werte und zeigt Ihnen, wo Sie sie eintragen; er ändert kein Profil.",
        "how_xy": "Erstellen Sie das Teil in Orca, ohne etwas herunterzuladen: Rechtsklick auf eine freie Stelle der Druckplatte → Primitiv hinzufügen → Würfel, und stellen Sie ihn auf 20 × 20 × 5 mm ein. Dann Rechtsklick auf den Würfel → Negatives Teil hinzufügen → Zylinder, 10 × 10 mm und höher als 5 mm, zentriert, damit er durch den Würfel geht. Slicen Sie mit Ihrem üblichen Profil und drucken Sie. Messen Sie mit dem Messschieber die Außenbreite in X und in Y und bilden Sie den Mittelwert; messen Sie das Loch in zwei Richtungen und bilden Sie den Mittelwert.",
        "ask_xy": "Gemessener Lochdurchmesser (Modell: 10 mm):",
        "xy_outer_x": "Gemessene Außenbreite in X (Modell: 20 mm):",
        "xy_outer_y": "Gemessene Außenbreite in Y (Modell: 20 mm):",
        "limit_xy_axes": "X und Y weichen um mehr als 0.1 mm voneinander ab: Es wird der Mittelwert verwendet, aber eine einzige Einstellung kann nicht beide Achsen korrigieren. Prüfen Sie vor dem Kompensieren die Riemenspannung oder die Rechtwinkligkeit des Druckers.",
        "xy_current": "Aktuelle Werte in Ihrem Prozessprofil: Konturen {contour} mm, Löcher {hole} mm. Im Ergebnis sind sie bereits enthalten.",
        "xy_result": "Werte für Ihr Prozessprofil (nicht gespeichert)",
        "xy_where": "Tragen Sie sie im Tab Prozess → Qualität → Präzision → „X-Y-Konturkompensation“ und „X-Y-Loch-Kompensation“ ein und speichern Sie dann das Prozessprofil.",
        "guide_title": "Werte für Ihr Prozessprofil",
        "xy_not_saved": "Der Assistent ändert das Prozessprofil nicht; auch das Wiederherstellen lässt es unberührt.",
        "err_ratio": "Die Maße weichen um mehr als 20% voneinander ab; prüfen Sie sie.",
        "k_filament_shrink": "Schrumpfung (XY)",
        "k_hot_plate_temp": "Druckbett, glattes PEI",
        "k_hot_plate_temp_initial_layer": "Druckbett, glattes PEI (erste Schicht)",
        "k_textured_plate_temp": "Druckbett, texturiertes PEI",
        "k_textured_plate_temp_initial_layer": "Druckbett, texturiertes PEI (erste Schicht)",
        "k_xy_contour_compensation": "X-Y-Konturkompensation",
        "k_xy_hole_compensation": "X-Y-Loch-Kompensation",
        "btn_keep": "Ohne Wiederherstellen beenden",
        "btn_restore": "Ursprüngliche Werte wiederherstellen",
        "restored": "Ursprüngliche Werte wiederhergestellt: {values}",
        "restore_missing": "Ohne ursprünglichen Wert konnten diese nicht wiederhergestellt werden: {keys}. Prüfen Sie sie im Profil.",
        "history": "Frühere Kalibrierungen",
        "btn_reapply": "Erneut anwenden",
    },
    "ru": {
        "title": "Калибровка материала",
        "purpose_title": "Что это исправляет",
        "show_tips": "Показывать советы",
        "btn_dock": "Открыть рядом с вкладкой «Подготовка»",
        "btn_dock_tip": "Открывает эту инструкцию в панели рядом с 3D-видом на вкладке «Подготовка», чтобы видеть её при работе с окном калибровки. Перейдите на вкладку «Подготовка», чтобы её увидеть.",
        "docked": "Открыто рядом с 3D-видом на вкладке «Подготовка» и останется на виду, пока вы работаете с окном калибровки. Панель можно переместить или открепить.",
        "how_title": "Как выбрать лучшее значение",
        "purpose_temp": "Определяет температуру сопла, при которой материал хорошо плавится и слои прочно спекаются. Слишком холодно: слабые слои, провисающие мосты и недоэкструзия. Слишком горячо: паутина, подтекание, провисшие нависания и размытые детали; выше предела материала пластик разлагается, детали становятся хрупкими, а при печати выделяется больше испарений.",
        "purpose_mvs": "Измеряет, сколько пластика (mm³/s) хотэнд успевает расплавить при этой температуре. Orca ограничивает скорость печати этим значением, чтобы при быстрой печати не было недоэкструзии и слабых слоёв.",
        "purpose_pa": "Компенсирует давление, которое возникает в сопле при разгоне и торможении головки. Без настройки углы вздуваются, сразу после каждого угла появляются пробелы, а ширина линии меняется вместе со скоростью.",
        "purpose_flow": "Настраивает, сколько пластика выходит на самом деле по сравнению с расчётом Orca (диаметр и плотность отличаются у разных марок и катушек). При избытке верхняя поверхность шершавая, а детали больше нужного; при недостатке остаются щели между линиями и слабые стенки.",
        "purpose_retraction": "Определяет самый короткий откат, при котором нет паутины и подтекания во время холостых перемещений. Лишний откат замедляет печать и может вызвать засор; недостаточный оставляет нити между деталями.",
        "how_temp": "Каждый блок башни напечатан при своей температуре (снизу вверх она снижается на 5 °C). Выберите блок с чистыми мостами, непровисшими нависаниями, ровной поверхностью и без паутины. Если хороши несколько, берите средний. По желанию: попробуйте сломать башню руками; если она легко ломается на каком-то блоке, эта температура слишком низкая.",
        "how_mvs": "Штангенциркулем или линейкой измерьте расстояние от стола до высоты, где стенка начинает портиться: появляются щели, поверхность становится матовой или шершавой либо слои расходятся. Введите эту высоту; плагин рассчитает расход и вычтет 15% как запас.",
        "how_pa": "Рядом с каждым образцом напечатано его значение. Выберите образец с самым острым углом и самой ровной шириной линии: без утолщения на кончике и без пробела сразу после него. Смотрите при боковом свете. Если несколько выглядят одинаково, отметьте все: будет взято среднее.",
        "how_flow": "На каждом блоке напечатана его поправка. Выберите блок с самой гладкой верхней поверхностью, пользуясь подсказками рядом с блоками. Если в проходах несколько блоков одинаково хороши, отметьте все.",
        "read_light": "Боковой свет: поднесите деталь к лампе и наклоните её; скользящий свет покажет каждую линию.",
        "read_nail": "Проведите ногтем: на лучшем блоке он скользит без зацепов.",
        "read_gaps": "Щели или бороздки между линиями: материала мало.",
        "read_ridges": "Гребни или приподнятые края между линиями: материала много.",
        "read_transparent": "Похоже, ваш материал прозрачный: оценить поверхность труднее, и несколько блоков могут выглядеть одинаково — это нормально. Доверяйте ногтю больше, чем глазам.",
        "how_retraction": "Штангенциркулем или линейкой измерьте расстояние от стола до высоты, где паутина исчезает. Каждый миллиметр башни добавляет один шаг отката; плагин рассчитает длину. Если измерение попало точно на границу участков, поправьте значение в поле «Будет сохранено». Башня Orca не меняет скорость: меняйте её, только если уже знаете нужное значение.",
        "example_retraction": "Пример: при начале {start} mm и шаге {step} mm измерение {h} mm даёт {v} mm.",
        "example_mvs": "Пример: при начале {start} mm³/s и шаге {step} mm³/s измерение {h} mm даёт {v} mm³/s (с учётом запаса).",
        "limit_retraction": "Паутина тянется до самого верха: даже наибольшая длина её не убрала, значит, это не решение. Прежде чем увеличивать откат, просушите материал, снизьте температуру или проверьте, не подтекает ли сопло.",
        "limit_mvs": "В проверенном диапазоне сбоев не было: известно лишь, что максимум не меньше этого значения. При необходимости повторите с более высоким диапазоном.",
        "pass2_range": "Точный проход проверит от {lo} до {hi}: если, по-вашему, лучший поток за этими пределами, выберите другой блок.",
        "limit_mvs_low": "Сбой начался с самого основания: уже начало диапазона оказалось слишком большим. Проверьте подачу материала или повторите с меньшим началом; это значение ненадёжно.",
        "limit_retraction_edge": "Измерение не дальше 0.05 mm от границы участков: оно может относиться к любой из двух соседних длин. Внимательно осмотрите башню в этом месте и при необходимости поправьте значение в поле «Будет сохранено».",
        "limit_shrink": "Результат вышел за диапазон Orca (50–150%) и был ограничен: небольшая ошибка размера останется. Проверьте измерение или компенсацию XY.",
        "pa_adaptive": "У этого материала включён адаптивный PA: Orca использует свою модель и не учитывает постоянное значение, которое вы здесь калибруете. Отключите его в настройках материала, если хотите использовать это значение.",
        "menu_temp": "Температура",
        "menu_mvs": "Макс. объёмный расход",
        "menu_pa": "Коэффициент PA",
        "menu_flow": "Коэффициент потока",
        "menu_retraction": "Откат",
        "dlg_temp": "Калибровка температуры",
        "dlg_mvs": "Тест максимального объёмного расхода",
        "dlg_pa": "Калибровка Pressure Advance",
        "dlg_flow": "Калибровка коэффициента потока",
        "dlg_retraction": "Откат",
        "dlg_ok": "Ок",
        "d_filament_type": "Тип материала",
        "d_settings": "Настройки",
        "d_start_temp": "Начальная температура",
        "d_end_temp": "Конечная температура",
        "d_temp_step": "Шаг температуры",
        "d_autoscale": "Адаптация к соплу",
        "d_start_vol": "Начальный объёмный расход",
        "d_end_vol": "Конечный объёмный расход",
        "d_step": "Шаг",
        "d_extruder_type": "Тип подающего механизма",
        "d_method": "Метод",
        "d_start_pa": "Начальный коэффициент PA",
        "d_end_pa": "Конечный коэффициент PA",
        "d_pa_step": "Шаг коэффициента PA",
        "d_print_numbers": "Печатать значения коэффициентов",
        "d_top_pattern": "Шаблон поверхности",
        "pat_archimedeanchords": "Спираль Архимеда",
        "pat_monotonic": "Аккуратный зигзаг",
        "d_accels": "Ускорения",
        "d_speeds": "Скорости",
        "empty": "пусто",
        "empty_hint": "Пустые поля оставьте в Orca пустыми.",
        "d_test_type": "Вариант калибровки",
        "d_start_retr": "Начальная длина отката",
        "d_end_retr": "Конечная длина отката",
        "i_dialog": "Заполните окно «{dialog}» так:",
        "i_ok": "Нажмите «Ок»: Orca создаст новый проект с тестовой моделью.",
        "i_print": "Нарежьте и напечатайте тест.",
        "edit_hint": "Перед продолжением значения можно поправить.",
        "i_measure": "Осмотрите отпечаток и выберите результат ниже.",
        "selected": "выбрано",
        "checked": "включено",
        "name_temp": "Температура",
        "name_mvs": "Макс. расход",
        "name_pa": "Pressure Advance",
        "name_flow_yolo": "Коэффициент потока",
        "name_flow_pass1": "Коэффициент потока 1",
        "name_flow_pass2": "Коэффициент потока 2",
        "name_retraction": "Откат",
        "i_open": "В Orca откройте Калибровка → {menu}.",
        "range": "От {min} до {max}",
        "err_empty": "Введите число.",
        "err_pick": "Выберите значение.",
        "err_message": "Страница прислала данные не для этого шага. Ничего не изменено: попробуйте ещё раз.",
        "err_range": "Значение должно быть от {min} до {max}.",
        "confirm_reset": "Отменить калибровку? Уже применённые значения останутся в материале несохранёнными. Исходные можно восстановить.",
        "btn_cancel": "Отмена",
        "working": "Выполняется…",
        "choose_brand": "Марка:",
        "choose_filament": "Материал:",
        "choose_level": "Насколько подробно:",
        "filament_kind": "Определённый тип: {kind}",
        "level_quick": "Быстро (~2 печати): PA + поток",
        "level_standard": "Стандартно (~5-6): температура, макс. расход, PA, поток, откат",
        "level_thorough": "Тщательно (~7-8): стандартно, но поток в 2 прохода",
        "resume": "Есть незавершённый сеанс для {filament} (шаг {n} из {total}).",
        "btn_resume": "Продолжить",
        "btn_new": "Начать заново",
        "printed_title": "С каким значением вы печатали?",
        "printed_col": "Из калибровки",
        "printed_use_session": "Со значением из калибровки",
        "printed_use_current": "С текущим значением",
        "drift_title": "Сброшенные значения",
        "drift_title_start": "Изменённые настройки",
        "drift_start": "Эти настройки изменились в Orca с начала калибровки, и ни один тест их ещё не откалибровал. С какими значениями продолжить?",
        "drift_col_start": "В начале",
        "drift_use_start": "Вернуть начальные значения",
        "pa_again": "Этот тест повторяется намеренно: с прошлого раза коэффициент потока изменился с {was} на {now}, а Pressure Advance от него зависит.",
        "review_note": "Вы уже выполнили этот тест: вот что вы ввели. Просмотр ничего не меняет. Если что-то исправить, обновятся значения только этого теста, остальные тесты останутся как есть.",
        "btn_repeat": "Повторить с этого теста",
        "undone_note": "Вы уже выполнили эти тесты, но они были отменены. Результаты можно вернуть без повторной печати:",
        "btn_redo": "Вернуть мои результаты",
        "redone": "Восстановлено: {steps}.",
        "confirm_repeat": "Повторить с этого теста? Его значения и значения следующих тестов будут отменены, в том числе в материале.",
        "review_updated": "Исправлено — {step}: {values}.",
        "review_same": "Исправлено — {step}. Материал не меняется: в нём уже есть это значение или значение более позднего теста.",
        "target_title": "Это материал из калибровки?",
        "origin_title": "Какой принтер и какой вариант?",
        "origin_q": "Эта калибровка начата в более старой версии плагина, которая не сохраняла ни принтер, ни вариант экструдера. Сейчас активен «{now}». Ничего не записано. Если калибровка для «{now}», продолжайте; если нет, смените принтер или вариант в Orca.",
        "origin_yes": "Она для «{now}»: продолжить",
        "target_cancel": "Ничего не записывать",
        "reapply_q": "Эта калибровка сделана с «{origin}», а сейчас активен «{now}». Если применить её, в «{filament}» для «{now}» будет записано: {values}. Пока ничего не записано.",
        "reapply_q_old": "Эта калибровка из более старой версии, которая не сохраняла ни принтер, ни вариант. Если применить её, в «{filament}» для «{now}» будет записано: {values}. Пока ничего не записано.",
        "reapply_yes": "Применить к «{now}»",
        "err_history_missing": "Материала «{filament}» из этой калибровки больше нет в Orca. Ничего не изменено.",
        "err_history_changed": "С момента выбора эта калибровка изменилась или была удалена из истории. Ничего не изменено: выберите её ещё раз.",
        "target_q": "В Orca активен «{active}», а эта калибровка записывает в «{filament}». Ничего не записано. Если «{active}» — это только что сохранённая вами копия «{filament}», продолжайте с ней; если нет, выберите «{filament}» в Orca.",
        "target_yes": "Это моя копия: продолжить с «{active}»",
        "target_no": "Нет: я выберу «{filament}»",
        "err_other_origin": "С начала калибровки сменился принтер или вариант экструдера: сейчас это «{now}», а калибровка для «{origin}». Ничего не записано: вернитесь в Orca к «{origin}» и попробуйте ещё раз.",
        "drift_q_printed": "Усадка в вашем профиле изменилась с начала калибровки. Результат зависит от того, с каким значением напечатана деталь: выберите его.",
        "drift_q_printed_xy": "Компенсация X-Y в вашем профиле процесса изменилась после показа этого шага. Результат зависит от того, с каким значением напечатан куб: выберите его.",
        "drift_text": "Значений из предыдущих шагов нет в текущем профиле; вероятно, они были сброшены при создании теста (Orca спрашивает, оставить ли несохранённые изменения). С какими значениями продолжить?",
        "drift_col_current": "Сейчас в Orca",
        "drift_col_session": "Откалибровано",
        "drift_use_session": "Использовать откалиброванные",
        "drift_use_current": "Оставить текущие",
        "drift_kept": "Если оставить текущие значения, откалиброванные сохранятся и их можно будет применить в конце; они пропадут, только если начать новую калибровку с нуля.",
        "unused_title": "Откалиброванные значения, которые не используются",
        "use_calibrated": "Использовать откалиброванные",
        "btn_diag": "Скопировать диагностику",
        "diag_copied": "Диагностика скопирована. Вставьте её в своё сообщение; адресов принтеров и паролей в ней нет.",
        "diag_manual": "Не удалось скопировать автоматически. Выделите текст и скопируйте его (Ctrl+C):",
        "btn_ai": "Скопировать, чтобы спросить ИИ",
        "ai_edit": "Перед копированием проверьте или измените текст. В нём нет адресов принтеров, учётных записей и путей.",
        "ai_notes": "Что вы видите на своих отпечатках?",
        "url_copied": "Адрес скопирован.",
        "btn_copy": "Копировать",
        "ai_copied": "Скопировано. Вставьте текст в ИИ, которым пользуетесь (Claude, ChatGPT…), и расскажите, что видите на отпечатках.",
        "ai_intro": "Я калибрую материал в OrcaSlicer с помощью плагина Filament Calibrator. Ниже моё оборудование и каждый тест: напечатанный диапазон, мои показания, формула и результат. Результаты меня не устраивают: что может быть не так и что стоит попробовать?",
        "ai_intro_values": "Я калибрую материал в OrcaSlicer с помощью плагина Filament Calibrator. Ниже моё оборудование и значения материала. Результаты меня не устраивают: что может быть не так и что стоит попробовать?",
        "ai_no_tests": "В этой калибровке пока не записано ни одного теста.",
        "ai_old": "Эту калибровку сохранила более старая версия плагина: остались только итоговые значения, без тестов и показаний.",
        "ai_value": "Сохранённое значение",
        "ai_equipment": "Оборудование",
        "ai_equipment_now": "Текущее оборудование",
        "ai_origin": "Откалибровано на",
        "ai_origin_none": "Не сохранено: эту калибровку сохранила более старая версия плагина.",
        "ai_printer": "Принтер",
        "ai_nozzle": "Сопло",
        "ai_extruder": "Экструдер",
        "ai_bowden": "Bowden",
        "ai_direct": "Прямой (Direct)",
        "ai_filament": "Материал",
        "ai_setting": "Параметр",
        "ai_start": "В начале",
        "ai_now": "После тестов",
        "ai_live": "Текущие значения материала в Orca",
        "ai_tests": "Тесты по порядку",
        "ai_test": "Тест Orca",
        "ai_reading": "Мои показания",
        "ai_formula": "Формула",
        "ai_result": "Результат",
        "ai_saved": "Сохранено (изменено вручную)",
        "ai_guide": "Только показано для профиля процесса; не сохранено.",
        "ai_outer": "снаружи",
        "ai_measures": "модель → деталь",
        "approx": "приблизительно",
        "f_floor": "минимум для материала",
        "f_cap": "предел Orca: 50–150%",
        "f_section": "на {z} mm: участок от {z0} mm",
        "ai_picks": "отмеченные блоки",
        "ai_doubt_same": "почти как в проходе 1: среднее значение",
        "ai_doubt_unsure": "нет уверенности: среднее значение",
        "ai_verify": "Проверка PA после изменения потока",
        "ai_undone": "Исправленные или повторённые результаты",
        "ai_notices": "Значения, сброшенные Orca",
        "ai_drift_session": "Откалиброванные значения применены снова",
        "ai_drift_current": "Оставлены значения Orca",
        "ai_at_finish": "При сохранении",
        "btn_start": "Начать",
        "btn_next": "Далее",
        "btn_back": "Назад",
        "btn_launch": "Создать тест автоматически",
        "btn_finish": "Применить профиль",
        "step_of": "Шаг {n} из {total}",
        "keep_changes": "Если Orca сообщит «В некоторых профилях имеются изменения», нажмите «Не сохранять». Материал уже сохранён, поэтому сбросятся только настройки предыдущего теста.",
        "save_title": "Сохраните материал перед следующим тестом",
        "save_why": "При создании теста Orca спрашивает, что делать с несохранёнными изменениями. Если материал уже сохранён, результаты калибровки не пропадут.",
        "save_open": "На боковой панели наведите курсор на материал и нажмите значок карандаша («Изменить профиль»). Откроются настройки материала.",
        "save_click": "Вверху, рядом с названием материала, нажмите значок сохранения (дискету). Откроется окно «Сохранить профиль».",
        "save_name_new": "Этот материал входит в состав Orca, и перезаписать его нельзя, поэтому Orca просит имя. Удалите предложенное, введите {name} и нажмите «Ок».",
        "save_name_same": "Оставьте имя без изменений ({name}) и нажмите «Ок». Если Orca спросит, заменить ли профиль, согласитесь.",
        "btn_saved": "Материал сохранён",
        "save_ok": "Материал сохранён. Теперь можно создать следующий тест.",
        "save_not_yet": "В Orca у материала всё ещё есть несохранённые изменения. Выполните шаги выше и снова нажмите «Материал сохранён».",
        "save_lost": "Откалиброванные значения пропали (возможно, до сохранения нажали «Не сохранять»). Они применены снова: сохраните материал сейчас.",
        "auto_ready": "Тест создан и нарезан. Проверьте стол и запустите печать.",
        "auto_failed": "Не удалось создать тест автоматически; воспользуйтесь меню.",
        "applied": "{step} — применено: {values}",
        "will_save": "Будет сохранено:",
        "k_nozzle_temperature": "Температура сопла",
        "k_nozzle_temperature_initial_layer": "Температура сопла (первый слой)",
        "k_filament_max_volumetric_speed": "Предел объёмного расхода",
        "k_enable_pressure_advance": "Pressure Advance включён",
        "k_pressure_advance": "Коэффициент PA",
        "k_filament_flow_ratio": "Коэффициент потока",
        "k_filament_retraction_length": "Откат",
        "k_filament_retraction_speed": "Скорость отката",
        "printer_value": "значение принтера",
        "k_filament_cost": "Цена за кг",
        "k_default_filament_colour": "Цвет",
        "summary": "Итоги калибровки",
        "col_key": "Параметр",
        "col_old": "Было",
        "col_new": "Стало",
        "name_label": "Имя профиля",
        "basic_info": "Основные",
        "b_filament_type": "Тип",
        "b_filament_vendor": "Производитель",
        "b_filament_soluble": "Растворимый материал",
        "b_filament_is_support": "Материал поддержки",
        "b_filament_change_length": "Длина рэмминга",
        "b_default_filament_colour": "Цвет по умолчанию",
        "b_filament_diameter": "Диаметр",
        "b_filament_density": "Плотность",
        "b_filament_shrink": "Компенсация усадки (XY)",
        "b_filament_shrinkage_compensation_z": "Компенсация усадки (Z)",
        "b_filament_cost": "Стоимость",
        "b_temperature_vitrification": "Температура размягчения",
        "b_idle_temperature": "Температура в простое",
        "b_nozzle_temperature_range_low": "Рекомендуемая температура сопла (мин.)",
        "b_nozzle_temperature_range_high": "Рекомендуемая температура сопла (макс.)",
        "vendor_hint": "Выберите производителя или введите нового.",
        "basic_hint": "Сохраняется только то, что вы измените.",
        "pick": "Выбрать…",
        "clear": "Очистить",
        "save_manual": "Значения применены, но ещё не сохранены. В Orca в разделе «Материал» нажмите «Сохранить» и сохраните его как «{name}»; если до этого сменить материал или закрыть Orca, они пропадут.",
        "saved": "Профиль сохранён как {name}.",
        "error": "Ошибка: {msg}",
        "variant_unknown": "Не удалось определить, какой вариант экструдера использует принтер (разные сопла?). Измените профиль в Orca.",
        "suffix": "откалибровано",
        "ask_temp": "Температура лучшего блока (°C):",
        "ask_mvs": "Высота (mm), на которой поверхность портится или начинается сбой:",
        "ask_pa": "У каких образцов самые острые углы? Если несколько выглядят одинаково, отметьте все.",
        "ask_flow_yolo": "Поправка самого гладкого блока; если одинаковы два, берите меньшую:",
        "err_gap": "Отмечены блоки, которые не стоят рядом. Проверьте ещё раз: если два одинаковы, то и блоки между ними должны выглядеть так же.",
        "doubt_q": "В проходе 1 вы выбрали {base}, а не соседний блок с меньшим значением. Теперь вы выбрали {value}, а это близко к тому блоку. Они выглядели почти одинаково?",
        "btn_doubt_same": "Да, почти одинаково: взять {v} (среднее)",
        "btn_doubt_clear": "Нет, этот явно лучше: взять {v}",
        "btn_doubt_unsure": "Нет уверенности: взять {v}",
        "doubt_yolo": "Поскольку уверенности не было, взято среднее значение. Если отпечатки вас не устроят, позже запустите тест YOLO (уровень «Выборочно»), чтобы уточнить его.",
        "ask_flow_pass1": "Какие лучше на вид и на ощупь? Если разницы не видно, отметьте все одинаковые.",
        "ask_flow_pass2": "Какие лучше на вид и на ощупь? Если разницы не видно, отметьте все одинаковые.",
        "ask_retraction": "Высота (mm), с которой начинается первый участок без паутины:",
        "level_problem": "У меня проблема: исправить только то, что не получается",
        "level_benchy": "Проверка на Benchy: оценить профиль на известной модели",
        "benchy_title": "Проверка на Benchy",
        "benchy_get_title": "1. Возьмите Benchy",
        "benchy_get": "В Orca она уже есть: щёлкните правой кнопкой по пустому месту стола → Добавить тестовую модель → 3DBenchy.",
        "benchy_alt": "Если в меню её нет, скачайте, выполнив поиск по слову «Benchy»:",
        "benchy_print_title": "2. Напечатайте",
        "benchy_print": "На своём принтере, этим материалом и с обычным профилем процесса, не меняя скоростей. Если вы уже печатали Benchy с этим профилем, пропустите этот шаг.",
        "benchy_check_title": "3. Проверьте каждую часть",
        "benchy_ok_label": "Хорошо",
        "benchy_bad_label": "Плохо",
        "benchy_unsure_label": "Не знаю",
        "benchy_unsure_help": "«Не знаю» или отсутствие ответа считается как «хорошо».",
        "btn_benchy_done": "Показать результат",
        "benchy_result_title": "Результат Benchy",
        "benchy_all_ok": "Профиль готов: плохих частей нет.",
        "benchy_tests": "Тесты, которые это исправят: {steps}.",
        "benchy_no_tests": "Тесты материала здесь не помогут: следуйте советам.",
        "btn_benchy_calibrate": "Откалибровать это",
        "ai_intro_benchy": "Этим материалом напечатан 3DBenchy, и некоторые его части получились плохо. Что посоветуете настроить?",
        "ai_benchy": "Части Benchy, которые получились плохо",
        "benchy_chimney_name": "Труба",
        "benchy_chimney_look": "Есть ли между трубой и рубкой нити или волоски?",
        "benchy_chimney_ok": "Хорошо: промежуток чистый, нитей нет.",
        "benchy_chimney_fix": "Паутина: сопло подтекает при перемещении между частями. Исправляется температурой и откатом.",
        "benchy_hull_name": "Корпус (борта)",
        "benchy_hull_look": "Есть ли на бортах бороздки, щели или наплывы, шершавые ли они на ощупь?",
        "benchy_hull_ok": "Хорошо: стенки ровные и гладкие на ощупь.",
        "benchy_hull_fix": "Материала слишком мало или слишком много. Исправляется коэффициентом потока.",
        "benchy_corners_name": "Углы рубки и окон",
        "benchy_corners_look": "Углы вздуты или скруглены, есть ли следы сразу после каждого угла?",
        "benchy_corners_ok": "Хорошо: углы острые и прямые.",
        "benchy_corners_fix": "Давление в сопле не успевает за изменением скорости. Исправляется калибровкой Pressure Advance.",
        "benchy_layers_name": "Слои корпуса",
        "benchy_layers_look": "Сожмите корпус пальцами: есть ли трещины или расходящиеся слои?",
        "benchy_layers_ok": "Хорошо: слои не расходятся.",
        "benchy_layers_fix": "Слои плохо спекаются; обычно температура слишком низкая. Исправляется температурной башней.",
        "benchy_bridge_name": "Крыша рубки и нос",
        "benchy_bridge_look": "Свисают ли нити под крышей рубки (мост)? Загибается ли нос (нависание) вверх или провисает?",
        "benchy_bridge_ok": "Хорошо: крыша снизу ровная, нос чистый.",
        "benchy_bridge_fix": "Мосты и нависания зависят в основном от обдува детали, который плагин не калибрует: по возможности усильте его. Температура тоже влияет, и её тест проверяет.",
        "benchy_size_name": "Размеры",
        "benchy_size_look": "Штангенциркулем: длина 60 mm, ширина 31 mm, высота 48 mm. Какой-то размер отличается?",
        "benchy_size_ok": "Хорошо: все три совпадают; отклонение в несколько десятых — норма.",
        "benchy_size_fix": "Деталь получается больше или меньше. Исправляется усадкой материала.",
        "benchy_base_name": "Основание и первый слой",
        "benchy_base_look": "Расширяется ли основание («слоновья нога»), приподняты ли углы?",
        "benchy_base_ok": "Хорошо: основание ровное и держится на столе.",
        "benchy_base_fix": "Дело в столе и первом слое, а не в материале: проверьте высоту первого слоя (смещение Z), чистоту покрытия и адгезию. Плагин это не проверяет.",
        "choose_symptoms": "Что не так с вашими отпечатками? Можно выбрать несколько вариантов.",
        "sym_stringing": "Нити или подтекание между частями",
        "sym_extrusion": "Щели между линиями или шершавая верхняя поверхность (пере- или недоэкструзия)",
        "sym_corners": "Вздутые или скруглённые углы либо пробел сразу после каждого угла",
        "sym_fast": "Недоэкструзия только на быстрых участках",
        "sym_layers": "Слои расходятся или детали легко ломаются",
        "sym_size": "Деталь получается больше или меньше модели",
        "sym_sticks": "Деталь слишком крепко прилипает к покрытию PEI и плохо снимается",
        "sym_holes": "Отверстия слишком малы или детали не подходят друг к другу",
        "err_symptom": "Выберите хотя бы одну проблему.",
        "level_custom": "Выборочно: выбрать нужные тесты",
        "choose_tests": "Какие тесты запустить? Они пойдут в обычном порядке.",
        "custom_how": "Как измерять",
        "custom_yolo": "YOLO (1 тест)",
        "custom_flow": "2 прохода",
        "err_custom": "Выберите хотя бы один тест.",
        "name_shrink": "Размер детали",
        "purpose_shrink": "Некоторые материалы при остывании дают усадку, и детали выходят меньше (или больше) модели. С параметром материала «Компенсация усадки (XY)» Orca масштабирует деталь, чтобы это исправить.",
        "how_shrink": "Возьмите деталь с длинной прямой стороной: 50 mm или больше; чем длиннее, тем точнее поправка. Измерьте эту сторону штангенциркулем в нескольких местах и возьмите среднее. Если не совпадают только отверстия или первый слой, это не усадка: это настраивается в профиле процесса.",
        "i_measure_part": "Для этой поправки калибровочный тест не нужен: достаточно измерить деталь, уже напечатанную этим материалом.",
        "ask_expected": "Размер в модели (mm):",
        "ask_shrink": "Измеренный размер детали (mm):",
        "name_bed": "Температура стола",
        "purpose_bed": "На слишком горячем столе некоторые детали так прилипают к покрытию PEI, что их трудно снять или они при этом повреждаются. Небольшое снижение температуры стола для этого материала решает проблему без потери адгезии.",
        "how_bed": "Прежде чем снижать: дайте покрытию полностью остыть, а потом снимайте деталь; остывший PEI отпускает её сам. С PETG или TPU на гладком PEI снижения температуры недостаточно: они прилипают так, что могут вырвать куски PEI; нанесите слой клея-карандаша как разделитель или возьмите текстурное покрытие. Если первый слой раздавлен (сильно блестит или с гребнями), дело в смещении Z, а не в температуре. Выберите своё покрытие и снижайте по 5 °C за раз; температура первого слоя снизится на столько же.",
        "ask_bed": "Новая температура стола (°C):",
        "plate_legend": "Какое у вас покрытие?",
        "plate_smooth": "Гладкий PEI (Гладкое (высокотемп.))",
        "plate_textured": "Текстурный PEI (Текстурный лист с PEI)",
        "plate_current": "Текущая температура: {t} °C",
        "plate_unsupported": "Этот материал не поддерживает такое покрытие (его температура равна 0). Выберите другое.",
        "plate_at_floor": "Это уже минимум для данного материала: снижать дальше не стоит. Оставьте как есть и проверьте смещение Z (раздавленный первый слой) или используйте разделитель, например клей-карандаш.",
        "err_plate": "Выберите своё покрытие.",
        "name_xy": "Отверстия и контуры",
        "purpose_xy": "Даже при верном общем размере отверстия обычно выходят меньше, а контуры чуть больше, и детали не подходят друг к другу. В Orca это исправляют параметры расширения пустот и контура в профиле процесса: этот шаг рассчитает значения и подскажет, куда их ввести; профили он не меняет.",
        "how_xy": "Сделайте деталь прямо в Orca, скачивать ничего не нужно: щёлкните правой кнопкой по пустому месту стола → Добавить фигуру → Куб и задайте размер 20 × 20 × 5 mm. Затем щёлкните правой кнопкой по кубу → Добавить вырез → Цилиндр, 10 × 10 mm и выше 5 mm, по центру, чтобы он проходил куб насквозь. Нарежьте с обычным профилем и напечатайте. Штангенциркулем измерьте наружную ширину по X и по Y и возьмите среднее; отверстие измерьте в двух направлениях и тоже возьмите среднее.",
        "ask_xy": "Измеренный диаметр отверстия (в модели 10 mm):",
        "xy_outer_x": "Измеренная наружная ширина по X (в модели 20 mm):",
        "xy_outer_y": "Измеренная наружная ширина по Y (в модели 20 mm):",
        "limit_xy_axes": "X и Y отличаются больше чем на 0.1 mm: берётся среднее, но один параметр не исправит обе оси. Прежде чем вводить компенсацию, проверьте натяжение ремней или перпендикулярность осей принтера.",
        "xy_current": "Текущие значения в вашем профиле процесса: контуры {contour} mm, отверстия {hole} mm. В результате они уже учтены.",
        "xy_result": "Значения для вашего профиля процесса (не сохранены)",
        "xy_where": "Введите их на вкладке «Настройки» → «Вид» → «Точность» → «Расширение контура слоя» и «Расширение пустот в слое», затем сохраните профиль процесса.",
        "guide_title": "Значения для вашего профиля процесса",
        "xy_not_saved": "Мастер не меняет профиль процесса; восстановление его тоже не затрагивает.",
        "err_ratio": "Размеры отличаются больше чем на 20%; проверьте их.",
        "k_filament_shrink": "Компенсация усадки (XY)",
        "k_hot_plate_temp": "Стол, гладкий PEI",
        "k_hot_plate_temp_initial_layer": "Стол, гладкий PEI (первый слой)",
        "k_textured_plate_temp": "Стол, текстурный PEI",
        "k_textured_plate_temp_initial_layer": "Стол, текстурный PEI (первый слой)",
        "k_xy_contour_compensation": "Расширение контура слоя",
        "k_xy_hole_compensation": "Расширение пустот в слое",
        "btn_keep": "Завершить без восстановления",
        "btn_restore": "Восстановить исходные значения",
        "restored": "Исходные значения восстановлены: {values}",
        "restore_missing": "Нет исходного значения, поэтому восстановить не удалось: {keys}. Проверьте их в профиле.",
        "history": "Прошлые калибровки",
        "btn_reapply": "Применить снова",
    },
    "zh": {
        "title": "耗材丝校准",
        "purpose_title": "这一步解决什么问题",
        "show_tips": "显示提示",
        "btn_dock": "在“准备”旁打开",
        "btn_dock_tip": "在“准备”标签页的 3D 视图旁打开一个面板显示这些说明，使用校准对话框时也能看到。请切换到“准备”查看。",
        "docked": "已在“准备”的 3D 视图旁打开，使用校准对话框时会一直可见。可以移动面板或让它浮动。",
        "how_title": "如何选出最佳值",
        "purpose_temp": "找出让这种耗材丝充分熔化、层间粘合良好的喷嘴温度。温度过低：层间强度差、桥接下垂、挤出不足。温度过高：拉丝、漏料、悬垂下塌、细节模糊；超过材料极限时塑料会降解，零件变脆，挤出时产生更多烟气。",
        "purpose_mvs": "测量热端在此温度下能熔化多少塑料（mm³/s）。Orca 会按这个值限制打印速度，避免高速打印时挤出不足或层间强度差。",
        "purpose_pa": "补偿打印头加速和减速时喷嘴内积聚的压力。未校准时，拐角会鼓起，拐角之后会出现缺口，线宽也会随速度变化。",
        "purpose_flow": "调整实际挤出的塑料量，使其与 Orca 的计算一致（不同品牌、不同料盘的直径和密度有差异）。流量过大，顶面粗糙、零件偏大；流量过小，线条之间有缝隙、墙体强度差。",
        "purpose_retraction": "找出能在空驶时消除拉丝和漏料的最短回抽。回抽过长会拖慢打印并可能造成堵塞；过短则会在零件之间留下拉丝。",
        "how_temp": "温度塔的每一块使用一个温度打印（越往上越低，每块降低 5 °C）。请选择桥接干净、悬垂不下塌、表面均匀且没有拉丝的一块。如果有几块都不错，选中间的一块。可选：试着用手掰断温度塔；如果在某一块很容易断开，说明该温度过低。",
        "how_mvs": "用卡尺或直尺，从热床量到墙体开始出现缺陷的高度：出现缝隙、表面变得暗淡或粗糙，或者层间开裂。输入该高度；插件会算出流量，并减去 15% 作为安全余量。",
        "how_pa": "每个图案旁都印有对应的值。请选择拐角尖端最锐利、线宽最均匀的图案：尖端没有鼓包，之后也没有缺口。请在侧光下观察。如果有几个看起来一样，全部勾选：将使用它们的平均值。",
        "how_flow": "每一块上都印有它的修正值。请参考各块旁的说明，选择顶面最光滑的一块。在两遍测试中，如果有几块难分高下，全部勾选。",
        "read_light": "侧面打光：把零件放在灯旁并倾斜，侧光能照出每一条线。",
        "read_nail": "用指甲划过表面：最好的一块划过时没有起伏。",
        "read_gaps": "线条之间有缝隙或凹槽：材料太少。",
        "read_ridges": "线条之间有棱或凸起的边：材料太多。",
        "read_transparent": "您的耗材丝看起来是透明的：表面更难判断，几块难分高下也很正常。请更相信指甲的触感，而不是眼睛。",
        "how_retraction": "用卡尺或直尺，从热床量到不再出现拉丝的高度。塔每升高 1 毫米，回抽就增加一个步长；插件会算出长度。如果测量值正好落在分段交界处，请在“将保存”下调整该值。Orca 的回抽塔不改变速度：只有在已知该用什么值时才修改速度。",
        "example_retraction": "示例：起始 {start} mm、步长 {step} mm 时，测得 {h} mm，将保存 {v} mm。",
        "example_mvs": "示例：起始 {start} mm³/s、步长 {step} mm³/s 时，测得 {h} mm，将保存 {v} mm³/s（已含余量）。",
        "limit_retraction": "拉丝一直延续到顶部：最长的回抽也没能消除，所以加长回抽不是解决办法。在加长之前，请先烘干耗材丝、降低温度，或检查喷嘴是否漏料。",
        "limit_mvs": "打印机在测试范围内没有出现缺陷：只能确定最大值不低于此值。如有需要，请用更高的范围重做。",
        "pass2_range": "精细测试的范围是 {lo} 到 {hi}：如果您认为最佳流量不在其中，请选择另一块。",
        "limit_mvs_low": "从底部就出现了缺陷：范围的起始值已经过高。请检查耗材丝进料，或降低起始值重做；这个值不可靠。",
        "limit_retraction_edge": "测量值距分段交界处不超过 0.05 mm：它可能属于相邻两个长度中的任何一个。请仔细查看塔的该处，必要时在“将保存”下修正。",
        "limit_shrink": "结果超出了 Orca 的范围（50–150%），已被限制：零件仍会有一些误差。请检查测量值或 XY 补偿。",
        "pa_adaptive": "此耗材丝启用了自适应 Pressure Advance：Orca 使用其模型，会忽略您在这里校准的固定值。如果想使用这个值，请在耗材丝设置中关闭它。",
        "menu_temp": "温度",
        "menu_mvs": "最大体积流量",
        "menu_pa": "Pressure Advance",
        "menu_flow": "流量比例",
        "menu_retraction": "回抽",
        "dlg_temp": "温度校准",
        "dlg_mvs": "最大体积流量测试",
        "dlg_pa": "PA 校准",
        "dlg_flow": "流量比例校准",
        "dlg_retraction": "回抽",
        "dlg_ok": "确认",
        "d_filament_type": "耗材丝类型",
        "d_settings": "设置",
        "d_start_temp": "起始温度",
        "d_end_temp": "结束温度",
        "d_temp_step": "温度步长",
        "d_autoscale": "根据喷嘴自动缩放",
        "d_start_vol": "起始体积流量",
        "d_end_vol": "结束体积流量",
        "d_step": "步骤",
        "d_extruder_type": "挤出机类型",
        "d_method": "方法",
        "d_start_pa": "起始PA值",
        "d_end_pa": "结束PA值",
        "d_pa_step": "PA步长",
        "d_print_numbers": "打印数字",
        "d_top_pattern": "顶面图案",
        "pat_archimedeanchords": "阿基米德和弦",
        "pat_monotonic": "单调",
        "d_accels": "加速度",
        "d_speeds": "速度",
        "empty": "空",
        "empty_hint": "空白的字段在 Orca 中也请留空。",
        "d_test_type": "校准测试类型",
        "d_start_retr": "起始回抽长度",
        "d_end_retr": "结束回抽长度",
        "i_dialog": "请这样设置“{dialog}”对话框：",
        "i_ok": "点击“确认”：Orca 会新建一个包含测试件的项目。",
        "i_print": "切片并打印测试件。",
        "edit_hint": "继续之前可以调整这些值。",
        "i_measure": "检查打印件，并在下方选择结果。",
        "selected": "已选择",
        "checked": "已勾选",
        "name_temp": "温度",
        "name_mvs": "最大流量",
        "name_pa": "Pressure Advance",
        "name_flow_yolo": "流量比例",
        "name_flow_pass1": "流量比例 1",
        "name_flow_pass2": "流量比例 2",
        "name_retraction": "回抽",
        "i_open": "在 Orca 中打开 校准 → {menu}。",
        "range": "{min} 到 {max} 之间",
        "err_empty": "请输入数字。",
        "err_pick": "请选择一个值。",
        "err_message": "页面发送的数据不属于这一步。未做任何更改：请重试。",
        "err_range": "必须在 {min} 到 {max} 之间。",
        "confirm_reset": "取消校准？已应用的值会留在耗材丝中，但未保存。您可以恢复原来的值。",
        "btn_cancel": "取消",
        "working": "正在处理…",
        "choose_brand": "品牌：",
        "choose_filament": "耗材丝：",
        "choose_level": "校准程度：",
        "filament_kind": "检测到的类型：{kind}",
        "level_quick": "快速（约 2 次打印）：PA + 流量",
        "level_standard": "标准（约 5-6 次）：温度、最大流量、PA、流量、回抽",
        "level_thorough": "全面（约 7-8 次）：标准测试，流量分两遍",
        "resume": "{filament} 有一个未完成的校准（第 {n} 步，共 {total} 步）。",
        "btn_resume": "继续",
        "btn_new": "重新开始",
        "printed_title": "您打印时用的是哪个值？",
        "printed_col": "校准时的值",
        "printed_use_session": "用校准时的值",
        "printed_use_current": "用当前值",
        "drift_title": "被放弃的值",
        "drift_title_start": "已更改的设置",
        "drift_start": "校准开始后，这些设置在 Orca 中发生了变化，而且还没有任何测试校准过它们。您想用哪些值继续？",
        "drift_col_start": "开始时",
        "drift_use_start": "恢复开始时的值",
        "pa_again": "这项测试是有意重复的：自上次测试以来，流量比例从 {was} 变为 {now}，而 Pressure Advance 取决于流量比例。",
        "review_note": "您已经做过这项测试：这是您当时输入的内容。查看不会更改任何内容。如果您更正了某项，只会更新这项测试的值，其他测试保持不变。",
        "btn_repeat": "从这项测试重新开始",
        "undone_note": "您已经做过这些测试，但它们被撤销了。无需重新打印即可恢复结果：",
        "btn_redo": "恢复我的结果",
        "redone": "已恢复：{steps}。",
        "confirm_repeat": "从这项测试重新开始？这项测试及其后测试的值都会被撤销，耗材丝中的值也会撤销。",
        "review_updated": "已更正{step}：{values}。",
        "review_same": "已更正{step}。耗材丝没有变化：它已经是这个值，或者是后面某项测试的值。",
        "target_title": "这是校准所用的耗材丝吗？",
        "origin_title": "哪台打印机、哪种类型？",
        "origin_q": "此校准由旧版插件开始，旧版没有保存打印机和挤出机类型。当前启用的是“{now}”。尚未写入任何内容。如果校准是针对“{now}”的，请继续；否则请在 Orca 中更换打印机或挤出机类型。",
        "origin_yes": "是针对“{now}”的：继续",
        "target_cancel": "不写入任何内容",
        "reapply_q": "此校准是用“{origin}”完成的，而当前启用的是“{now}”。如果应用，将为“{now}”向“{filament}”写入：{values}。目前尚未写入任何内容。",
        "reapply_q_old": "此校准来自旧版插件，旧版没有保存打印机和挤出机类型。如果应用，将为“{now}”向“{filament}”写入：{values}。目前尚未写入任何内容。",
        "reapply_yes": "应用到“{now}”",
        "err_history_missing": "该校准的耗材丝“{filament}”已不在 Orca 中。未做任何更改。",
        "err_history_changed": "在您选择之后，该校准已更改或已从历史记录中删除。未做任何更改：请重新选择。",
        "target_q": "Orca 当前启用的是“{active}”，但此校准写入的是“{filament}”。尚未写入任何内容。如果“{active}”是您刚保存的“{filament}”的副本，请用它继续；否则请在 Orca 中选择“{filament}”。",
        "target_yes": "这是我的副本：用“{active}”继续",
        "target_no": "不是：我会选择“{filament}”",
        "err_other_origin": "校准开始后，打印机或挤出机类型已更改：现在是“{now}”，而校准针对的是“{origin}”。尚未写入任何内容：请在 Orca 中切换回“{origin}”后重试。",
        "drift_q_printed": "开始校准后，配置中的收缩率已更改。结果取决于零件打印时使用的是哪个值：请选择那个值。",
        "drift_q_printed_xy": "显示这一步之后，工艺配置中的 X-Y 补偿已更改。结果取决于立方体打印时使用的是哪个值：请选择那个值。",
        "drift_text": "之前步骤的值不在当前配置中；很可能是在创建测试时被放弃了（Orca 会询问是否保留未保存的更改）。您想用哪些值继续？",
        "drift_col_current": "Orca 当前值",
        "drift_col_session": "校准值",
        "drift_use_session": "使用校准值",
        "drift_use_current": "保留当前值",
        "drift_kept": "如果保留当前值，校准值仍会保存，最后可以再应用；只有从头开始新的校准时才会丢失。",
        "unused_title": "未使用的校准值",
        "use_calibrated": "使用校准值",
        "btn_diag": "复制诊断信息",
        "diag_copied": "诊断信息已复制。请粘贴到您的问题报告中；其中不包含打印机地址和登录凭据。",
        "diag_manual": "无法自动复制。请选中文本并复制（Ctrl+C）：",
        "btn_ai": "复制内容以向 AI 求助",
        "ai_edit": "复制前请检查或修改文本。其中不包含打印机地址、账户和路径。",
        "ai_notes": "您在打印件上看到了什么？",
        "url_copied": "地址已复制。",
        "btn_copy": "复制",
        "ai_copied": "已复制。请粘贴到您使用的 AI（Claude、ChatGPT…），并告诉它您在打印件上看到了什么。",
        "ai_intro": "我正在 OrcaSlicer 中用 Filament Calibrator 插件校准耗材丝。下面是我的设备和每项测试，包括打印的范围、我的读数、公式和结果。我对结果不满意：可能是哪里出了问题？你会建议尝试什么？",
        "ai_intro_values": "我正在 OrcaSlicer 中用 Filament Calibrator 插件校准耗材丝。下面是我的设备和耗材丝的参数值。我对结果不满意：可能是哪里出了问题？你会建议尝试什么？",
        "ai_no_tests": "这次校准还没有记录任何测试。",
        "ai_old": "此校准由旧版插件保存：只有最终值，没有测试和读数。",
        "ai_value": "保存的值",
        "ai_equipment": "设备",
        "ai_equipment_now": "当前设备",
        "ai_origin": "校准所用设备",
        "ai_origin_none": "未保存：此校准由旧版插件保存。",
        "ai_printer": "打印机",
        "ai_nozzle": "喷嘴",
        "ai_extruder": "挤出机",
        "ai_bowden": "远程挤出机",
        "ai_direct": "近程挤出机",
        "ai_filament": "耗材丝",
        "ai_setting": "设置",
        "ai_start": "开始时",
        "ai_now": "测试后",
        "ai_live": "Orca 中耗材丝的当前值",
        "ai_tests": "测试（按顺序）",
        "ai_test": "Orca 测试",
        "ai_reading": "我的读数",
        "ai_formula": "公式",
        "ai_result": "结果",
        "ai_saved": "已保存（手动修改）",
        "ai_guide": "仅供工艺配置参考；未保存。",
        "ai_outer": "外部",
        "ai_measures": "模型 → 零件",
        "approx": "近似值",
        "f_floor": "材料最低值",
        "f_cap": "Orca 的限制：50–150%",
        "f_section": "在 {z} mm 处：从 {z0} mm 开始的分段",
        "ai_picks": "勾选的块",
        "ai_doubt_same": "与第 1 遍几乎相同：取中间值",
        "ai_doubt_unsure": "不确定：取中间值",
        "ai_verify": "更改流量后复查 PA",
        "ai_undone": "已更正或重做的读数",
        "ai_notices": "被 Orca 放弃的值",
        "ai_drift_session": "我重新应用了校准值",
        "ai_drift_current": "我保留了 Orca 的值",
        "ai_at_finish": "保存时",
        "btn_start": "开始",
        "btn_next": "下一步",
        "btn_back": "返回",
        "btn_launch": "自动生成测试",
        "btn_finish": "应用配置",
        "step_of": "第 {n} 步，共 {total} 步",
        "keep_changes": "如果 Orca 提示“预设已被修改”，请点击“放弃”。您的耗材丝已经保存，这样只会清除上一项测试的设置。",
        "save_title": "进行下一项测试前请保存耗材丝",
        "save_why": "创建测试时，Orca 会询问如何处理未保存的更改。如果耗材丝已经保存，校准结果就不会丢失。",
        "save_open": "在侧边栏中，将鼠标移到耗材丝上，点击铅笔图标（“点击编辑预设”）。耗材丝设置随即打开。",
        "save_click": "在顶部耗材丝名称旁，点击保存图标（软盘）。“保存预设”窗口随即打开。",
        "save_name_new": "此耗材丝是 Orca 自带的，无法覆盖，因此 Orca 会要求输入名称。请删除建议的名称，输入 {name}，然后点击“确认”。",
        "save_name_same": "名称保持不变（{name}），点击“确认”。如果 Orca 询问是否替换，请选择“是”。",
        "btn_saved": "我已保存",
        "save_ok": "耗材丝已保存。现在可以创建下一项测试。",
        "save_not_yet": "Orca 中的耗材丝仍有未保存的更改。请按上面的步骤操作，然后再次点击“我已保存”。",
        "save_lost": "校准值曾经丢失（可能在保存前点击了“放弃”）。已重新应用：请现在保存耗材丝。",
        "auto_ready": "测试已生成并切片。请检查打印板，然后开始打印。",
        "auto_failed": "无法自动生成；请使用菜单。",
        "applied": "已应用{step}：{values}",
        "will_save": "将保存：",
        "k_nozzle_temperature": "喷嘴温度",
        "k_nozzle_temperature_initial_layer": "首层喷嘴温度",
        "k_filament_max_volumetric_speed": "最大体积流量",
        "k_enable_pressure_advance": "启用 Pressure Advance",
        "k_pressure_advance": "Pressure Advance",
        "k_filament_flow_ratio": "流量比例",
        "k_filament_retraction_length": "回抽",
        "k_filament_retraction_speed": "回抽速度",
        "printer_value": "打印机的值",
        "k_filament_cost": "每千克价格",
        "k_default_filament_colour": "颜色",
        "summary": "校准摘要",
        "col_key": "设置",
        "col_old": "之前",
        "col_new": "现在",
        "name_label": "配置名称",
        "basic_info": "基础信息",
        "b_filament_type": "类型",
        "b_filament_vendor": "供应商",
        "b_filament_soluble": "可溶性材料",
        "b_filament_is_support": "支撑材料",
        "b_filament_change_length": "耗材丝尖端成型长度",
        "b_default_filament_colour": "默认颜色",
        "b_filament_diameter": "直径",
        "b_filament_density": "密度",
        "b_filament_shrink": "收缩率（XY）",
        "b_filament_shrinkage_compensation_z": "收缩率（Z）",
        "b_filament_cost": "价格",
        "b_temperature_vitrification": "软化温度",
        "b_idle_temperature": "待机温度",
        "b_nozzle_temperature_range_low": "推荐喷嘴温度（最低）",
        "b_nozzle_temperature_range_high": "推荐喷嘴温度（最高）",
        "vendor_hint": "选择供应商或输入新的供应商。",
        "basic_hint": "只保存您修改的内容。",
        "pick": "选择…",
        "clear": "清除",
        "save_manual": "值已应用，但尚未保存。请在 Orca 的耗材丝部分点击“保存”，并保存为“{name}”；如果在此之前更换耗材丝或关闭 Orca，这些值将丢失。",
        "saved": "配置已保存为 {name}。",
        "error": "错误：{msg}",
        "variant_unknown": "无法确定打印机使用的挤出机类型（喷嘴不同？）。请在 Orca 中编辑预设。",
        "suffix": "已校准",
        "ask_temp": "最佳块的温度（°C）：",
        "ask_mvs": "表面变差或出现缺陷的高度（mm）：",
        "ask_pa": "哪些图案的拐角最锐利？如果有几个看起来一样，请全部勾选。",
        "ask_flow_yolo": "最光滑一块的修正值；如果有两块难分高下，取较小的：",
        "err_gap": "您勾选的块并不相邻。请再检查一遍：如果两块难分高下，它们之间的块看起来也应该一样。",
        "doubt_q": "第 1 遍您选择了 {base}，而不是旁边较低的一块。现在您选择了 {value}，与那一块很接近。它们当时看起来几乎一样吗？",
        "btn_doubt_same": "是，几乎一样：使用 {v}（中间值）",
        "btn_doubt_clear": "不，这一块明显更好：使用 {v}",
        "btn_doubt_unsure": "我不确定：使用 {v}",
        "doubt_yolo": "由于您不确定，使用了中间值。如果对打印效果不满意，以后可以运行 YOLO 测试（“自定义”级别）进行微调。",
        "ask_flow_pass1": "哪些看起来和摸起来最好？如果看不出区别，请勾选所有难分高下的。",
        "ask_flow_pass2": "哪些看起来和摸起来最好？如果看不出区别，请勾选所有难分高下的。",
        "ask_retraction": "第一个没有拉丝的分段的起始高度（mm）：",
        "level_problem": "我遇到了问题：只解决有问题的地方",
        "level_benchy": "用 Benchy 检查：用熟悉的模型检验配置",
        "benchy_title": "用 Benchy 检查",
        "benchy_get_title": "1. 获取 Benchy",
        "benchy_get": "Orca 已自带：右键点击打印板的空白处 → 添加实用模型 → 3DBenchy。",
        "benchy_alt": "如果菜单中没有，请下载并搜索“Benchy”：",
        "benchy_print_title": "2. 打印",
        "benchy_print": "使用您的打印机、这种耗材丝和常用工艺，不要更改速度。如果已经用此配置打印过 Benchy，请跳过这一步。",
        "benchy_check_title": "3. 检查每个部位",
        "benchy_ok_label": "良好",
        "benchy_bad_label": "不好",
        "benchy_unsure_label": "不确定",
        "benchy_unsure_help": "选择“不确定”或不回答都视为良好。",
        "btn_benchy_done": "查看结果",
        "benchy_result_title": "Benchy 结果",
        "benchy_all_ok": "您的配置已经就绪：没有不好的部位。",
        "benchy_tests": "可以解决问题的测试：{steps}。",
        "benchy_no_tests": "这些问题都无法通过耗材丝测试解决：请按建议处理。",
        "btn_benchy_calibrate": "校准这些项目",
        "ai_intro_benchy": "我用这种耗材丝打印了一个 3DBenchy，有些部位效果不好。你建议调整什么？",
        "ai_benchy": "Benchy 效果不好的部位",
        "benchy_chimney_name": "烟囱",
        "benchy_chimney_look": "烟囱和船舱之间有拉丝或细毛吗？",
        "benchy_chimney_ok": "良好：间隙干净，没有拉丝。",
        "benchy_chimney_fix": "拉丝：喷嘴在部位之间移动时漏料。通过温度和回抽解决。",
        "benchy_hull_name": "船体（侧面）",
        "benchy_hull_look": "侧面有凹槽、缝隙或疙瘩，或者摸起来粗糙吗？",
        "benchy_hull_ok": "良好：墙体均匀，摸起来光滑。",
        "benchy_hull_fix": "材料太少或太多。通过流量比例解决。",
        "benchy_corners_name": "船舱和窗户的拐角",
        "benchy_corners_look": "拐角鼓起或变圆了吗？拐角之后有痕迹吗？",
        "benchy_corners_ok": "良好：拐角锐利、方正。",
        "benchy_corners_fix": "喷嘴压力跟不上速度变化。通过 Pressure Advance 解决。",
        "benchy_layers_name": "船体的层",
        "benchy_layers_look": "用手指捏一捏船体：有裂缝或层间分离吗？",
        "benchy_layers_ok": "良好：各层没有分离。",
        "benchy_layers_fix": "层间粘合不好；通常是温度过低。通过温度塔解决。",
        "benchy_bridge_name": "船舱顶和船头",
        "benchy_bridge_look": "船舱顶下方（桥接）有垂下的丝吗？船头（悬垂）翘起或下塌了吗？",
        "benchy_bridge_ok": "良好：舱顶底面平整，船头干净。",
        "benchy_bridge_fix": "桥接和悬垂主要取决于零件冷却风扇，插件不校准它：如果可以，请调高风扇。温度也有影响，这一项会进行测试。",
        "benchy_size_name": "尺寸",
        "benchy_size_look": "用卡尺测量：长 60 mm、宽 31 mm、高 48 mm。有哪一项不符吗？",
        "benchy_size_ok": "良好：三项都符合；相差零点几毫米属于正常。",
        "benchy_size_fix": "零件偏大或偏小。通过耗材丝的收缩率解决。",
        "benchy_base_name": "底部和首层",
        "benchy_base_look": "底部向外扩张（象脚）或边角翘起了吗？",
        "benchy_base_ok": "良好：底部平直，牢牢粘在热床上。",
        "benchy_base_fix": "这是热床和首层的问题，与耗材丝无关：请检查首层高度（Z 偏移）、打印板清洁度和附着力。插件不测试这一项。",
        "choose_symptoms": "您的打印件有什么问题？可以多选。",
        "sym_stringing": "部件之间有拉丝或漏料",
        "sym_extrusion": "线条之间有缝隙或顶面粗糙（挤出过多或不足）",
        "sym_corners": "拐角鼓起或变圆，或者拐角之后有缺口",
        "sym_fast": "仅在高速区域挤出不足",
        "sym_layers": "层间开裂或零件容易折断",
        "sym_size": "零件比模型大或小",
        "sym_sticks": "零件在 PEI 板上粘得太牢，很难取下",
        "sym_holes": "孔太小或零件无法装配",
        "err_symptom": "请至少选择一个问题。",
        "level_custom": "自定义：选择要运行的测试",
        "choose_tests": "您想运行哪些测试？它们会按通常的顺序进行。",
        "custom_how": "测量方式",
        "custom_yolo": "YOLO（1 项测试）",
        "custom_flow": "两遍测试",
        "err_custom": "请至少选择一项测试。",
        "name_shrink": "零件尺寸",
        "purpose_shrink": "有些材料冷却时会收缩，因此零件会比模型小（或大）。Orca 会根据耗材丝的“收缩率（XY）”缩放零件来补偿。",
        "how_shrink": "请使用有一条长直边的零件：50 mm 或以上；越长，修正越准确。用卡尺在多个位置测量这条边，取平均值。如果只有孔或首层不准，那就不是收缩：请在工艺配置中调整。",
        "i_measure_part": "这项修正不需要校准测试：测量一个已经用这种耗材丝打印的零件即可。",
        "ask_expected": "模型中的尺寸（mm）：",
        "ask_shrink": "零件的实测尺寸（mm）：",
        "name_bed": "热床温度",
        "purpose_bed": "热床过热时，有些零件会牢牢粘在 PEI 板上，很难取下，或者取下时会损坏。稍微降低这种耗材丝的热床温度即可解决，而不会失去附着力。",
        "how_bed": "降低之前：先让打印板完全冷却，再取下零件；PEI 冷却后会自行松开。在光滑 PEI 上打印 PETG 或 TPU 时，仅降低温度是不够的：它们粘得太牢，可能会撕下 PEI；请涂一层固体胶作为隔离层，或使用纹理板。如果首层被压扁（非常光亮或有棱），问题在于 Z 偏移，而不是温度。请选择您使用的打印板，每次降低 5 °C；首层温度会降低同样的幅度。",
        "ask_bed": "新的热床温度（°C）：",
        "plate_legend": "您使用哪种打印板？",
        "plate_smooth": "光滑 PEI（光滑高温打印热床）",
        "plate_textured": "纹理 PEI（纹理PEI热床）",
        "plate_current": "当前温度：{t} °C",
        "plate_unsupported": "此耗材丝不支持该打印板（其温度为 0）。请选择另一种。",
        "plate_at_floor": "已经是这种材料的最低值：不建议继续降低。请保持不变，并检查 Z 偏移（首层被压扁），或使用固体胶等隔离剂。",
        "err_plate": "请选择您使用的打印板。",
        "name_xy": "孔和轮廓",
        "purpose_xy": "即使整体尺寸正确，孔往往也会偏小，轮廓略微偏大，导致零件无法装配。Orca 通过工艺配置中的 X-Y 孔洞和外轮廓尺寸补偿来解决：这一步会算出数值并告诉您在哪里输入；它不会更改任何配置。",
        "how_xy": "直接在 Orca 中制作零件，无需下载：右键点击打印板的空白处 → 添加标准模型 → 立方体，尺寸设为 20 × 20 × 5 mm。然后右键点击立方体 → 添加负零件 → 圆柱体，10 × 10 mm，高度大于 5 mm，居中并贯穿立方体。用常用配置切片并打印。用卡尺测量 X 和 Y 方向的外部宽度并取平均值；在两个方向上测量孔并取平均值。",
        "ask_xy": "实测孔径（模型：10 mm）：",
        "xy_outer_x": "X 方向实测外部宽度（模型：20 mm）：",
        "xy_outer_y": "Y 方向实测外部宽度（模型：20 mm）：",
        "limit_xy_axes": "X 和 Y 相差超过 0.1 mm：将使用平均值，但一个设置无法同时修正两个轴。补偿之前，请检查皮带张力或打印机的垂直度。",
        "xy_current": "工艺配置中的当前值：轮廓 {contour} mm，孔 {hole} mm。结果中已经计入。",
        "xy_result": "用于工艺配置的值（未保存）",
        "xy_where": "请在 工艺 标签页 → 质量 → 精度 → “X-Y 外轮廓尺寸补偿”和“X-Y 孔洞尺寸补偿”中输入，然后保存工艺配置。",
        "guide_title": "用于工艺配置的值",
        "xy_not_saved": "向导不会更改工艺配置；恢复原值时也不会改动它。",
        "err_ratio": "两个尺寸相差超过 20%；请检查。",
        "k_filament_shrink": "收缩率（XY）",
        "k_hot_plate_temp": "光滑 PEI 热床",
        "k_hot_plate_temp_initial_layer": "光滑 PEI 热床（首层）",
        "k_textured_plate_temp": "纹理 PEI 热床",
        "k_textured_plate_temp_initial_layer": "纹理 PEI 热床（首层）",
        "k_xy_contour_compensation": "X-Y 外轮廓尺寸补偿",
        "k_xy_hole_compensation": "X-Y 孔洞尺寸补偿",
        "btn_keep": "结束但不恢复",
        "btn_restore": "恢复原来的值",
        "restored": "已恢复原来的值：{values}",
        "restore_missing": "没有原来的值，因此无法恢复：{keys}。请在配置中检查。",
        "history": "以往的校准",
        "btn_reapply": "重新应用",
    },
}


def clean(value):
    """Primer elemento de un valor de texto de Orca, sin comillas (`'"Generic";"X"'` -> `Generic`)."""
    text = str(value or "").replace(";", ",").split(",")[0]
    return text.strip().strip("'\"[] ")


def lang_of(code):
    code = str(code or "").replace("-", "_").lower()
    if code.startswith("zh") and code not in ("zh", "zh_cn"):
        return "en"         # chino tradicional: los textos son en simplificado
    return code[:2] if code[:2] in I18N else "en"


SECRET_PREFIXES = ("print_host", "printhost_")
SECRET_PARTS = ("password", "apikey", "api_key", "secret", "token")   # lista de FlowSlice AI


def redact(config):
    """Copia sin hosts de impresión ni credenciales (sin distinguir mayúsculas)."""
    def secret(key):
        k = key.lower()
        return k.startswith(SECRET_PREFIXES) or any(part in k for part in SECRET_PARTS)
    return {k: v for k, v in config.items() if not secret(k)}


def _plugin_version():
    """La versión de la cabecera: un solo sitio, el que revisa el release."""
    try:
        return re.search(r'^# version = "([^"]+)"', Path(__file__).read_text(encoding="utf-8"), re.M)[1]
    except (OSError, NameError, TypeError):
        return "?"


def diagnostic(info, printer, filament, session):
    """Texto para pegar en un reporte de bug. `printer`/`filament`: (nombre, config). Todo pasa por redact."""
    def block(title, data):
        return [f"[{title}]", *(f"{k} = {v}" for k, v in sorted(redact(data).items()))]
    app = {k: info.get(k, "") for k in ("version", "build", "language")}
    lines = [f"Filament Calibrator {_plugin_version()}", *block("orca", app),
             *block("printer", {"name": printer[0], **printer[1]}),
             *block("filament", {"name": filament[0], **filament[1]})]
    if session is not None:
        lines += block("session", {"level": session.level, "bowden": session.bowden, "kind": session.kind,
                                   "steps": ",".join(session.steps), "idx": session.idx,
                                   "readings": json.dumps(session.readings), "values": json.dumps(session.values),
                                   "calibrated": json.dumps(session.calibrated), "guide": json.dumps(session.guide)})
    return "\n".join(lines)


AI_PRINTER_KEYS = ("printer_model", "nozzle_diameter", "printer_extruder_variant")


def _ai_row(r, tr):
    """[etiqueta, valor, unidad, tipo] de dialog_texts -> "Etiqueta valor unidad"; vacío y casillas en palabras."""
    if r[3:] == ["check"]:
        return f"{r[0]} {tr['checked']}"
    return f"{r[0]} {tr['empty']}" if r[1] == "" else " ".join(filter(None, (r[0], str(r[1]), r[2])))


def _ai_dialog(e, data, tr):
    """La prueba de Orca con el rango que se imprimió; '' sin diálogo (medidas) o sin parámetros (0.2.4)."""
    try:
        d = dialog_texts(e["step"], e["params"], data.get("bowden"), data.get("kind", "PLA"), tr)
    except (KeyError, ValueError):
        return ""
    groups = [f"{g['label']}: {g['radio']}" if "radio" in g else " · ".join(_ai_row(r, tr) for r in g["rows"])
              for g in d["groups"]]
    return f"{d['menu']} ({'; '.join(groups)})"


def _pick_notes(r, x, tr):
    """Bloques marcados si la lectura salió de ellos, y la respuesta a "¿casi iguales?"."""
    picks = x.get("picks") or [r]
    notes = ([f"{tr['ai_picks']}: {', '.join(fmt(v) for v in picks)}"] if picks != [r] else []) + \
        ([tr["ai_doubt_" + x["doubt"]]] if x.get("doubt") in ("same", "unsure") else [])
    return "; ".join(notes)


def _ai_reading(e, tr):
    r, x = e["reading"], e.get("extra") or {}
    text = " ".join(filter(None, (("+" if e["step"].startswith("flow") and r > 0 else "") + fmt(r),
                                  REPORT_UNITS.get(e["step"]))))
    if "plate" in x:
        text += f" ({tr['plate_' + x['plate']]})"
    notes = _pick_notes(r, x, tr)
    if notes:
        text += f" ({notes})"
    if "outer_x" in x:
        text += f" · {tr['ai_outer']}: X {fmt(x['outer_x'])} mm, Y {fmt(x['outer_y'])} mm"
    if "real" in x:
        text += f" · {tr['ai_measures']}: {x['model']} mm → {x['real']} mm"
    return text


def _ai_limit(e, tr):
    try:
        key = reading_limit(e["step"], e["reading"], {**e["params"], **e["extra"]}, e["before"])
    except KeyError:    # lectura de 0.2.4
        return ""
    return tr[key] if key else ""


def _ai_entry(e, data, tr, title):
    computed, edits = e.get("computed"), e.get("overrides")
    lines = [f"### {title}"]
    dialog = _ai_dialog(e, data, tr)
    if dialog:
        lines.append(f"- {tr['ai_test']}: {dialog}")
    lines += [f"- {tr['ai_reading']}: {_ai_reading(e, tr)}",
              f"- {tr['ai_formula']}: {formula_text(e, tr) or '-'}",
              f"- {tr['ai_result']}: {describe(computed, tr) if computed else '-'}"]
    if edits:
        lines.append(f"- {tr['ai_saved']}: {describe(e['saved'], tr)}")
    if e["step"] in GUIDE_STEPS:
        lines.append(f"- {tr['ai_guide']}")
    limit = _ai_limit(e, tr)
    if limit:
        lines.append(f"- ⚠ {limit}")
    return lines + [""]


def _ai_tests(readings, data, tr):
    lines, seen = [], set()
    for n, e in enumerate(readings, 1):
        flag = f" ({tr['ai_verify']})" if e["step"] == "pa" and "pa" in seen else ""
        seen.add(e["step"])
        lines += _ai_entry(e, data, tr, f"{n}. {tr['name_' + e['step']]}{flag}")
    return lines


def _ai_filament(data, tr):
    """Al empezar y ahora; sin `base` (historial de 0.2.4 y anteriores) solo lo que se guardó."""
    base = data.get("base")
    now = {**(base or {}), **(data.get("values") or {})}
    base = data.get("start") or base        # 0.2.6+: la de al empezar, aunque luego se adoptara un valor de Orca
    def cell(d, k):
        return "-" if d.get(k) in (None, "") else show_value(k, d[k], tr)
    if base is None:
        return [f"| {tr['ai_setting']} | {tr['ai_value']} |", "|---|---|",
                *(f"| {tr.get('k_' + k, k)} | {cell(now, k)} |" for k in REPORT_KEYS if k in now)]
    return [f"| {tr['ai_setting']} | {tr['ai_start']} | {tr['ai_now']} |", "|---|---|---|",
            *(f"| {tr.get('k_' + k, k)} | {cell(base, k)} | {cell(now, k)} |" for k in REPORT_KEYS if k in now)]


# Una IP en el nombre del preset (p. ej. "K1C 0.4 192.168.0.186") es un host de impresión.
# ponytail: solo IPv4 con puerto opcional; un nombre de host (k1c.local) pasaría.
HOST_RE = re.compile(r"\s*\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")


def _ai_origin(data, tr, equipment):
    """Una entrada del historial: con qué impresora y variante se calibró, y el equipo pasa a ser el de ahora (V9-4)."""
    if "date" not in data:
        return equipment
    origin = HOST_RE.sub("", data.get("origin") or data.get("printer") or "").strip()
    if origin and data.get("bowden") is not None:
        origin += " · " + tr["ai_bowden" if data["bowden"] else "ai_direct"]
    return [f"## {tr['ai_origin']}", f"- {origin or tr['ai_origin_none']}", "", f"## {tr['ai_equipment_now']}", *equipment[1:]]


def _ai_equipment(info, printer, data, tr):
    name, cfg = printer
    model, nozzle, variant = (clean(cfg.get(k)) or "-" for k in AI_PRINTER_KEYS)
    bowden = {**data, **cfg}.get("bowden")         # el de ahora si se da (historial: V10-4)
    extruder = [tr["ai_bowden" if bowden else "ai_direct"]] if bowden is not None else []
    extruder += [variant] if variant != "-" else []
    return [f"## {tr['ai_equipment']}", f"- {tr['ai_printer']}: {HOST_RE.sub('', name).strip() or '-'} ({model})",
            f"- {tr['ai_nozzle']}: {nozzle}{' mm' if nozzle != '-' else ''}", *([f"- {tr['ai_extruder']}: {' · '.join(extruder)}"] if extruder else []),
            f"- OrcaSlicer {info.get('version') or '-'} · Filament Calibrator {_plugin_version()}", ""]


def _ai_intro(data, tr):
    """Sin lecturas no se prometen pruebas, y se dice por qué faltan."""
    if "benchy" in data:
        return [tr["ai_intro_benchy"], ""]
    if data.get("readings"):
        return [tr["ai_intro"], ""]
    return [tr["ai_intro_values"], "", tr["ai_no_tests" if "base" in data else "ai_old"], ""]


def _ai_drift(drift, tr):
    return [f"## {tr['ai_notices']}", *(
        f"- {tr['name_' + d['step']] if d['step'] else tr['ai_at_finish']}: {tr['ai_drift_' + d['choice']]}"
        f" ({', '.join(tr.get('k_' + k, k) for k in d['keys'])})" for d in drift), ""]


def _ai_live(live, tr):
    """El perfil del filamento tal como está ahora en Orca: deja ver lo que Orca descartó o se cambió fuera."""
    return [f"## {tr['ai_live']}", f"| {tr['ai_setting']} | {tr['drift_col_current']} |", "|---|---|",
            *(f"| {tr.get('k_' + k, k)} | {show_value(k, live[k], tr)} |" for k in REPORT_KEYS if live.get(k) not in (None, "")), ""]


def ai_report(info, printer, data, tr, live=None):
    """Markdown para pedir consejo de impresión a una IA. `printer`: (nombre, {clave de AI_PRINTER_KEYS: valor});
    `data`: una sesión (asdict) o una entrada del historial; `live`: las KEYS del perfil en Orca ahora, o None.
    Solo lleva claves de calibración: nada de hosts ni cuentas."""
    kind = f" ({data['kind']})" if data.get("kind") else ""
    lines = [*_ai_intro(data, tr), *_ai_origin(data, tr, _ai_equipment(info, printer, data, tr)),
             f"## {tr['ai_filament']}: {data.get('filament') or '-'}{kind}", *_ai_filament(data, tr), ""]
    for key, title in (("readings", "ai_tests"), ("undone", "ai_undone")):
        if data.get(key):
            lines += [f"## {tr[title]}", "", *_ai_tests(data[key], data, tr)]
    if data.get("drift"):
        lines += _ai_drift(data["drift"], tr)
    if data.get("benchy"):
        lines += [f"## {tr['ai_benchy']}", *(f"- {tr[f'benchy_{p}_name']}: {tr[f'benchy_{p}_look']}" for p in data["benchy"]), ""]
    if live:
        lines += _ai_live(live, tr)
    return "\n".join(lines)


def same_value(a, b):
    """Mismo valor de config: números por valor ("215" = "215.0"), lo demás como texto (nil = nil)."""
    if a is None or b is None:
        return a is b
    fa, fb = first_float(a, None), first_float(b, None)
    return fa == fb if fa is not None else str(a).strip() == str(b).strip()


def drift(values, live):
    """Lo que la sesión aplicó y el perfil ya no tiene: [(clave, valor de la sesión, valor actual o None)]."""
    return [(k, v, live.get(k)) for k, v in values.items() if not same_value(v, live.get(k))]


def unused_calibrated(s):
    """Resultados de pruebas que la sesión no está usando (el usuario siguió con los de Orca)."""
    return {k: v for k, (v, _) in s.calibrated.items() if not same_value(v, s.values.get(k))}


def restore_values(s):
    """Los valores de antes de la calibración, solo para lo que el wizard cambió."""
    return {k: s.base[k] for k in s.values if s.base.get(k, "") != ""}


def unrestorable(s):
    """Lo que el wizard cambió y no tenía valor antes: no se puede volver atrás."""
    return [k for k in s.values if s.base.get(k, "") == ""]


READING_UNITS = {"temp": "°C", "mvs": "mm", "retraction": "mm", "bed": "°C"}
REPORT_UNITS = {**READING_UNITS, "flow_pass1": "%", "flow_pass2": "%", "shrink": "%", "xy": "mm"}


READ_GUIDE = ("read_light", "read_nail", "read_gaps", "read_ridges")
# Filamento transparente por el nombre del preset: la superficie cuesta más de leer.
CLEAR_RE = re.compile(r"transpar|translu|clear|crystal|cristal", re.I)


def step_view(s, tr, ctx=None):
    """Lo que la página necesita para dibujar el paso actual. `ctx`: datos de Orca que el paso necesita
    (la placa a marcar en `bed`, los valores del perfil de proceso en `xy`)."""
    ctx = ctx or {}
    p = s.params()
    topic = "flow" if s.step.startswith("flow") else s.step
    lo, hi = reading_range(s.step, p)
    choices = reading_choices(s.step, p)
    signed = s.step.startswith("flow")
    view = {
        "screen": "step",
        "title": tr[f"name_{s.step}"],
        "progress": tr["step_of"].format(n=s.idx + 1, total=len(s.steps)),
        "steps": [tr[f"name_{x}"] for x in s.steps],
        "current": s.idx,
        "choices": None if choices is None else [[c, ("+" if signed and c > 0 else "") + fmt(c)] for c in choices],
        "multi": s.step in MULTI_PICK,
        "unit": READING_UNITS.get(s.step, ""),
        "purpose": tr[f"purpose_{topic}"],
        "how": tr[f"how_{topic}"],
        "example": example_text(s.step, p, tr),
        "ask": tr[f"ask_{s.step}"],
        "range": tr["range"].format(min=fmt(lo), max=fmt(hi)),
        "min": lo,
        "max": hi,
        "can_back": s.idx > 0,
    }
    if s.step == "pa" and "pa" in s.steps[:s.idx]:      # la repetición de _recheck_pa: sin explicarla parece un error
        was = s.pa_flow if s.pa_flow is not None else _flow(s.base)
        view["why"] = tr["pa_again"].format(was=fmt(was), now=fmt(_flow(s.current())))
    if ctx.get("caution"):
        view["caution"] = tr[ctx["caution"]]
    if topic == "flow":     # cómo leer los bloques, junto a ellos (los consejos se pueden ocultar)
        view["read"] = [tr[k] for k in READ_GUIDE]
        if CLEAR_RE.search(s.filament):
            view["read_warn"] = tr["read_transparent"]
    view.update(_STEP_EXTRAS.get(s.step, _dialog_view)(s, p, tr, ctx))
    return view


def _dialog_view(s, p, tr, ctx):
    """El diálogo de Orca que el usuario tiene que llenar."""
    return dialog_texts(s.step, p, s.bowden, s.kind, tr)


def dialog_texts(step, p, bowden, kind, tr):
    """dialog_spec ya traducido: lo que se muestra en el paso y lo que va en la exportación."""
    spec = dialog_spec(step, p, bowden, kind)
    groups = []
    for g in spec["groups"]:
        if "radio" in g:
            groups.append({"label": tr[g["label"]], "radio": g["radio"]})
        else:
            groups.append({"label": tr[g["label"]], "rows": [
                [tr[r[0]], tr[r[1]] if r[3:] == ["choice"] else r[1], *r[2:]] for r in g["rows"]]})
    return {"menu": tr[spec["menu"]], "dialog": tr[spec["title"]], "groups": groups,
            "checks": [tr[k] for k in spec.get("checks", [])]}


# Pasos sin diálogo de Orca: lo que la página dibuja en su lugar.
_STEP_EXTRAS = {
    "shrink": lambda s, p, tr, ctx: {"measure": True},     # dos medidas de una pieza
    "xy": lambda s, p, tr, ctx: {"xy": True, "process": ctx.get("process", {})},
    "bed": lambda s, p, tr, ctx: {"plate": ctx.get("plate"), "plates": [
        plate_view(pid, current, p["floor"], tr) for pid, current in p["plates"].items()]},
}

def plate_view(pid, current, floor, tr):
    lo, hi = plate_range(current, floor)
    return {"id": pid, "label": tr[f"plate_{pid}"], "current": current, "min": lo, "max": hi,
            "suggest": max(lo, current - BED_SUGGEST), "unsupported": current <= 0, "at_floor": 0 < current <= floor}


UNITS = {
    "nozzle_temperature": "°C",
    "nozzle_temperature_initial_layer": "°C",
    "filament_max_volumetric_speed": "mm³/s",
    "filament_retraction_length": "mm",
    "filament_retraction_speed": "mm/s",
    **{key: "°C" for plate in PLATES.values() for key in plate[:2]},
    **{key: "mm" for key in XY_KEYS},
    "filament_shrink": "%",
}


# Límites de Orca (PrintConfig.cpp v2.5.4): (mínimo, máximo), None = sin tope. Las de OPEN_MIN no admiten
# el mínimo: Orca rechaza un flujo <= 0 (validate) y la MVS "no puede ser cero" (tooltip).
TEMP_LIMITS = (0, 1500)     # max_temp
LIMITS = {
    "nozzle_temperature": TEMP_LIMITS,
    "nozzle_temperature_initial_layer": TEMP_LIMITS,
    "filament_max_volumetric_speed": (0, None),
    "pressure_advance": (0, 2),
    "filament_flow_ratio": (0, 2),
    "filament_retraction_length": (0, None),
    "filament_retraction_speed": (0, None),
    "filament_shrink": (50, 150),
    **{key: (0, 300) for plate in PLATES.values() for key in plate[:2]},
    **{key: (None, None) for key in XY_KEYS},   # con signo: agrandar o achicar
}
OPEN_MIN = {"filament_flow_ratio", "filament_max_volumetric_speed", "filament_retraction_speed"}


def _in_limits(k, x):
    lo, hi = LIMITS[k]
    low_ok = lo is None or (x > lo if k in OPEN_MIN else x >= lo)
    return math.isfinite(x) and low_ok and (hi is None or x <= hi)


def validate(values):
    """Lanza ValueError si un valor no es un número finito dentro de los límites de Orca. nil se respeta."""
    bad = [f"{k} = {v}" for k, v in values.items()
           if v != "nil" and k in LIMITS and not _in_limits(k, first_float(v, math.nan))]
    if bad:
        raise ValueError(", ".join(bad))


def apply_overrides(result, overrides):
    """Sustituye en `result` los valores editados a mano. Solo claves del propio paso; los límites los pone `validate`."""
    out = dict(result)
    for k, v in (overrides or {}).items():
        if k not in out or k == "enable_pressure_advance":
            continue
        x = float(v)
        out[k] = str(int(round(x))) if UNITS.get(k) == "°C" else fmt(x)
    return out


def editable_fields(values, tr):
    """[[clave, etiqueta, valor, unidad, mínimo, máximo]] para editar antes de guardar."""
    return [[k, tr.get("k_" + k, k), v, UNITS.get(k, ""), *LIMITS.get(k, (None, None))]
            for k, v in values.items() if k != "enable_pressure_advance"]


def config_or_none(preset, key):
    """Valor serializado de la clave; None si Orca no la tiene (puede lanzar o devolver None)."""
    try:
        return preset.config_value(key)
    except Exception:
        return None


def filament_base(preset, i, printer, keys=KEYS):
    """`keys` de la columna i del filamento (nil se queda nil) + retraction_speed de la impresora.
    Una clave que Orca no tiene se omite."""
    base = {}
    for key in keys:
        raw = config_or_none(preset, key)
        if raw is None:
            continue
        raw = variant_get(raw, i).strip()
        if key in NULLABLE and raw == "nil":
            base[key] = "nil"
        elif (x := first_float(raw, None)) is not None:     # ilegible (o nil donde no cabe): como ausente
            base[key] = fmt(x)
    # ponytail: primera columna; el wizard ya rechaza impresoras con variantes mezcladas.
    speed = config_or_none(printer, "retraction_speed")
    if speed is not None:
        base["retraction_speed"] = fmt(first_float(speed))
    return base


def show_value(k, v, tr):
    """Valor con su unidad para mostrar; nil es "valor de la impresora"."""
    unit = UNITS.get(k, "")    # la contracción llega serializada como "97%": la unidad una sola vez
    return tr["printer_value"] if v == "nil" else f"{str(v).removesuffix(unit)} {unit}".strip()


def describe(values, tr):
    """{clave: valor} -> "Temp. boquilla 215 °C · Flow ratio 0.96" (sin el interruptor de PA)."""
    return " · ".join(f"{tr.get('k_' + k, k)} {show_value(k, v, tr)}"
                      for k, v in values.items() if k != "enable_pressure_advance")


def profile_name(s, tr):
    return f"{s.filament} - {tr['suffix']} {date.today().isoformat()}"


# "Basic information" del editor de filamento de Orca (Tab.cpp TabFilament::build, 2.5.4).
# (clave, tipo, unidad, mín, máx). Rangos de PrintConfig.cpp; None = sin límite.
BASIC_FIELDS = [
    ("filament_type", "type", "", None, None),
    ("filament_vendor", "text", "", None, None),
    ("filament_soluble", "bool", "", None, None),
    ("filament_is_support", "bool", "", None, None),
    ("filament_change_length", "num", "mm", 0, None),
    ("default_filament_colour", "color", "", None, None),
    ("filament_diameter", "num", "mm", 0, None),
    ("filament_density", "num", "g/cm³", 0, None),
    ("filament_shrink", "pct", "%", 50, 150),
    ("filament_shrinkage_compensation_z", "pct", "%", 50, 150),
    ("filament_cost", "num", "money/kg", 0, None),
    ("temperature_vitrification", "int", "°C", None, None),
    ("idle_temperature", "int", "°C", 0, None),
    ("nozzle_temperature_range_low", "int", "°C", 0, None),
    ("nozzle_temperature_range_high", "int", "°C", 0, None),
]
BASIC = {k: (kind, unit, lo, hi) for k, kind, unit, lo, hi in BASIC_FIELDS}
# MaterialType.cpp (2.5.4). Lista abierta, como en Orca: se puede escribir otro tipo.
MATERIAL_TYPES = ("ABS ABS-CF ABS-GF ASA ASA-CF ASA-GF ASA-AERO BVOH CoPE EVA FLEX HIPS PA PA-CF PA-GF PA6 PA6-CF "
                  "PA6-GF PA11 PA11-CF PA11-GF PA12 PA12-CF PA12-GF PAHT PAHT-CF PAHT-GF PC PC-ABS PC-CF PC-PBT PCL "
                  "PCTG PE PE-CF PE-GF PEI-1010 PEI-1010-CF PEI-1010-GF PEI-9085 PEI-9085-CF PEI-9085-GF PEEK PEEK-CF "
                  "PEEK-GF PEKK PEKK-CF PES PET PET-CF PET-GF PETG PETG-CF PETG-GF PHA PI PLA PLA-AERO PLA-CF POM PP "
                  "PP-CF PP-GF PPA-CF PPA-GF PPS PPS-CF PPSU PSU PVA PVB PVDF SBS TPI TPS TPU").split()
COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")


def basic_display(key, raw):
    """Valor de config de Orca (`"PLA";"PLA"`, `100%,100%`, `1`) -> texto para el formulario."""
    kind = BASIC[key][0]
    if kind in ("type", "text"):
        return clean(raw)
    if kind == "color":
        c = clean(raw)
        return c.upper() if COLOR_RE.fullmatch(c) else ""
    if kind == "bool":
        return "1" if clean(raw).lower() in ("1", "true") else "0"
    x = first_float(raw, None)
    if x is None:
        return ""
    return str(int(round(x))) if kind == "int" else fmt(x)


def _quote(text):
    """Cadena de Orca entre comillas (Config.cpp unescape_strings_cstyle): admite ; y espacios."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _in_range(text, lo, hi):
    """Número (no NaN) dentro de [lo, hi]; None = sin límite. Texto que no es número: ValueError."""
    x = float(text)
    return x == x and (lo is None or x >= lo) and (hi is None or x <= hi)


def _valid(kind, text, lo, hi):
    if kind in ("type", "text"):
        return bool(text)
    if kind == "color":
        return not text or bool(COLOR_RE.fullmatch(text))
    if kind == "bool":
        return text in ("0", "1")
    return _in_range(text, lo, hi)


def basic_value(key, value):
    """Valor del formulario -> valor serializado para Orca. ValueError si no es válido."""
    kind, _unit, lo, hi = BASIC[key]
    text = str(value if value is not None else "").strip()
    if not _valid(kind, text, lo, hi):
        raise ValueError(f"{key}: {text!r}")
    if kind in ("type", "text", "color"):
        return _quote(text.upper() if kind == "color" else text)
    if kind == "bool":
        return text
    if kind == "int":
        return str(int(round(float(text))))
    return fmt(float(text)) + ("%" if kind == "pct" else "")


def orca_value(key, value):
    """Valor calculado -> como lo guarda Orca: los porcentajes llevan su %."""
    pct = BASIC.get(key, ("",))[0] == "pct"
    return value + "%" if pct and not value.endswith("%") else value


def finish_extras(msg, default_name, base):
    """Paso final: nombre y Basic information editados -> (nombre, {clave: valor}) solo con lo que cambió."""
    name = str(msg.get("name") or "").strip() or default_name
    values = {}
    for key, value in (msg.get("basic") or {}).items():
        if key not in BASIC:
            continue
        shown = str(value if value is not None else "").strip()
        if shown == base.get(key, ""):
            continue
        values[key] = basic_value(key, shown)
    return name, values


# ---------------------------------------------------------------------------
# Página HTML (origen opaco: todo inline, colores --orca-*)
# ---------------------------------------------------------------------------

PAGE = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>
:root{--err:#e5484d;--ok:#30a46c;--warn:#f0892b;
  /* Texto y bordes: mezclados con el color del texto, oscurecen en tema claro y aclaran en oscuro (≥4.5:1 texto, ≥3:1 borde) */
  --err-ink:color-mix(in srgb,var(--err) 70%,var(--orca-fg,currentColor));--warn-ink:color-mix(in srgb,var(--warn) 70%,var(--orca-fg,currentColor))}
*{box-sizing:border-box}
input{accent-color:var(--orca-accent)}
th{text-align:left;font-size:13px;color:var(--orca-muted);font-weight:600}
body{margin:0;font-family:var(--orca-font,system-ui,sans-serif);font-size:14px;line-height:1.5;background:var(--orca-bg);color:var(--orca-fg)}
main{max-width:640px;margin:0 auto;padding:24px}
h1{font-size:20px;margin:0;word-break:keep-all}h1:focus{outline:none}h2{font-size:16px;margin:0 0 8px}
.read{margin:0 0 8px;padding-left:20px}.read li{margin-top:2px}.confirm.ask{border-color:var(--orca-border)}.doubt{display:flex;flex-direction:column;gap:8px}.tools{margin-top:24px;padding-top:16px;border-top:1px solid var(--orca-border)}.tools-row,.hist-act{display:flex;flex-wrap:wrap;gap:8px}.diag:empty{display:none}
@media (max-width:480px){.tools-row button,.hist-act button{flex:1 1 100%}}   /* en el panel angosto se apilan: mismo ancho */
.diag{margin-top:16px}.diag label{display:block;margin-top:8px}.diag textarea~button{margin-top:8px}#ai-n{font:inherit}.diag textarea{width:100%;box-sizing:border-box;margin-top:4px;font:12px/1.4 monospace;color:inherit;background:transparent;border:1px solid var(--orca-border);border-radius:6px}
.sub,.help{color:var(--orca-muted)}.help{font-size:13px;margin:4px 0 0}
.card{border:1px solid var(--orca-border);border-radius:8px;padding:16px;margin-top:16px}
.stepper{display:flex;gap:4px;list-style:none;padding:0;margin:12px 0 4px}
.stepper li{flex:1;height:4px;border-radius:2px;background:var(--orca-border)}
.stepper li.done{background:var(--orca-accent);opacity:.55}.stepper li.cur{background:var(--orca-accent)}
.howto{margin:0;padding-left:20px}.howto li{margin:4px 0}.pname{user-select:all;overflow-wrap:anywhere}
.params{display:grid;grid-template-columns:repeat(auto-fit,minmax(90px,1fr));gap:8px;margin:8px 0}
.param{border:1px solid var(--orca-border);border-radius:6px;padding:8px;text-align:center}
.param span{display:block;font-size:13px;color:var(--orca-muted)}
.param b{font-size:18px;font-variant-numeric:tabular-nums}
.callout{border-left:3px solid var(--orca-accent);padding:8px 12px;margin-top:16px}
.callout b{display:block}
.top{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.top h1{flex:1}
.switch{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--orca-muted);cursor:pointer}
.tip{margin-top:16px;border-left:3px solid var(--orca-accent);border-radius:0 6px 6px 0;background:color-mix(in srgb,var(--orca-fg) 4%,transparent)}
.tip.purpose{border-left-color:var(--orca-border)}
.tip summary{display:flex;align-items:center;gap:8px;padding:8px 12px;min-height:36px;cursor:pointer;font-weight:600;list-style:none}
.tip summary::-webkit-details-marker{display:none}
.tip summary span{flex:1}
.tip .ic{flex:none;color:var(--orca-accent)}.tip.purpose .ic{color:var(--orca-muted)}
.tip .chev{flex:none;color:var(--orca-muted);transition:transform .15s ease-out}
.tip[open] .chev{transform:rotate(90deg)}
.tip p{margin:0;padding:0 12px 10px 38px}
@media (prefers-reduced-motion:reduce){.tip .chev{transition:none}}
.field{margin-top:16px}.field label{display:block;font-weight:600;margin-bottom:4px}
.field input[type=number],.field input[type=text],.field select{width:100%;min-height:32px}
.error{color:var(--err-ink);font-size:13px;margin:4px 0 0;min-height:1.5em}
input[aria-invalid=true]{border-color:var(--err)!important}
:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--orca-accent)!important;outline-offset:2px}
.level{display:flex;align-items:flex-start;border:1px solid var(--orca-border);border-radius:8px;padding:12px;margin-top:8px;cursor:pointer}
.level:has(input:checked){border-color:var(--orca-accent)}.level input{margin:4px 12px 0 0;flex:none}
.actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:24px}.actions .end{margin-left:auto;display:flex;flex-wrap:wrap;gap:8px}
@media (max-width:480px){.actions>button,.actions .end,.actions .end button{flex:1 1 auto}}   /* panel angosto: llenan la fila; si no caben, se apilan al mismo ancho */
button{min-height:32px;padding:6px 16px}
button.secondary{background:transparent;color:var(--orca-fg);border-color:var(--orca-border)}
button.danger{background:var(--err);border-color:var(--err)}
.notice{display:flex;gap:8px;align-items:flex-start;margin-top:12px;padding:8px 12px;border-radius:6px;border:1px solid var(--ok)}
.notice.err{border-color:var(--err)}
.notice.warn{border:2px solid var(--warn-ink);background:color-mix(in srgb,var(--warn) 14%,transparent);font-weight:600;padding:12px}
.sym{border:0;padding:0 0 0 12px;margin:4px 0 0}.sym legend{font-weight:600;margin-top:8px}
.src{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-top:6px}.src code{overflow-wrap:anywhere}
.bpart{border:0;padding:0;margin:20px 0 0}.bpart legend{font-weight:600;padding:0}.bpart p{margin:2px 0 0}.bpart .chips{margin-top:8px}
.symopt{display:flex;align-items:flex-start;margin-top:6px;cursor:pointer}.symopt input{margin:4px 8px 0 0;flex:none}
.sub{border:0;padding:0 0 0 24px;margin:2px 0 0}.sub legend{padding:0;margin-top:4px;font-weight:400;color:var(--orca-muted)}.sub:disabled{opacity:.5}
.hist{list-style:none;margin:0;padding:0 12px 8px}
.hist li{display:flex;gap:12px;align-items:center;padding:8px 0;border-top:1px solid var(--orca-border)}
.hist li{flex-wrap:wrap}.hist+.diag{margin:0;padding:0 12px 12px}.hist-info{flex:1;min-width:12em;display:flex;flex-direction:column}.notice svg{flex:none;margin-top:2px}
.confirm{margin-top:16px;padding:12px;border:1px solid var(--err);border-radius:6px}
table{width:100%;margin-top:8px}td.num{font-variant-numeric:tabular-nums}
.color-row{display:flex;gap:12px;align-items:center}
.pick{display:inline-flex;align-items:center;gap:8px;min-width:140px;justify-content:center;background:color-mix(in srgb,var(--orca-fg) 12%,transparent);color:var(--orca-fg);border:1px solid var(--orca-border)}
.basic{min-width:0;margin:16px 0 0;padding:8px 12px 4px;border:1px solid var(--orca-border);border-radius:6px}
.basic legend{padding:0 4px;font-weight:600}
.bf{display:grid;grid-template-columns:minmax(0,1fr) 11em 4.5em;gap:4px 8px;align-items:center;margin-top:6px;overflow-wrap:break-word;hyphens:auto}
.bf input[type=text],.bf input[type=number]{width:100%;box-sizing:border-box;min-width:0;min-height:28px}
.bf input[type=number]{text-align:right;font-variant-numeric:tabular-nums}
.bf input[type=checkbox]{justify-self:start}
.bf .full,.pf .full{grid-column:1/-1;margin:0}.bf.name{grid-template-columns:auto minmax(0,1fr);gap:4px 16px}.bf .error:empty,.pf .error:empty{display:none}
.bf .color-row{display:flex;gap:6px}.bf .pick{min-width:0;flex:1;padding-inline:4px}
@media (max-width:480px){.bf:not(.name){grid-template-columns:minmax(0,1fr) 7em 4.5em}.bf .color-row{grid-column:2/-1}.bf .color-row+.unit{display:none}}
.swatch{flex:none;width:16px;height:16px;border-radius:3px;border:1px solid var(--orca-border)}
.color-row label{font-weight:600}
.dlg{border:1px solid var(--orca-border);border-radius:6px;margin:8px 0;overflow:hidden}
.dlg-title{padding:6px 12px;border-bottom:1px solid var(--orca-border);font-weight:600;font-size:13px}
.grp{margin:8px 12px;border:1px solid var(--orca-border);border-radius:4px;padding:4px 12px 8px}
.grp-l{font-size:13px;color:var(--orca-muted)}
.radio{display:flex;align-items:center;gap:8px;margin-top:4px;font-weight:600}
.dot{width:14px;height:14px;border-radius:50%;border:2px solid var(--orca-accent);display:inline-flex;align-items:center;justify-content:center}
.dot::after{content:"";width:6px;height:6px;border-radius:50%;background:var(--orca-accent)}
.row{display:grid;grid-template-columns:minmax(0,1fr) auto 3.5em;gap:8px;align-items:baseline;margin-top:4px;overflow-wrap:break-word;hyphens:auto}
.row.txt{grid-template-columns:minmax(0,1fr) fit-content(55%)}.row.txt .unit{display:none}   /* valor de texto: usa también el sitio de la unidad */
.row b{font-size:16px;font-variant-numeric:tabular-nums;text-align:right}
.unit{color:var(--orca-muted);font-size:13px}
.empty{color:var(--orca-muted);text-align:right;font-size:13px}
.row .box{justify-self:end}
.check{display:flex;align-items:center;gap:8px;margin:8px 12px}
.box{width:14px;height:14px;border-radius:3px;background:var(--orca-accent);color:var(--orca-accent-fg);display:inline-flex;align-items:center;justify-content:center}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:4px;border:0;padding:0}
.chip input{position:absolute;opacity:0}
.chip span{display:inline-block;min-width:56px;min-height:32px;padding:5px 10px;text-align:center;border:1px solid var(--orca-border);border-radius:16px;cursor:pointer;font-variant-numeric:tabular-nums}
.chip input:checked+span{background:var(--orca-accent);border-color:var(--orca-accent);color:var(--orca-accent-fg);font-weight:600}
.chip input:focus-visible+span{outline:2px solid var(--orca-accent);outline-offset:2px}
.preview{margin:16px 0 0;padding:8px 12px 4px;border:1px solid var(--orca-accent);border-radius:6px}
.preview legend{padding:0 4px;font-weight:600}
.pf{display:grid;grid-template-columns:1fr 8em 3.5em;gap:8px;align-items:center;margin-top:8px}
.pf input{width:100%;font-variant-numeric:tabular-nums;text-align:right}
.dlg-ok{display:flex;justify-content:flex-end;padding:0 12px 12px}
.dlg-ok span{padding:4px 28px;border-radius:4px;background:var(--orca-accent);color:var(--orca-accent-fg);font-weight:600;outline:2px dashed var(--orca-accent);outline-offset:3px}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
</style></head><body><main id="app"></main><div id="live" class="sr" role="status"></div><script>
let T={},CAT={},busy=false,last=null;
// La región viva existe desde el inicio: los lectores no anuncian una región que se inserta ya con texto.
function announce(t){const l=$("live");l.textContent="";if(t)setTimeout(()=>{l.textContent=t;},100);}
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const ICON_OK='<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--ok)" stroke-width="2.5" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>';
const ICON_ERR='<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--err)" stroke-width="2.5" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v6M12 16.5v.5"/></svg>';
const ICON_WARN='<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--warn-ink)" stroke-width="2.5" stroke-linejoin="round" aria-hidden="true"><path d="M12 3 2 21h20z"/><path d="M12 10v5M12 18v.5"/></svg>';
function send(action,extra){
  if(busy)return;               // evita doble envío (doble clic en Siguiente)
  busy=true;dropPreview();      // una vista previa que llegue después es de una lectura que ya se fue
  document.querySelectorAll("button").forEach(b=>b.disabled=true);
  orca.postMessage(Object.assign({action},extra||{}));
}
const opts=(list,sel)=>list.map(v=>`<option ${v===sel?"selected":""}>${esc(v)}</option>`).join("");
function fillFil(sel){const l=CAT[$("brand").value]||[];$("fil").innerHTML=opts(l,sel);}
// Orca no avisa cuando cambian los filamentos activos: al volver a verse, la pantalla de inicio pide la lista.
let PICKED=false;   // el usuario eligió en los desplegables: se respeta si sigue en la lista
function askCatalog(){if(last&&last.screen==="start"&&!busy&&document.visibilityState==="visible")orca.postMessage({action:"catalog"});}
document.addEventListener("visibilitychange",askCatalog);
window.addEventListener("focus",askCatalog);
function refreshCatalog(m){
  const b=$("brand"),f=$("fil");if(!b)return;
  const keep=PICKED&&(m.catalog[b.value]||[]).includes(f.value);
  const vendor=keep?b.value:m.vendor,fil=keep?f.value:m.filament;
  // Sin cambios no se toca: rehacer las opciones cerraría un desplegable que el usuario está abriendo.
  if(JSON.stringify(m.catalog)===JSON.stringify(CAT)&&b.value===vendor&&f.value===fil)return;
  CAT=m.catalog;b.innerHTML=opts(Object.keys(CAT),vendor);fillFil(fil);
}
function notice(m){
  if(!m.notice)return"";
  return `<div class="notice ${m.error?"err":""}" ${m.error?'role="alert"':""}>${m.error?ICON_ERR:ICON_OK}<span>${esc(m.notice)}</span></div>`;
}
const ICON_INFO='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.5v.5"/></svg>';
const ICON_HELP='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .8-1 1.5v.4M12 16.5v.5"/></svg>';
const CHEVRON='<svg class="chev" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>';
let TIPS=true,DOCKED=false;   // DOCKED: esta página es el panel de Prepare
function tip(cls,icon,title,body,extra){
  return `<details class="tip ${cls}" ${TIPS?"open":""}><summary>${icon}<span>${esc(title)}</span>${CHEVRON}</summary><p>${esc(body)}</p>${extra?`<p>${esc(extra)}</p>`:""}</details>`;
}
function setTips(v){
  TIPS=v;
  document.querySelectorAll("details.tip").forEach(d=>d.open=v);
  orca.postMessage({action:"set_tips",value:v});
}
function header(sub,withTips,withDock){
  const sw=(withTips?`<label class="switch"><input type="checkbox" ${TIPS?"checked":""} onchange="setTips(this.checked)"> ${esc(T.show_tips)}</label>`:"")
    +(withDock&&!DOCKED?`<button class="secondary" title="${esc(T.btn_dock_tip)}" onclick="send('dock')">${esc(T.btn_dock)}</button>`:"");
  return `<div class="top"><h1 tabindex="-1">${esc(T.title)}</h1>${sw}</div>${sub?`<p class="sub">${esc(sub)}</p>`:""}`;
}

function viewStart(m){
  CAT=m.catalog||{};PICKED=false;
  let h=header("",false,true);
  h+=`<div class="field"><label for="brand">${esc(T.choose_brand)}</label><select id="brand" onchange="PICKED=true;fillFil()">${opts(Object.keys(CAT),m.vendor)}</select></div>`;
  h+=`<div class="field"><label for="fil">${esc(T.choose_filament)}</label><select id="fil" onchange="PICKED=true"></select></div>`;
  h+=`<fieldset class="field" style="border:0;padding:0;margin-top:16px"><legend style="font-weight:600">${esc(T.choose_level)}</legend>`;
  for(const l of ["quick","standard","thorough","custom","problem","benchy"])
    h+=`<label class="level"><input type="radio" name="lvl" value="${l}" ${l==="standard"?"checked":""} onchange="toggleSym()"><span>${esc(T["level_"+l])}</span></label>`;
  h+=`<fieldset id="sym" class="sym" hidden><legend>${esc(T.choose_symptoms)}</legend>`;
  h+=m.symptoms.map(([k,l])=>`<label class="symopt"><input type="checkbox" name="sym" value="${esc(k)}" aria-describedby="sym-err"><span>${esc(l)}</span></label>`).join("");
  h+=`<p class="error" id="sym-err" aria-live="polite"></p></fieldset>`;
  h+=`<fieldset id="tests" class="sym" hidden><legend>${esc(T.choose_tests)}</legend>`;
  const ex=m.exclusive||[],how=m.tests.filter(([k])=>ex.includes(k));
  const box=(k,l,on="")=>`<label class="symopt"><input type="checkbox" name="test" value="${esc(k)}" checked aria-describedby="test-err"${on}><span>${esc(l)}</span></label>`;
  for(const [k,l] of m.tests){
    if(!ex.includes(k))h+=box(k,l);
    else if(k===how[0][0])   // flujo: una casilla y, dentro, una sola de sus formas (radio)
      h+=box("",m.flow_label,` onchange="$('flow-how').disabled=!this.checked"`)+`<fieldset class="sub" id="flow-how"><legend>${esc(T.custom_how)}</legend>`
        +how.map(([j,lj])=>`<label class="symopt"><input type="radio" name="flowhow" value="${esc(j)}" ${j===ex[0]?"checked":""}><span>${esc(lj)}</span></label>`).join("")+`</fieldset>`;
  }
  h+=`<p class="error" id="test-err" aria-live="polite"></p></fieldset>`;
  h+=`</fieldset><div class="actions"><div class="end"><button onclick="startRun()">${esc(T.btn_start)}</button></div></div>`;
  if(m.history.length){
    h+=`<details class="tip history"><summary>${ICON_INFO}<span>${esc(T.history)} (${m.history.length})</span>${CHEVRON}</summary><ul class="hist">`;
    h+=m.history.map((r,i)=>`<li><div class="hist-info"><b id="hist-${i}">${esc(r[1])}</b><span class="help">${esc(r[0])}${r[2]?" · "+esc(r[2]):""}</span><span class="help">${esc(r[3])}</span></div><div class="hist-act"><button class="secondary" aria-describedby="hist-${i}" onclick="send('reapply',{index:${i},id:${esc(JSON.stringify(r[4]))}})">${esc(T.btn_reapply)}</button>${aiBtn(`,history:${i},id:${esc(JSON.stringify(r[4]))}`,`hist-${i}`)}</div></li>`).join("");
    h+=`</ul><div class="diag" id="ai"></div></details>`;
  }
  return h;
}
const level=()=>document.querySelector('input[name=lvl]:checked').value;
function toggleSym(){$("sym").hidden=level()!=="problem";$("tests").hidden=level()!=="custom";}
const picked=n=>[...document.querySelectorAll(`input[name=${n}]:checked`)].map(i=>i.value||picked("flowhow")[0]);   // la casilla del flujo vale su forma elegida
function startRun(){
  const sym=picked("sym"),tests=picked("test");
  for(const [l,n,list,err,msg] of [["problem","sym",sym,"sym-err",T.err_symptom],["custom","test",tests,"test-err",T.err_custom]])
    if(level()===l&&!list.length){$(err).textContent=msg;document.querySelector(`input[name=${n}]`).focus();return;}
  if(level()==="benchy"){send('benchy',{filament:$('fil').value});return;}   // solo revisa: no abre sesión
  send('start',{filament:$('fil').value,level:level(),symptoms:sym,tests});
}
// Modo Benchy. La dirección va como texto con Copiar: no se sabe si el webview de Orca abre enlaces.
const H2=t=>`<h2 style="font-size:14px;margin:0 0 8px">${esc(t)}</h2>`;
function viewBenchy(m){
  let h=header(T.benchy_title)+`<section class="card">${H2(T.benchy_get_title)}<p>${esc(T.benchy_get)}</p><p class="help">${esc(T.benchy_alt)}</p>`
    +m.sources.map(([n,u],i)=>`<div class="src"><span>${esc(n)}: <code id="src-${i}">${esc(u)}</code></span><button class="secondary" onclick="copySrc(${i})">${esc(T.btn_copy)}</button></div>`).join("")
    +`<p class="help" id="src-s" role="status"></p></section><section class="card">${H2(T.benchy_print_title)}<p style="margin:0">${esc(T.benchy_print)}</p></section>`
    +`<section class="card">${H2(T.benchy_check_title)}<p class="help">${esc(T.benchy_unsure_help)}</p>`
    +m.parts.map(([k,n,look,ok])=>`<fieldset class="bpart" aria-describedby="bl-${esc(k)} bk-${esc(k)}"><legend>${esc(n)}</legend><p id="bl-${esc(k)}">${esc(look)}</p><p class="help" id="bk-${esc(k)}">${esc(ok)}</p><div class="chips">`
      +["ok","bad","unsure"].map(v=>`<label class="chip"><input type="radio" name="b-${esc(k)}" value="${v}"><span>${esc(T["benchy_"+v+"_label"])}</span></label>`).join("")+`</div></fieldset>`).join("")+`</section>`;
  return h+`<div class="actions"><button class="secondary" onclick="send('reset')">${esc(T.btn_cancel)}</button><div class="end"><button onclick="benchyDone(${esc(JSON.stringify({parts:m.parts.map(p=>p[0]),filament:m.filament}))})">${esc(T.btn_benchy_done)}</button></div></div>`;
}
function copySrc(i){const t=$("src-"+i).textContent;clip(t,()=>{$("src-s").textContent=T.url_copied;},()=>{getSelection().selectAllChildren($("src-"+i));});}
function benchyDone(b){
  const failed=b.parts.filter(k=>{const c=document.querySelector(`input[name="b-${k}"]:checked`);return c&&c.value==="bad";});   // "no sé" o sin marcar: bien
  send('benchy_done',{failed,filament:b.filament});
}
function viewBenchyResult(m){
  let h=header(T.benchy_result_title);
  if(!m.advice.length)return h+`<div class="notice">${ICON_OK}<span>${esc(T.benchy_all_ok)}</span></div><div class="actions"><div class="end"><button onclick="send('reset')">${esc(T.btn_new)}</button></div></div>`;
  h+=m.advice.map(([n,fix])=>`<section class="card">${H2(n)}<p style="margin:0">${esc(fix)}</p></section>`).join("");
  h+=`<p>${esc(m.steps.length?T.benchy_tests.replace("{steps}",m.steps.join(", ")):T.benchy_no_tests)}</p>`;
  const go=m.steps.length?`<button onclick="send('start',${esc(JSON.stringify({level:"problem",symptoms:m.symptoms,filament:m.filament}))})">${esc(T.btn_benchy_calibrate)}</button>`:"";
  return h+`<div class="actions"><button class="secondary" onclick="send('reset')">${esc(T.btn_new)}</button><div class="end">${go}</div></div>`
    +`<div class="tools"><div class="tools-row">${aiBtn(`,benchy:[${m.failed.map(f=>`'${f}'`).join(",")}]`)}</div><div class="diag" id="ai"></div></div>`;
}
function viewResume(m){
  return header()+`<div class="card"><p>${esc(m.text)}</p></div><div class="actions"><button class="secondary" onclick="askCancel()">${esc(T.btn_new)}</button><div class="end"><button onclick="send('resume')">${esc(T.btn_resume)}</button></div></div><div id="confirm"></div>`;
}
function viewDialog(m){
  let h=`<div class="dlg" aria-label="${esc(m.dialog)}"><div class="dlg-title">${esc(m.dialog)}</div>`;
  for(const g of m.groups){
    h+=`<div class="grp"><div class="grp-l">${esc(g.label)}</div>`;
    if(g.radio)h+=`<div class="radio"><span class="dot" aria-hidden="true"></span>${esc(g.radio)}<span class="sr"> (${esc(T.selected)})</span></div>`;
    else h+=g.rows.map(r=>{
      if(r[3]==="check")return `<div class="row"><span>${esc(r[0])}</span><span class="box" aria-hidden="true">&#10003;</span><span class="sr">${esc(T.checked)}</span></div>`;
      if(r[1]==="")return `<div class="row"><span>${esc(r[0])}</span><i class="empty">${esc(T.empty)}</i><span class="unit">${esc(r[2])}</span></div>`;
      return `<div class="row${!r[2]&&isNaN(r[1])?" txt":""}"><span>${esc(r[0])}</span><b>${esc(r[1])}</b><span class="unit">${esc(r[2])}</span></div>`;
    }).join("");
    if(g.rows&&g.rows.some(r=>r[1]===""))h+=`<p class="help">${esc(T.empty_hint)}</p>`;
    h+=`</div>`;
  }
  for(const c of m.checks)h+=`<div class="check"><span class="box" aria-hidden="true">&#10003;</span>${esc(c)}<span class="sr"> (${esc(T.checked)})</span></div>`;
  return h+`<div class="dlg-ok" aria-hidden="true"><span>${esc(T.dlg_ok)}</span></div></div>`;
}
function viewStep(m){
  let h=header(m.progress+" · "+m.title,true,true);
  h+=`<ol class="stepper" aria-label="${esc(m.progress)}">`+m.steps.map((s,i)=>`<li class="${i<m.current?"done":i===m.current?"cur":""}" title="${esc(s)}" ${i===m.current?'aria-current="step"':""}><span class="sr">${esc(s)}</span></li>`).join("")+`</ol>`;
  if(m.why)h+=`<div class="notice">${ICON_INFO}<span>${esc(m.why)}</span></div>`;
  if(m.review)h+=`<section class="card"><p style="margin-top:0">${esc(T.review_note)}</p><button class="secondary" onclick="askRepeat()">${esc(T.btn_repeat)}</button></section>`;
  if(m.undone)h+=`<section class="card"><p style="margin-top:0">${esc(T.undone_note)}</p><ul class="help">${m.undone.map(([n,v])=>`<li><b>${esc(n)}</b>: ${esc(v)}</li>`).join("")}</ul><button class="secondary" onclick="send('redo',{at:${m.current},all:true})">${esc(T.btn_redo)}</button></section>`;
  if(m.save){   // la prueba crea un proyecto nuevo: antes, guardar el filamento (el plugin no puede)
    const nm=`<b class="pname">${esc(m.save.name)}</b>`;
    h+=`<section class="card" aria-labelledby="save-t"><h2 id="save-t" style="font-size:14px;margin:0 0 8px">${esc(T.save_title)}</h2><p class="help" style="margin-top:0">${esc(T.save_why)}</p>`;
    h+=`<ol class="howto"><li>${esc(T.save_open)}</li><li>${esc(T.save_click)}</li><li>${esc(m.save.new?T.save_name_new:T.save_name_same).replace("{name}",nm)}</li></ol></section>`;
    h+=`<div class="actions"><button class="secondary" onclick="askCancel()">${esc(T.btn_cancel)}</button>`;
    h+=`<div class="end">${m.can_back?`<button class="secondary" onclick="send('prev')">${esc(T.btn_back)}</button>`:""}<button onclick="send('check_saved')">${esc(T.btn_saved)}</button></div></div><div id="confirm"></div>`;
    return h+tools(true,true);
  }
  h+=tip("purpose",ICON_INFO,T.purpose_title,m.purpose);
  if(m.caution)h+=`<div class="notice warn" role="note">${ICON_WARN}<span>${esc(m.caution)}</span></div>`;
  if(m.plates){
    h+=tip("how",ICON_HELP,T.how_title,m.how);
    h+=`<fieldset class="field" style="border:0;padding:0" aria-describedby="plate-err"><legend style="font-weight:600;margin-bottom:4px">${esc(T.plate_legend)}</legend><div class="chips">`;
    h+=m.plates.map(p=>`<label class="chip"><input type="radio" name="plate" value="${esc(p.id)}" ${p.id===m.plate?"checked":""} onchange="pickPlate()"><span>${esc(p.label)}</span></label>`).join("");
    h+=`</div><p class="help" id="plate-cur"></p><p class="error" id="plate-err" aria-live="polite"></p></fieldset>`;
    h+=`<div class="field" id="bed-f"><label for="r">${esc(m.ask)}</label><input id="r" type="number" step="1" inputmode="numeric" aria-describedby="r-help r-err">`;
    h+=`<p class="help" id="r-help"></p><p class="error" id="r-err" aria-live="polite"></p></div>`;
  }else if(m.xy){
    h+=tip("how",ICON_HELP,T.how_title,m.how);
    h+=`<p class="help">${esc(T.xy_current.replace("{contour}",m.process.xy_contour_compensation??0).replace("{hole}",m.process.xy_hole_compensation??0))}</p>`;
    h+=["o","oy"].map(id=>`<div class="field"><label for="${id}">${esc(id==="o"?T.xy_outer_x:T.xy_outer_y)}</label><input id="${id}" type="number" step="any" min="18" max="22" inputmode="decimal" aria-describedby="${id}-err"><p class="error" id="${id}-err" aria-live="polite"></p></div>`).join("");
    h+=`<div class="field"><label for="r">${esc(m.ask)}</label><input id="r" type="number" step="any" inputmode="decimal" min="${m.min}" max="${m.max}" aria-describedby="r-help r-err">`;
    h+=`<p class="help" id="r-help">${esc(m.range)}</p><p class="error" id="r-err" aria-live="polite"></p></div>`;
  }else if(m.measure){
    h+=`<section class="card"><p style="margin:0">${esc(T.i_measure_part)}</p></section>`+tip("how",ICON_HELP,T.how_title,m.how);
    h+=`<div class="field"><label for="e">${esc(T.ask_expected)}</label><input id="e" type="number" step="any" min="0" inputmode="decimal"></div>`;
    h+=`<div class="field"><label for="r">${esc(m.ask)}</label><input id="r" type="number" step="any" min="0" inputmode="decimal" aria-describedby="r-err"><p class="error" id="r-err" aria-live="polite"></p></div>`;
  }else{
    h+=`<section class="card"><ol class="howto"><li>${esc(T.i_open.replace("{menu}",m.menu))}</li>`;
    h+=`<li>${esc(T.i_dialog.replace("{dialog}",m.dialog))}${viewDialog(m)}</li>`;
    h+=`<li><b>${esc(T.i_ok)}</b></li><li>${esc(T.i_print)}</li><li>${esc(T.i_measure)}</li></ol><p class="help">${esc(T.keep_changes)}</p>`;
    if(m.can_launch)h+=`<button class="secondary" onclick="send('launch')">${esc(T.btn_launch)}</button>`;
    h+=`</section>`+tip("how",ICON_HELP,T.how_title,m.how,m.example);
    if(m.choices){
      h+=`<fieldset class="field" style="border:0;padding:0" aria-describedby="${m.read?"r-guide ":""}r-err"><legend style="font-weight:600;margin-bottom:4px">${esc(m.ask)}</legend>${readGuide(m)}<div class="chips">`;
      h+=m.choices.map(c=>`<label class="chip"><input type="${m.multi?"checkbox":"radio"}" name="r" value="${c[0]}"><span>${esc(c[1])}${m.unit?" "+esc(m.unit):""}</span></label>`).join("");
      h+=`</div><p class="error" id="r-err" aria-live="polite"></p></fieldset>`;
    }else{
      h+=`<div class="field"><label for="r">${esc(m.ask)}</label><input id="r" type="number" step="any" inputmode="decimal" min="${m.min}" max="${m.max}" aria-describedby="r-help r-err">`;
      h+=`<p class="help" id="r-help">${esc(m.range)}</p><p class="error" id="r-err" aria-live="polite"></p></div>`;
    }
  }
  h+=`<fieldset class="preview" id="preview" hidden><legend>${esc(T.will_save)}</legend><div id="preview-v"></div><p class="help" id="preview-f"></p><div id="preview-limit" role="status"></div><p class="help">${esc(T.edit_hint)}</p></fieldset>`;
  h+=`<div class="actions"><button class="secondary" onclick="askCancel()">${esc(T.btn_cancel)}</button>`;
  h+=`<div class="end">${m.can_back?`<button class="secondary" onclick="send('prev')">${esc(T.btn_back)}</button>`:""}<button id="next" onclick="submitReading()">${esc(T.btn_next)}</button></div></div><div id="confirm"></div>`;
  return h+tools(true,true);
}
// Cómo leer los bloques de flujo, junto a ellos; con filamento transparente, un aviso.
const readGuide=m=>m.read?`<ul class="help read" id="r-guide">${m.read.map(l=>`<li>${esc(l)}</li>`).join("")}</ul>`+(m.read_warn?`<div class="notice warn">${ICON_WARN}<span>${esc(m.read_warn)}</span></div>`:""):"";
// Paso de cama: la placa elegida fija el rango, la sugerencia y si se puede seguir.
const plateOf=()=>{const c=document.querySelector('input[name=plate]:checked');return c?last.plates.find(p=>p.id===c.value):null;};
function pickPlate(){
  const p=plateOf(),r=$("r");if(!p)return;
  $("plate-err").textContent="";
  $("plate-cur").textContent=T.plate_current.replace("{t}",p.current)+(p.at_floor?" "+T.plate_at_floor:"");
  $("bed-f").hidden=p.unsupported;$("next").disabled=p.unsupported;
  if(p.unsupported){$("plate-err").textContent=T.plate_unsupported;$("preview").hidden=true;return;}
  last.min=p.min;last.max=p.max;r.min=p.min;r.max=p.max;
  $("r-help").textContent=T.range.replace("{min}",p.min).replace("{max}",p.max);
  r.value=p.suggest;validReading(false);preview();
}
function extra(){
  if(last.multi)return {picks:[...document.querySelectorAll("input[name=r]:checked")].map(i=>parseFloat(i.value))};   // el plugin deriva la lectura
  if(last.xy)return {outer_x:parseFloat($("o").value),outer_y:parseFloat($("oy").value)};
  if(last.measure)return {model:$("e").value.trim(),real:$("r").value.trim()};   // el plugin divide en decimal
  const p=last.plates?plateOf():null;return p?{plate:p.id}:{};
}
// Ancho exterior del paso xy: mismo rango que valida el plugin (18-22 mm).
function validOuter(show){
  let ok=true;
  for(const id of ["o","oy"]){
    const o=$(id),v=parseFloat(o.value),bad=isNaN(v)||v<18||v>22;
    if(show||o.value!==""){o.setAttribute("aria-invalid",bad?"true":"false");$(id+"-err").textContent=bad?(o.value===""?T.err_empty:T.err_range.replace("{min}",18).replace("{max}",22)):"";}
    if(bad)ok=false;
  }
  return ok;
}
function readingValue(){
  if(last.measure){const e=parseFloat($("e").value),r=parseFloat($("r").value);return e>0&&r>0?String(100*r/e):"";}
  if(last.choices){const c=document.querySelector('input[name=r]:checked');return c?c.value:"";}
  return $("r").value.trim();
}
// La vista previa vieja no cuenta: al cambiar la entrada se desactiva (y sus ediciones se olvidan),
// y solo se pinta la respuesta a la última petición (seq).
let pvTimer=null,pvSeq=0;
function dropPreview(){clearTimeout(pvTimer);++pvSeq;}   // auditoría 2.2: ninguna respuesta pendiente vale ya
function preview(){
  clearTimeout(pvTimer);
  document.querySelectorAll("#preview-v input").forEach(i=>{i.disabled=true;delete i.dataset.edited;});
  const seq=++pvSeq;
  pvTimer=setTimeout(()=>{const v=readingValue();if(v!==""&&!isNaN(parseFloat(v)))orca.postMessage({action:"preview",value:parseFloat(v),extra:extra(),seq:seq});else $("preview").hidden=true;},150);
}
function validReading(show){
  const m=last,v=readingValue(),err=$("r-err");
  let msg="";
  if(m.plates&&!plateOf()){if(show)$("plate-err").textContent=T.err_plate;return false;}
  if(m.xy&&!validOuter(show))return false;
  if(v===""||isNaN(parseFloat(v)))msg=m.choices?T.err_pick:T.err_empty;
  else if(parseFloat(v)<m.min-1e-9||parseFloat(v)>m.max+1e-9)msg=m.measure?T.err_ratio:T.err_range.replace("{min}",m.min).replace("{max}",m.max);
  if(show||v!==""){if(!m.choices)$("r").setAttribute("aria-invalid",msg?"true":"false");err.textContent=msg;}
  return !msg;
}
// Solo lo que el usuario editó a mano: lo demás lo calcula el plugin con la última lectura.
function overrides(){
  const o={};let ok=true;
  document.querySelectorAll("#preview-v input[data-edited]:not([disabled])").forEach(i=>{
    const v=parseFloat(i.value),lo=i.min===""?-Infinity:parseFloat(i.min),hi=i.max===""?Infinity:parseFloat(i.max);
    const empty=i.value.trim()==="",bad=empty||isNaN(v)||v<lo||v>hi;
    i.setAttribute("aria-invalid",bad?"true":"false");
    $(i.id+"-err").textContent=bad?(empty?T.err_empty:T.err_range.replace("{min}",i.min||"−∞").replace("{max}",i.max||"∞")):"";
    if(bad)ok=false;else o[i.dataset.key]=v;
  });
  return ok?o:null;
}
// Revisar un paso ya hecho (Atrás): se pinta lo que se puso; solo si el usuario toca algo se manda como corrección.
// Igual con un paso deshecho (prior): sin tocarlo, Siguiente recupera esa lectura.
let TOUCHED=false;
const was=m=>m.review||m.prior;
$("app").addEventListener("input",e=>{if(e.target.matches("input[name=r],input[name=plate],#r,#e,#o,#oy,#preview-v input"))TOUCHED=true;});
function fillReview(m){
  const {reading:v,extra:x}=was(m);
  if(m.choices){const on=x.picks||[v];document.querySelectorAll("input[name=r]").forEach(i=>{i.checked=on.includes(parseFloat(i.value));});}
  else if(m.measure){$("e").value=x.model??"";$("r").value=x.real??"";}
  else{
    if(m.plates){document.querySelectorAll("input[name=plate]").forEach(i=>{i.checked=i.value===x.plate;});pickPlate();}
    if(m.xy){$("o").value=x.outer_x;$("oy").value=x.outer_y;}
    $("r").value=v;
  }
  preview();
}
function submitReading(){
  if(last.review&&!TOUCHED){send("next");return;}
  if(last.prior&&!TOUCHED){send("redo",{at:last.current});return;}
  const o=overrides();
  if(o===null){document.querySelector('#preview-v input[aria-invalid=true]').focus();return;}
  if(validReading(true))send("reading",{at:last.current,value:parseFloat(readingValue()),overrides:o,extra:extra()});
  else if(last.xy&&!validOuter(false))document.querySelector('#o[aria-invalid=true],#oy[aria-invalid=true]').focus();
  else (last.choices||(last.plates&&!plateOf())?document.querySelector('input[name=r],input[name=plate]'):$("r")).focus();
}
let OPENER=null;
function closeConfirm(){$("confirm").innerHTML="";if(OPENER)OPENER.focus();}
function askCancel(){
  OPENER=document.activeElement;
  $("confirm").innerHTML=`<div class="confirm" role="alertdialog" aria-label="${esc(T.confirm_reset)}" onkeydown="if(event.key==='Escape')closeConfirm()"><p>${esc(T.confirm_reset)}</p><div class="actions"><button class="secondary" id="no" onclick="closeConfirm()">${esc(T.btn_back)}</button><div class="end"><button class="secondary" onclick="send('reset')">${esc(T.btn_keep)}</button><button onclick="send('restore')">${esc(T.btn_restore)}</button></div></div></div>`;
  $("no").focus();
}
function askRepeat(){
  OPENER=document.activeElement;
  $("confirm").innerHTML=`<div class="confirm" role="alertdialog" aria-label="${esc(T.confirm_repeat)}" onkeydown="if(event.key==='Escape')closeConfirm()"><p>${esc(T.confirm_repeat)}</p><div class="actions"><button class="secondary" id="no" onclick="closeConfirm()">${esc(T.btn_back)}</button><div class="end"><button onclick="send('back')">${esc(T.btn_repeat)}</button></div></div></div>`;
  $("no").focus();
}
// La pasada fina contradice a la gruesa: se reenvía la lectura con la respuesta.
// Reenvía la lectura que la causó (m.pending): sirve también tras el aviso de cambios, sin la pantalla del paso.
let DOUBT=null;
function answerDoubt(k){send(DOUBT.action,Object.assign({},DOUBT,{extra:Object.assign({},DOUBT.extra,{doubt:k})}));}
function showDoubt(m){
  DOUBT=m.pending;
  const onStep=!!$("next");     // sobre el paso: Escape vuelve a los bloques marcados; si no, al paso
  if(!onStep){last=m;$("app").innerHTML=header(T.name_flow_pass2)+`<div id="confirm"></div>`;}
  OPENER=$("next");
  const b=(k,v,c)=>`<button${c} onclick="answerDoubt('${k}')">${esc(T["btn_doubt_"+k].replace("{v}",v))}</button>`;
  $("confirm").innerHTML=`<div class="confirm ask" role="alertdialog" aria-label="${esc(m.text)}" onkeydown="if(event.key==='Escape')${onStep?"closeConfirm()":"send('resume')"}"><p>${esc(m.text)}</p><div class="doubt">${b("same",m.same,"")}${b("clear",m.clear,' class="secondary"')}${b("unsure",m.same,' class="secondary"')}</div></div>`;
  $("confirm").querySelector("button").focus();
}
// Ajuste / actual en Orca / resultado de la calibración (paso que lo calibró).
function driftTable(rows,session){
  return `<table><thead><tr><th>${esc(T.col_key)}</th><th>${esc(T.drift_col_current)}</th><th>${esc(session||T.drift_col_session)}</th></tr></thead><tbody>`
    +rows.map(r=>`<tr><td>${esc(r[0])}${r[3]?`<span class="help" style="display:block">${esc(r[3])}</span>`:""}</td><td class="num">${esc(r[1])}</td><td class="num"><b>${esc(r[2])}</b></td></tr>`).join("")+`</tbody></table>`;
}
let PENDING=null;   // la acción que esperaba (lectura o guardar): se reenvía con la elección
function viewDrift(m){
  PENDING=m.pending;
  const p=m.printed;   // la pregunta es con qué se imprimió la pieza, no qué se descartó
  return header(p?T.printed_title:m.start?T.drift_title_start:T.drift_title)+`<div class="notice warn" role="alert">${ICON_WARN}<span>${esc(m.text||T.drift_text)}</span></div><section class="card">${driftTable(m.rows,p?T.printed_col:m.start&&T.drift_col_start)}${p||m.start?"":`<p class="help">${esc(T.drift_kept)}</p>`}</section>`
    +`<div class="actions"><button class="secondary" onclick="resolveDrift('current')">${esc(p?T.printed_use_current:T.drift_use_current)}</button><div class="end"><button onclick="resolveDrift('session')">${esc(p?T.printed_use_session:m.start?T.drift_use_start:T.drift_use_session)}</button></div></div>`;
}
let TARGET=null;   // la acción que se paró: con «es mi copia» se reenvía con ese nombre
function viewTarget(m){
  TARGET=m;
  return header(m.title||T.target_title)+`<div class="notice warn" role="alert">${ICON_WARN}<span>${esc(m.text)}</span></div>`
    +`<div class="actions"><button class="secondary" onclick="send('resume')">${esc(m.no)}</button><div class="end"><button onclick="send(TARGET.pending.action,Object.assign({},TARGET.pending,{[TARGET.key]:TARGET.active}))">${esc(m.yes)}</button></div></div>`;
}
function resolveDrift(choice){send(PENDING.action,Object.assign({},PENDING,{drift:choice}));}
function viewSummary(m){
  let h=header(T.summary)+`<section class="card"><table><thead><tr><th>${esc(T.col_key)}</th><th>${esc(T.col_old)}</th><th>${esc(T.col_new)}</th></tr></thead><tbody>`;
  for(const r of m.rows)h+=`<tr><td>${esc(r[0])}</td><td class="num">${esc(r[1])}</td><td class="num"><b>${esc(r[2])}</b></td></tr>`;
  h+=`</tbody></table></section>`;
  if(m.guide&&m.guide.length)h+=`<section class="card"><h2 style="font-size:14px;margin:0 0 8px">${esc(T.guide_title)}</h2><table><thead><tr><th>${esc(T.col_key)}</th><th>${esc(T.drift_col_current)}</th><th>${esc(T.col_new)}</th></tr></thead><tbody>`
    +m.guide.map(r=>`<tr><td>${esc(r[0])}</td><td class="num">${esc(r[1])}</td><td class="num"><b>${esc(r[2])}</b></td></tr>`).join("")
    +`</tbody></table><p class="help">${esc(T.xy_where)}</p><p class="help">${esc(T.xy_not_saved)}</p></section>`;
  if(m.unused&&m.unused.length)h+=`<section class="card"><h2 style="font-size:14px;margin:0 0 8px">${esc(T.unused_title)}</h2>${driftTable(m.unused)}<button class="secondary" onclick="send('use_calibrated')">${esc(T.use_calibrated)}</button></section>`;
  h+=`<fieldset class="basic"><legend>${esc(T.basic_info)}</legend>`;
  h+=`<div class="bf name"><label for="pname">${esc(T.name_label)}</label><input id="pname" type="text" value="${esc(m.name)}" required></div>`;
  h+=`<p class="help">${esc(T.basic_hint)}</p>`;
  h+=`<datalist id="types">${m.types.map(t=>`<option value="${esc(t)}">`).join("")}</datalist>`;
  h+=`<datalist id="vendors">${m.vendors.map(t=>`<option value="${esc(t)}">`).join("")}</datalist>`;
  for(const [k,label,kind,v,unit,lo,hi] of m.basic){
    const id="b-"+k,attrs=`id="${id}" data-key="${esc(k)}" data-kind="${kind}" aria-describedby="${id}-err"`;
    let ctl;
    if(kind==="bool")ctl=`<input type="checkbox" ${attrs} ${v==="1"?"checked":""}>`;
    else if(kind==="color")ctl=`<span class="color-row"><button type="button" id="pick" class="pick" aria-labelledby="pick-l pick" onclick="$('color').click()"></button><button type="button" id="clear" class="secondary" onclick="pickColor('')">${esc(T.clear)}</button><input id="color" class="sr" type="color" value="${esc(v||"#FFFFFF")}" tabindex="-1" aria-hidden="true" oninput="pickColor(this.value)"></span>`;
    else if(kind==="type"||kind==="text")ctl=`<input type="text" ${attrs} value="${esc(v)}" list="${kind==="type"?"types":"vendors"}" required>`;
    else ctl=`<input type="number" ${attrs} value="${esc(v)}" step="${kind==="int"?1:"any"}" inputmode="decimal" ${lo!==null?`min="${lo}"`:""} ${hi!==null?`max="${hi}"`:""}>`;
    h+=`<div class="bf"><label ${kind==="color"?'id="pick-l" for="pick"':`for="${id}"`}>${esc(label)}</label>${ctl}<span class="unit">${esc(unit)}</span>`;
    if(k==="filament_vendor")h+=`<p class="help full">${esc(T.vendor_hint)}</p>`;
    h+=`<p class="error full" id="${id}-err" aria-live="polite"></p></div>`;
    if(kind==="color")COLOR0=v;
  }
  h+=`</fieldset><div class="actions"><button class="secondary" onclick="askCancel()">${esc(T.btn_cancel)}</button><div class="end">${m.can_back?`<button class="secondary" onclick="send('prev')">${esc(T.btn_back)}</button>`:""}<button onclick="finish()">${esc(T.btn_finish)}</button></div></div><div id="confirm"></div>`;
  return h+tools(true,false);
}
// Como el editor de filamento de Orca: "Pick…" si no hay color.
let COLOR="",COLOR0="";
function pickColor(c){
  COLOR=c;
  $("pick").innerHTML=c?`<span class="swatch" style="background:${esc(c)}" aria-hidden="true"></span>${esc(c.toUpperCase())}`:esc(T.pick);
  $("clear").hidden=!c;
}
function basicValues(){
  const out={};let first=null;
  document.querySelectorAll(".basic [data-key]").forEach(i=>{
    let v,bad=false;
    if(i.dataset.kind==="bool")v=i.checked?"1":"0";
    else{
      v=i.value.trim();
      if(i.type==="number")bad=v===""||!i.checkValidity();
      else bad=v==="";
    }
    i.setAttribute("aria-invalid",bad?"true":"false");
    $(i.id+"-err").textContent=bad?(i.type==="number"&&v!==""?T.err_range.replace("{min}",i.min||"−∞").replace("{max}",i.max||"∞"):T.err_empty):"";
    if(bad&&!first)first=i;
    out[i.dataset.key]=v;
  });
  out.default_filament_colour=COLOR;
  if(first){first.focus();return null;}
  return out;
}
function finish(){
  const b=basicValues();
  if(b)send("finish",{name:$("pname").value,basic:b});
}
function viewDone(m){
  const kind=m.error?"err":m.warn?"warn":"",icon=m.error?ICON_ERR:m.warn?ICON_WARN:ICON_OK;
  return header()+`<div class="notice ${kind}" ${kind?'role="alert"':""}>${icon}<span>${esc(m.text)}</span></div><div class="actions"><div class="end"><button onclick="send('reset')">${esc(T.btn_new)}</button></div></div>`+(m.error?tools(false,true):"");
}
// Diagnóstico para reportar un bug: no pasa por send() (no bloquea la pantalla) y no se envía a ningún lado.
// Herramientas (exportar, diagnóstico): una fila aparte, debajo de las acciones; su resultado va debajo de la fila.
const diagBtn=()=>`<button class="secondary" onclick="orca.postMessage({action:'diagnostic'})">${esc(T.btn_diag)}</button>`;
const tools=(ai,diag)=>`<div class="tools"><div class="tools-row">${ai?aiBtn():""}${diag?diagBtn():""}</div>${ai?'<div id="ai" class="diag"></div>':""}${diag?'<div id="diag" class="diag"></div>':""}</div>`;
// Exportar para pedir consejo a una IA: como el diagnóstico, no bloquea la pantalla y solo se copia.
const aiBtn=(a="",of="")=>`<button class="secondary"${of?` aria-describedby="${of}"`:""} onclick="aiAt(this);orca.postMessage({action:'ai_report'${a}})">${esc(T.btn_ai)}</button>`;
// El resultado va justo debajo del botón pulsado: en el historial largo, al final quedaba fuera de la vista.
function aiAt(b){const box=$("ai");if(box){box.innerHTML="";b.parentNode.after(box);}}
// El webview de Orca puede no tener portapapeles: `manual` muestra el texto para copiarlo a mano.
const clip=(t,ok,manual)=>{try{navigator.clipboard.writeText(t).then(ok,manual);}catch(e){manual();}};
// Se copia directo; solo si no se puede aparece el texto editable, con las notas y el botón Copiar.
function showAi(t){
  const box=$("ai");if(!box)return;
  clip(t,()=>{box.innerHTML=`<p class="help">${esc(T.ai_copied)}</p>`;box.scrollIntoView({block:"nearest"});announce(T.ai_copied);},()=>{
    box.innerHTML=`<label for="ai-t" class="help">${esc(T.ai_edit)}</label><textarea id="ai-t" rows="12">${esc(t)}</textarea><label for="ai-n" class="help">${esc(T.ai_notes)}</label><textarea id="ai-n" rows="3"></textarea><button class="secondary" onclick="copyAi()">${esc(T.btn_copy)}</button><p class="help" id="ai-s" role="status"></p>`;
    $("ai-t").focus();
  });
}
function copyAi(){
  const n=$("ai-n").value.trim(),t=$("ai-t").value+(n?`\n## ${T.ai_notes}\n\n${n}\n`:""),st=$("ai-s");
  const ok=()=>{st.textContent=T.ai_copied;};   // #ai-s ya es role=status
  const manual=()=>{st.textContent=T.diag_manual;$("ai-n").value="";const a=$("ai-t");a.value=t;a.focus();a.select();};   // las notas pasan al texto
  clip(t,ok,manual);
}
function showDiag(t){
  const box=$("diag");if(!box)return;
  const ok=()=>{box.innerHTML=`<p class="help">${esc(T.diag_copied)}</p>`;announce(T.diag_copied);};
  const manual=()=>{box.innerHTML=`<label for="diag-t" class="help">${esc(T.diag_manual)}</label><textarea id="diag-t" readonly rows="8">${esc(t)}</textarea>`;const a=$("diag-t");a.focus();a.select();};
  clip(t,ok,manual);
}
const VIEWS={start:viewStart,resume:viewResume,step:viewStep,summary:viewSummary,done:viewDone,drift:viewDrift,target:viewTarget,benchy:viewBenchy,benchy_result:viewBenchyResult};
function render(m){
  if(m.screen==="i18n"){T=m.t;TIPS=m.tips!==false;DOCKED=m.docked===true;document.title=T.title;document.documentElement.lang=m.lang||"en";return;}
  if(m.screen==="diagnostic"){showDiag(m.text);return;}
  if(m.screen==="ai_report"){showAi(m.text);return;}
  if(m.screen==="catalog"){if(last&&last.screen==="start")refreshCatalog(m);return;}
  if(m.screen==="preview"){
    const p=$("preview");if(!p||(m.seq!==undefined&&m.seq!==pvSeq))return;   // respuesta vieja
    p.hidden=!m.fields.length;
    p.querySelector("legend").textContent=m.guide?T.xy_result:T.will_save;
    // La guía (xy) se copia a mano al perfil de proceso: solo lectura.
    const lim=(a,v)=>v===null||v===undefined?"":` ${a}="${esc(v)}"`;
    $("preview-v").innerHTML=m.fields.map(f=>{const id="ov-"+esc(f[0]);return `<div class="pf"><label for="${id}">${esc(f[1])}</label><input id="${id}" data-key="${esc(f[0])}" type="number"${lim("min",f[4])}${lim("max",f[5])} step="any" inputmode="decimal" value="${esc(f[2])}"${m.guide?" readonly":""} oninput="this.dataset.edited=1" aria-describedby="${id}-err"><span class="unit">${esc(f[3])}</span><p class="error full" id="${id}-err" aria-live="polite"></p></div>`;}).join("");
    if(was(last)&&!TOUCHED)for(const [k,v] of Object.entries(was(last).overrides||{})){const i=$("ov-"+k);if(i){i.value=v;i.dataset.edited=1;}}
    $("preview-f").textContent=last.prior&&!TOUCHED?"":m.formula||"";   // lo recuperado no se recalcula
    // Solo se reescribe si el aviso cambia: cada tecla repinta la vista previa y no debe repetirlo.
    const lm=$("preview-limit"),lt=m.limit||"";
    if(lm.dataset.t!==lt){lm.dataset.t=lt;lm.innerHTML=lt?`<div class="notice warn">${ICON_WARN}<span>${esc(lt)}</span></div>`:"";}
    p.querySelectorAll("input").forEach(i=>i.addEventListener("keydown",e=>{if(e.key==="Enter")submitReading();}));
    return;
  }
  if(m.screen==="doubt"){busy=false;document.querySelectorAll("button").forEach(b=>b.disabled=false);showDoubt(m);return;}   // sin repintar: los bloques marcados siguen
  busy=false;last=m;TOUCHED=false;dropPreview();
  $("app").innerHTML=(VIEWS[m.screen]||(()=>""))(m);
  if(m.screen!=="done"&&m.notice)(document.querySelector(".stepper")||document.querySelector(".sub")||document.querySelector("h1")).insertAdjacentHTML("afterend",notice(m));
  announce(m.error||m.warn?"":m.screen==="done"?m.text:m.notice);   // los errores y avisos ya son role=alert
  if(m.screen==="start")fillFil(m.filament);
  if(m.screen==="summary")pickColor(COLOR0);
  if(m.screen==="step"){
    const inputs=document.querySelectorAll(m.choices?"input[name=r]":"#r,#e,#o,#oy");
    inputs.forEach(i=>{i.addEventListener(m.choices?"change":"input",()=>{validReading(false);preview();});i.addEventListener("keydown",e=>{if(e.key==="Enter")submitReading();});});
    if(was(m)&&!m.save)fillReview(m);
    else if(m.plates){if(plateOf()){pickPlate();$("r").focus();}else document.querySelector('input[name=plate]').focus();return;}
    if(!was(m)&&!m.choices){$(m.measure?"e":m.xy?"o":"r").focus();return;}
  }
  const h1=document.querySelector("h1");if(h1)h1.focus({preventScroll:true});
}
orca.onMessage(render);
send("ready");
</script></body></html>"""


# ---------------------------------------------------------------------------
# Capacidad de Orca (solo dentro de Orca)
# ---------------------------------------------------------------------------

# Icono de la pestaña: 20x20, trazo blanco como las pestañas de Orca. Orca lo carga desde un
# archivo (nanosvg: sin clipPath), así que se escribe en el storage del plugin.
TAB_ICON = '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 20 20"><circle cx="10" cy="7" r="5.8" style="fill:none;stroke:#fff;stroke-width:1.2"/><circle cx="10" cy="7" r="3.7" style="fill:none;stroke:#F0892B;stroke-width:1.6"/><circle cx="10" cy="7" r="1.3" style="fill:#fff"/><path d="M10,12.8V16" style="fill:none;stroke:#F0892B;stroke-width:1.4"/><path d="M2,18.5h16M8,18.5v-4.2h0.8M12,18.5v-4.2h-0.8M15,18.5v-1.3M17,18.5v-1.3" style="fill:none;stroke:#fff;stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"/></svg>'

if orca is not None:

    def _tools():
        return getattr(orca.host, "tools", None)

    def _flag(obj, name):
        """Atributo o método booleano de un Preset."""
        v = getattr(obj, name, False)
        return bool(v() if callable(v) else v)

    def _call_tool(name, args):
        """Llama a un comando de Orca y espera si devuelve un job."""
        res = orca.host.tools.call(name, args)
        if isinstance(res, dict) and res.get("status") in ("running", "blocked_by_dialog"):
            res = orca.host.tools.call("app_wait", {"for": "job", "job": res["job"]})
        return res

    class FilamentWizard(orca.pages.PagesPluginCapabilityBase):
        """Pestaña fija en la ventana principal de Orca."""
        _q = None
        _lang = None
        _info = None    # orca.host.app_info(), leído en el hilo de UI
        _panel = None   # panel acoplado en Prepare (orca.host.ui.create_dock_panel), si está abierto

        def get_name(self):
            return "Filament Calibrator"

        def get_ui(self):
            return PAGE

        def get_icon(self):
            path = Path(orca.host.plugin.storage()) / "tab_icon.svg"
            if not path.exists() or path.read_text() != TAB_ICON:
                path.write_text(TAB_ICON)
            return str(path)

        def get_default_config(self):
            return dict(DEFAULT_CONFIG)

        def _config(self):
            try:
                stored = json.loads(self.get_config() or "{}")
            except (TypeError, ValueError):
                stored = {}
            return {**DEFAULT_CONFIG, **(stored if isinstance(stored, dict) else {})}

        # -- infraestructura ------------------------------------------------
        # Una sesión por instancia de Orca, bloqueada mientras la instancia siga abierta: dos Orca abiertos
        # calibran cada uno lo suyo. La de una instancia ya cerrada se ofrece a la siguiente que abra.
        def _sessions(self):
            folder = Path(orca.host.plugin.storage()) / "sessions"
            folder.mkdir(exist_ok=True)
            return folder

        def _session_file(self):
            own = self._sessions() / f"{INSTANCE}.json"
            lock = own.with_suffix(".lock")
            if lock not in _LOCKS:
                _LOCKS[lock] = try_lock(lock) or try_lock(lock)   # si se lo borraron al crearlo, otra vez
            return own

        def _adopt(self, own):
            """Sin sesión propia: toma una cuyo bloqueo nadie tiene (su instancia se cerró), o la de una
            versión anterior, que no tenía bloqueo. De paso borra los bloqueos de instancias cerradas sin sesión."""
            for lock in own.parent.glob("*.lock"):
                held = None if lock.with_suffix(".json").exists() or lock in _LOCKS else try_lock(lock)
                if held is not None:
                    held.close()
                    lock.unlink(missing_ok=True)
            for f in [*own.parent.glob("*.json"), own.parent.parent / "session.json"]:
                held = None if f == own else try_lock(f.with_suffix(".lock"))
                if held is None:
                    continue
                try:
                    f.rename(own)        # atómico: si otra instancia la tomó antes, falla y se sigue
                    return
                except OSError:
                    continue
                finally:
                    held.close()
                    f.with_suffix(".lock").unlink(missing_ok=True)

        def _load(self):
            own = self._session_file()
            if not own.exists():
                self._adopt(own)
            try:
                return Session.from_json(own.read_text())
            except (OSError, ValueError, TypeError):
                return None

        def _save(self, s):
            self._session_file().write_text(s.to_json())

        def _clear(self):
            self._session_file().unlink(missing_ok=True)

        def _prefs_file(self):
            return Path(orca.host.plugin.storage()) / "prefs.json"   # sobrevive a _clear(), a diferencia de la sesión

        def _prefs(self):
            try:
                data = json.loads(self._prefs_file().read_text())
            except (OSError, ValueError):
                return {}
            return data if isinstance(data, dict) else {}

        def _save_prefs(self, **values):
            self._prefs_file().write_text(json.dumps({**self._prefs(), **values}))

        def _process_xy(self):
            """Compensaciones X-Y del perfil de proceso activo; 0 si faltan o no son números."""
            try:
                process = orca.host.preset_bundle().current_process_preset()
                return {k: first_float(process.config_value(k), 0.0) for k in XY_KEYS}
            except Exception:
                return dict.fromkeys(XY_KEYS, 0.0)

        def _step_ctx(self, s):
            if s.step == "pa":
                return self._pa_ctx(s)
            if s.step == "bed":
                return {"plate": self._default_plate()}
            if s.step == "xy":
                if not s.xy_base:           # la base con la que se imprime el cubo: se compara al registrar
                    s.xy_base = self._process_xy()
                    self._save(s)
                return {"process": self._process_xy()}
            return {}

        def _pa_ctx(self, s):
            """Con PA adaptativa Orca ignora la PA fija. ponytail: cualquier variante activa basta para avisar."""
            preset = orca.host.preset_bundle().current_filament_presets()[s.slot - 1]
            raw = config_or_none(preset, "adaptive_pressure_advance")
            return {"caution": "pa_adaptive"} if "1" in str(raw or "").split(",") else {}

        def _step_extra(self, s, msg, tr):
            """Datos del paso que manda la página, más los de Orca que el cálculo necesita."""
            extra = page_extra(s.step, msg, tr)
            # Una respuesta dada con otro flujo de base no confirma la cifra de ahora: se vuelve a preguntar (V5-3).
            if msg.get("doubt_base", fmt(_flow(s.current()))) != fmt(_flow(s.current())):
                extra.pop("doubt", None)
            if s.step in FLOW0_STEPS:
                flow0 = s.launched.get(s.step) or self._flow0(s)     # la de la prueba que generó el plugin
                if flow0:
                    extra["flow0"] = flow0
            if s.step == "xy":
                cur = s.xy_base or self._process_xy()
                extra.update(cur_contour=cur["xy_contour_compensation"], cur_hole=cur["xy_hole_compensation"])
            return extra

        def _flow0(self, s):
            preset = orca.host.preset_bundle().current_filament_presets()[s.slot - 1]
            return first_float(variant_get(config_or_none(preset, "filament_flow_ratio"), 0), None)

        def _default_plate(self):
            try:
                bed = orca.host.preset_bundle().full_config_value("curr_bed_type")
            except Exception:
                bed = None
            return default_plate(bed, self._prefs().get("last_plate"))

        def _history_file(self):
            return Path(orca.host.plugin.storage()) / "history.json"

        def _history_entry(self, msg, tr):
            """La entrada que se mostró: por su id, que no cambia si otra calibración se guarda antes (V8-2)."""
            history = self._history()
            if "id" not in msg:                     # sin id (mensajes de antes): la posición
                return history[int(msg["index"])]
            entry = next((e for e in history if history_id(e) == msg["id"]), None)
            if entry is None:
                raise ValueError(tr["err_history_changed"])
            return entry

        def _history(self):
            """Calibraciones terminadas, la más reciente primero. Archivo dañado -> vacío."""
            try:
                data = json.loads(self._history_file().read_text())
            except (OSError, ValueError):
                return []
            return data if isinstance(data, list) else []

        def _remember(self, s, name, applied):
            try:
                printer = orca.host.preset_bundle().current_printer_preset().name
            except Exception:
                printer = ""
            # Lo que se escribió de verdad (con lo editado en el resumen) y las lecturas que lo explican.
            entry = {"date": date.today().isoformat(), "filament": s.copy or s.filament, "name": name, "printer": printer,
                     "origin": s.origin,
                     "values": applied, "readings": [{k: v for k, v in r.items() if k != "undo"} for r in s.readings],
                     **{k: getattr(s, k) for k in HISTORY_FIELDS}}
            # ponytail: tope fijo; si alguien necesita más, paginar.
            self._history_file().write_text(json.dumps([entry, *self._history()][:HISTORY_MAX]))

        def on_message(self, msg):
            # Hilo de UI: único sitio donde app_info() es válido. El trabajo va a un hilo propio
            # porque begin_update() bloquea mientras Orca selecciona el preset en la UI.
            if isinstance(msg, str):
                msg = json.loads(msg)
            if self._lang is None:
                try:
                    self._info = dict(orca.host.app_info())
                    self._lang = lang_of(self._info.get("language"))
                except Exception:
                    self._lang = "en"
            if self._q is None:
                self._q = queue.Queue()
                threading.Thread(target=self._work, name="filament-calibrator", daemon=True).start()
            self._q.put(msg)

        def _work(self):
            # ponytail: un solo hilo para toda la vida de Orca; los mensajes se atienden en orden.
            while True:
                msg = self._q.get()
                try:
                    self._serve(msg, I18N[self._lang or "en"])
                finally:
                    self._q.task_done()

        def _post(self, data):
            """Una pantalla va a todas las vistas abiertas: la pestaña y el panel."""
            self.post_message(data)     # thread-safe en Orca (CallAfter)
            if self._panel is not None:
                self._panel.post(data)

        def _post_to(self, view, data):
            """Solo a la vista que preguntó (p. ej. sus textos al cargar)."""
            (self._panel.post if view == "panel" and self._panel is not None else self.post_message)(data)

        def _from_panel(self, msg):
            msg = json.loads(msg) if isinstance(msg, str) else msg
            self.on_message({**msg, "view": "panel"})

        def _panel_closed(self, *_):
            # Hilo de UI: no tocar _panel aquí; solo el hilo de trabajo lo cambia (en orden).
            self.on_message({"action": "panel_closed"})

        # -- lectura y escritura de presets (worker) -------------------------
        def _variant(self, slot, tr, preset=None):
            """(preset del slot, o `preset`, y la columna de la variante activa de la impresora)."""
            bundle = orca.host.preset_bundle()
            preset = preset or bundle.current_filament_presets()[slot - 1]
            i = variant_index(preset.config_value("filament_extruder_variant"),
                              bundle.current_printer_preset().config_value("printer_extruder_variant"))
            if i is None:
                raise ValueError(tr["variant_unknown"])
            return preset, i

        def _read_filament(self, tr):
            bundle = orca.host.preset_bundle()
            name = bundle.current_filament_preset_names()[0]
            preset, i = self._variant(1, tr)
            base = filament_base(preset, i, bundle.current_printer_preset())
            for key in BASIC:
                try:
                    base[key] = basic_display(key, bundle.full_config_value(key))
                except Exception:
                    pass
            bowden = bool(self._bowden(bundle))
            try:
                ftype = clean(bundle.full_config_value("filament_type"))
            except Exception:
                ftype = ""
            return name, base, bowden, filament_kind(ftype, name)

        def _catalog(self):
            """{marca: [filamentos visibles y compatibles con la impresora]} + selección actual."""
            bundle = orca.host.preset_bundle()
            fl = bundle.filaments
            cat = {}
            for i in range(fl.size()):
                p = fl.preset(i)
                if _flag(p, "is_default") or not _flag(p, "is_visible") or not _flag(p, "is_compatible"):
                    continue
                vendor = clean(p.config_value("filament_vendor")) or "Generic"
                cat.setdefault(vendor, []).append(p.label())
            cat = {v: sorted(set(names)) for v, names in sorted(cat.items(), key=lambda kv: kv[0].lower())}
            current = bundle.current_filament_preset_names()[0]
            vendor = next((v for v, names in cat.items() if current in names), next(iter(cat), ""))
            return cat, vendor, current

        def _apply(self, slot, values, tr, raw=None):
            """`raw`: valores ya serializados (p. ej. los que deshacen una prueba); mandan sobre `values`."""
            preset, i = self._variant(slot, tr)
            # Serializar todo antes de abrir la transacción: un error no deja nada a medias.
            values = {k: variant_set(preset.config_value(k), i, v) if k in KEYS else orca_value(k, v)
                      for k, v in values.items() if k not in (raw or {})}
            values.update(raw or {})
            tx = orca.host.preset.filament.begin_update(slot, "")
            for key, value in values.items():
                tx.set(key, value)
            tx.commit()

        def _write(self, s, values, tr, raw=None):
            """Escribe en el filamento de la sesión: queda sin guardar hasta que el usuario lo guarde."""
            self._apply(s.slot, values, tr, raw)
            s.unsaved = True

        def _check_target(self, s, msg, tr):
            """True si se puede escribir: el slot tiene el destino de la sesión, con su impresora y variante.
            Otro nombre solo si el usuario confirma que es su copia (Guardar de un preset de sistema pide otro
            nombre): parecerse no basta (V5-1). Otra impresora o variante: ValueError (V5-2)."""
            name = orca.host.preset_bundle().current_filament_preset_names()[s.slot - 1]
            target = s.copy or s.filament
            if name != target and msg.get("adopt") != name:
                self._ask(msg, "adopt", name, tr["target_q"].format(active=name, filament=target),
                          tr["target_yes"].format(active=name), tr["target_no"].format(filament=target), tr["target_title"])
                return False
            origin = self._origin(s.slot, tr)
            if not s.origin and msg.get("origin") != origin:    # sesión de antes de 0.2.6: no se sabe (V7-5)
                self._ask(msg, "origin", origin, tr["origin_q"].format(now=origin), tr["origin_yes"].format(now=origin),
                          tr["target_cancel"], tr["origin_title"])
                return False
            if s.origin and origin != s.origin:
                raise ValueError(tr["err_other_origin"].format(now=origin, origin=s.origin))
            if (name, origin) != (target, s.origin):
                s.copy, s.origin = name, origin
                self._save(s)
            return True

        def _ask(self, msg, key, value, text, yes, no, title):
            """Pantalla de confirmación: «sí» reenvía la acción parada con `key` = `value`; «no» no escribe nada."""
            self._post({"screen": "target", "key": key, "active": value, "pending": {k: v for k, v in msg.items() if k != "view"},
                        "title": title, "text": text, "yes": yes, "no": no})

        def _origin(self, slot, tr, preset=None):
            """Impresora y variante del extrusor: de ellas depende la columna en que se escribe."""
            preset, i = self._variant(slot, tr, preset)
            names = _strings(preset.config_value("filament_extruder_variant"))
            printer = orca.host.preset_bundle().current_printer_preset().name
            return printer + (f" · {names[i]}" if len(names) > 1 else "")

        def _filament(self, s):
            return orca.host.preset_bundle().current_filament_presets()[s.slot - 1]

        def _save_hint(self, s, tr):
            """Cómo guardar: un preset de sistema no se sobrescribe, Orca pide un nombre nuevo (propone «… - Copy»)."""
            preset = self._filament(s)
            new = bool(preset.is_system)
            return {"name": profile_name(s, tr) if new else preset.name, "new": new}

        # -- pantallas -------------------------------------------------------
        def _show_step(self, s, tr, notice=None, error=False):
            if s.done and s.look is None:
                cur, approx = s.base, approx_keys(s.readings)
                rows = [[tr.get(f"k_{k}", k), show_value(k, cur.get(k, "-"), tr),
                         show_value(k, v, tr) + (f" ({tr['approx']})" if k in approx else "")]
                        for k, v in s.values.items()]
                now = s.current()      # el formulario parte de lo calibrado (p. ej. la contracción)
                basic = [[k, tr[f"b_{k}"], kind, now.get(k, ""), unit, lo, hi]
                         for k, kind, unit, lo, hi in BASIC_FIELDS]
                unused = self._drift_rows(s, [(k, v, s.values.get(k)) for k, v in unused_calibrated(s).items()], tr)
                process = self._process_xy() if s.guide else {}
                guide = [[tr.get(f"k_{k}", k), show_value(k, fmt(process[k]), tr), show_value(k, v, tr)]
                         for k, v in s.guide.items()]
                self._post({"screen": "summary", "rows": rows, "name": profile_name(s, tr), "basic": basic, "unused": unused, "guide": guide,
                            "types": MATERIAL_TYPES, "vendors": list(self._catalog()[0]),
                            "notice": notice, "error": error, "can_back": s.can_look(s.pos - 1)})
                return
            if s.look is not None:      # solo mirar: ni prueba nueva ni guardar
                past, entry = s.at(s.look), s.readings[s.look]
                self._post({**step_view(past, tr, self._step_ctx(past)), "can_back": s.can_look(s.look - 1), "can_launch": False,
                            "notice": notice, "error": error,
                            "review": {k: entry[k] for k in ("reading", "extra", "overrides")}})
                return
            self._adopt_results(s, tr)
            view = step_view(s, tr, self._step_ctx(s))
            view["can_back"] = s.can_look(s.idx - 1)
            if entry := s.prior():
                view["prior"] = {"reading": entry["reading"], "extra": entry["extra"], "overrides": entry["saved"]}   # lo que se recupera
                view["undone"] = [[tr[f"name_{e['step']}"], describe(e["saved"], tr)] for e in copy.deepcopy(s).redo()]
            view.update(can_launch=_tools() is not None and s.step not in NO_TEST, notice=notice, error=error)
            if s.unsaved and s.step not in NO_TEST:     # la prueba crea un proyecto nuevo: antes, guardar
                view["save"] = self._save_hint(s, tr)
            self._post(view)

        def _adopt_results(self, s, tr):
            """Si Orca tiene resultados de pruebas deshechas (se guardaron antes de deshacerlas), se parte de ellos: son
            tuyos, no hay nada que preguntar."""
            names = orca.host.preset_bundle().current_filament_preset_names()
            if not s.undone or names[s.slot - 1] != (s.copy or s.filament):
                return
            try:
                rows = s.own_results(self._live_slot(s.slot, tr))
            except ValueError:      # variante desconocida: lo dice la acción que escriba
                return
            if rows:
                self._keep_current(s, {}, rows)
                self._save(s)

        def _show_start(self, tr, notice=None):
            s = self._load()
            if s is not None:
                self._post({"screen": "resume", "text": tr["resume"].format(
                    filament=s.filament, n=min(s.idx + 1, len(s.steps)), total=len(s.steps))})
                return
            cat, vendor, current = self._catalog()
            history = [[h.get("date", ""), h.get("name", ""), h.get("printer", ""), describe(h.get("values", {}), tr), history_id(h)]
                       for h in self._history()]
            self._post({"screen": "start", "catalog": cat, "vendor": vendor, "filament": current,
                        "symptoms": [[k, tr[f"sym_{k}"]] for k in SYMPTOMS], "history": history,
                        "tests": [[k, tr.get(f"custom_{k}") or tr[f"name_{k}"]] for k in CUSTOM],
                        "exclusive": list(CUSTOM_EXCLUSIVE), "flow_label": tr["name_flow_yolo"],
                        "notice": notice, "error": False})

        # Qué sesión exige cada acción: None = ninguna, "any" = alguna,
        # "active" = sin terminar, "done" = terminada. Lo demás -> pantalla de inicio.
        NEEDS = {"ready": None, "set_tips": None, "reset": None, "start": None, "reapply": None,
                 "resume": "any", "prev": "any", "next": "any", "back": "any", "restore": "any",
                 "preview": "active", "redo": "active", "launch": "active", "reading": "active", "check_saved": "active", "finish": "done", "use_calibrated": "done",
                 "dock": None, "panel_closed": None, "catalog": None, "diagnostic": None,
                 "ai_report": None, "benchy": None, "benchy_done": None}
        SILENT = ("preview", "set_tips", "panel_closed")  # la página no espera respuesta

        # Acciones que escriben en el filamento del slot: antes se comprueba que sea el de la sesión.
        WRITES = {"reading", "redo", "back", "check_saved", "finish", "restore", "use_calibrated", "launch"}

        def _handle(self, msg, tr):
            action = msg.get("action")
            s = self._load()
            need = self.NEEDS.get(action, "unknown")
            if need is None or (s is not None and need in ("any", "done" if s.done and s.look is None else "active")):
                if s is not None and action in self.WRITES and not self._check_target(s, msg, tr):
                    return
                getattr(self, f"_do_{action}")(msg, s, tr)
            elif action not in self.SILENT:
                # Sin sesión válida (p. ej. session.json borrado): la UI espera respuesta.
                self._show_start(tr)

        def _do_ready(self, msg, s, tr):
            view = msg.get("view", "tab")
            self._post_to(view, {"screen": "i18n", "t": tr, "lang": self._lang or "en",
                                 "tips": bool(self._config()["show_tips"]), "docked": view == "panel"})
            if view == "panel" and s is not None:
                self._show_step(s, tr)      # el panel se abre para seguir el paso en curso
            else:
                self._show_start(tr)

        def _do_catalog(self, msg, s, tr):
            # Orca 2.5.4 no avisa cuando cambian los filamentos activos: la página pide la lista al volver a verse.
            cat, vendor, current = self._catalog()
            self._post_to(msg.get("view", "tab"), {"screen": "catalog", "catalog": cat, "vendor": vendor, "filament": current})

        def _do_benchy(self, msg, s, tr):
            """Modo Benchy: solo revisa; no abre sesión ni toca el perfil."""
            if s is not None:               # hay una calibración abierta: no mezclar
                self._show_start(tr)
                return
            model = orca.host.preset_bundle().current_printer_preset().config_value("printer_model")
            source = benchy_source(model)
            sources = [source] + ([BENCHY_OFFICIAL] if source[0] == "MakerWorld" else [])   # Bambu: también la oficial
            self._post({"screen": "benchy", "filament": msg.get("filament"), "sources": [list(x) for x in sources],
                        "parts": [[p, tr[f"benchy_{p}_name"], tr[f"benchy_{p}_look"], tr[f"benchy_{p}_ok"]] for p, _ in BENCHY]})

        def _do_benchy_done(self, msg, s, tr):
            failed = list(msg.get("failed") or [])
            steps, advice = benchy_result(failed)
            self._post({"screen": "benchy_result", "filament": msg.get("filament"), "failed": failed,
                        "symptoms": benchy_symptoms(failed), "steps": [tr[f"name_{x}"] for x in steps],
                        "advice": [[tr[f"benchy_{p}_name"], tr[f"benchy_{p}_fix"]] for p in advice]})

        def _session_live(self, s, tr):
            """El perfil de ahora, solo si es el de la sesión y con su impresora y variante: otro no dice nada (V11-3)."""
            same = (orca.host.preset_bundle().current_filament_preset_names()[s.slot - 1] == (s.copy or s.filament)
                    and self._origin(s.slot, tr) == s.origin)
            return self._live_slot(s.slot, tr) if same else None

        @staticmethod
        def _bowden(bundle):
            """El tipo de extrusor de ahora; None si Orca no da uno conocido (V11-4)."""
            try:
                kind = str(bundle.full_config_value("extruder_type")).lower()
            except Exception:
                return None
            return True if "bowden" in kind else False if "direct" in kind else None

        def _do_ai_report(self, msg, s, tr):
            if "benchy" in msg:             # el perfil tal como está: no hay pruebas que explicar
                benchy_symptoms(msg["benchy"])             # valida las partes
                data, live = {"filament": orca.host.preset_bundle().current_filament_preset_names()[0],
                              "values": self._live_slot(1, tr), "benchy": list(msg["benchy"])}, None
            elif "history" in msg:
                data = self._history_entry({**msg, "index": msg["history"]}, tr)     # la fila que se mostró (V9-3)
                # Solo si ese filamento es el activo: el perfil de otro no dice nada de esta calibración.
                same = orca.host.preset_bundle().current_filament_preset_names()[0] == data.get("filament")
                live = self._live_slot(1, tr) if same else None
            elif s is not None:
                data, live = asdict(s), self._session_live(s, tr)
            else:
                self._show_start(tr)
                return
            # El equipo es la impresora activa; para el historial, _ai_origin dice con cuál se calibró.
            printer = orca.host.preset_bundle().current_printer_preset()
            cfg = {k: printer.config_value(k) for k in AI_PRINTER_KEYS}
            # El extrusor que Orca dice ahora, no el de la calibración (V10-4) ni el supuesto directo del cálculo (C1-05).
            cfg["bowden"] = self._bowden(orca.host.preset_bundle())
            text = ai_report(self._info or {}, (printer.name, cfg), data, tr, live)
            self._post_to(msg.get("view", "tab"), {"screen": "ai_report", "text": text})

        def _do_diagnostic(self, msg, s, tr):
            def config(preset):
                return {k: preset.config_value(k) for k in preset.config_keys()}
            bundle = orca.host.preset_bundle()
            printer = bundle.current_printer_preset()
            filament = bundle.current_filament_presets()[0]
            text = diagnostic(self._info or {}, (printer.name, config(printer)), (filament.name, config(filament)), s)
            self._post_to(msg.get("view", "tab"), {"screen": "diagnostic", "text": text})

        def _do_panel_closed(self, msg, s, tr):
            self._panel = None

        def _do_dock(self, msg, s, tr):
            if self._panel is None:
                self._panel = orca.host.ui.create_dock_panel(
                    PAGE, title=self.get_name(), width=360, height=640, on_message=self._from_panel,
                    on_close=self._panel_closed, dock="right")
            else:
                self._panel.show()
            if _tools() is not None:    # master/2.6+: llevar al usuario a donde está el panel
                try:
                    _call_tool("view_set", {"tab": "prepare"})
                except Exception:
                    pass                # sin el cambio de pestaña, el aviso y el tooltip guían
            if s is None:
                self._show_start(tr, tr["docked"])
            else:
                self._show_step(s, tr, tr["docked"])

        def _do_set_tips(self, msg, s, tr):
            self.save_config(json.dumps({**self._config(), "show_tips": bool(msg.get("value"))}))

        def _do_reset(self, msg, s, tr):
            self._clear()
            self._show_start(tr)

        def _do_start(self, msg, s, tr):
            level = msg["level"]
            # valida antes de tocar Orca
            steps = {"problem": lambda: steps_for(msg.get("symptoms")),
                     "custom": lambda: custom_steps(msg.get("tests"))}.get(level, list)()
            # begin_update con nombre selecciona ese filamento en el slot 1 (flujo normal de la UI).
            orca.host.preset.filament.begin_update(1, msg["filament"])
            name, base, bowden, kind = self._read_filament(tr)
            preset, _ = self._variant(1, tr)
            s = Session(filament=name, slot=1, level=level, bowden=bowden, base=base, kind=kind, steps=steps,
                        snapshot={k: preset.config_value(k) for k in TEST_TOUCHED},
                        unsaved=bool(preset.is_dirty), origin=self._origin(1, tr))
            self._save(s)
            self._show_step(s, tr, tr["filament_kind"].format(kind=f"{name} → {kind}"))

        def _do_resume(self, msg, s, tr):
            self._show_step(s, tr)

        def _do_prev(self, msg, s, tr):
            """El botón Atrás: enseña lo que se puso en el paso anterior. No escribe ni deshace nada."""
            if s.can_look(s.pos - 1):
                s.look = s.pos - 1
                self._save(s)
            self._show_step(s, tr)

        def _do_next(self, msg, s, tr):
            """Siguiente sin haber corregido nada."""
            self._look_next(s)
            self._save(s)
            self._show_step(s, tr)

        def _do_redo(self, msg, s, tr):
            """Recuperar lo deshecho: todo lo que sigue siendo válido (`all`), o solo el paso en pantalla."""
            step = s.step
            done = s.redo(bool(msg.get("all"))) if s.look is None and msg.get("at") == s.idx else []
            values = {k: v for e in done if e["step"] not in GUIDE_STEPS for k, v in e["saved"].items()}
            if values:
                s.repeat = ""
                self._write(s, values, tr, self._test_undo(s, step, tr))
            self._save(s)
            self._show_step(s, tr, tr["redone"].format(steps=", ".join(tr[f"name_{e['step']}"] for e in done)) if done else None)

        def _look_next(self, s):
            if s.look is not None:
                s.look = s.look + 1 if s.look + 1 < s.idx else None

        def _do_back(self, msg, s, tr):
            """Repetir desde la prueba que se está viendo (o la última): deshace esa y las siguientes, también en Orca."""
            raw = self._test_undo(s, s.step, tr)    # la prueba que se deja, antes de pedir guardar (V11-1)
            target = s.idx - 1 if s.look is None else s.look
            values, s.repeat, s.look = s.back(), "", None
            while s.idx > target >= 0:
                values.update(s.back())
            if values or raw:
                self._write(s, values, tr, raw)
            self._save(s)
            self._show_step(s, tr)

        def _do_preview(self, msg, s, tr):
            # Solo calcula: no registra ni aplica. Fuera de rango -> sin campos. `seq`: la página descarta respuestas viejas.
            seq = {"seq": msg["seq"]} if "seq" in msg else {}
            s = s if s.look is None else s.at(s.look)
            try:
                extra = self._step_extra(s, msg, tr)
                value = reading_of(s.step, msg.get("value"), extra, s.params())
                entry = s.entry(value, None, extra)
            except (TypeError, ValueError):     # None (bloques separados) también cae aquí
                self._post({"screen": "preview", "fields": [], **seq})
                return
            limit = reading_limit(s.step, value, {**s.params(), **extra}, s.current())
            hint = pass2_hint(entry, tr)
            self._post({"screen": "preview", "fields": editable_fields(entry["computed"], tr),
                        **({"guide": True} if s.step in GUIDE_STEPS else {}),
                        **({"limit": tr[limit]} if limit else {}), "formula": " ".join(filter(None, (formula_text(entry, tr), hint))),
                        **seq})

        def _do_launch(self, msg, s, tr):
            found = self._touched(s, tr)[0]
            marks = test_marks(s, s.step, found)
            if self._drifted(msg, s, tr):
                return
            before = self._touched(s, tr)[0]
            if before != found:     # reponer lo de la sesión borra parte de una prueba lanzada antes desde Orca: recordarla
                s.generated = marks
            ok = self._auto_launch(s)
            if ok and s.step in FLOW0_STEPS:
                s.launched[s.step] = self._flow0(s)
            saw_launch(s, before, self._touched(s, tr)[0])
            self._save(s)
            self._show_step(s, tr, tr["auto_ready"] if ok else tr["auto_failed"], not ok)

        def _live_slot(self, slot, tr):
            """Lo que el perfil tiene ahora, con la misma columna de variante que escribe _apply."""
            preset, i = self._variant(slot, tr)
            bundle = orca.host.preset_bundle()
            live = filament_base(preset, i, bundle.current_printer_preset())
            try:        # como la lee _read_filament: en la misma forma que s.base
                live["filament_shrink"] = basic_display("filament_shrink", bundle.full_config_value("filament_shrink"))
            except Exception:
                pass
            return live

        def _drift_rows(self, s, rows, tr):
            def step_name(k):
                return tr[f"name_{s.calibrated[k][1]}"] if k in s.calibrated else ""
            return [[tr.get(f"k_{k}", k), "-" if cur is None else show_value(k, cur, tr), show_value(k, v, tr), step_name(k)]
                    for k, v, cur in rows]

        def _drifted(self, msg, s, tr, skip=()):
            """Orca pudo descartar lo aplicado al crear una prueba. True si hay que esperar la elección del usuario.
            `skip`: claves que la prueba del paso escribe ella misma (TEST_WRITES): no son un descarte."""
            # Todas las claves, no solo las que escribió la sesión: un cambio hecho en Orca también cambia la prueba.
            keys = watched_keys(s)
            rows = drift({k: v for k, v in s.current().items() if k in keys and k not in skip}, self._live_slot(s.slot, tr))
            xy = self._xy_drift(s)      # el proceso no se escribe: solo decide con qué base se calcula
            rows, xy, rest = drift_first(s.step, rows, xy)
            if not rows and not xy:
                return False
            choice, shown = msg.get("drift"), [[k, str(v), str(cur)] for k, v, cur in rows + xy]
            # La elección vale para las filas y valores que se mostraron: si cambiaron, se vuelve a mostrar (V7-2).
            if choice not in ("session", "current") or msg.get("drift_rows", shown) != shown:
                self._ask_drift(s, msg, rows + xy, shown, tr)
                return True
            self._resolve_drift(s, msg, choice, rows, xy, tr)
            s.drift.append({"step": s.step, "choice": choice, "keys": [k for k, _, _ in rows + xy]})   # para la exportación
            self._save(s)
            # Queda la pregunta de la pieza, sin la elección que era para los otros ajustes.
            return rest and self._drifted({k: v for k, v in msg.items() if k not in ("drift", "drift_rows")}, s, tr, skip)

        def _ask_drift(self, s, msg, rows, shown, tr):
            pending = {k: v for k, v in msg.items() if k not in ("view", "drift", "drift_rows")}
            text, printed = drift_text(s.step, [k for k, _, _ in rows], tr)
            start = not any(k in s.calibrated for k, _, _ in rows)      # ninguna prueba dio esos valores: son los iniciales
            self._post({"screen": "drift", "rows": self._drift_rows(s, rows, tr), "pending": {**pending, "drift_rows": shown},
                        "text": text if printed or not start else tr["drift_start"], "printed": printed, "start": start and not printed})

        def _resolve_drift(self, s, msg, choice, rows, xy, tr):
            if choice == "session":
                if rows:
                    self._write(s, {k: v for k, v, _ in rows}, tr)
                return
            self._keep_current(s, msg, rows)   # no se escribe nada; los resultados siguen en s.calibrated
            # Cambió el flujo: la pieza es del perfil de ahora y vale su columna 0. Otra clave no toca el flow0 (V4-2).
            if any(k == "filament_flow_ratio" for k, _, _ in rows):
                s.launched.pop(s.step, None)
            if xy:
                s.xy_base = self._process_xy()

        def _xy_drift(self, s):
            """Paso xy: la compensación del proceso cambió desde que se mostró el paso (cuando se imprime el cubo)."""
            if s.step != "xy" or not s.xy_base:
                return []
            return drift({k: fmt(v) for k, v in s.xy_base.items()}, {k: fmt(v) for k, v in self._process_xy().items()})

        def _keep_current(self, s, msg, rows):
            """El usuario sigue con lo que Orca tiene ahora."""
            for k, _, cur in rows:
                (msg.get("overrides") or {}).pop(k, None)   # una edición hecha sobre la base vieja ya no vale
                target = s.values if k in s.values else s.base   # fuera de la sesión: el cambio pasa a la base
                if cur is None:
                    target.pop(k, None)
                else:
                    target[k] = cur

        def _do_check_saved(self, msg, s, tr):
            """El usuario dice que guardó el filamento: se comprueba antes de mostrar la siguiente prueba."""
            # Solo lo que escribió la sesión: otro ajuste distinto lo cambiaste tú, no se descartó (C1-01)
            lost = drift({k: v for k, v in s.values.items() if k in watched_keys(s)}, self._live_slot(s.slot, tr))
            if lost:            # pulsó Discard o cambió de filamento: se vuelve a aplicar y a pedir
                self._write(s, {k: v for k, v, _ in lost}, tr)
                notice = "save_lost"
            elif self._filament(s).is_dirty:
                notice = "save_not_yet"
            else:
                s.unsaved, notice = False, "save_ok"
            self._save(s)
            self._show_step(s, tr, tr[notice], notice != "save_ok")

        def _do_use_calibrated(self, msg, s, tr):
            values = unused_calibrated(s)
            if values:
                self._write(s, values, tr)
                s.values.update(values)
                self._save(s)
            self._show_step(s, tr)

        def _do_reading(self, msg, s, tr):
            # `at`: el paso que la página tenía delante. Una entrega repetida o de otra ventana no vale para otro paso.
            if msg.get("at", s.pos) != s.pos or (s.look is None and s.unsaved and s.repeat == reading_key(msg)):   # C1-09
                self._show_step(s, tr)
                return
            if s.look is None and self._drifted(msg, s, tr, TEST_WRITES.get(s.step, ())):
                return
            now = s if s.look is None else s.at(s.look)     # corregir: se calcula con lo que había al hacer la prueba
            # float() rechaza texto/None y compute() rechaza NaN y valores fuera de rango.
            step, extra = now.step, self._step_extra(now, msg, tr)
            reading, doubt = reading_of(step, msg.get("value"), extra, now.params()), extra.pop("doubt", None)
            if reading is None:
                self._show_step(s, tr, tr["err_gap"], True)
                return
            # Después del aviso de cambios: la cifra del botón ya usa la base elegida (revisión 4, V4-3).
            # Una respuesta a una pregunta que no procede se ignora (V15-4).
            if step == "flow_pass2" and pass2_doubt(now.readings, reading):
                if doubt is None:
                    self._ask_doubt(now, msg, reading, extra, tr)
                    return
                extra["doubt"], reading = doubt, reading if doubt == "clear" else reading / 2
            self._record(s, msg, reading, extra, tr)

        def _record(self, s, msg, reading, extra, tr):
            overrides = dict(msg.get("overrides") or {})
            if "doubt" in extra:            # el valor es el del botón elegido, no una edición anterior
                overrides.pop("filament_flow_ratio", None)
            s.repeat, step = reading_key(msg), s.step
            if s.look is not None:
                self._revised(s, reading, overrides, extra, tr)
                return
            self._recorded(s, step, s.record(reading, overrides, extra), extra, tr)

        def _revised(self, s, reading, overrides, extra, tr):
            """Tras corregir una lectura ya hecha: escribir solo lo que cambia y seguir con el paso siguiente."""
            i, old = s.look, s.readings[s.look]
            written = s.revise(i, reading, overrides, extra)
            entry = s.readings[i]
            self._look_next(s)
            if entry["step"] == "bed":
                self._save_prefs(last_plate=extra["plate"])
            if written:     # la prueba en curso, si ya se creó, usaba el valor viejo: se deshace y se vuelve a crear
                s.launched.pop(s.step, None)
                self._write(s, written, tr, self._test_undo(s, s.step, tr))
            self._save(s)
            shown = entry["saved"] if entry["step"] in GUIDE_STEPS else written
            notice = tr["review_updated" if shown else "review_same"].format(
                step=tr[f"name_{entry['step']}"], values=describe(shown, tr))
            self._show_step(s, tr, None if entry is old else notice)

        def _touched(self, s, tr):
            """(lo que tienen ahora en crudo las claves que escriben las pruebas, columna activa)."""
            preset, i = self._variant(s.slot, tr)
            return {k: preset.config_value(k) for k in TEST_TOUCHED}, i

        def _test_undo(self, s, step, tr):
            """Lo crudo que deshace lo que puso en el filamento la prueba de `step`, si cambia algo. El paso se deja:
            lo que se sabía de su prueba caduca."""
            live, i = self._touched(s, tr)
            undo = test_cleanup(step, s.snapshot, s.values, i, live, test_marks(s, step, live), s.kept)
            s.generated, s.kept = {}, {}
            return {k: v for k, v in undo.items() if v != live[k]}

        def _recorded(self, s, step, result, extra, tr):
            """Tras registrar: escribir lo calculado, deshacer lo que puso la prueba y mostrar el siguiente paso."""
            if step == "bed":
                self._save_prefs(last_plate=extra["plate"])
            if not result:              # paso de guía: no hay nada que escribir ni que avisar
                self._save(s)
                self._show_step(s, tr)
                return
            # Aplicar ya: la siguiente prueba debe usar el valor nuevo (p. ej. temperatura antes de MVS).
            # De paso se deshace lo que la prueba puso en el filamento, para no guardarlo con lo calibrado.
            self._write(s, result, tr, self._test_undo(s, step, tr))
            self._save(s)
            unsure = " " + tr["doubt_yolo"] if extra.get("doubt") == "unsure" else ""
            self._show_step(s, tr, tr["applied"].format(
                step=tr[f"name_{step}"], values=describe(result, tr)) + unsure)

        def _ask_doubt(self, s, msg, reading, extra, tr):
            """La fina contradice a la gruesa: ¿se veían casi iguales? La página reenvía la lectura con la respuesta.
            Con los bloques marcados en `p`: el punto medio cae entre bloques y no es un valor impreso."""
            cur, p = s.current(), {**s.params(), **extra}
            flow = lambda r: compute(s.step, r, cur, p)["filament_flow_ratio"]
            self._post({"screen": "doubt", "text": tr["doubt_q"].format(base=fmt(_flow(cur)), value=flow(reading)),
                        "same": flow(reading / 2), "clear": flow(reading),
                        # la página reenvía esto con la respuesta: no depende de la pantalla en la que esté
                        "pending": {**{k: v for k, v in msg.items() if k not in ("view", "drift")}, "doubt_base": fmt(_flow(cur))}})

        def _do_finish(self, msg, s, tr):
            name, extras = finish_extras(msg, profile_name(s, tr), s.current())
            if self._drifted(msg, s, tr, extras):      # lo editado en el resumen manda sobre Orca
                return
            # Reaplicar todo: una prueba pudo crear un proyecto nuevo y descartarlo.
            applied = {**s.values, **extras}
            self._apply(s.slot, applied, tr)
            self._remember(s, name, applied)
            self._clear()
            self._done_saving(s.slot, name, tr)

        def _do_restore(self, msg, s, tr):
            values, missing = restore_values(s), [tr.get(f"k_{k}", k) for k in unrestorable(s)]
            preset, i = self._variant(s.slot, tr)                          # lo que pudo dejar una prueba sin leer
            live = {k: preset.config_value(k) for k in s.snapshot}
            raw = restore_raw(s, live, i)
            if values or raw:
                self._apply(s.slot, values, tr, raw)
            self._clear()
            notice = [tr["restored"].format(values=describe(values, tr))] if values else []
            if missing:
                notice.append(tr["restore_missing"].format(keys=", ".join(missing)))
            self._show_start(tr, " ".join(notice) or None)

        def _do_reapply(self, msg, s, tr):
            if s is not None:               # hay una calibración abierta: no mezclar
                self._show_start(tr)
                return
            entry = self._history_entry(msg, tr)
            fl = orca.host.preset_bundle().filaments
            preset = next((p for p in map(fl.preset, range(fl.size())) if p.name == entry["filament"]), None)
            if preset is None:
                raise ValueError(tr["err_history_missing"].format(filament=entry["filament"]))
            # Sin seleccionarlo todavía: cancelar deja el filamento activo como estaba (V8-1).
            now = self._origin(None, tr, preset)
            if entry.get("origin") != now and msg.get("origin") != now:     # otra impresora o variante (V7-4)
                text = tr["reapply_q" if entry.get("origin") else "reapply_q_old"].format(
                    origin=entry.get("origin"), now=now, filament=entry["filament"], values=describe(entry["values"], tr))
                self._ask({**msg, "id": history_id(entry)}, "origin", now, text, tr["reapply_yes"].format(now=now),
                          tr["target_cancel"], tr["origin_title"])
                return
            orca.host.preset.filament.begin_update(1, entry["filament"])
            self._apply(1, entry["values"], tr)
            self._done_saving(1, entry["name"], tr)

        def _done_saving(self, slot, name, tr):
            """Guarda con tools si existen; si no, avisa bien visible que falta guardar."""
            if _tools() is not None:
                try:
                    _call_tool("preset_save", {"type": "filament", "name": name, "filament_slot": slot})
                    self._post({"screen": "done", "text": tr["saved"].format(name=name), "warn": False})
                    return
                except Exception:
                    pass
            self._post({"screen": "done", "text": tr["save_manual"].format(name=name), "warn": True})

        def _auto_launch(self, s):
            """Solo con orca.host.tools (master/2.6+). False ante cualquier fallo."""
            if _tools() is None:
                return False
            try:
                args = dict(s.params())
                args.update(filament_slot=s.slot, silent=True, preset_changes="keep")
                _call_tool("calibration_generate_test", args)
                _call_tool("plate_slice", {"plates": "current"})
                return True
            except Exception:
                return False

        def _serve(self, msg, tr):
            """Un mensaje; un fallo se muestra en la pantalla actual en vez de romper el bucle."""
            try:
                self._handle(msg, tr)
            except Exception as e:
                s = self._load()
                if s is not None and msg.get("action") != "ready":
                    self._show_step(s, tr, tr["error"].format(msg=e), True)
                else:
                    self._post({"screen": "done", "text": tr["error"].format(msg=e), "error": True})


    @orca.plugin
    class FilamentCalibratorPackage(orca.base):
        def register_capabilities(self):
            orca.register_capability(FilamentWizard)
