"""Icono en la bandeja del sistema (Fase 3) con pystray: Mostrar / Bypass / Salir.

El icono se dibuja con Pillow al arrancar (no hay archivos externos). pystray corre en su propio
hilo; los clics sólo llaman a las funciones que le pasa la app (que encolan en el controlador o
muestran/cierran la ventana), nunca tocan el motor de audio directamente.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

TRAY_TITLE = "VoiceMod"


def make_icon_image(size: int = 64) -> Any:
    """Dibuja el icono: círculo con degradado violeta y un micrófono blanco."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    # Fondo: círculos concéntricos para simular un degradado suave.
    steps = 8
    for i in range(steps):
        inset = i * size / (2 * steps) * 0.5
        shade = (110 + i * 12, 70 + i * 6, 230, 255)
        draw.ellipse((inset, inset, size - 1 - inset, size - 1 - inset), fill=shade)
    s = size / 64.0
    white = (255, 255, 255, 255)
    # Cápsula del micrófono, arco del soporte y pie.
    draw.rounded_rectangle((25 * s, 12 * s, 39 * s, 38 * s), radius=7 * s, fill=white)
    draw.arc((18 * s, 22 * s, 46 * s, 46 * s), start=0, end=180, fill=white, width=max(1, round(3 * s)))
    draw.line((32 * s, 46 * s, 32 * s, 52 * s), fill=white, width=max(1, round(3 * s)))
    draw.line((24 * s, 53 * s, 40 * s, 53 * s), fill=white, width=max(1, round(3 * s)))
    return image


class TrayIcon:
    """Icono de bandeja; `start()` lo muestra en un hilo propio y `stop()` lo quita."""

    def __init__(
        self,
        on_show: Callable[[], None],
        on_toggle_bypass: Callable[[], None],
        on_quit: Callable[[], None],
        is_bypass: Callable[[], bool],
    ) -> None:
        self._on_show = on_show
        self._on_toggle_bypass = on_toggle_bypass
        self._on_quit = on_quit
        self._is_bypass = is_bypass
        self._icon: Any = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        """Muestra el icono; False (con aviso en el log) si pystray no está disponible."""
        try:
            import pystray

            menu = pystray.Menu(
                pystray.MenuItem("Mostrar", lambda _icon, _item: self._on_show(), default=True),
                pystray.MenuItem("Bypass", lambda _icon, _item: self._on_toggle_bypass(),
                                 checked=lambda _item: self._is_bypass()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Salir", lambda _icon, _item: self._on_quit()),
            )
            self._icon = pystray.Icon("voicemod", make_icon_image(), TRAY_TITLE, menu)
        except Exception as exc:  # noqa: BLE001 - sin bandeja la ventana sigue funcionando
            logger.warning("No se pudo crear el icono de la bandeja: %s", exc)
            self._icon = None
            return False
        self._thread = threading.Thread(target=self._run, name="voicemod-bandeja", daemon=True)
        self._thread.start()
        return True

    def notify(self, message: str) -> None:
        """Globo de aviso (p. ej. la primera vez que la ventana se oculta en la bandeja)."""
        icon = self._icon
        if icon is None:
            return
        try:
            icon.notify(message, TRAY_TITLE)
        except Exception:  # noqa: BLE001 - el aviso es opcional
            logger.debug("No se pudo mostrar el aviso de la bandeja", exc_info=True)

    def refresh(self) -> None:
        """Actualiza la marca del bypass en el menú."""
        icon = self._icon
        if icon is not None:
            try:
                icon.update_menu()
            except Exception:  # noqa: BLE001 - cosmético
                logger.debug("No se pudo actualizar el menú de la bandeja", exc_info=True)

    def stop(self) -> None:
        icon, self._icon = self._icon, None
        if icon is not None:
            try:
                icon.stop()
            except Exception:  # noqa: BLE001 - al cerrar no importa el motivo
                logger.debug("Error al quitar el icono de la bandeja", exc_info=True)
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _run(self) -> None:
        icon = self._icon
        if icon is None:
            return
        try:
            icon.run()
        except Exception:  # noqa: BLE001 - no tumbar la app por la bandeja
            logger.exception("El icono de la bandeja terminó con un error")
