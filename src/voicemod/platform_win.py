"""Integración con Windows para la ventana (Fase 3).

- WebView2: detección del runtime Evergreen según la documentación de Microsoft
  ("Detect if a WebView2 Runtime is already installed"): valor `pv` de la clave
  `EdgeUpdate\\Clients\\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}` en HKLM (con y sin WOW6432Node)
  o en HKCU; instalado si `pv` existe y no es vacío ni "0.0.0.0".
- Si falta, un MessageBox nativo con el enlace oficial de descarga.
- Fondo translúcido (Mica) sólo en Windows 11 (build >= 22000), con pywinstyles sobre el HWND de
  la ventana de pywebview. Para que Mica se vea, WebView2 debe tener fondo transparente y la página
  también (la UI cambia su fondo a transparente cuando `settings.translucent` está activo).
- Ventana sin marco (barra de título propia en HTML): pywebview crea el Form de WinForms con
  `FormBorderStyle.None`, que no se puede redimensionar ni acoplar (Aero Snap). `enable_frame_resize`
  le devuelve el marco de tamaño de Windows (WS_THICKFRAME + botones de sistema) y subclasifica su
  WndProc: WM_NCCALCSIZE quita el borde superior (no se ve barra nativa) y WM_NCHITTEST convierte en
  "barra de título" las zonas `app-region: drag` que WebView2 deja pasar (arrastre nativo con Snap,
  doble clic = maximizar). Si algo falla, la ventana queda sin marco y la barra HTML sigue funcionando.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import webbrowser
from collections.abc import Callable
from ctypes import wintypes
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

# Estilos y mensajes de ventana (winuser.h)
GWL_STYLE = -16
GWLP_WNDPROC = -4
WS_MAXIMIZEBOX = 0x00010000
WS_MINIMIZEBOX = 0x00020000
WS_THICKFRAME = 0x00040000
WS_SYSMENU = 0x00080000
FRAME_STYLES = WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCDESTROY = 0x0082
WM_GETMINMAXINFO = 0x0024
WM_WINDOWPOSCHANGING = 0x0046
WM_SIZE = 0x0005
SIZE_RESTORED = 0
GWL_EXSTYLE = -20
MONITOR_DEFAULTTONEAREST = 2
HTCLIENT = 1
HTCAPTION = 2
HTTOP = 12
HTTOPLEFT = 13
HTTOPRIGHT = 14
# Franja superior (px físicos) que redimensiona por arriba cuando llega a la ventana.
TOP_RESIZE_BORDER = 6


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


# --- Ventana sin marco: redimensionar y acoplar ------------------------------------------------

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM)


class _NCCALCSIZE_PARAMS(ctypes.Structure):  # noqa: N801 - nombre de la API de Windows
    _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]


class _MINMAXINFO(ctypes.Structure):  # noqa: N801
    _fields_ = [("ptReserved", wintypes.POINT), ("ptMaxSize", wintypes.POINT), ("ptMaxPosition", wintypes.POINT),
                ("ptMinTrackSize", wintypes.POINT), ("ptMaxTrackSize", wintypes.POINT)]


class _WINDOWPOS(ctypes.Structure):  # noqa: N801
    _fields_ = [("hwnd", wintypes.HWND), ("hwndInsertAfter", wintypes.HWND), ("x", ctypes.c_int),
                ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", ctypes.c_uint)]


class _MONITORINFO(ctypes.Structure):  # noqa: N801
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


def _user32() -> Any:
    """user32 propio (no el compartido de ctypes.windll): sus prototipos no afectan a pywebview."""
    lib = ctypes.WinDLL("user32", use_last_error=True)
    lib.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    lib.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    lib.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    lib.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    lib.CallWindowProcW.restype = LRESULT
    lib.CallWindowProcW.argtypes = [ctypes.c_ssize_t, wintypes.HWND, ctypes.c_uint, wintypes.WPARAM,
                                    wintypes.LPARAM]
    lib.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_uint]
    lib.IsZoomed.argtypes = [wintypes.HWND]
    lib.IsIconic.argtypes = [wintypes.HWND]
    lib.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    lib.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    lib.GetDpiForWindow.restype = ctypes.c_uint
    lib.GetDpiForWindow.argtypes = [wintypes.HWND]
    lib.MonitorFromWindow.restype = ctypes.c_void_p
    lib.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    lib.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
    lib.AdjustWindowRectEx.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    return lib


def top_hit_test(x: int, y: int, rect: tuple[int, int, int, int], maximized: bool,
                 border: int = TOP_RESIZE_BORDER) -> int:
    """Resultado de WM_NCHITTEST para un punto de la página que WebView2 dejó pasar (zona de arrastre).

    `rect` es (left, top, right, bottom) de la ventana en coordenadas de pantalla. La franja superior
    redimensiona (esquinas en diagonal) salvo maximizada; el resto es barra de título (arrastre nativo).
    """
    left, top, right, _bottom = rect
    if not maximized and y < top + border:
        if x < left + border * 2:
            return HTTOPLEFT
        if x >= right - border * 2:
            return HTTOPRIGHT
        return HTTOP
    return HTCAPTION


class FrameSubclass:
    """WndProc propio sobre el Form sin marco (se encadena al de WinForms con CallWindowProcW)."""

    def __init__(self, hwnd: int, user32: Any) -> None:
        self.hwnd = hwnd
        self._user32 = user32
        self._proc = WNDPROC(self._wndproc)  # referencia viva mientras exista la ventana
        self._old = 0
        self._size_kind = SIZE_RESTORED
        # Tras restaurar (desde maximizada o minimizada): (tamaño cliente, tamaño de ventana correcto).
        self._restored: tuple[tuple[int, int], tuple[int, int]] | None = None

    def install(self) -> None:
        address = ctypes.cast(self._proc, ctypes.c_void_p).value or 0
        ctypes.set_last_error(0)
        old = self._user32.SetWindowLongPtrW(self.hwnd, GWLP_WNDPROC, address)
        if not old:
            raise OSError(f"SetWindowLongPtrW(GWLP_WNDPROC) falló ({ctypes.get_last_error()})")
        self._old = old

    def _default(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        return int(self._user32.CallWindowProcW(self._old, hwnd, msg, wparam, lparam))

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        try:
            if msg == WM_NCCALCSIZE and wparam:
                return self._calc_size(hwnd, msg, wparam, lparam)
            if msg == WM_NCHITTEST:
                return self._hit_test(hwnd, msg, wparam, lparam)
            if msg == WM_GETMINMAXINFO:
                return self._min_max_info(hwnd, msg, wparam, lparam)
            if msg == WM_SIZE:
                self._on_size(hwnd, wparam, lparam)
            elif msg == WM_WINDOWPOSCHANGING:
                self._fix_restore_size(lparam)
            if msg == WM_NCDESTROY:
                _SUBCLASSES.pop(self.hwnd, None)
                self._user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, self._old)
        except Exception:  # noqa: BLE001 - nunca propagar una excepción dentro del WndProc
            logger.debug("Error en el WndProc de la ventana sin marco", exc_info=True)
        return self._default(hwnd, msg, wparam, lparam)

    def _calc_size(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        # Windows reserva el marco de tamaño en los 4 lados; arriba se devuelve al área cliente para
        # que no aparezca una franja nativa (los lados e inferior son invisibles en Windows 10/11).
        # Maximizada, la ventana sobresale el grosor del marco: ahí se respeta el recorte de Windows.
        params = ctypes.cast(lparam, ctypes.POINTER(_NCCALCSIZE_PARAMS)).contents
        top = params.rgrc[0].top
        result = self._default(hwnd, msg, wparam, lparam)
        if not self._user32.IsZoomed(hwnd):
            params.rgrc[0].top = top
        return result

    def _on_size(self, hwnd: int, kind: int, lparam: int) -> None:
        if kind == SIZE_RESTORED and self._size_kind != SIZE_RESTORED:
            rect = wintypes.RECT()
            self._user32.GetWindowRect(hwnd, ctypes.byref(rect))
            client = (lparam & 0xFFFF, (lparam >> 16) & 0xFFFF)
            self._restored = (client, (rect.right - rect.left, rect.bottom - rect.top))
        self._size_kind = kind

    def _fix_restore_size(self, lparam: int) -> None:
        # WinForms cree que el Form no tiene marco (FormBorderStyle.None): justo después de restaurar
        # pide un tamaño de ventana igual al tamaño cliente, y la ventana se achicaría el grosor del
        # marco en cada maximizar/restaurar. Ese pedido se corrige al tamaño que Windows restauró.
        restored, self._restored = self._restored, None
        if restored is None:
            return
        pos = ctypes.cast(lparam, ctypes.POINTER(_WINDOWPOS)).contents
        if pos.flags & SWP_NOSIZE:
            self._restored = restored  # todavía no es el pedido de tamaño
            return
        client, window = restored
        if (pos.cx, pos.cy) == client:
            pos.cx, pos.cy = window

    def _min_max_info(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        # Sin barra de título, Windows maximiza a pantalla completa (tapa la barra de tareas): se limita
        # al área de trabajo del monitor más el grosor del marco que WM_NCCALCSIZE recorta al maximizar.
        result = self._default(hwnd, msg, wparam, lparam)
        user32 = self._user32
        monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return result
        frame = wintypes.RECT(0, 0, 0, 0)
        style = int(user32.GetWindowLongPtrW(hwnd, GWL_STYLE))
        exstyle = int(user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))
        user32.AdjustWindowRectEx(ctypes.byref(frame), style & 0xFFFFFFFF, False, exstyle & 0xFFFFFFFF)
        work, screen = info.rcWork, info.rcMonitor
        mmi = ctypes.cast(lparam, ctypes.POINTER(_MINMAXINFO)).contents
        mmi.ptMaxPosition.x = work.left - screen.left + frame.left
        mmi.ptMaxPosition.y = work.top - screen.top + frame.top
        mmi.ptMaxSize.x = (work.right - work.left) - frame.left + frame.right
        mmi.ptMaxSize.y = (work.bottom - work.top) - frame.top + frame.bottom
        return result

    def _hit_test(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        result = self._default(hwnd, msg, wparam, lparam)
        if result != HTCLIENT:
            return result  # bordes de tamaño, etc.
        # El área cliente está cubierta por WebView2: aquí sólo llegan las zonas `app-region: drag`.
        x = ctypes.c_short(lparam & 0xFFFF).value
        y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
        rect = wintypes.RECT()
        self._user32.GetWindowRect(hwnd, ctypes.byref(rect))
        return top_hit_test(x, y, (rect.left, rect.top, rect.right, rect.bottom), bool(self._user32.IsZoomed(hwnd)))


# Subclases activas por HWND (mantienen vivo el callback de ctypes).
_SUBCLASSES: dict[int, FrameSubclass] = {}


def _client_size(hwnd: int, user32: Any) -> tuple[int, int]:
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    return rect.right - rect.left, rect.bottom - rect.top


def _window_size(hwnd: int, user32: Any) -> tuple[int, int]:
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.right - rect.left, rect.bottom - rect.top


def enable_frame_resize(hwnd: int, client_size: tuple[int, int] | None = None, user32: Any = None) -> bool:
    """Devuelve a la ventana sin marco el borde de tamaño, Aero Snap y Win+flechas.

    El borde de tamaño es invisible pero ocupa sitio dentro del rectángulo de la ventana: se agranda
    la ventana para que el área visible (cliente) mida `client_size` (píxeles lógicos, se escalan con
    el DPI del monitor) o, sin él, lo mismo que antes de añadir el borde. La posición no cambia.

    Se llama en el hilo de la interfaz antes de mostrar la ventana. False (registrado) si falla:
    la ventana queda sin marco y la barra de título HTML sigue funcionando.
    """
    if hwnd in _SUBCLASSES:
        return True
    try:
        user32 = _user32() if user32 is None else user32
        style = int(user32.GetWindowLongPtrW(hwnd, GWL_STYLE))
        if client_size is None:
            target = _client_size(hwnd, user32)
        else:
            scale = (int(user32.GetDpiForWindow(hwnd)) or 96) / 96
            target = (round(client_size[0] * scale), round(client_size[1] * scale))
        subclass = FrameSubclass(hwnd, user32)
        subclass.install()
        _SUBCLASSES[hwnd] = subclass
        user32.SetWindowLongPtrW(hwnd, GWL_STYLE, style | FRAME_STYLES)
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
    except Exception as exc:  # noqa: BLE001 - sin redimensionar, la app sigue siendo usable
        logger.warning("No se pudo activar el borde de tamaño de la ventana: %s", exc)
        return False
    try:
        # Grosor real del borde (lo que WM_NCCALCSIZE dejó fuera del área cliente).
        window, client = _window_size(hwnd, user32), _client_size(hwnd, user32)
        width = target[0] + window[0] - client[0]
        height = target[1] + window[1] - client[1]
        if (width, height) != window:
            user32.SetWindowPos(hwnd, None, 0, 0, width, height, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE)
    except Exception as exc:  # noqa: BLE001 - el borde ya funciona; sólo queda algo más chica
        logger.warning("No se pudo ajustar el tamaño de la ventana sin marco: %s", exc)
    return True


def window_is_minimized(hwnd: int | None, user32: Any = None) -> bool:
    """True si la ventana está minimizada (lectura inmediata, segura desde cualquier hilo)."""
    if hwnd is None:
        return False
    try:
        user32 = _user32() if user32 is None else user32
        return bool(user32.IsIconic(hwnd))
    except Exception:  # noqa: BLE001 - sin dato, se asume que no
        return False


def window_is_maximized(hwnd: int | None, user32: Any = None) -> bool:
    """True si la ventana está maximizada (lectura inmediata, segura desde cualquier hilo)."""
    if hwnd is None:
        return False
    try:
        user32 = _user32() if user32 is None else user32
        return bool(user32.IsZoomed(hwnd))
    except Exception:  # noqa: BLE001 - sin dato, se asume restaurada
        return False


def enable_drag_regions(window: Any, on_result: Callable[[bool], None] = lambda _ok: None) -> bool:
    """Activa en WebView2 las zonas `app-region: drag` (barra de título nativa dentro de la página).

    Se llama en el hilo de la interfaz antes de mostrar la ventana (evento before_show de pywebview):
    la opción se pone en cuanto CoreWebView2 termina de iniciarse, antes de cargar la página, y
    `on_result(True/False)` avisa si quedó activa. Sin ella (runtime antiguo u otro backend) la
    página usa el arrastre por JS de pywebview (clase `pywebview-drag-region`).
    """
    try:
        control = window.native.browser.webview
    except Exception:  # noqa: BLE001 - backend distinto de WinForms + EdgeChromium
        logger.debug("Sin control WebView2 para las zonas de arrastre", exc_info=True)
        on_result(False)
        return False

    def on_ready(sender: Any, args: Any) -> None:
        enabled = False
        try:
            if args.IsSuccess:
                sender.CoreWebView2.Settings.IsNonClientRegionSupportEnabled = True
                enabled = True
        except Exception:  # noqa: BLE001 - runtime antiguo: queda el arrastre por JS
            logger.info("WebView2 no admite zonas de arrastre nativas; se usa el arrastre de pywebview.")
        on_result(enabled)

    try:
        control.CoreWebView2InitializationCompleted += on_ready
    except Exception:  # noqa: BLE001
        logger.debug("No se pudo suscribir a CoreWebView2InitializationCompleted", exc_info=True)
        on_result(False)
        return False
    return True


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
