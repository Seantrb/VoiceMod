"""Controlador de la ventana (Fase 3): la API que la página llama como `window.pywebview.api`.

Python puro (no importa pywebview): dueño del motor de audio, la config y los presets.
- Hilo seguro con un único lock: pywebview llama a cada método desde un hilo propio, y también
  llaman el temporizador de parámetros y el hilo despachador de atajos/bandeja.
- Todos los métodos públicos devuelven valores serializables a JSON. Los que cambian algo
  devuelven `{"ok": bool, "error": str | None}`; el estado completo se lee con `get_state()`.
- Sólo los métodos de la API de la página son públicos para JS: los auxiliares de Python llevan
  `@python_only` (pywebview no expone lo marcado con `_serializable = False`).
- Los errores de audio quedan en `get_state()["error"]` como `{code, message}`; `retry()` reintenta.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol, TypeVar

from voicemod.audio_engine import SILENCE_DB, AudioEngine, AudioEngineError, Endpoint
from voicemod.config import load_config, save_config
from voicemod.devices import (
    DEFAULT_HOSTAPI,
    DEFAULT_INPUT_HINT,
    DEFAULT_OUTPUT_HINT,
    DeviceInfo,
    filter_devices,
    find_device,
    query_devices,
)
from voicemod.effects import PRESETS, EffectChain, build_preset, get_preset, resolve_params
from voicemod.hotkey_manager import (
    BYPASS_ACTION,
    DEFAULT_HOTKEYS,
    HotkeyError,
    HotkeyListener,
    action_label,
    load_bindings,
    preset_from_action,
    validate_binding,
)

logger = logging.getLogger(__name__)

# Espera tras el último movimiento de un slider antes de reconstruir la cadena.
PARAM_DEBOUNCE_S = 0.1
# Cada cuánto el hilo despachador revisa la salud del audio si no llegan acciones.
HEALTH_INTERVAL_S = 0.5
VB_CABLE_URL = "https://vb-audio.com/Cable/"
# Los audífonos para escucharse suelen ser los mismos ROG Delta del micrófono.
MONITOR_HINT = DEFAULT_INPUT_HINT
# Fragmentos de nombre de dispositivos virtuales que nunca sirven como monitor.
_VIRTUAL_DEVICE_HINTS = ("cable", "vb-audio", "voicemeeter")


def _is_virtual_device(name: str) -> bool:
    lowered = name.casefold()
    return any(hint in lowered for hint in _VIRTUAL_DEVICE_HINTS)


DEVICE_KINDS = ("input", "output", "monitor")

Result = dict[str, Any]
F = TypeVar("F", bound=Callable[..., Any])


def python_only(func: F) -> F:
    """Marca un método como interno: pywebview no lo expone a JavaScript."""
    func._serializable = False  # type: ignore[attr-defined]
    return func


class Cancellable(Protocol):
    def cancel(self) -> None: ...


class WindowControls(Protocol):
    """Operaciones de la ventana para la barra de título HTML (las da app.py; aquí no se importa webview).

    `is_maximized` y `native_drag` deben responder al instante desde cualquier hilo.
    """

    def minimize(self) -> None: ...

    def toggle_maximize(self) -> None: ...

    def close(self) -> None: ...

    def is_maximized(self) -> bool: ...

    def native_drag(self) -> bool: ...


WINDOW_NOT_READY = "La ventana todavía no está lista."


Scheduler = Callable[[float, Callable[[], None]], Cancellable]


def _thread_timer(delay: float, fn: Callable[[], None]) -> Cancellable:
    timer = threading.Timer(delay, fn)
    timer.daemon = True
    timer.start()
    return timer


def _ok() -> Result:
    return {"ok": True, "error": None}


def _fail(message: str) -> Result:
    return {"ok": False, "error": message}


def _endpoint(device: DeviceInfo) -> Endpoint:
    return Endpoint(index=device.index, name=device.name, wasapi="WASAPI" in device.hostapi)


def _gui_message(problem: str) -> str:
    """Adapta un mensaje del motor (pensado para la consola) a la ventana, que tiene Reintentar."""
    if "ejecuta el programa de nuevo" in problem:
        return problem.replace("ejecuta el programa de nuevo", "pulsa Reintentar")
    return f"{problem} Pulsa Reintentar."


def _preset_info() -> list[dict[str, Any]]:
    return [
        {
            "slug": spec.slug,
            "label": spec.label,
            "params": [
                {"name": p.name, "label": p.label, "min": float(p.minimum), "max": float(p.maximum),
                 "default": float(p.default), "step": float(p.step), "unit": p.unit}
                for p in spec.params
            ],
        }
        for spec in PRESETS.values()
    ]


class Controller:
    """Estado de la app y operaciones que pide la ventana, los atajos y la bandeja."""

    def __init__(
        self,
        *,
        engine_factory: Callable[..., Any] = AudioEngine,
        list_devices: Callable[[], list[DeviceInfo]] = query_devices,
        config_file: Path | None = None,
        scheduler: Scheduler = _thread_timer,
        translucent_supported: bool = False,
        on_translucent: Callable[[bool], bool | None] | None = None,
        host_api: str = DEFAULT_HOSTAPI,
        window_controls: WindowControls | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._engine_factory = engine_factory
        self._list_devices = list_devices
        self._config_file = config_file
        self._scheduler = scheduler
        self._translucent_supported = translucent_supported
        self._on_translucent = on_translucent
        self._host_api = host_api
        self._window_controls = window_controls

        self._cfg = load_config(config_file)
        cfg = self._cfg
        self._blocksize = cfg.blocksize if cfg.blocksize > 0 else 256
        self._sample_rate = cfg.sample_rate if cfg.sample_rate > 0 else 48000
        self._input_name = cfg.input_device
        self._output_name = cfg.output_device
        self._monitor_name = cfg.monitor_device
        self._monitor_enabled = cfg.monitor_enabled
        self._translucent = cfg.translucent and translucent_supported
        self._hotkeys = load_bindings(cfg.hotkeys)
        self._presets = _preset_info()

        # Preset inicial: el guardado (con sus parámetros si siguen siendo válidos) o el primero.
        self._params_by_preset: dict[str, dict[str, float]] = {}
        self._preset = cfg.preset if cfg.preset in PRESETS else next(iter(PRESETS))
        if cfg.preset == self._preset and cfg.preset_params:
            try:
                self._params_by_preset[self._preset] = resolve_params(self._preset, cfg.preset_params)
            except ValueError as exc:
                logger.warning("Se ignoran los parámetros guardados del preset: %s", exc)
        self._bypass = False

        self._engine: Any = None
        self._running = False
        # Cadena que suena (y de qué preset/parámetros es) y la anterior, por si el audio la rechaza.
        self._chain: EffectChain | None = None
        self._chain_spec: tuple[str, dict[str, float]] | None = None
        self._previous: tuple[str, dict[str, float], EffectChain] | None = None
        self._failed_seen = 0
        self._error: dict[str, str] | None = None
        self._notice: str | None = None

        self._inputs: list[DeviceInfo] = []
        self._outputs: list[DeviceInfo] = []
        self._timer: Cancellable | None = None
        self._param_generation = 0
        self._actions: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        self._dispatcher: threading.Thread | None = None
        self._listener: HotkeyListener | None = None
        self._bypass_observer: Callable[[bool], None] | None = None
        # Cambios de bypass a avisar al observador cuando se suelte el lock (nunca con el lock tomado).
        self._bypass_changes: list[bool] = []
        self._refresh_devices()

    # --- API de la página: estado ----------------------------------------------------------

    def get_state(self) -> dict[str, Any]:
        """Estado completo para la ventana (la página lo consulta ~4 veces por segundo)."""
        window = self._window_state()  # fuera del lock: no toca el estado del audio
        with self._lock:
            self._poll_engine()
            latency = None
            if self._running and self._engine is not None:
                latency = round(float(self._engine.latency_report().total_ms), 1)
            return {
                "running": self._running,
                "status": self._status_text(),
                "latency_ms": latency,
                "devices": {
                    "inputs": [d.name for d in self._inputs],
                    "outputs": [d.name for d in self._outputs],
                    "monitors": [d.name for d in self._monitor_candidates()],
                    "input": self._selected_name(self._inputs, self._input_name, DEFAULT_INPUT_HINT),
                    "output": self._selected_name(self._outputs, self._output_name, DEFAULT_OUTPUT_HINT),
                    "monitor": self._selected_monitor_name(),
                    "monitor_enabled": self._monitor_enabled,
                },
                "presets": self._presets,
                "selected_preset": self._preset,
                "params": dict(self._current_params()),
                "bypass": self._bypass,
                "hotkeys": dict(self._hotkeys),
                "hotkey_actions": [{"action": a, "label": action_label(a)} for a in DEFAULT_HOTKEYS],
                "error": dict(self._error) if self._error is not None else None,
                "settings": {"translucent": self._translucent, "blocksize": self._blocksize},
                "translucent_supported": self._translucent_supported,
                "window": window,
            }

    def get_levels(self) -> dict[str, float]:
        """Picos de entrada/salida en dBFS desde la última consulta (~10 veces por segundo).

        Sin lock: sólo lee la referencia al motor y sus picos (lectura sin bloqueo del motor).
        """
        engine = self._engine
        if engine is None or not self._running:
            return {"input_db": SILENCE_DB, "output_db": SILENCE_DB}
        level_in, level_out = engine.read_levels_db()
        return {"input_db": round(float(level_in), 1), "output_db": round(float(level_out), 1)}

    # --- API de la página: audio ---------------------------------------------------------------

    def start(self) -> Result:
        """Abre el audio con los dispositivos elegidos; si falla, el error queda en el estado."""
        with self._lock:
            return self._result(self._start())

    def stop(self) -> Result:
        with self._lock:
            self._stop()
            self._error = None
            self._notice = None
            return _ok()

    def retry(self) -> Result:
        """Vuelve a consultar los dispositivos y reabre el audio (botón Reintentar).

        Si el único problema es el monitor, sólo se reabre el monitor: el audio a CABLE Input sigue.
        """
        with self._lock:
            if self._running and self._error is not None and self._error["code"] == "monitor_failed":
                self._error = None
                return self._apply_monitor()
            self._stop()
            self._error = None
            return self._result(self._start())

    def set_device(self, kind: str, name: str) -> Result:
        """Elige micrófono ("input"), salida ("output") o monitoreo ("monitor") por nombre exacto."""
        with self._lock:
            if kind not in DEVICE_KINDS:
                return _fail(f"Tipo de dispositivo desconocido '{kind}': usa input, output o monitor.")
            devices = self._inputs if kind == "input" else self._outputs
            device = next((d for d in devices if d.name == name), None)
            if kind == "monitor" and device is not None and device not in self._monitor_candidates():
                return _fail(f"'{name}' no sirve para monitoreo: elige tus audífonos o altavoces, "
                             "no un cable virtual ni la salida a Discord.")
            if device is None:
                return _fail(f"No se encontró el dispositivo '{name}'. Pulsa Reintentar para actualizar la lista.")
            if kind == "monitor":
                self._monitor_name = device.name
                self._save()
                if self._running and self._monitor_enabled:
                    return self._apply_monitor()
                return _ok()
            if kind == "input":
                self._input_name = device.name
            else:
                self._output_name = device.name
            self._save()
            if not self._running:
                return _ok()
            # Cambiar micrófono o salida principal requiere reabrir el audio.
            self._stop()
            return self._result(self._start())

    def set_monitor_enabled(self, enabled: bool) -> Result:
        """Activa/desactiva escucharse en la salida de monitoreo sin cortar el audio a Discord."""
        with self._lock:
            enabled = bool(enabled)
            if enabled:
                monitor = self._find_monitor()
                if monitor is None:
                    return _fail("Elige primero la salida donde quieres escucharte (monitoreo).")
                self._monitor_name = monitor.name
            self._monitor_enabled = enabled
            result = self._apply_monitor() if self._running else _ok()
            self._save()
            return result

    # --- API de la página: efectos ---------------------------------------------------------------

    def select_preset(self, slug: str) -> Result:
        """Cambia de preset en caliente (crossfade); elegir un preset quita el bypass."""
        with self._lock:
            result = self._select_preset(slug)
        self._notify_bypass_changes()
        return result

    def _select_preset(self, slug: str) -> Result:
        """Cuerpo de select_preset (con el lock tomado)."""
        try:
            spec = get_preset(slug)
        except ValueError as exc:
            return _fail(str(exc))
        # Un rebuild pendiente del preset anterior ya no aplica (sus valores quedan guardados).
        self._cancel_param_timer()
        params = self._params_for(slug)
        if self._running:
            try:
                self._switch_chain(slug, params)
            except Exception as exc:  # noqa: BLE001 - nunca cortar el audio por un preset
                return _fail(f"No se pudo aplicar el preset {spec.label}: {exc}")
            if self._bypass:
                self._engine.set_bypass(False)
        self._preset = slug
        self._set_bypass_flag(False)
        self._save()
        return _ok()

    def set_param(self, name: str, value: float) -> Result:
        """Ajusta un parámetro del preset actual; la cadena se reconstruye ~100 ms después del último cambio."""
        with self._lock:
            slug = self._preset
            current = self._current_params()
            try:
                number = float(value)
            except (TypeError, ValueError):
                return _fail(f"El valor de '{name}' debe ser un número.")
            try:
                resolved = resolve_params(slug, {**current, name: number})
            except ValueError as exc:
                return _fail(str(exc))
            if resolved == current:
                return _ok()
            self._params_by_preset[slug] = resolved
            self._cancel_param_timer()
            generation = self._param_generation
            self._timer = self._scheduler(PARAM_DEBOUNCE_S, lambda: self._apply_params(generation))
            return _ok()

    def set_bypass(self, enabled: bool) -> Result:
        """Bypass = voz normal (crossfade a la voz original); al quitarlo vuelve el preset."""
        with self._lock:
            self._set_bypass(bool(enabled))
        self._notify_bypass_changes()
        return _ok()

    def _set_bypass(self, enabled: bool) -> None:
        if enabled != self._bypass and self._running:
            self._engine.set_bypass(enabled)
        self._set_bypass_flag(enabled)

    # --- API de la página: ajustes --------------------------------------------------------------

    def set_hotkey(self, action: str, combo: str) -> Result:
        """Asigna un atajo global ("" lo quita). Rechaza combinaciones inválidas o repetidas."""
        if not isinstance(combo, str):
            return _fail("El atajo debe ser un texto como Ctrl+Alt+B (o vacío para quitarlo).")
        with self._lock:
            try:
                normalized = validate_binding(self._hotkeys, action, combo)
            except HotkeyError as exc:
                return _fail(str(exc))
            if self._hotkeys.get(action) == normalized:
                return _ok()
            self._hotkeys[action] = normalized
            self._save()
            if self._listener is not None:
                self._listener.rebind(dict(self._hotkeys))
            return _ok()

    def set_translucent(self, enabled: bool) -> Result:
        """Fondo translúcido (Mica de Windows 11); si no se puede, queda el fondo propio de la app."""
        with self._lock:
            enabled = bool(enabled)
            if enabled and not self._translucent_supported:
                return _fail("El fondo translúcido sólo está disponible en Windows 11.")
            previous = self._translucent
            self._translucent = enabled
            callback = self._on_translucent
        applied = True
        if callback is not None:
            # Fuera del lock: aplicar Mica espera al hilo de la interfaz.
            try:
                applied = callback(enabled) is not False
            except Exception as exc:  # noqa: BLE001 - se informa y se vuelve atrás
                logger.warning("No se pudo aplicar el fondo translúcido: %s", exc)
                applied = False
        with self._lock:
            if not applied:
                # Se deshace: la config no cambia y la ventana ya volvió a su fondo propio.
                self._translucent = previous
                return _fail("No se pudo aplicar el fondo translúcido; se mantiene el fondo propio de la app.")
            self._save()
        return _ok()

    # --- API de la página: barra de título (ventana sin marco) ------------------------------------

    def window_minimize(self) -> Result:
        return self._window_action("minimize", "No se pudo minimizar la ventana")

    def window_toggle_maximize(self) -> Result:
        return self._window_action("toggle_maximize", "No se pudo maximizar o restaurar la ventana")

    def window_close(self) -> Result:
        """Botón Cerrar: igual que cerrar la ventana (se oculta en la bandeja; el audio sigue)."""
        return self._window_action("close", "No se pudo cerrar la ventana")

    def _window_action(self, name: str, failure: str) -> Result:
        # Sin el lock: la operación espera al hilo de la interfaz y no toca el estado del audio.
        controls = self._window_controls
        if controls is None:
            return _fail(WINDOW_NOT_READY)
        try:
            getattr(controls, name)()
        except Exception as exc:  # noqa: BLE001 - se informa a la página, nunca se propaga
            logger.warning("%s: %s", failure, exc)
            return _fail(f"{failure}: {exc}")
        return _ok()

    def _window_state(self) -> dict[str, bool]:
        controls = self._window_controls
        if controls is None:
            return {"maximized": False, "native_drag": False}
        try:
            maximized = bool(controls.is_maximized())
        except Exception:  # noqa: BLE001 - sin dato, se muestra como restaurada
            maximized = False
        try:
            native_drag = bool(controls.native_drag())
        except Exception:  # noqa: BLE001
            native_drag = False
        return {"maximized": maximized, "native_drag": native_drag}

    # --- sólo Python (app, bandeja, atajos) -------------------------------------------------------

    @python_only
    def attach_hotkey_listener(self, listener: HotkeyListener) -> None:
        """Conecta el escucha de atajos globales y lo arranca con los atajos actuales."""
        with self._lock:
            self._listener = listener
            bindings = dict(self._hotkeys)
        listener.start(bindings)

    @python_only
    def enqueue_action(self, action: str) -> None:
        """Encola una acción ("bypass" o "preset:<slug>"). Seguro desde cualquier hilo (pynput, bandeja)."""
        self._actions.put(action)

    @python_only
    def process_pending_actions(self) -> None:
        """Ejecuta las acciones encoladas (lo usa el hilo despachador; en tests se llama directo)."""
        while True:
            try:
                action = self._actions.get_nowait()
            except queue.Empty:
                return
            if action is not None:
                self._run_action(action)

    @python_only
    def start_dispatcher(self) -> None:
        """Hilo que ejecuta las acciones encoladas y vigila la salud del audio aunque la ventana esté oculta."""
        if self._dispatcher is not None:
            return
        self._dispatcher = threading.Thread(target=self._dispatch_loop, name="voicemod-acciones", daemon=True)
        self._dispatcher.start()

    @python_only
    def set_bypass_observer(self, observer: Callable[[bool], None] | None) -> None:
        """Función a la que se avisa cada vez que cambia el bypass (p. ej. para refrescar la bandeja)."""
        self._bypass_observer = observer

    @python_only
    def bypass_enabled(self) -> bool:
        return self._bypass

    @python_only
    def translucent_enabled(self) -> bool:
        return self._translucent

    @python_only
    def shutdown(self) -> None:
        """Al salir: guarda parámetros pendientes, detiene el audio y el hilo despachador."""
        with self._lock:
            if self._timer is not None:
                self._cancel_param_timer()
                self._save()
            self._stop()
        dispatcher, self._dispatcher = self._dispatcher, None
        if dispatcher is not None:
            self._actions.put(None)
            dispatcher.join(timeout=2.0)

    # --- internos (con el lock tomado) ----------------------------------------------------------

    def _dispatch_loop(self) -> None:
        while True:
            try:
                action = self._actions.get(timeout=HEALTH_INTERVAL_S)
            except queue.Empty:
                with self._lock:
                    self._poll_engine()
                continue
            if action is None:
                return
            self._run_action(action)

    def _run_action(self, action: str) -> None:
        if action == BYPASS_ACTION:
            with self._lock:
                self._set_bypass(not self._bypass)
            self._notify_bypass_changes()
            logger.info("Atajo: bypass %s", "activado" if self._bypass else "desactivado")
            return
        slug = preset_from_action(action)
        if slug is None:
            logger.warning("Acción desconocida: %s", action)
            return
        result = self.select_preset(slug)
        if not result["ok"]:
            logger.warning("%s", result["error"])

    def _set_bypass_flag(self, enabled: bool) -> None:
        """Con el lock tomado: cambia el bypass y deja el aviso pendiente para después del lock."""
        if enabled != self._bypass:
            self._bypass_changes.append(enabled)
        self._bypass = enabled

    def _notify_bypass_changes(self) -> None:
        """Sin el lock: avisa al observador (p. ej. la bandeja, que redibuja su menú)."""
        with self._lock:
            changes, self._bypass_changes = self._bypass_changes, []
            observer = self._bypass_observer
        if observer is None:
            return
        for enabled in changes:
            try:
                observer(enabled)
            except Exception:  # noqa: BLE001 - un aviso cosmético nunca corta el audio
                logger.debug("Error en el observador del bypass", exc_info=True)

    def _result(self, error: str | None) -> Result:
        return _ok() if error is None else _fail(error)

    def _set_error(self, code: str, message: str) -> str:
        self._error = {"code": code, "message": message}
        logger.error("%s", message)
        return message

    def _refresh_devices(self) -> bool:
        try:
            devices = self._list_devices()
        except Exception as exc:  # noqa: BLE001 - PortAudio puede fallar de muchas formas
            self._inputs, self._outputs = [], []
            self._set_error("devices_query_failed",
                            f"No se pudieron consultar los dispositivos de audio ({exc}). Pulsa Reintentar.")
            return False
        self._inputs = filter_devices(devices, "input", self._host_api)
        self._outputs = filter_devices(devices, "output", self._host_api)
        return True

    @staticmethod
    def _find(devices: list[DeviceInfo], name: str | None, hint: str) -> DeviceInfo | None:
        """Recordado (nombre exacto o fragmento) > pista por defecto, como la consola."""
        if name:
            exact = next((d for d in devices if d.name == name), None)
            found = exact or find_device(devices, name)
            if found is not None:
                return found
        return find_device(devices, hint)

    def _monitor_candidates(self) -> list[DeviceInfo]:
        """Salidas válidas para escucharse: sin cables virtuales ni la salida que va a Discord."""
        output = self._find(self._outputs, self._output_name, DEFAULT_OUTPUT_HINT)
        return [d for d in self._outputs
                if not _is_virtual_device(d.name) and (output is None or d.name != output.name)]

    def _find_monitor(self) -> DeviceInfo | None:
        """Monitor recordado o por defecto, sólo entre las salidas válidas para escucharse."""
        return self._find(self._monitor_candidates(), self._monitor_name, MONITOR_HINT)

    def _selected_monitor_name(self) -> str | None:
        found = self._find_monitor()
        return found.name if found is not None else None

    def _selected_name(self, devices: list[DeviceInfo], name: str | None, hint: str) -> str | None:
        found = self._find(devices, name, hint)
        return found.name if found is not None else name

    def _params_for(self, slug: str) -> dict[str, float]:
        params = self._params_by_preset.get(slug)
        if params is None:
            params = resolve_params(slug)
            self._params_by_preset[slug] = params
        return params

    def _current_params(self) -> dict[str, float]:
        return self._params_for(self._preset)

    def _build_chain(self, slug: str, params: Mapping[str, float]) -> EffectChain:
        # Se construye aquí, fuera del hilo de audio.
        return build_preset(slug, params, self._sample_rate, self._blocksize)

    def _switch_chain(self, slug: str, params: dict[str, float]) -> None:
        chain = self._build_chain(slug, params)
        if self._chain is not None and self._chain_spec is not None:
            self._previous = (self._chain_spec[0], dict(self._chain_spec[1]), self._chain)
        self._engine.set_chain(chain)
        self._chain = chain
        self._chain_spec = (slug, dict(params))

    def _start(self) -> str | None:
        if self._running:
            return None
        self._error = None
        self._notice = None
        if not self._refresh_devices():
            return self._error["message"] if self._error else "Error de dispositivos"
        mic = self._find(self._inputs, self._input_name, DEFAULT_INPUT_HINT)
        if mic is None:
            wanted = self._input_name or DEFAULT_INPUT_HINT
            return self._set_error("mic_missing",
                                   f"No se encontró el micrófono '{wanted}'. Conéctalo o elige otro en la lista "
                                   "y pulsa Reintentar.")
        out = self._find(self._outputs, self._output_name, DEFAULT_OUTPUT_HINT)
        if out is None:
            return self._set_error("vbcable_missing",
                                   f"No se encontró la salida '{DEFAULT_OUTPUT_HINT}'. ¿Está instalado VB-Cable? "
                                   f"Descárgalo de {VB_CABLE_URL}, instálalo como administrador, reinicia Windows "
                                   "y pulsa Reintentar.")
        monitor: Endpoint | None = None
        if self._monitor_enabled:
            found = self._find_monitor()
            if found is not None:
                monitor = _endpoint(found)
                self._monitor_name = found.name
        params = self._current_params()
        try:
            chain = self._build_chain(self._preset, params)
        except Exception as exc:  # noqa: BLE001 - p. ej. pedalboard no disponible
            return self._set_error("audio_open_failed", f"No se pudo preparar el efecto: {exc}")
        engine = self._engine_factory(_endpoint(mic), [_endpoint(out)], self._sample_rate, self._blocksize,
                                      chain, monitor_device=monitor)
        if self._bypass:
            engine.set_bypass(True)
        try:
            engine.start()
        except AudioEngineError as exc:
            return self._set_error("audio_open_failed", str(exc))
        self._engine = engine
        self._running = True
        self._chain = chain
        self._chain_spec = (self._preset, dict(params))
        self._previous = None
        self._failed_seen = engine.failed_switches
        self._input_name, self._output_name = mic.name, out.name
        self._save()
        logger.info("Audio iniciado desde la ventana: %s -> %s", mic.name, out.name)
        return None

    def _stop(self) -> None:
        engine, self._engine = self._engine, None
        self._running = False
        self._chain = None
        self._chain_spec = None
        self._previous = None
        if engine is not None:
            engine.stop()

    def _apply_monitor(self) -> Result:
        endpoint: Endpoint | None = None
        if self._monitor_enabled:
            found = self._find_monitor()
            endpoint = _endpoint(found) if found is not None else None
        try:
            self._engine.set_monitor(endpoint)
        except AudioEngineError as exc:
            self._monitor_enabled = False
            self._set_error("monitor_failed", str(exc))
            return _fail(str(exc))
        if self._error is not None and self._error["code"] == "monitor_failed":
            self._error = None
        return _ok()

    def _apply_params(self, generation: int) -> None:
        """Rebuild con debounce (lo llama el temporizador desde su hilo)."""
        with self._lock:
            if generation != self._param_generation:
                return  # se canceló o llegó un cambio más nuevo
            self._timer = None
            if self._running:
                try:
                    self._switch_chain(self._preset, self._current_params())
                except Exception as exc:  # noqa: BLE001 - se informa y sigue la cadena actual
                    self._notice = f"No se pudo aplicar el ajuste: {exc}"
                    logger.warning("%s", self._notice)
            self._save()

    def _cancel_param_timer(self) -> None:
        self._param_generation += 1
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()

    def _poll_engine(self) -> None:
        """Revisa cortes de audio, cambios rechazados por el hilo de audio y el monitor."""
        engine = self._engine
        if engine is None or not self._running:
            return
        problem = engine.check_health()
        if problem:
            self._stop()
            self._set_error("device_lost", _gui_message(problem))
            return
        if engine.failed_switches != self._failed_seen:
            self._failed_seen = engine.failed_switches
            if self._previous is not None:
                failed = self._chain_spec[0] if self._chain_spec is not None else self._preset
                slug, params, chain = self._previous
                # Volver a pedir la cadena que sigue sonando no hace nada en el audio.
                engine.set_chain(chain)
                self._chain, self._chain_spec, self._previous = chain, (slug, dict(params)), None
                self._preset = slug
                self._params_by_preset[slug] = dict(params)
                self._notice = (f"No se pudo aplicar {PRESETS[failed].label}; "
                                f"se volvió a {PRESETS[slug].label}.")
                logger.warning("%s", self._notice)
                self._save()
        monitor_problem = engine.monitor_error
        if monitor_problem and self._error is None:
            self._set_error("monitor_failed", monitor_problem)

    def _status_text(self) -> str:
        if not self._running:
            text = "Error" if self._error is not None else "Detenido"
        elif self._bypass:
            text = "Bypass activo (voz normal)"
        else:
            text = f"Activo: {PRESETS[self._preset].label}"
        if self._notice:
            text = f"{text} - {self._notice}"
        return text

    def _save(self) -> None:
        cfg = replace(
            self._cfg,
            input_device=self._input_name,
            output_device=self._output_name,
            monitor_device=self._monitor_name,
            monitor_enabled=self._monitor_enabled,
            preset=self._preset,
            preset_params=dict(self._current_params()),
            hotkeys=dict(self._hotkeys),
            translucent=self._translucent,
        )
        try:
            save_config(cfg, self._config_file)
        except OSError as exc:
            logger.warning("No se pudo guardar la configuración: %s", exc)
            return
        self._cfg = cfg
