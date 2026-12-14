"""Integración con Windows para la ventana (Fase 3).

- WebView2: detección del runtime Evergreen según la documentación de Microsoft
  ("Detect if a WebView2 Runtime is already installed"): valor `pv` de la clave
  `EdgeUpdate\\Clients\\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}` en HKLM (con y sin WOW6432Node)
  o en HKCU; instalado si `pv` existe y no es vacío ni "0.0.0.0".
- Si falta, un MessageBox nativo con el enlace oficial de descarga.
- Fondo translúcido (Mica) sólo en Windows 11 (build >= 22000), con pywinstyles sobre el HWND de
  la ventana de pywebview. Para que Mica se vea, WebView2 debe tener fondo transparente y la página
  también (la UI cambia su fondo a transparente cuando `settings.translucent` está activo).
"""

from __future__ import annotations

import logging
import sys
import webbrowser
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

WEBVIEW2_CLIENT_ID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
# Página oficial de Microsoft con el instalador "Evergreen Bootstrapper".
WEBVIEW2_DOWNLOAD_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"
WINDOWS_11_BUILD = 22000

# MessageBoxW
MB_YESNO = 0x04
MB_ICONERROR = 0x10
IDYES = 6
IDNO = 7

# DWMWA_SYSTEMBACKDROP_TYPE (Windows 11 22H2+): 1 = ninguno, 2 = Mica, 3 = Acrylic.
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2

_PROGRAM_NAME = "VoiceMod"


def _winreg() -> Any:
    try:
        import winreg
    except ImportError:  # pragma: no cover - no es Windows
        return None
    return winreg


def _query_pv(reg: Any, root: int, path: str) -> str | None:
    try:
        key = reg.OpenKey(root, path)
    except OSError:
        return None
    try:
        value, _kind = reg.QueryValueEx(key, "pv")
    except OSError:
        return None
    finally:
        reg.CloseKey(key)
    return value if isinstance(value, str) else None


def webview2_version(reg: Any) -> str | None:
    """Versión del runtime WebView2 instalado (None si no está)."""
    candidates = (
        (reg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_ID}"),
        (reg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_ID}"),
        (reg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_ID}"),
    )
    for root, path in candidates:
        version = _query_pv(reg, root, path)
        if version and version != "0.0.0.0":
            return version
    return None


def webview2_installed() -> bool:
    """True si el runtime de WebView2 (Edge) está instalado."""
    reg = _winreg()
    if reg is None:
        return False
    version = webview2_version(reg)
    logger.debug("WebView2 runtime: %s", version or "no instalado")
    return version is not None


def webview2_missing_message() -> str:
    return (
        "VoiceMod necesita Microsoft Edge WebView2 Runtime para mostrar su ventana y no está instalado.\n\n"
        f"Descárgalo gratis desde la página oficial de Microsoft:\n{WEBVIEW2_DOWNLOAD_URL}\n"
        "(elige \"Evergreen Bootstrapper\"), instálalo y vuelve a abrir VoiceMod.\n\n"
        "¿Abrir la página de descarga ahora?"
    )


def _native_message_box(text: str, title: str, flags: int) -> int:
    import ctypes

    return int(ctypes.windll.user32.MessageBoxW(None, text, title, flags))


def show_webview2_missing(
    message_box: Callable[[str, str, int], int] = _native_message_box,
    open_url: Callable[[str], Any] = webbrowser.open,
) -> None:
    """Avisa con un MessageBox nativo que falta WebView2 y ofrece abrir la descarga oficial."""
    logger.error("Falta Microsoft Edge WebView2 Runtime (%s).", WEBVIEW2_DOWNLOAD_URL)
    try:
        answer = message_box(webview2_missing_message(), f"{_PROGRAM_NAME} - Falta WebView2", MB_YESNO | MB_ICONERROR)
    except Exception:  # noqa: BLE001 - sin MessageBox, al menos queda el log
        logger.debug("No se pudo mostrar el MessageBox", exc_info=True)
        return
    if answer == IDYES:
        open_url(WEBVIEW2_DOWNLOAD_URL)


def windows_build() -> int:
    """Número de build de Windows (0 si no es Windows)."""
    getter = getattr(sys, "getwindowsversion", None)
    return int(getter().build) if getter is not None else 0


def _styles_available() -> bool:
    try:
        import pywinstyles  # noqa: F401
    except Exception:  # noqa: BLE001 - ImportError u otro fallo al cargar
        return False
    return True


def translucent_supported(
    system: str | None = None, build: int | None = None, styles_available: bool | None = None
) -> bool:
    """El fondo translúcido (Mica) se ofrece sólo en Windows 11 con pywinstyles disponible."""
    system = sys.platform if system is None else system
    if system != "win32":
        return False
    build = windows_build() if build is None else build
    if build < WINDOWS_11_BUILD:
        return False
    return _styles_available() if styles_available is None else styles_available


class PyWinStyles:
    """Adaptador mínimo sobre pywinstyles (separado para poder probar `apply_translucent`)."""

    def apply_style(self, hwnd: int, style: str) -> None:
        import pywinstyles

        pywinstyles.apply_style(hwnd, style)

    def set_backdrop(self, hwnd: int, kind: int) -> None:
        from ctypes import c_int

        import pywinstyles

        from pywinstyles.py_win_style import ExtendFrameIntoClientArea

        # Atributo documentado de Windows 11 22H2+; el estilo "mica" de pywinstyles usa el antiguo.
        pywinstyles.ChangeDWMAttrib(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, c_int(kind))
        if kind != DWMSBT_NONE:
            # El material sólo se ve en el área cliente si el marco se extiende sobre ella
            # (el estilo "normal" de pywinstyles lo deshace al desactivar).
            ExtendFrameIntoClientArea(hwnd)


def window_handle(window: Any) -> int | None:
    """HWND de una ventana de pywebview en Windows (su `native` es un Form de WinForms)."""
    native = getattr(window, "native", None)
    if native is None:
        return None
    try:
        return int(native.Handle.ToInt64())
    except Exception:  # noqa: BLE001 - ventana todavía sin crear o backend distinto
        logger.debug("No se pudo obtener el HWND de la ventana", exc_info=True)
        return None


def webview_surface_setter(window: Any, background: str) -> Callable[[bool], None]:
    """Devuelve una función que pone el fondo de WebView2 y del Form en transparente u opaco.

    Se ejecuta en el hilo de la interfaz (Invoke de WinForms): WebView2 sólo acepta cambios ahí.
    """

    def set_surface(transparent: bool) -> None:
        from System import Action  # type: ignore[import-not-found]  # pythonnet, cargado por pywebview
        from System.Drawing import Color, ColorTranslator  # type: ignore[import-not-found]

        form = window.native
        opaque = ColorTranslator.FromHtml(background)

        def apply() -> None:
            webview = form.browser.webview
            webview.DefaultBackgroundColor = Color.Transparent if transparent else opaque
            # Negro + marco extendido: DWM dibuja el material de fondo donde no hay contenido opaco.
            form.BackColor = Color.Black if transparent else opaque

        form.Invoke(Action(apply))

    return set_surface


def apply_translucent(
    hwnd: int,
    enabled: bool,
    styles: Any = None,
    set_transparent_surface: Callable[[bool], None] | None = None,
) -> bool:
    """Activa/desactiva Mica en la ventana. Devuelve False (y lo registra) si algo falla."""
    styles = PyWinStyles() if styles is None else styles
    try:
        if set_transparent_surface is not None:
            set_transparent_surface(enabled)
        if enabled:
            styles.apply_style(hwnd, "mica")
            styles.set_backdrop(hwnd, DWMSBT_MAINWINDOW)
        else:
            styles.apply_style(hwnd, "normal")
            styles.set_backdrop(hwnd, DWMSBT_NONE)
    except Exception as exc:  # noqa: BLE001 - el fondo propio de la app sigue siendo válido
        logger.warning("No se pudo cambiar el fondo translúcido: %s", exc)
        _restore_opaque(hwnd, styles, set_transparent_surface)
        return False
    return True


def _restore_opaque(hwnd: int, styles: Any, set_transparent_surface: Callable[[bool], None] | None) -> None:
    """Tras un fallo, vuelve al fondo propio opaco (si no, la ventana quedaría negra/transparente)."""
    if set_transparent_surface is not None:
        try:
            set_transparent_surface(False)
        except Exception:  # noqa: BLE001 - se intenta igual el resto
            logger.debug("No se pudo restaurar el fondo opaco de WebView2", exc_info=True)
    try:
        styles.apply_style(hwnd, "normal")
    except Exception:  # noqa: BLE001 - mejor esfuerzo
        logger.debug("No se pudo restaurar el estilo normal de la ventana", exc_info=True)
