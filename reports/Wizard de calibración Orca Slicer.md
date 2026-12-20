# Construye el wizard: plugin hoy, MCP mañana

**No existe ningún plugin de Orca Slicer que guíe todas las calibraciones de un filamento, lance cada prueba, reciba los resultados y guarde el perfil al final.** Lo que hay son piezas sueltas. PerfectFit tiene el mejor wizard, pero es una app externa que no lanza pruebas. Filament Lab y OverCalibrated sí son plugins y escriben presets, pero están muy verdes y fabrican sus propias placas en vez de usar las pruebas de Orca. La buena noticia es que desde la **v2.5.0 (noviembre de 2026) Orca tiene un sistema oficial de plugins en Python**, instalable sin recompilar. En la versión estable actual, **v2.5.4**, ese sistema permite construir casi todo el wizard dentro de Orca: interfaz, captura de resultados y escritura del perfil. Faltan dos cosas. La primera: un plugin no puede lanzar las calibraciones nativas, así que en ese paso solo puede guiar al usuario. La segunda: no puede guardar el perfil en silencio, así que el usuario tiene que pulsar Guardar. Ambos huecos se cierran en la rama de desarrollo de Orca, que ya trae `orca.host.tools` y un **servidor MCP oficial** con `calibration_generate_test` y `preset_save`. Ese código no está publicado en ninguna versión estable y sus nombres pueden cambiar. La recomendación tiene dos capas. Primero, un plugin con detección de capacidades que funcione hoy en Klipper/Moonraker y se automatice solo cuando llegue la 2.6. Después, una skill de Claude/Codex sobre el MCP oficial, que es la vía más barata para la experiencia conversacional y la que hereda el soporte de todas las impresoras de Orca.

## Veredicto por etapa: un archivo omitido y dos creados

| Etapa | Archivo | ¿Creado? | Motivo |
|---|---|---|---|
| 1. Plugin existente | `plugin_existente.md` | **No** | Ninguna herramienta cumple los cuatro requisitos (guiar, lanzar, recibir, guardar). Las soluciones parciales se documentan como estado del arte en la etapa 2 |
| 2. Nuevo plugin | [`nuevo_plugin.md`](../nuevo_plugin.md) | **Sí** | Es viable en gran parte. Incluye la API, las claves de perfil, la metodología, los niveles de intensidad, la viabilidad pieza a pieza, la arquitectura y los riesgos |
| 3. Alternativas | [`alternativas_mcp_skill.md`](../alternativas_mcp_skill.md) | **Sí** | El lanzamiento automático no es viable como plugin en la versión estable, y el MCP oficial de Orca (nightly) lo resuelve |
| 3. Otras alternativas | `alternativas_app_companion.md`, etc. | **No** | No resultaron competitivas. Se resumen en un párrafo dentro de `alternativas_mcp_skill.md` |

El panorama de soluciones parciales explica por qué la etapa 1 no aplica. **PerfectFit** guía siete pruebas con modo Coach, pero solo indica en qué menú de Orca está cada una. Su escritura directa del preset es experimental, está verificada solo en Windows y no menciona Klipper ([GitHub](https://github.com/Django1982/Filament_Calibration_Wizard); [3DBoma](https://3dboma.com/en/news/perfectfit-walks-you-through-filament-calibration-for-orcaslicer-and-bambu)). **Filament Lab** es un plugin real que guarda un preset por bobina, pero tiene 1 estrella, funciona solo en Windows y su interfaz está en ruso ([GitHub](https://github.com/ValenokMC/Filament-Lab)). **OverCalibrated** se distribuye por el hub de Orca Cloud con un botón "Apply to Orca", pero su propio autor lo describe como "vibe coded" ([Orca Cloud](https://cloud.orcaslicer.com/p/36056a166aeb)). Todos tienen semanas de vida, así que conviene revisar el hub otra vez antes de construir.

## Un plugin en 2.5.4 cubre cuatro de las seis piezas

El sistema de plugins ofrece una pestaña HTML (`Pages`), ventanas y paneles. Lee presets con `orca.host.preset_bundle()` y los edita con `orca.host.preset.filament.begin_update(...)`→`set`→`commit` ([PluginHostPresets.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/plugin/host/PluginHostPresets.cpp)). Hay dos límites. La API **edita el preset en memoria y no guarda en disco**, por diseño ("No hidden persistence") ([preset-plugin-api.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/docs/HLSD/preset-plugin-api.md)). Y **ningún binding de Python de la versión estable expone las calibraciones**, que siguen dentro del C++ de `Plater::calib_*` ([Plater.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/GUI/Plater.cpp)).

| Pieza | v2.5.4 estable | master (sin publicar) |
|---|---|---|
| Interfaz dentro de Orca | Sí | Sí |
| Lanzar calibración | **Solo guiando al usuario** | Sí, con `calibration_generate_test` |
| Enviar a la impresora | El usuario pulsa Imprimir; o HTTP directo a Moonraker | `print_start` / `printer_send` (con diálogo de confirmación) |
| Recibir resultados | Sí | Sí |
| Escribir el perfil | Sí, sin guardar | Sí, con `settings_set` + `preset_save` |
| Que Orca lo vea | Tras un clic en Guardar | Inmediato |

La metodología ya está resuelta en la documentación oficial. Hay cinco pruebas por filamento, en un orden fijo: Temperatura → Velocidad volumétrica máxima → Pressure Advance → Flow ratio → Retracción. Las pruebas avanzadas son mayormente por impresora ([guía de calibración](https://www.orcaslicer.com/wiki/guides/calibration_guide)). El wizard tiene que cuidar tres detalles fáciles de pasar por alto: el flujo YOLO usa una fórmula **aditiva** y el método de dos pasadas una **multiplicativa** ([wiki flow ratio](https://www.orcaslicer.com/wiki/calibration/flow_ratio_calib.html)); escribir `pressure_advance` sin activar `enable_pressure_advance` no tiene efecto ([GCode.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/GCode.cpp)); y Orca inyecta el PA según el firmware (Klipper, Marlin, RRF, Bambu), así que escribir valores no requiere lógica por impresora ([GCodeWriter.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/GCodeWriter.cpp)). Los tres niveles de intensidad propuestos (Rápido ~2 impresiones, Estándar ~5–6, Exhaustivo 8+) son diseño propio, ya que no hay un esquema publicado y los tiempos no están medidos.

## El MCP oficial convierte la idea en una skill

El PR #17819 incorporó a Orca un servidor MCP oficial con unos ~130 comandos. Se fusionó el 26 de noviembre de 2026, está en nightly y se espera para la 2.6.0 ([PR #17819](https://github.com/OrcaSlicer/OrcaSlicer/pull/17819)). Escucha solo en `127.0.0.1:13619`, se autentica con un token y viene apagado por defecto ([mcp-server.md](https://github.com/OrcaSlicer/OrcaSlicer/blob/3e1f6ede9d0d47782dad62a3fa090af1f7c844cc/docs/HLSD/mcp-server.md)). Con él, la pieza propia se reduce a una **skill compartida por Claude Code y Codex**, que usan el mismo formato `SKILL.md` ([Codex Skills](https://developers.openai.com/codex/skills)), y opcionalmente a un MCP mínimo que guarde la sesión para retomarla entre impresiones largas. Como el envío pasa por las conexiones de Orca, esta vía **hereda todas las impresoras que Orca soporta**, Bambu incluida. Los MCP comunitarios (MaxEllis, ShreddyKrueger75, DMontgomery40) no tienen herramientas de calibración. El plan B para la versión estable sería la CLI de Orca más Moonraker, pero la CLI no tiene modo de calibración, así que habría que reconstruir las pruebas ([cli_actions](https://github.com/OrcaSlicer/OrcaSlicer/wiki/cli_actions)).

| Opción | Cobertura de la idea | Funciona hoy en estable | Impresoras | Esfuerzo | Riesgo principal |
|---|---|---|---|---|---|
| **Plugin con detección de capacidades** | ~80 % hoy, ~100 % con la 2.6 | Sí | Todas vía Orca; Moonraker directo | Medio | API joven; lanzamiento manual hasta la 2.6 |
| **Skill + MCP oficial** | ~90 %, conversacional | No (solo nightly) | Todas las de Orca | Bajo | Nombres de herramientas sin publicar; Orca debe estar abierto |
| **Skill + MCP propio (CLI + Moonraker)** | ~75 % | Sí | Klipper primero, el resto con adaptadores | Medio-alto | Pruebas reconstruidas frágiles |
| App complementaria | Como la anterior, sin agente | Sí | Según adaptadores | Alto | Duplica a PerfectFit |

**Recomendación:** construir primero el plugin. Es la única opción que funciona en la versión estable, está dentro de Orca y no depende de un LLM. Su lanzador debe aislarse detrás de `hasattr(orca.host, "tools")`. En paralelo, escribir la skill contra el MCP oficial en nightly, reutilizando la misma tabla de pruebas, fórmulas y niveles. Ambos productos comparten casi todo el conocimiento de dominio.

## Lo que sigue sin confirmarse

Hay cuatro incertidumbres que pueden cambiar el diseño. **Los nombres `orca.host.tools.call`, `calibration_generate_test`, `settings_set` y `preset_save` salen de la documentación de un commit de master** (`3e1f6ed`, 19 de diciembre de 2026): no se ejecutaron y no hay fecha para la 2.6. **La recarga en caliente de presets no está confirmada.** No se encontró ningún *file watcher*, y tampoco se sabe si `bundles.reload_local()` vuelve a escanear los presets de usuario normales. Por eso escribir JSON con Orca abierto no es seguro ([Preset.cpp](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/libslic3r/Preset.cpp)). **No se sabe si `orca.host.model` permite reconstruir una prueba desde Python**, que sería la única forma de lanzar pruebas en la versión estable sin el usuario. Y **no se hizo ningún prototipo de extremo a extremo.**

## Conclusión

La pregunta de partida, "¿plugin o MCP?", resulta ser falsa: Orca está convirtiendo su catálogo de comandos en una sola superficie que comparten los plugins (`orca.host.tools`) y los agentes (MCP). Lo que de verdad hay que construir, y que nadie ha publicado, es el **conocimiento de dominio**: el orden de las pruebas, las fórmulas, las reglas para repetir y los avisos por firmware. Ese conocimiento debe vivir en un módulo independiente de la interfaz, para que el plugin y la skill lo compartan. Quien lo tenga listo cuando salga la 2.6 tendrá el wizard completo casi sin coste adicional.

El orden práctico es: un prototipo del plugin en v2.5.4 con Klipper para validar en tiempo de ejecución el guardado y la recarga de presets, y después una prueba de `calibration_generate_test` en nightly. Ese segundo paso confirma o descarta la mitad automática del proyecto antes de invertir en ella.
