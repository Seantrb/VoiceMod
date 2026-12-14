"""Configuración persistente en %APPDATA%\\voicemod\\config.json."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field, fields
from typing import Any
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class AppConfig:
    """Preferencias del usuario. Los dispositivos se recuerdan por nombre, no por índice."""

    input_device: str | None = None
    output_device: str | None = None
    blocksize: int = 256
    sample_rate: int = 48000
    pitch_semitones: float = 0.0
    # Fase 2: preset elegido (slug; None = modo tono de la Fase 1) y sus parámetros.
    preset: str | None = None
    preset_params: dict[str, float] = field(default_factory=dict)


def config_path() -> Path:
    """Ruta del archivo de configuración (usa %APPDATA%, o el home si no existe)."""
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "voicemod" / "config.json"


def load_config(path: Path | None = None) -> AppConfig:
    """Carga la config; ante archivo ausente o corrupto devuelve valores por defecto."""
    path = path or config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return AppConfig()
    except (OSError, ValueError) as exc:
        logger.warning("No se pudo leer la configuración %s (%s); se usan valores por defecto", path, exc)
        return AppConfig()
    if not isinstance(data, dict):
        logger.warning("Configuración %s con formato inválido; se usan valores por defecto", path)
        return AppConfig()
    known = {f.name for f in fields(AppConfig)}
    values = _sanitize_preset({k: v for k, v in data.items() if k in known}, path)
    try:
        return AppConfig(**values)
    except TypeError as exc:
        logger.warning("Configuración %s inválida (%s); se usan valores por defecto", path, exc)
        return AppConfig()


def _sanitize_preset(values: dict[str, Any], path: Path) -> dict[str, Any]:
    """Descarta preset/parámetros con tipos inválidos (archivo editado a mano) sin perder el resto."""
    preset = values.get("preset")
    if preset is not None and not isinstance(preset, str):
        logger.warning("Preset inválido en %s; se ignora", path)
        values.pop("preset")
    params = values.get("preset_params")
    if params is not None:
        valid = isinstance(params, dict) and all(
            isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) for k, v in params.items()
        )
        if valid:
            values["preset_params"] = {k: float(v) for k, v in params.items()}
        else:
            logger.warning("Parámetros de preset inválidos en %s; se ignoran", path)
            values.pop("preset_params")
    return values


def save_config(config: AppConfig, path: Path | None = None) -> None:
    """Guarda la config de forma atómica (escribe a un temporal y reemplaza)."""
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(config), indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    logger.debug("Configuración guardada en %s", path)
