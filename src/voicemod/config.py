"""Configuración persistente en %APPDATA%\\voicemod\\config.json."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, fields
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
    try:
        return AppConfig(**{k: v for k, v in data.items() if k in known})
    except TypeError as exc:
        logger.warning("Configuración %s inválida (%s); se usan valores por defecto", path, exc)
        return AppConfig()


def save_config(config: AppConfig, path: Path | None = None) -> None:
    """Guarda la config de forma atómica (escribe a un temporal y reemplaza)."""
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(config), indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    logger.debug("Configuración guardada en %s", path)
