"""Fase 1: prototipo de consola.

Lista dispositivos, elige entrada (preselecciona "ROG Delta") y salida (preselecciona
"CABLE Input"), aplica un cambio de tono configurable y reporta la latencia estimada.
Ctrl+C sale limpio.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from collections.abc import Sequence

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
from voicemod.effects import MAX_SEMITONES, build_pitch_chain

logger = logging.getLogger("voicemod")

EXIT_OK = 0
EXIT_AUDIO_ERROR = 1
EXIT_USAGE_ERROR = 2
LATENCY_TARGET_MS = 80.0
VB_CABLE_URL = "https://vb-audio.com/Cable/"


class SelectionError(Exception):
    """Error de selección de dispositivo con mensaje para el usuario."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voicemod",
        description="Modulador de voz en tiempo real: micrófono -> efectos -> VB-Cable (CABLE Input).",
    )
    parser.add_argument("--list-devices", action="store_true", help="lista los dispositivos y sale")
    parser.add_argument("--input", metavar="DISPOSITIVO",
                        help=f"índice o parte del nombre del micrófono (por defecto '{DEFAULT_INPUT_HINT}')")
    parser.add_argument("--output", metavar="DISPOSITIVO",
                        help=f"índice o parte del nombre de la salida (por defecto '{DEFAULT_OUTPUT_HINT}')")
    parser.add_argument("--pitch", type=float, metavar="SEMITONOS",
                        help=f"cambio de tono en semitonos, entre -{MAX_SEMITONES:g} y {MAX_SEMITONES:g} "
                             "(0 = voz original)")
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


def _endpoint(device: DeviceInfo) -> Endpoint:
    return Endpoint(index=device.index, name=device.name, wasapi="WASAPI" in device.hostapi)


def run(args: argparse.Namespace) -> int:
    try:
        all_devices = query_devices()
    except Exception as exc:  # noqa: BLE001 - PortAudio puede fallar de muchas formas
        logger.error("No se pudieron consultar los dispositivos de audio: %s", exc)
        return EXIT_AUDIO_ERROR

    inputs = filter_devices(all_devices, "input", args.host_api)
    outputs = filter_devices(all_devices, "output", args.host_api)

    if args.list_devices:
        _log_devices("Micrófonos (entrada)", inputs)
        _log_devices("Salidas", outputs)
        return EXIT_OK

    cfg = load_config()
    pitch = args.pitch if args.pitch is not None else cfg.pitch_semitones
    blocksize = args.blocksize or cfg.blocksize
    sample_rate = args.samplerate or cfg.sample_rate
    if blocksize <= 0 or sample_rate <= 0:
        logger.error("El tamaño de bloque y la frecuencia de muestreo deben ser positivos.")
        return EXIT_USAGE_ERROR
    try:
        chain = build_pitch_chain(pitch, sample_rate, blocksize)
    except ValueError as exc:
        logger.error("Cambio de tono inválido: %s", exc)
        return EXIT_USAGE_ERROR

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
        logger.info("Tono: %+g semitonos | bloque %d muestras a %d Hz", pitch, blocksize, sample_rate)
        logger.info("Latencia estimada: %s", report.describe())
        if report.total_ms > LATENCY_TARGET_MS:
            logger.warning("La latencia supera el objetivo de %.0f ms; prueba con --blocksize menor.",
                           LATENCY_TARGET_MS)
        save_config(AppConfig(input_device=mic.name, output_device=out.name, blocksize=blocksize,
                              sample_rate=sample_rate, pitch_semitones=pitch))
        logger.info("Procesando audio... pulsa Ctrl+C para salir.")
        while True:
            time.sleep(0.5)
            problem = engine.check_health()
            if problem:
                logger.error("%s", problem)
                return EXIT_AUDIO_ERROR
    except KeyboardInterrupt:
        logger.info("Deteniendo...")
    finally:
        engine.stop()
        logger.debug("underruns=%d overruns=%d errores_callback=%d avisos_estado=%d",
                     engine.underruns, engine.overruns, engine.callback_errors, engine.status_flags)
    logger.info("Listo. ¡Hasta luego!")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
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
