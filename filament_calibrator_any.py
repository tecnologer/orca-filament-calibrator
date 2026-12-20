# /// script
# requires-python = ">=3.12"
#
# [tool.orcaslicer.plugin]
# name = "Filament Calibrator"
# description = "Guided per-filament calibration wizard for OrcaSlicer."
# author = "tecnologer"
# version = "0.1.0"
# ///
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 tecnologer
"""Filament Calibrator: wizard de calibración por filamento para OrcaSlicer 2.5+.

El núcleo (pruebas, fórmulas, sesión, textos) no depende de `orca`, para poder
probarlo con `python test_filament_calibrator.py` fuera de Orca.
"""
import json
import math
import queue
import re
import threading
from dataclasses import asdict, dataclass, field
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

# Claves de filamento que el wizard lee como base y puede escribir.
KEYS = [
    "nozzle_temperature",
    "nozzle_temperature_initial_layer",
    "filament_max_volumetric_speed",
    "enable_pressure_advance",
    "pressure_advance",
    "filament_flow_ratio",
    "filament_retraction_length",
]

DEFAULT_CONFIG = {"show_tips": True}  # consejos abiertos por defecto; se cambia desde el wizard
RETR_BASE = 0.4  # GCode.cpp: length = start + floor(max(0, z - 0.4)) * step
MVS_MARGIN = 0.85  # 15 % de margen sobre el máximo medido (wiki: 10-20 %)
# ponytail: umbral propio, sin fuente publicada; ajustar con experiencia real.
PA_RECHECK_FLOW_DELTA = 0.03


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
    start = min(350, 5 * math.ceil((first_float(cur.get("nozzle_temperature"), 210) + 20) / 5))
    return start, start - 40


def _pa_params(prof, bowden):
    end, inc = (1.0, 0.05) if bowden else prof.get("pa_dde", (0.08, 0.005))
    out = {"test": "pressure_advance", "method": "pattern", "start": 0, "end": end, "step": inc}
    # Adaptive PA: listas "a,b,c" -> un patrón por combinación. Vacío = un solo patrón.
    for key in ("accelerations", "speeds"):
        if prof.get("pa_" + key):
            out[key] = prof["pa_" + key]
    return out


def step_params(step, bowden, cur, kind="PLA"):
    """Argumentos de la prueba (los mismos que el diálogo y `calibration_generate_test`)."""
    prof = PROFILES.get(kind, PROFILES["OTHER"])
    if step == "temp":
        start, end = prof["temp"] or _custom_temp_range(cur)
        return {"test": "temperature", "start": start, "end": end}
    if step == "mvs":
        start, end, inc = prof.get("mvs", (5, 20, 0.5))
        return {"test": "max_volumetric", "start": start, "end": end, "step": inc}
    if step == "pa":
        return _pa_params(prof, bowden)
    if step.startswith("flow"):
        method = {"flow_yolo": "yolo", "flow_pass1": "pass1", "flow_pass2": "pass2"}[step]
        return {"test": "flow_ratio", "method": method,
                "top_surface_pattern": prof.get("flow_pattern", "archimedeanchords")}
    if step == "retraction":
        if bowden:
            return {"test": "retraction", "start": 1, "end": 6, "step": 0.2}
        start, end, inc = prof.get("retraction_dde", (0, 2, 0.1))
        return {"test": "retraction", "start": start, "end": end, "step": inc}
    raise ValueError(f"unknown step {step}")


def reading_range(step, p):
    """Rango válido de la lectura que el usuario escribe."""
    if step == "temp":
        return (p["end"], p["start"])
    if step == "mvs":  # altura en mm donde falla
        return (0, (p["end"] - p["start"]) / p["step"])
    if step == "pa":
        return (p["start"], p["end"])
    if step == "retraction":  # altura en mm: 0.4 de base + 1 mm por paso
        return (0, round(RETR_BASE + (p["end"] - p["start"]) / p["step"] + 1, 1))
    if step == "flow_yolo":
        return (-0.05, 0.05)
    if step == "flow_pass1":
        return (-20, 20)
    if step == "flow_pass2":
        return (-9, 0)
    raise ValueError(f"unknown step {step}")


def _frange(start, end, inc):
    n = int(round((end - start) / inc))
    return [round(start + i * inc, 4) for i in range(n + 1)]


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
        return _frange(-9, 0, 1)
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


def compute(step, reading, cur, p):
    """Lectura -> {clave: valor serializado}. Lanza ValueError si está fuera de rango."""
    lo, hi = reading_range(step, p)
    if not lo - 1e-9 <= reading <= hi + 1e-9:
        raise ValueError(f"{fmt(reading)} fuera de rango [{fmt(lo)}, {fmt(hi)}]")
    if step == "temp":
        t = str(int(round(reading)))
        return {"nozzle_temperature": t, "nozzle_temperature_initial_layer": t}
    if step == "mvs":
        return {"filament_max_volumetric_speed": fmt(round((p["start"] + reading * p["step"]) * MVS_MARGIN, 1))}
    if step == "pa":
        return {"enable_pressure_advance": "1", "pressure_advance": fmt(round(reading, 4))}
    flow = first_float(cur.get("filament_flow_ratio"), 1.0)
    if step == "flow_yolo":  # aditiva
        return {"filament_flow_ratio": fmt(round(flow + reading, 3))}
    if step in ("flow_pass1", "flow_pass2"):  # multiplicativa
        return {"filament_flow_ratio": fmt(round(flow * (100 + reading) / 100, 3))}
    if step == "retraction":  # GCode.cpp Calib_Retraction_tower
        length = p["start"] + math.floor(max(0.0, reading - RETR_BASE) + 1e-9) * p["step"]
        return {"filament_retraction_length": fmt(round(min(length, p["end"]), 2))}
    raise ValueError(f"unknown step {step}")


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

    def __post_init__(self):
        if not self.steps:
            self.steps = list(LEVELS[self.level])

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

    def record(self, reading, overrides=None):
        """Aplica la lectura al paso actual (con los valores que el usuario editó), avanza
        y devuelve los valores nuevos."""
        step, cur = self.step, self.current()
        result = apply_overrides(compute(step, reading, cur, self.params()), overrides)
        if step.startswith("flow") and self.level != "quick" and not self.pa_rechecked:
            delta = abs(first_float(result["filament_flow_ratio"]) - first_float(cur.get("filament_flow_ratio"), 1.0))
            if delta >= PA_RECHECK_FLOW_DELTA:
                self.steps.insert(self.idx + 1, "pa")
                self.pa_rechecked = True
        self.values.update(result)
        self.readings.append({"step": step, "reading": reading})
        self.idx += 1
        return result

    def back(self):
        self.idx = max(0, self.idx - 1)

    def to_json(self):
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text):
        return cls(**json.loads(text))


# ---------------------------------------------------------------------------
# Textos es/en
# ---------------------------------------------------------------------------

I18N = {
    "es": {
        "title": "Calibrador de filamento",
        "purpose_title": "Qué corrige",
        "show_tips": "Mostrar consejos",
        "how_title": "Cómo elegir el mejor valor",
        "purpose_temp": "Busca la temperatura de boquilla a la que este filamento funde y se une bien entre capas. Demasiado fría: capas débiles, puentes que se caen y subextrusión. Demasiado caliente: hilos, goteo, voladizos caídos y detalles blandos; si pasa el límite del material, el plástico se degrada, la pieza queda frágil y libera más gases durante la extrusión.",
        "purpose_mvs": "Mide cuánto plástico (mm³/s) puede fundir el hotend a esta temperatura. Orca limita la velocidad de impresión a ese valor para que a velocidades altas no haya subextrusión ni capas débiles.",
        "purpose_pa": "Compensa la presión que se acumula en la boquilla al acelerar y frenar. Sin ajustar, las esquinas salen abultadas, aparecen huecos después de cada esquina y el ancho de línea varía con la velocidad.",
        "purpose_flow": "Ajusta cuánto plástico sale realmente frente a lo que Orca calcula (el diámetro y la densidad varían entre marcas y bobinas). Con flujo alto la superficie superior queda rugosa y las piezas salen grandes; con flujo bajo quedan huecos entre líneas y paredes débiles.",
        "purpose_retraction": "Encuentra la retracción mínima que evita hilos y goteo en los desplazamientos. Más de la necesaria hace la impresión más lenta y puede causar atascos; menos deja hilos entre partes.",
        "how_temp": "Cada bloque de la torre se imprimió a una temperatura (de abajo hacia arriba baja de 5 en 5 °C). Elige el bloque con puentes limpios, voladizo sin caerse, superficie uniforme y sin hilos. Si varios se ven bien, elige el del medio. Opcional: intenta romper la torre con las manos; si se parte fácil en un bloque, esa temperatura es demasiado fría.",
        "how_mvs": "Usa un vernier o una regla y mide desde la cama hasta la altura donde la pared empieza a fallar: aparecen huecos, la superficie se vuelve mate o rugosa, o las capas se separan. Escribe esa altura; el plugin calcula el flujo y le resta un 15 % de margen.",
        "how_pa": "Cada patrón tiene su valor impreso al lado. Elige el que tenga la punta de la esquina más definida y el ancho de línea más parejo: sin bulto en la punta ni hueco justo después. Míralo con luz rasante. Si dudas entre dos, elige el menor.",
        "how_flow": "Cada bloque tiene impreso su modificador. Elige el de superficie superior más lisa: pasa el dedo y mírala inclinada contra la luz. Sin surcos ni huecos entre líneas (falta flujo) y sin crestas ni rugosidad (sobra flujo). Si dos empatan, elige el de menor valor.",
        "how_retraction": "Usa un vernier o una regla y mide desde la cama hasta la altura donde ya no aparecen hilos. Cada milímetro de torre sube la retracción un paso; el plugin calcula la longitud. Si la medida cae justo en un cambio de sección, ajusta el valor en «Se guardará».",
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
        "err_range": "Debe estar entre {min} y {max}.",
        "confirm_reset": "¿Descartar la calibración en curso y empezar de nuevo?",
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
        "btn_start": "Empezar",
        "btn_next": "Siguiente",
        "btn_back": "Atrás",
        "btn_launch": "Generar prueba automáticamente",
        "btn_finish": "Aplicar perfil",
        "step_of": "Paso {n} de {total}",
        "keep_changes": "Si Orca pregunta por cambios sin guardar, elige conservarlos/transferirlos.",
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
        "save_manual": "Valores aplicados. Pulsa Guardar en la pestaña Filamento y guárdalo como: {name}",
        "saved": "Perfil guardado como {name}.",
        "error": "Error: {msg}",
        "variant_unknown": "No se pudo saber qué variante de extrusor usa la impresora (¿boquillas distintas?). Edita el preset en Orca.",
        "suffix": "calibrado",
        "ask_temp": "Temperatura del mejor bloque (°C):",
        "ask_mvs": "Altura (mm) donde la superficie pierde calidad o falla:",
        "ask_pa": "Valor de PA impreso junto al patrón más nítido:",
        "ask_flow_yolo": "Modificador del bloque más liso (p. ej. -0.02):",
        "ask_flow_pass1": "Modificador del bloque más liso (-20 a 20):",
        "ask_flow_pass2": "Modificador del bloque más liso (-9 a 0):",
        "ask_retraction": "Altura (mm) donde empieza la primera sección sin hilos:",
    },
    "en": {
        "title": "Filament calibrator",
        "purpose_title": "What this corrects",
        "show_tips": "Show tips",
        "how_title": "How to pick the best value",
        "purpose_temp": "Finds the nozzle temperature at which this filament melts and bonds well between layers. Too cold: weak layers, sagging bridges and under-extrusion. Too hot: stringing, oozing, drooping overhangs and soft details; past the material's limit the plastic degrades, parts turn brittle and it releases more fumes during extrusion.",
        "purpose_mvs": "Measures how much plastic (mm³/s) the hotend can melt at this temperature. Orca caps print speed to that value so fast prints do not under-extrude or end up with weak layers.",
        "purpose_pa": "Compensates the pressure that builds up in the nozzle when the toolhead speeds up and slows down. Untuned, corners bulge, gaps appear right after each corner and line width changes with speed.",
        "purpose_flow": "Adjusts how much plastic actually comes out versus what Orca calculates (diameter and density vary between brands and spools). Too much flow gives a rough top surface and oversized parts; too little leaves gaps between lines and weak walls.",
        "purpose_retraction": "Finds the shortest retraction that stops stringing and oozing during travel moves. More than needed slows the print and can cause jams; less leaves strings between parts.",
        "how_temp": "Each block of the tower was printed at one temperature (going up it drops by 5 °C). Pick the block with clean bridges, overhangs that do not droop, an even surface and no strings. If several look good, pick the middle one. Optional: try to snap the tower by hand; if it breaks easily at a block, that temperature is too cold.",
        "how_mvs": "Use calipers or a ruler and measure from the bed up to the height where the wall starts to fail: gaps appear, the surface turns matte or rough, or layers split. Enter that height; the plugin works out the flow and takes 15% off as a safety margin.",
        "how_pa": "Each pattern has its value printed next to it. Pick the one with the sharpest corner tip and the most even line width: no bulge at the tip and no gap right after it. Look at it under raking light. If torn between two, pick the lower.",
        "how_flow": "Each block has its modifier printed on it. Pick the one with the smoothest top surface: run a finger over it and tilt it against the light. No grooves or gaps between lines (too little flow) and no ridges or roughness (too much flow). If two tie, pick the lower value.",
        "how_retraction": "Use calipers or a ruler and measure from the bed up to the height where strings stop appearing. Each millimetre of tower adds one retraction step; the plugin works out the length. If the measurement lands right on a section change, adjust the value under \u201cWill save\u201d.",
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
        "err_range": "Must be between {min} and {max}.",
        "confirm_reset": "Discard the current calibration and start over?",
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
        "btn_start": "Start",
        "btn_next": "Next",
        "btn_back": "Back",
        "btn_launch": "Generate test automatically",
        "btn_finish": "Apply profile",
        "step_of": "Step {n} of {total}",
        "keep_changes": "If Orca asks about unsaved changes, choose to keep/transfer them.",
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
        "save_manual": "Values applied. Press Save in the Filament tab and save it as: {name}",
        "saved": "Profile saved as {name}.",
        "error": "Error: {msg}",
        "variant_unknown": "Couldn't tell which extruder variant the printer uses (different nozzles?). Edit the preset in Orca.",
        "suffix": "calibrated",
        "ask_temp": "Temperature of the best block (°C):",
        "ask_mvs": "Height (mm) where the surface degrades or fails:",
        "ask_pa": "PA value printed next to the sharpest pattern:",
        "ask_flow_yolo": "Modifier of the smoothest block (e.g. -0.02):",
        "ask_flow_pass1": "Modifier of the smoothest block (-20 to 20):",
        "ask_flow_pass2": "Modifier of the smoothest block (-9 to 0):",
        "ask_retraction": "Height (mm) where the first stringing-free section starts:",
    },
}


def clean(value):
    """Primer elemento de un valor de texto de Orca, sin comillas (`'"Generic";"X"'` -> `Generic`)."""
    text = str(value or "").replace(";", ",").split(",")[0]
    return text.strip().strip("'\"[] ")


def lang_of(code):
    return "es" if str(code or "").lower().startswith("es") else "en"


READING_UNITS = {"temp": "°C", "mvs": "mm", "retraction": "mm"}


def step_view(s, tr):
    """Lo que la página necesita para dibujar el paso actual."""
    p = s.params()
    topic = "flow" if s.step.startswith("flow") else s.step
    lo, hi = reading_range(s.step, p)
    spec = dialog_spec(s.step, p, s.bowden, s.kind)
    groups = []
    for g in spec["groups"]:
        if "radio" in g:
            groups.append({"label": tr[g["label"]], "radio": g["radio"]})
        else:
            groups.append({"label": tr[g["label"]], "rows": [
                [tr[r[0]], tr[r[1]] if r[3:] == ["choice"] else r[1], *r[2:]] for r in g["rows"]]})
    choices = reading_choices(s.step, p)
    signed = s.step.startswith("flow")
    return {
        "screen": "step",
        "title": tr[f"name_{s.step}"],
        "progress": tr["step_of"].format(n=s.idx + 1, total=len(s.steps)),
        "steps": [tr[f"name_{x}"] for x in s.steps],
        "current": s.idx,
        "menu": tr[spec["menu"]],
        "dialog": tr[spec["title"]],
        "groups": groups,
        "checks": [tr[k] for k in spec.get("checks", [])],
        "choices": None if choices is None else [[c, ("+" if signed and c > 0 else "") + fmt(c)] for c in choices],
        "unit": READING_UNITS.get(s.step, ""),
        "purpose": tr[f"purpose_{topic}"],
        "how": tr[f"how_{topic}"],
        "ask": tr[f"ask_{s.step}"],
        "range": tr["range"].format(min=fmt(lo), max=fmt(hi)),
        "min": lo,
        "max": hi,
        "can_back": s.idx > 0,
    }


UNITS = {
    "nozzle_temperature": "°C",
    "nozzle_temperature_initial_layer": "°C",
    "filament_max_volumetric_speed": "mm³/s",
    "filament_retraction_length": "mm",
}


def apply_overrides(result, overrides):
    """Sustituye en `result` los valores editados a mano. Solo claves del propio paso."""
    out = dict(result)
    for k, v in (overrides or {}).items():
        if k not in out or k == "enable_pressure_advance":
            continue
        x = float(v)
        if not x >= 0:
            raise ValueError(f"{k}: {v}")
        out[k] = str(int(round(x))) if UNITS.get(k) == "°C" else fmt(x)
    return out


def editable_fields(values, tr):
    """[[clave, etiqueta, valor, unidad]] para editar antes de guardar."""
    return [[k, tr.get("k_" + k, k), v, UNITS.get(k, "")]
            for k, v in values.items() if k != "enable_pressure_advance"]


def describe(values, tr):
    """{clave: valor} -> "Temp. boquilla 215 °C · Flow ratio 0.96" (sin el interruptor de PA)."""
    parts = []
    for k, v in values.items():
        if k == "enable_pressure_advance":
            continue
        unit = UNITS.get(k, "")
        parts.append(f"{tr.get('k_' + k, k)} {v}{' ' + unit if unit else ''}")
    return " · ".join(parts)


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


def basic_value(key, value):
    """Valor del formulario -> valor serializado para Orca. ValueError si no es válido."""
    kind, _unit, lo, hi = BASIC[key]
    text = str(value if value is not None else "").strip()
    if kind in ("type", "text"):
        if not text:
            raise ValueError(f"{key}: vacío")
        return _quote(text)
    if kind == "color":
        if text and not COLOR_RE.fullmatch(text):
            raise ValueError(f"{key}: {text}")
        return _quote(text.upper())
    if kind == "bool":
        if text not in ("0", "1"):
            raise ValueError(f"{key}: {text}")
        return text
    x = float(text)
    if x != x or (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ValueError(f"{key}: {text}")
    if kind == "int":
        return str(int(round(x)))
    return fmt(x) + ("%" if kind == "pct" else "")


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
:root{--err:#e5484d;--ok:#30a46c}
*{box-sizing:border-box}
input{accent-color:var(--orca-accent)}
th{text-align:left;font-size:13px;color:var(--orca-muted);font-weight:600}
body{margin:0;font-family:var(--orca-font,system-ui,sans-serif);font-size:14px;line-height:1.5;background:var(--orca-bg);color:var(--orca-fg)}
main{max-width:640px;margin:0 auto;padding:24px}
h1{font-size:20px;margin:0}h1:focus{outline:none}h2{font-size:16px;margin:0 0 8px}
.sub,.help{color:var(--orca-muted)}.help{font-size:13px;margin:4px 0 0}
.card{border:1px solid var(--orca-border);border-radius:8px;padding:16px;margin-top:16px}
.stepper{display:flex;gap:4px;list-style:none;padding:0;margin:12px 0 4px}
.stepper li{flex:1;height:4px;border-radius:2px;background:var(--orca-border)}
.stepper li.done{background:var(--orca-accent);opacity:.55}.stepper li.cur{background:var(--orca-accent)}
.howto{margin:0;padding-left:20px}.howto li{margin:4px 0}
.params{display:grid;grid-template-columns:repeat(auto-fit,minmax(90px,1fr));gap:8px;margin:8px 0}
.param{border:1px solid var(--orca-border);border-radius:6px;padding:8px;text-align:center}
.param span{display:block;font-size:12px;color:var(--orca-muted)}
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
.error{color:var(--err);font-size:13px;margin:4px 0 0;min-height:1.5em}
input[aria-invalid=true]{border-color:var(--err)!important}
:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--orca-accent)!important;outline-offset:2px}
.level{display:flex;gap:12px;align-items:flex-start;border:1px solid var(--orca-border);border-radius:8px;padding:12px;margin-top:8px;cursor:pointer}
.level:has(input:checked){border-color:var(--orca-accent)}.level input{margin-top:4px}
.actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:24px}.actions .end{margin-left:auto;display:flex;gap:8px}
button{min-height:32px;padding:6px 16px}
button.secondary{background:transparent;color:var(--orca-fg);border-color:var(--orca-border)}
button.danger{background:var(--err);border-color:var(--err)}
.notice{display:flex;gap:8px;align-items:flex-start;margin-top:16px;padding:8px 12px;border-radius:6px;border:1px solid var(--ok)}
.notice.err{border-color:var(--err)}.notice svg{flex:none;margin-top:2px}
.confirm{margin-top:16px;padding:12px;border:1px solid var(--err);border-radius:6px}
table{width:100%;margin-top:8px}td.num{font-variant-numeric:tabular-nums}
.color-row{display:flex;gap:12px;align-items:center}
.pick{display:inline-flex;align-items:center;gap:8px;min-width:140px;justify-content:center;background:color-mix(in srgb,var(--orca-fg) 12%,transparent);color:var(--orca-fg);border:1px solid var(--orca-border)}
.basic{margin:16px 0 0;padding:8px 12px 4px;border:1px solid var(--orca-border);border-radius:6px}
.basic legend{padding:0 4px;font-weight:600}
.bf{display:grid;grid-template-columns:1fr 11em 4.5em;gap:4px 8px;align-items:center;margin-top:6px}
.bf input[type=text],.bf input[type=number]{width:100%;min-height:28px}
.bf input[type=number]{text-align:right;font-variant-numeric:tabular-nums}
.bf input[type=checkbox]{justify-self:start}
.bf .full{grid-column:1/-1;margin:0}.bf.name{grid-template-columns:auto 1fr;gap:4px 16px}.bf .error:empty{display:none}
.bf .color-row{display:flex;gap:6px}.bf .pick{min-width:0;flex:1}
.swatch{width:16px;height:16px;border-radius:3px;border:1px solid var(--orca-border)}
.color-row label{font-weight:600}
.dlg{border:1px solid var(--orca-border);border-radius:6px;margin:8px 0;overflow:hidden}
.dlg-title{padding:6px 12px;border-bottom:1px solid var(--orca-border);font-weight:600;font-size:13px}
.grp{margin:8px 12px;border:1px solid var(--orca-border);border-radius:4px;padding:4px 12px 8px}
.grp-l{font-size:12px;color:var(--orca-muted)}
.radio{display:flex;align-items:center;gap:8px;margin-top:4px;font-weight:600}
.dot{width:14px;height:14px;border-radius:50%;border:2px solid var(--orca-accent);display:inline-flex;align-items:center;justify-content:center}
.dot::after{content:"";width:6px;height:6px;border-radius:50%;background:var(--orca-accent)}
.row{display:grid;grid-template-columns:1fr auto 3.5em;gap:8px;align-items:baseline;margin-top:4px}
.row b{font-size:16px;font-variant-numeric:tabular-nums;text-align:right}
.unit{color:var(--orca-muted);font-size:12px}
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
.notice{margin-top:12px}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
</style></head><body><main id="app"></main><script>
let T={},CAT={},busy=false,last=null;
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const ICON_OK='<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--ok)" stroke-width="2.5" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>';
const ICON_ERR='<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--err)" stroke-width="2.5" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v6M12 16.5v.5"/></svg>';
function send(action,extra){
  if(busy)return;               // evita doble envío (doble clic en Siguiente)
  busy=true;
  document.querySelectorAll("button").forEach(b=>b.disabled=true);
  orca.postMessage(Object.assign({action},extra||{}));
}
const opts=(list,sel)=>list.map(v=>`<option ${v===sel?"selected":""}>${esc(v)}</option>`).join("");
function fillFil(sel){const l=CAT[$("brand").value]||[];$("fil").innerHTML=opts(l,sel);}
function notice(m){
  if(!m.notice)return"";
  return `<div class="notice ${m.error?"err":""}" role="${m.error?"alert":"status"}">${m.error?ICON_ERR:ICON_OK}<span>${esc(m.notice)}</span></div>`;
}
const ICON_INFO='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.5v.5"/></svg>';
const ICON_HELP='<svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .8-1 1.5v.4M12 16.5v.5"/></svg>';
const CHEVRON='<svg class="chev" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>';
let TIPS=true;
function tip(cls,icon,title,body){
  return `<details class="tip ${cls}" ${TIPS?"open":""}><summary>${icon}<span>${esc(title)}</span>${CHEVRON}</summary><p>${esc(body)}</p></details>`;
}
function setTips(v){
  TIPS=v;
  document.querySelectorAll("details.tip").forEach(d=>d.open=v);
  orca.postMessage({action:"set_tips",value:v});
}
function header(sub,withTips){
  const sw=withTips?`<label class="switch"><input type="checkbox" ${TIPS?"checked":""} onchange="setTips(this.checked)"> ${esc(T.show_tips)}</label>`:"";
  return `<div class="top"><h1 tabindex="-1">${esc(T.title)}</h1>${sw}</div>${sub?`<p class="sub">${esc(sub)}</p>`:""}`;
}

function viewStart(m){
  CAT=m.catalog||{};
  let h=header();
  h+=`<div class="field"><label for="brand">${esc(T.choose_brand)}</label><select id="brand" onchange="fillFil()">${opts(Object.keys(CAT),m.vendor)}</select></div>`;
  h+=`<div class="field"><label for="fil">${esc(T.choose_filament)}</label><select id="fil"></select></div>`;
  h+=`<fieldset class="field" style="border:0;padding:0;margin-top:16px"><legend style="font-weight:600">${esc(T.choose_level)}</legend>`;
  for(const l of ["quick","standard","thorough"])
    h+=`<label class="level"><input type="radio" name="lvl" value="${l}" ${l==="standard"?"checked":""}><span>${esc(T["level_"+l])}</span></label>`;
  h+=`</fieldset><div class="actions"><div class="end"><button onclick="send('start',{filament:$('fil').value,level:document.querySelector('input[name=lvl]:checked').value})">${esc(T.btn_start)}</button></div></div>`;
  return h;
}
function viewResume(m){
  return header()+`<div class="card"><p>${esc(m.text)}</p></div><div class="actions"><button class="secondary" onclick="send('reset')">${esc(T.btn_new)}</button><div class="end"><button onclick="send('resume')">${esc(T.btn_resume)}</button></div></div>`;
}
function viewDialog(m){
  let h=`<div class="dlg" aria-label="${esc(m.dialog)}"><div class="dlg-title">${esc(m.dialog)}</div>`;
  for(const g of m.groups){
    h+=`<div class="grp"><div class="grp-l">${esc(g.label)}</div>`;
    if(g.radio)h+=`<div class="radio"><span class="dot" aria-hidden="true"></span>${esc(g.radio)}<span class="sr"> (${esc(T.selected)})</span></div>`;
    else h+=g.rows.map(r=>{
      if(r[3]==="check")return `<div class="row"><span>${esc(r[0])}</span><span class="box" aria-hidden="true">&#10003;</span><span class="sr">${esc(T.checked)}</span></div>`;
      if(r[1]==="")return `<div class="row"><span>${esc(r[0])}</span><i class="empty">${esc(T.empty)}</i><span class="unit">${esc(r[2])}</span></div>`;
      return `<div class="row"><span>${esc(r[0])}</span><b>${esc(r[1])}</b><span class="unit">${esc(r[2])}</span></div>`;
    }).join("");
    if(g.rows&&g.rows.some(r=>r[1]===""))h+=`<p class="help">${esc(T.empty_hint)}</p>`;
    h+=`</div>`;
  }
  for(const c of m.checks)h+=`<div class="check"><span class="box" aria-hidden="true">&#10003;</span>${esc(c)}<span class="sr"> (${esc(T.checked)})</span></div>`;
  return h+`<div class="dlg-ok" aria-hidden="true"><span>OK</span></div></div>`;
}
function viewStep(m){
  let h=header(m.progress+" · "+m.title,true);
  h+=`<ol class="stepper" aria-label="${esc(m.progress)}">`+m.steps.map((s,i)=>`<li class="${i<m.current?"done":i===m.current?"cur":""}" title="${esc(s)}" ${i===m.current?'aria-current="step"':""}><span class="sr">${esc(s)}</span></li>`).join("")+`</ol>`;
  h+=tip("purpose",ICON_INFO,T.purpose_title,m.purpose);
  h+=`<section class="card"><ol class="howto"><li>${esc(T.i_open.replace("{menu}",m.menu))}</li>`;
  h+=`<li>${esc(T.i_dialog.replace("{dialog}",m.dialog))}${viewDialog(m)}</li>`;
  h+=`<li><b>${esc(T.i_ok)}</b></li><li>${esc(T.i_print)}</li><li>${esc(T.i_measure)}</li></ol><p class="help">${esc(T.keep_changes)}</p>`;
  if(m.can_launch)h+=`<button class="secondary" onclick="send('launch')">${esc(T.btn_launch)}</button>`;
  h+=`</section>`+tip("how",ICON_HELP,T.how_title,m.how);
  if(m.choices){
    h+=`<fieldset class="field" style="border:0;padding:0" aria-describedby="r-err"><legend style="font-weight:600;margin-bottom:4px">${esc(m.ask)}</legend><div class="chips">`;
    h+=m.choices.map(c=>`<label class="chip"><input type="radio" name="r" value="${c[0]}"><span>${esc(c[1])}${m.unit?" "+esc(m.unit):""}</span></label>`).join("");
    h+=`</div><p class="error" id="r-err" aria-live="polite"></p></fieldset>`;
  }else{
    h+=`<div class="field"><label for="r">${esc(m.ask)}</label><input id="r" type="number" step="any" inputmode="decimal" min="${m.min}" max="${m.max}" aria-describedby="r-help r-err">`;
    h+=`<p class="help" id="r-help">${esc(m.range)}</p><p class="error" id="r-err" aria-live="polite"></p></div>`;
  }
  h+=`<fieldset class="preview" id="preview" hidden><legend>${esc(T.will_save)}</legend><div id="preview-v"></div><p class="help">${esc(T.edit_hint)}</p></fieldset>`;
  h+=`<div class="actions"><button class="secondary" onclick="askCancel()">${esc(T.btn_cancel)}</button>`;
  h+=`<div class="end">${m.can_back?`<button class="secondary" onclick="send('back')">${esc(T.btn_back)}</button>`:""}<button id="next" onclick="submitReading()">${esc(T.btn_next)}</button></div></div><div id="confirm"></div>`;
  return h;
}
function readingValue(){
  if(last.choices){const c=document.querySelector('input[name=r]:checked');return c?c.value:"";}
  return $("r").value.trim();
}
let pvTimer=null;
function preview(){
  clearTimeout(pvTimer);
  pvTimer=setTimeout(()=>{const v=readingValue();if(v!==""&&!isNaN(parseFloat(v)))orca.postMessage({action:"preview",value:parseFloat(v)});else $("preview").hidden=true;},150);
}
function validReading(show){
  const m=last,v=readingValue(),err=$("r-err");
  let msg="";
  if(v===""||isNaN(parseFloat(v)))msg=m.choices?T.err_pick:T.err_empty;
  else if(parseFloat(v)<m.min-1e-9||parseFloat(v)>m.max+1e-9)msg=T.err_range.replace("{min}",m.min).replace("{max}",m.max);
  if(show||v!==""){if(!m.choices)$("r").setAttribute("aria-invalid",msg?"true":"false");err.textContent=msg;}
  return !msg;
}
function overrides(){
  const o={};let ok=true;
  document.querySelectorAll("#preview-v input").forEach(i=>{
    const bad=i.value.trim()===""||!(parseFloat(i.value)>=0);
    i.setAttribute("aria-invalid",bad?"true":"false");
    if(bad)ok=false;else o[i.dataset.key]=parseFloat(i.value);
  });
  return ok?o:null;
}
function submitReading(){
  const o=overrides();
  if(o===null){document.querySelector('#preview-v input[aria-invalid=true]').focus();return;}
  if(validReading(true))send("reading",{value:parseFloat(readingValue()),overrides:o});
  else (last.choices?document.querySelector('input[name=r]'):$("r")).focus();
}
function askCancel(){
  $("confirm").innerHTML=`<div class="confirm" role="alertdialog" aria-label="${esc(T.confirm_reset)}"><p>${esc(T.confirm_reset)}</p><div class="actions"><button class="secondary" id="no" onclick="$('confirm').innerHTML=''">${esc(T.btn_back)}</button><div class="end"><button class="danger" onclick="send('reset')">${esc(T.btn_new)}</button></div></div></div>`;
  $("no").focus();
}
function viewSummary(m){
  let h=header(T.summary)+`<section class="card"><table><thead><tr><th>${esc(T.col_key)}</th><th>${esc(T.col_old)}</th><th>${esc(T.col_new)}</th></tr></thead><tbody>`;
  for(const r of m.rows)h+=`<tr><td>${esc(r[0])}</td><td class="num">${esc(r[1])}</td><td class="num"><b>${esc(r[2])}</b></td></tr>`;
  h+=`</tbody></table></section>`;
  h+=`<fieldset class="basic"><legend>${esc(T.basic_info)}</legend>`;
  h+=`<div class="bf name"><label for="pname">${esc(T.name_label)}</label><input id="pname" type="text" value="${esc(m.name)}" required></div>`;
  h+=`<p class="help">${esc(T.basic_hint)}</p>`;
  h+=`<datalist id="types">${m.types.map(t=>`<option value="${esc(t)}">`).join("")}</datalist>`;
  h+=`<datalist id="vendors">${m.vendors.map(t=>`<option value="${esc(t)}">`).join("")}</datalist>`;
  for(const [k,label,kind,v,unit,lo,hi] of m.basic){
    const id="b-"+k,attrs=`id="${id}" data-key="${esc(k)}" data-kind="${kind}" aria-describedby="${id}-err"`;
    let ctl;
    if(kind==="bool")ctl=`<input type="checkbox" ${attrs} ${v==="1"?"checked":""}>`;
    else if(kind==="color")ctl=`<span class="color-row"><button type="button" id="pick" class="pick" onclick="$('color').click()"></button><button type="button" id="clear" class="secondary" onclick="pickColor('')">${esc(T.clear)}</button><input id="color" class="sr" type="color" value="${esc(v||"#FFFFFF")}" tabindex="-1" aria-hidden="true" oninput="pickColor(this.value)"></span>`;
    else if(kind==="type"||kind==="text")ctl=`<input type="text" ${attrs} value="${esc(v)}" list="${kind==="type"?"types":"vendors"}" required>`;
    else ctl=`<input type="number" ${attrs} value="${esc(v)}" step="${kind==="int"?1:"any"}" inputmode="decimal" ${lo!==null?`min="${lo}"`:""} ${hi!==null?`max="${hi}"`:""}>`;
    h+=`<div class="bf"><label for="${kind==="color"?"pick":id}">${esc(label)}</label>${ctl}<span class="unit">${esc(unit)}</span>`;
    if(k==="filament_vendor")h+=`<p class="help full">${esc(T.vendor_hint)}</p>`;
    h+=`<p class="error full" id="${id}-err" aria-live="polite"></p></div>`;
    if(kind==="color")COLOR0=v;
  }
  h+=`</fieldset><div class="actions"><button class="secondary" onclick="send('back')">${esc(T.btn_back)}</button><div class="end"><button onclick="finish()">${esc(T.btn_finish)}</button></div></div>`;
  return h;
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
  return header()+`<div class="notice" role="status">${ICON_OK}<span>${esc(m.text)}</span></div><div class="actions"><div class="end"><button onclick="send('reset')">${esc(T.btn_new)}</button></div></div>`;
}
const VIEWS={start:viewStart,resume:viewResume,step:viewStep,summary:viewSummary,done:viewDone};
function render(m){
  if(m.screen==="i18n"){T=m.t;TIPS=m.tips!==false;document.title=T.title;document.documentElement.lang=m.lang||"en";return;}
  if(m.screen==="preview"){
    const p=$("preview");if(!p)return;
    p.hidden=!m.fields.length;
    $("preview-v").innerHTML=m.fields.map(f=>`<div class="pf"><label for="ov-${esc(f[0])}">${esc(f[1])}</label><input id="ov-${esc(f[0])}" data-key="${esc(f[0])}" type="number" min="0" step="any" inputmode="decimal" value="${esc(f[2])}"><span class="unit">${esc(f[3])}</span></div>`).join("");
    p.querySelectorAll("input").forEach(i=>i.addEventListener("keydown",e=>{if(e.key==="Enter")submitReading();}));
    return;
  }
  busy=false;last=m;
  $("app").innerHTML=(VIEWS[m.screen]||(()=>""))(m);
  if(m.screen!=="done"&&m.notice)(document.querySelector(".stepper")||document.querySelector(".sub")||document.querySelector("h1")).insertAdjacentHTML("afterend",notice(m));
  if(m.screen==="start")fillFil(m.filament);
  if(m.screen==="summary")pickColor(COLOR0);
  if(m.screen==="step"){
    const inputs=document.querySelectorAll(m.choices?"input[name=r]":"#r");
    inputs.forEach(i=>{i.addEventListener(m.choices?"change":"input",()=>{validReading(false);preview();});i.addEventListener("keydown",e=>{if(e.key==="Enter")submitReading();});});
    if(!m.choices){$("r").focus();return;}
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
        def _session_file(self):
            return Path(orca.host.plugin.storage()) / "session.json"

        def _load(self):
            try:
                return Session.from_json(self._session_file().read_text())
            except (OSError, ValueError, TypeError):
                return None

        def _save(self, s):
            self._session_file().write_text(s.to_json())

        def _clear(self):
            self._session_file().unlink(missing_ok=True)

        def on_message(self, msg):
            # Hilo de UI: único sitio donde app_info() es válido. El trabajo va a un hilo propio
            # porque begin_update() bloquea mientras Orca selecciona el preset en la UI.
            if isinstance(msg, str):
                msg = json.loads(msg)
            if self._lang is None:
                try:
                    self._lang = lang_of(orca.host.app_info().get("language"))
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
            self.post_message(data)     # thread-safe en Orca (CallAfter)

        # -- lectura y escritura de presets (worker) -------------------------
        def _variant(self, slot, tr):
            """(preset del slot, columna de la variante activa)."""
            bundle = orca.host.preset_bundle()
            preset = bundle.current_filament_presets()[slot - 1]
            i = variant_index(preset.config_value("filament_extruder_variant"),
                              bundle.current_printer_preset().config_value("printer_extruder_variant"))
            if i is None:
                raise ValueError(tr["variant_unknown"])
            return preset, i

        def _read_filament(self, tr):
            bundle = orca.host.preset_bundle()
            name = bundle.current_filament_preset_names()[0]
            preset, i = self._variant(1, tr)
            base = {}
            for key in KEYS:
                try:
                    base[key] = fmt(first_float(variant_get(preset.config_value(key), i)))
                except Exception:
                    pass
            for key in BASIC:
                try:
                    base[key] = basic_display(key, bundle.full_config_value(key))
                except Exception:
                    pass
            try:
                bowden = "bowden" in str(bundle.full_config_value("extruder_type")).lower()
            except Exception:
                bowden = False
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

        def _apply(self, s, values, tr):
            preset, i = self._variant(s.slot, tr)
            # Serializar todo antes de abrir la transacción: un error no deja nada a medias.
            values = {k: variant_set(preset.config_value(k), i, v) if k in KEYS else v for k, v in values.items()}
            tx = orca.host.preset.filament.begin_update(s.slot, "")
            for key, value in values.items():
                tx.set(key, value)
            tx.commit()

        # -- pantallas -------------------------------------------------------
        def _show_step(self, s, tr, notice=None, error=False):
            if s.done:
                cur = s.base
                rows = [[tr.get(f"k_{k}", k), f"{cur.get(k, '-')} {UNITS.get(k, '')}".strip(),
                         f"{v} {UNITS.get(k, '')}".strip()]
                        for k, v in s.values.items() if k != "enable_pressure_advance"]
                basic = [[k, tr[f"b_{k}"], kind, cur.get(k, ""), unit, lo, hi]
                         for k, kind, unit, lo, hi in BASIC_FIELDS]
                self._post({"screen": "summary", "rows": rows, "name": profile_name(s, tr), "basic": basic,
                            "types": MATERIAL_TYPES, "vendors": list(self._catalog()[0]),
                            "notice": notice, "error": error})
                return
            view = step_view(s, tr)
            view.update(can_launch=_tools() is not None, notice=notice, error=error)
            self._post(view)

        def _show_start(self, tr):
            s = self._load()
            if s is not None:
                self._post({"screen": "resume", "text": tr["resume"].format(
                    filament=s.filament, n=min(s.idx + 1, len(s.steps)), total=len(s.steps))})
                return
            cat, vendor, current = self._catalog()
            self._post({"screen": "start", "catalog": cat, "vendor": vendor, "filament": current})

        # Qué sesión exige cada acción: None = ninguna, "any" = alguna,
        # "active" = sin terminar, "done" = terminada. Lo demás -> pantalla de inicio.
        NEEDS = {"ready": None, "set_tips": None, "reset": None, "start": None,
                 "resume": "any", "back": "any",
                 "preview": "active", "launch": "active", "reading": "active", "finish": "done"}
        SILENT = ("preview", "set_tips")  # la página no espera respuesta

        def _handle(self, msg, tr):
            action = msg.get("action")
            s = self._load()
            need = self.NEEDS.get(action, "unknown")
            if need is None or (s is not None and need in ("any", "done" if s.done else "active")):
                getattr(self, f"_do_{action}")(msg, s, tr)
            elif action not in self.SILENT:
                # Sin sesión válida (p. ej. session.json borrado): la UI espera respuesta.
                self._show_start(tr)

        def _do_ready(self, msg, s, tr):
            self._post({"screen": "i18n", "t": tr, "lang": self._lang or "en",
                        "tips": bool(self._config()["show_tips"])})
            self._show_start(tr)

        def _do_set_tips(self, msg, s, tr):
            self.save_config(json.dumps({**self._config(), "show_tips": bool(msg.get("value"))}))

        def _do_reset(self, msg, s, tr):
            self._clear()
            self._show_start(tr)

        def _do_start(self, msg, s, tr):
            # begin_update con nombre selecciona ese filamento en el slot 1 (flujo normal de la UI).
            orca.host.preset.filament.begin_update(1, msg["filament"])
            name, base, bowden, kind = self._read_filament(tr)
            s = Session(filament=name, slot=1, level=msg["level"], bowden=bowden, base=base, kind=kind)
            self._save(s)
            self._show_step(s, tr, tr["filament_kind"].format(kind=f"{name} → {kind}"))

        def _do_resume(self, msg, s, tr):
            self._show_step(s, tr)

        def _do_back(self, msg, s, tr):
            s.back()
            self._save(s)
            self._show_step(s, tr)

        def _do_preview(self, msg, s, tr):
            # Solo calcula: no registra ni aplica. Fuera de rango -> sin campos.
            try:
                fields = editable_fields(compute(s.step, float(msg.get("value")), s.current(), s.params()), tr)
            except (TypeError, ValueError):
                fields = []
            self._post({"screen": "preview", "fields": fields})

        def _do_launch(self, msg, s, tr):
            ok = self._auto_launch(s)
            self._show_step(s, tr, tr["auto_ready"] if ok else tr["auto_failed"], not ok)

        def _do_reading(self, msg, s, tr):
            # float() rechaza texto/None y compute() rechaza NaN y valores fuera de rango.
            result = s.record(float(msg.get("value")), msg.get("overrides"))
            # Aplicar ya: la siguiente prueba debe usar el valor nuevo (p. ej. temperatura antes de MVS).
            self._apply(s, result, tr)
            self._save(s)
            self._show_step(s, tr, tr["applied"].format(
                step=tr[f"name_{s.steps[s.idx - 1]}"], values=describe(result, tr)))

        def _do_finish(self, msg, s, tr):
            name, extras = finish_extras(msg, profile_name(s, tr), s.base)
            # Reaplicar todo: una prueba pudo crear un proyecto nuevo y descartarlo.
            self._apply(s, {**s.values, **extras}, tr)
            text = tr["save_manual"].format(name=name)
            if _tools() is not None:
                try:
                    _call_tool("preset_save", {"type": "filament", "name": name, "filament_slot": s.slot})
                    text = tr["saved"].format(name=name)
                except Exception:
                    pass
            self._clear()
            self._post({"screen": "done", "text": text})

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
                    self._post({"screen": "done", "text": tr["error"].format(msg=e)})


    @orca.plugin
    class FilamentCalibratorPackage(orca.base):
        def register_capabilities(self):
            orca.register_capability(FilamentWizard)
