"""Punto de entrada: sin argumentos abre la ventana (Fase 3); con --cli (u otras opciones), la consola.

CLI de consola (Fases 1 y 2, más el preset "Voz femenina"):

Lista dispositivos, elige entrada (preselecciona "ROG Delta") y salida (preselecciona
"CABLE Input"), aplica un cambio de tono o un preset de efectos y reporta la latencia estimada.
Mientras corre, las teclas 1-8 cambian de preset, b/0 activan el bypass y +/- ajustan el primer
parámetro del preset (cambios en caliente con crossfade). Ctrl+C sale limpio.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from voicemod import __version__
from voicemod.audio_engine import AudioEngine, AudioEngineError, Endpoint
from voicemod.config import AppConfig, load_config, save_config
from voicemod.devices import (
    DEFAULT_HOSTAPI,
    DEFAULT_INPUT_HINT,
    DEFAULT_OUTPUT_HINT,
    DeviceInfo,
    DeviceKind,
    filter_devices,
    query_devices,
    resolve_device,
)
from voicemod.effects import (
    MAX_SEMITONES,
    PRESETS,
    EffectChain,
    build_pitch_chain,
    build_preset,
    get_preset,
    resolve_params,
)
from voicemod.hotkeys import HOTKEYS_HELP, BypassAction, HotkeyState, KeyReader, PresetAction, handle_key

logger = logging.getLogger("voicemod")

EXIT_OK = 0
EXIT_AUDIO_ERROR = 1
EXIT_USAGE_ERROR = 2
LATENCY_TARGET_MS = 80.0
VB_CABLE_URL = "https://vb-audio.com/Cable/"
# Cada cuánto se leen las teclas y se revisa la salud del audio en el bucle principal.
POLL_INTERVAL_S = 0.05


class SelectionError(Exception):
    """Error de selección de dispositivo con mensaje para el usuario."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voicemod",
        description="Modulador de voz en tiempo real: micrófono -> efectos -> VB-Cable (CABLE Input). "
                    "Sin argumentos abre la ventana; con --cli usa la consola.",
    )
    parser.add_argument("--cli", action="store_true",
                        help="usa la consola en vez de la ventana (sin argumentos se abre la ventana)")
    parser.add_argument("--list-devices", action="store_true", help="lista los dispositivos y sale")
    parser.add_argument("--input", metavar="DISPOSITIVO",
                        help=f"índice o parte del nombre del micrófono (por defecto '{DEFAULT_INPUT_HINT}')")
    parser.add_argument("--output", metavar="DISPOSITIVO",
                        help=f"índice o parte del nombre de la salida (por defecto '{DEFAULT_OUTPUT_HINT}')")
    parser.add_argument("--pitch", type=float, metavar="SEMITONOS",
                        help=f"cambio de tono en semitonos, entre -{MAX_SEMITONES:g} y {MAX_SEMITONES:g} "
                             "(0 = voz original); no se combina con --preset")
    parser.add_argument("--preset", metavar="NOMBRE",
                        help=f"preset de efectos: {', '.join(PRESETS)} (ver --list-presets); "
                             "no se combina con --pitch")
    parser.add_argument("--param", action="append", metavar="NOMBRE=VALOR",
                        help="ajusta un parámetro del preset, p. ej. --param semitonos=-5 (se puede repetir)")
    parser.add_argument("--list-presets", action="store_true",
                        help="lista los presets con sus parámetros y rangos, y sale")
    parser.add_argument("--blocksize", type=int, metavar="MUESTRAS",
                        help="tamaño de bloque de audio (por defecto 256; menor = menos latencia, más CPU)")
    parser.add_argument("--samplerate", type=int, metavar="HZ", help="frecuencia de muestreo (por defecto 48000)")
    parser.add_argument("--host-api", default=DEFAULT_HOSTAPI,
                        help=f"host API de audio a usar (por defecto '{DEFAULT_HOSTAPI}')")
    parser.add_argument("-y", "--yes", action="store_true",
                        help="no preguntar: usar los dispositivos preseleccionados")
    parser.add_argument("-v", "--verbose", action="store_true", help="muestra detalles de depuración")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def setup_logging(verbose: bool) -> None:
    """Logging a stdout con formato simple (es la salida de la consola)."""
    # Nombres de dispositivos con caracteres raros no deben romper la consola cp1252.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="replace")
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s" if not verbose else "%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
        force=True,
    )


def _log_devices(title: str, devices: Sequence[DeviceInfo], selected: DeviceInfo | None = None) -> None:
    logger.info("%s:", title)
    for d in devices:
        mark = "*" if selected is not None and d.index == selected.index else " "
        logger.info(" %s [%d] %s  (%s, %d Hz)", mark, d.index, d.name, d.hostapi, int(d.default_samplerate))


def _not_found_message(kind: DeviceKind, spec: str) -> str:
    if kind == "output" and spec.casefold() == DEFAULT_OUTPUT_HINT.casefold():
        return (
            f"No se encontró la salida '{spec}'. ¿Está instalado VB-Cable? "
            f"Descárgalo de {VB_CABLE_URL}, instálalo como administrador y reinicia Windows."
        )
    label = "el micrófono" if kind == "input" else "la salida"
    return f"No se encontró {label} '{spec}'. Usa --list-devices para ver los disponibles."


def choose_device(
    devices: Sequence[DeviceInfo],
    kind: DeviceKind,
    explicit: str | None,
    remembered: str | None,
    hint: str,
    interactive: bool,
) -> DeviceInfo:
    """Elige un dispositivo: --opción explícita > recordado en config > pista por defecto."""
    if explicit is not None:
        found = resolve_device(devices, explicit)
        if found is None:
            raise SelectionError(_not_found_message(kind, explicit))
        return found

    preselected = (resolve_device(devices, remembered) if remembered else None) or resolve_device(devices, hint)
    if not interactive:
        if preselected is None:
            raise SelectionError(_not_found_message(kind, hint))
        return preselected

    title = "Micrófonos (entrada)" if kind == "input" else "Salidas"
    _log_devices(title, devices, preselected)
    if preselected is None:
        logger.warning(_not_found_message(kind, hint))
    while True:
        default_txt = f" [{preselected.index}]" if preselected else ""
        answer = input(f"Elige {'la entrada' if kind == 'input' else 'la salida'}{default_txt}: ").strip()
        if not answer and preselected is not None:
            return preselected
        chosen = resolve_device(devices, answer) if answer else None
        if chosen is not None:
            return chosen
        logger.warning("Opción no válida: %r", answer)


@dataclass
class VoiceSelection:
    """Qué se aplica a la voz: un preset con sus parámetros o el cambio de tono de la Fase 1."""

    preset: str | None
    params: dict[str, float] = field(default_factory=dict)
    pitch: float = 0.0

    def describe(self) -> str:
        if self.preset is None:
            return f"Tono: {self.pitch:+g} semitonos"
        spec = PRESETS[self.preset]
        return f"Preset: {spec.label} ({spec.describe_params(self.params)})"

    def build_chain(self, sample_rate: int, blocksize: int) -> EffectChain:
        if self.preset is None:
            return build_pitch_chain(self.pitch, sample_rate, blocksize)
        return build_preset(self.preset, self.params, sample_rate, blocksize)


def parse_param(text: str) -> tuple[str, float]:
    """Convierte "nombre=valor" en (nombre, valor); ValueError con un mensaje claro si no se puede."""
    name, sep, raw = text.partition("=")
    name = name.strip()
    try:
        if not sep or not name:
            raise ValueError
        return name, float(raw)
    except ValueError:
        raise ValueError(
            f"Parámetro inválido '{text}': usa nombre=valor con un número (p. ej. --param semitonos=-5)"
        ) from None


def _remembered_params(slug: str, cfg: AppConfig) -> dict[str, float]:
    """Parámetros guardados del preset (si son del mismo preset y siguen siendo válidos)."""
    if cfg.preset != slug or not cfg.preset_params:
        return {}
    try:
        return resolve_params(slug, cfg.preset_params)
    except ValueError as exc:
        logger.warning("Se ignoran los parámetros guardados del preset: %s", exc)
        return {}


def resolve_selection(args: argparse.Namespace, cfg: AppConfig) -> VoiceSelection:
    """--preset/--pitch explícitos > preset recordado > tono recordado. ValueError si algo no vale.

    Un `--preset` explícito parte de los valores por defecto (+ `--param`); los parámetros
    guardados sólo se usan al retomar el preset recordado sin `--preset` ni `--pitch`.
    """
    if args.preset is not None and args.pitch is not None:
        raise ValueError("--preset y --pitch no se pueden usar juntos: elige un preset o un cambio de tono.")
    overrides = dict(parse_param(text) for text in args.param or ())
    slug = args.preset
    base: dict[str, float] = {}
    if slug is None and args.pitch is None and cfg.preset is not None:
        if cfg.preset in PRESETS:
            slug = cfg.preset
            base = _remembered_params(slug, cfg)
        else:
            logger.warning("Se ignora el preset guardado desconocido '%s'.", cfg.preset)
    if slug is not None:
        get_preset(slug)  # valida el nombre antes de mirar los parámetros
        params = resolve_params(slug, {**base, **overrides})
        return VoiceSelection(slug, params, cfg.pitch_semitones)
    if overrides:
        raise ValueError("--param necesita un preset: usa --preset NOMBRE (ver --list-presets).")
    pitch = args.pitch if args.pitch is not None else cfg.pitch_semitones
    return VoiceSelection(None, {}, pitch)


def list_presets() -> None:
    logger.info("Presets disponibles (tecla, nombre para --preset, parámetros):")
    for key, spec in enumerate(PRESETS.values(), start=1):
        params = "; ".join(p.describe() for p in spec.params)
        logger.info("  [%d] %-8s %-15s %s", key, spec.slug, spec.label, params)
    logger.info("Ejemplo: python -m voicemod --preset robot --param frecuencia=60")
    logger.info(HOTKEYS_HELP)


def _apply_action(
    action: PresetAction | BypassAction,
    selection: VoiceSelection,
    bypass: bool,
    engine: AudioEngine,
    sample_rate: int,
    blocksize: int,
    chain: EffectChain,
) -> tuple[VoiceSelection, bool, EffectChain]:
    """Aplica una acción de teclado al motor (la cadena se construye aquí, fuera del callback).

    Devuelve la selección, el bypass y la cadena de esa selección tal como quedan pedidos.
    """
    if isinstance(action, BypassAction):
        engine.set_bypass(action.enabled)
        logger.info("Bypass: %s", "activado (voz normal)" if action.enabled else f"desactivado ({selection.describe()})")
        return selection, action.enabled, chain
    new = VoiceSelection(action.slug, dict(action.params), selection.pitch)
    try:
        new_chain = new.build_chain(sample_rate, blocksize)
    except Exception as exc:  # noqa: BLE001 - una tecla nunca debe cortar la sesión de audio
        logger.warning("No se pudo aplicar el preset %s: %s", PRESETS[action.slug].label, exc)
        return selection, bypass, chain
    engine.set_chain(new_chain)
    if bypass:
        # Elegir un preset quita el bypass: se quiere escuchar el efecto elegido.
        engine.set_bypass(False)
        logger.info("Bypass: desactivado")
    logger.info("%s", new.describe())
    return new, False, new_chain


def _selection_name(selection: VoiceSelection) -> str:
    """Nombre corto de lo que se intentó aplicar (para el aviso de un cambio fallido)."""
    if selection.preset is None:
        return f"tono {selection.pitch:+g} semitonos"
    return PRESETS[selection.preset].label


def _endpoint(device: DeviceInfo) -> Endpoint:
    return Endpoint(index=device.index, name=device.name, wasapi="WASAPI" in device.hostapi)


class _AudioLost(Exception):
    """El audio se cortó mientras corría (mensaje para el usuario)."""


def _run_loop(
    engine: AudioEngine,
    reader: KeyReader,
    selection: VoiceSelection,
    chain: EffectChain,
    sample_rate: int,
    blocksize: int,
    remember: Callable[[VoiceSelection], None],
) -> None:
    """Bucle principal: atajos de teclado y vigilancia del audio hasta Ctrl+C o un corte.

    Si el hilo de audio abandona una cadena nueva (`failed_switches` sube), se vuelve a la
    selección anterior: estado de las teclas, bypass y config quedan como antes del cambio.
    """
    bypass = False
    # Selección, bypass y cadena previos al último cambio aplicado (a los que se vuelve si falla).
    previous = (selection, bypass, chain)
    failed_seen = engine.failed_switches
    while True:
        time.sleep(POLL_INTERVAL_S)
        # Se revisa antes de leer teclas: el hilo de audio tuvo una vuelta entera para tomar el
        # último pedido, así el fallo se atribuye a ese cambio y no a uno posterior.
        if engine.failed_switches != failed_seen:
            failed = selection
            selection, bypass, chain = previous
            # Volver a pedir la cadena anterior (la que sigue sonando: no hace nada en el audio)
            # deja al motor con esa selección para el próximo bypass.
            engine.set_chain(chain)
            if bypass:
                engine.set_bypass(True)
            failed_seen = engine.failed_switches
            logger.warning("No se pudo aplicar el cambio de efecto: %s (la cadena nueva falló en el audio); "
                           "se vuelve a %s%s.", _selection_name(failed), selection.describe(),
                           " con bypass activado" if bypass else "")
            remember(selection)
        for key in reader.read_keys():
            action = handle_key(key, HotkeyState(selection.preset, selection.params, bypass))
            if action is None:
                continue
            current = (selection, bypass, chain)
            selection, bypass, chain = _apply_action(action, selection, bypass, engine, sample_rate, blocksize, chain)
            if (selection, bypass, chain) != current:
                previous = current
            logger.debug("Latencia estimada: %s", engine.latency_report().describe())
            if isinstance(action, PresetAction):
                remember(selection)
        problem = engine.check_health()
        if problem:
            raise _AudioLost(problem)


def _query_devices() -> list[DeviceInfo] | None:
    """Consulta los dispositivos; None (con el error ya registrado) si PortAudio falla."""
    try:
        return query_devices()
    except Exception as exc:  # noqa: BLE001 - PortAudio puede fallar de muchas formas
        logger.error("No se pudieron consultar los dispositivos de audio: %s", exc)
        return None


def run(args: argparse.Namespace) -> int:
    if args.list_presets:
        list_presets()
        return EXIT_OK
    if args.list_devices:
        devices = _query_devices()
        if devices is None:
            return EXIT_AUDIO_ERROR
        _log_devices("Micrófonos (entrada)", filter_devices(devices, "input", args.host_api))
        _log_devices("Salidas", filter_devices(devices, "output", args.host_api))
        return EXIT_OK

    # Primero se validan los argumentos: un --preset/--param/--pitch inválido sale con código 2
    # aunque PortAudio falle.
    cfg = load_config()
    blocksize = args.blocksize or cfg.blocksize
    sample_rate = args.samplerate or cfg.sample_rate
    if blocksize <= 0 or sample_rate <= 0:
        logger.error("El tamaño de bloque y la frecuencia de muestreo deben ser positivos.")
        return EXIT_USAGE_ERROR
    try:
        selection = resolve_selection(args, cfg)
    except ValueError as exc:
        logger.error("%s", exc)
        return EXIT_USAGE_ERROR
    try:
        chain = selection.build_chain(sample_rate, blocksize)
    except ValueError as exc:
        logger.error("Cambio de tono inválido: %s", exc)
        return EXIT_USAGE_ERROR

    all_devices = _query_devices()
    if all_devices is None:
        return EXIT_AUDIO_ERROR
    inputs = filter_devices(all_devices, "input", args.host_api)
    outputs = filter_devices(all_devices, "output", args.host_api)

    interactive = not args.yes
    try:
        mic = choose_device(inputs, "input", args.input, cfg.input_device, DEFAULT_INPUT_HINT, interactive)
        out = choose_device(outputs, "output", args.output, cfg.output_device, DEFAULT_OUTPUT_HINT, interactive)
    except SelectionError as exc:
        logger.error("%s", exc)
        return EXIT_USAGE_ERROR

    engine = AudioEngine(_endpoint(mic), [_endpoint(out)], sample_rate, blocksize, chain)
    try:
        # Si falla o se pulsa Ctrl+C a mitad de arranque, start() ya cierra los streams abiertos;
        # el KeyboardInterrupt se relanza y main() lo trata como cancelación.
        engine.start()
    except AudioEngineError as exc:
        logger.error("%s", exc)
        return EXIT_AUDIO_ERROR

    try:
        report = engine.latency_report()
        logger.info("Entrada: %s | Salida: %s", mic.name, out.name)
        logger.info("%s | bloque %d muestras a %d Hz", selection.describe(), blocksize, sample_rate)
        logger.info("Latencia estimada: %s", report.describe())
        if report.total_ms > LATENCY_TARGET_MS:
            logger.warning("La latencia supera el objetivo de %.0f ms; prueba con --blocksize menor.",
                           LATENCY_TARGET_MS)

        def remember(sel: VoiceSelection) -> None:
            # No poder guardar la config nunca corta la sesión de audio.
            try:
                # replace(): se conservan los ajustes de la ventana (monitoreo, atajos, fondo).
                save_config(replace(cfg, input_device=mic.name, output_device=out.name, blocksize=blocksize,
                                    sample_rate=sample_rate, pitch_semitones=sel.pitch,
                                    preset=sel.preset, preset_params=dict(sel.params)))
            except OSError as exc:
                logger.warning("No se pudo guardar la configuración: %s", exc)

        remember(selection)
        logger.info("Procesando audio... pulsa Ctrl+C para salir.")
        logger.info(HOTKEYS_HELP)
        _run_loop(engine, KeyReader(), selection, chain, sample_rate, blocksize, remember)
    except _AudioLost as exc:
        logger.error("%s", exc)
        return EXIT_AUDIO_ERROR
    except KeyboardInterrupt:
        logger.info("Deteniendo...")
    finally:
        engine.stop()
        logger.debug("underruns=%d overruns=%d errores_callback=%d avisos_estado=%d",
                     engine.underruns, engine.overruns, engine.callback_errors, engine.status_flags)
    logger.info("Listo. ¡Hasta luego!")
    return EXIT_OK


def launch_gui() -> int:
    """Abre la ventana (import diferido: la consola no carga pywebview).

    Log a %APPDATA%\\voicemod\\logs\\voicemod.log (más la consola si existe); en el .exe sin
    consola es el único registro, incluidas las excepciones no controladas.
    """
    from voicemod import app, logging_setup

    log_path = logging_setup.setup_gui_logging()
    logger.info("VoiceMod %s (log: %s)", __version__, log_path or "sin archivo")
    return app.run_gui()


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        return launch_gui()
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)
    try:
        return run(args)
    except KeyboardInterrupt:
        # Ctrl+C durante la selección de dispositivos: salir sin traza.
        logger.info("\nCancelado.")
        return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
