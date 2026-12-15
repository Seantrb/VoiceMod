"""Aplicación de escritorio (Fase 3): ventana pywebview + bandeja + atajos globales.

`python -m voicemod` (sin argumentos) llega aquí. La ventana carga `ui/index.html` y expone el
`Controller` a la página como `window.pywebview.api`. Cerrar la ventana la oculta en la bandeja
(el audio sigue); "Salir" en la bandeja detiene audio, atajos y bandeja y termina.

La ventana no tiene marco nativo: la barra de título es HTML (ui/index.html). Antes de mostrarse se
le devuelve el borde de tamaño y Aero Snap (platform_win.enable_frame_resize) y se activan las zonas
`app-region: drag` de WebView2 (arrastre nativo, doble clic = maximizar). `WindowControls` da al
controlador minimizar / maximizar-restaurar / cerrar sin que éste importe pywebview.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from types import ModuleType
from typing import Any

from voicemod import platform_win, resources
from voicemod.controller import Controller
from voicemod.hotkey_manager import BYPASS_ACTION, PynputHotkeyListener
from voicemod.tray import TrayIcon

logger = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_WEBVIEW2_MISSING = 3
WINDOW_TITLE = "VoiceMod"
WINDOW_SIZE = (900, 640)
WINDOW_MIN_SIZE = (760, 560)
# Fondo propio de la app (debe coincidir con --base de la página): se ve mientras carga y
# cuando el fondo translúcido está apagado.
WINDOW_BACKGROUND = "#0a0c16"
TRAY_NOTICE = "VoiceMod sigue funcionando en la bandeja. Usa Salir para cerrarlo."


class WindowControls:
    """Operaciones de la barra de título HTML sobre la ventana de pywebview (las usa el controlador).

    Se llaman desde hilos de pywebview: los métodos de la ventana ya hacen Invoke al hilo de la
    interfaz, y el estado maximizado se lee directo de Windows (IsZoomed), sin esperar a nadie.
    """

    def __init__(self, app: App) -> None:
        self._app = app

    def _window(self) -> Any:
        window = self._app.window
        if window is None:
            raise RuntimeError("La ventana todavía no está lista.")
        return window

    def minimize(self) -> None:
        self._window().minimize()

    def toggle_maximize(self) -> None:
        window = self._window()
        if self.is_maximized():
            window.restore()
        else:
            window.maximize()

    def close(self) -> None:
        self._window()
        self._app.hide_to_tray()

    def is_maximized(self) -> bool:
        if self._app.window is None:
            return False
        return bool(self._app.platform.window_is_maximized(self._app.hwnd))

    def native_drag(self) -> bool:
        return self._app.native_drag


class App:
    """Arma ventana, controlador, bandeja y atajos; `run()` bloquea hasta "Salir"."""

    def __init__(
        self,
        *,
        controller_factory: Callable[..., Any] = Controller,
        webview_module: ModuleType | Any = None,
        platform: ModuleType | Any = platform_win,
        tray_factory: Callable[..., Any] = TrayIcon,
        listener_factory: Callable[..., Any] = PynputHotkeyListener,
    ) -> None:
        self._controller_factory = controller_factory
        self._webview = webview_module
        self._platform = platform
        self._tray_factory = tray_factory
        self._listener_factory = listener_factory
        self.controller: Any = None
        self.window: Any = None
        self.tray: Any = None
        self.listener: Any = None
        self._quitting = False
        self._hidden_notice_shown = False
        self._lock = threading.Lock()
        # HWND del Form (se toma en before_show) y si WebView2 confirmó las zonas de arrastre nativas.
        self.hwnd: int | None = None
        self.native_drag = False
        self.window_controls = WindowControls(self)

    @property
    def platform(self) -> ModuleType | Any:
        return self._platform

    def run(self) -> int:
        if not self._platform.webview2_installed():
            self._platform.show_webview2_missing()
            return EXIT_WEBVIEW2_MISSING
        webview = self._webview
        if webview is None:
            import webview as webview_module  # import diferido: la consola no lo necesita

            webview = webview_module

        controller = self._controller_factory(
            translucent_supported=self._platform.translucent_supported(),
            on_translucent=self._apply_translucent,
            window_controls=self.window_controls,
        )
        self.controller = controller
        # El hilo de pynput sólo encola acciones en el controlador.
        self.listener = self._listener_factory(controller.enqueue_action)
        controller.attach_hotkey_listener(self.listener)

        self.window = webview.create_window(
            WINDOW_TITLE,
            # ui/ sale de resources: junto al paquete en desarrollo, de sys._MEIPASS en el .exe.
            url=str(resources.ui_index()),
            js_api=controller,
            width=WINDOW_SIZE[0],
            height=WINDOW_SIZE[1],
            min_size=WINDOW_MIN_SIZE,
            background_color=WINDOW_BACKGROUND,
            # Sin marco nativo: la barra de título es HTML. Sin easy_drag (arrastraría desde cualquier
            # punto de la página): sólo se arrastra desde la barra (app-region / pywebview-drag-region).
            frameless=True,
            easy_drag=False,
        )
        self.window.events.closing += self._on_closing
        self.window.events.shown += self._on_shown
        before_show = getattr(self.window.events, "before_show", None)
        if before_show is not None:
            before_show += self._on_before_show

        self.tray = self._tray_factory(
            on_show=self.show_window,
            on_toggle_bypass=lambda: controller.enqueue_action(BYPASS_ACTION),
            on_quit=self.quit,
            is_bypass=controller.bypass_enabled,
        )
        self.tray.start()
        # pystray guarda el menú armado: se refresca la marca de Bypass cuando cambia por otra vía.
        refresh = getattr(self.tray, "refresh", None)
        if refresh is not None and hasattr(controller, "set_bypass_observer"):
            controller.set_bypass_observer(lambda _enabled: refresh())
        # Icono de la ventana y de la barra de tareas (WinForms lo pone en el Form). Sin archivo,
        # pywebview usa el icono del ejecutable (el del .exe ya es el de la app).
        icon = resources.app_icon_path()
        try:
            webview.start(func=self._on_gui_started, icon=str(icon) if icon is not None else None)
        finally:
            self._shutdown()
        return EXIT_OK

    # --- acciones de la bandeja ------------------------------------------------------------

    def show_window(self) -> None:
        window = self.window
        if window is None:
            return
        try:
            window.show()
            # Sólo se restaura si estaba minimizada: oculta estando maximizada, vuelve maximizada.
            # Sin HWND no se puede saber: se restaura como siempre.
            if self.hwnd is None or self._platform.window_is_minimized(self.hwnd):
                window.restore()
        except Exception:  # noqa: BLE001 - la ventana pudo cerrarse mientras tanto
            logger.debug("No se pudo mostrar la ventana", exc_info=True)

    def quit(self) -> None:
        """"Salir": cierra la ventana de verdad; `run()` termina y detiene todo."""
        with self._lock:
            self._quitting = True
        window = self.window
        if window is not None:
            window.destroy()

    # --- eventos de la ventana -------------------------------------------------------------

    def _on_gui_started(self) -> None:
        # Corre en un hilo de pywebview cuando la interfaz ya arrancó: arranca el audio.
        self.controller.start_dispatcher()
        result = self.controller.start()
        if not result["ok"]:
            logger.warning("El audio no arrancó: %s", result["error"])

    def _on_before_show(self) -> None:
        """Hilo de la interfaz, Form ya creado y aún sin mostrar: borde de tamaño y zonas de arrastre.

        Cada parte falla por separado sin romper la ventana: sin borde, la barra HTML sigue
        funcionando; sin zonas nativas, la página arrastra con el JS de pywebview.
        """
        window = self.window
        try:
            self.hwnd = self._platform.window_handle(window)
            if self.hwnd is not None:
                # El área visible mide WINDOW_SIZE: el borde de tamaño añadido es invisible.
                self._platform.enable_frame_resize(self.hwnd, client_size=WINDOW_SIZE)
        except Exception:  # noqa: BLE001
            logger.warning("No se pudo preparar el borde de la ventana sin marco", exc_info=True)
        try:
            self._platform.enable_drag_regions(window, on_result=self._set_native_drag)
        except Exception:  # noqa: BLE001
            logger.warning("No se pudieron activar las zonas de arrastre de WebView2", exc_info=True)

    def _set_native_drag(self, enabled: bool) -> None:
        self.native_drag = bool(enabled)

    def hide_to_tray(self) -> None:
        """Oculta la ventana en la bandeja (el audio sigue); la primera vez avisa con una notificación."""
        window = self.window
        if window is None:
            return
        window.hide()
        with self._lock:
            notify = not self._hidden_notice_shown and self.tray is not None and hasattr(self.tray, "notify")
            if notify:
                self._hidden_notice_shown = True
        if notify:
            self.tray.notify(TRAY_NOTICE)

    def _on_closing(self) -> bool:
        """Cerrar la ventana (Alt+F4) la oculta en la bandeja (False cancela el cierre en pywebview)."""
        with self._lock:
            if self._quitting:
                return True
        self.hide_to_tray()
        return False

    def _on_shown(self) -> None:
        if self.controller is not None and self.controller.translucent_enabled():
            self._apply_translucent(True)

    def _apply_translucent(self, enabled: bool) -> bool:
        """Aplica o quita Mica; False si falló (la ventana ya volvió a su fondo opaco)."""
        window = self.window
        hwnd = self._platform.window_handle(window) if window is not None else None
        if hwnd is None:
            return True  # todavía no hay ventana: se aplica al mostrarse
        setter = self._platform.webview_surface_setter(window, WINDOW_BACKGROUND)
        return bool(self._platform.apply_translucent(hwnd, enabled, set_transparent_surface=setter))

    def _shutdown(self) -> None:
        logger.info("Cerrando VoiceMod...")
        for name, part, method in (("audio", self.controller, "shutdown"), ("atajos", self.listener, "stop"),
                                   ("bandeja", self.tray, "stop")):
            if part is None:
                continue
            try:
                getattr(part, method)()
            except Exception:  # noqa: BLE001 - cerrar lo demás aunque una parte falle
                logger.exception("Error al cerrar %s", name)


def run_gui() -> int:
    """Punto de entrada de la ventana."""
    return App().run()
