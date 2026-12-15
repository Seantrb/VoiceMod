"""Tests de controller.py (API para la ventana) con un motor y una lista de dispositivos falsos."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from voicemod.audio_engine import SILENCE_DB, AudioEngineError, Endpoint, LatencyReport
from voicemod.config import AppConfig, load_config, save_config
from voicemod.controller import PARAM_DEBOUNCE_S, Controller
from voicemod.devices import DeviceInfo, parse_devices
from voicemod.effects import PRESETS
from voicemod.hotkey_manager import BYPASS_ACTION, DEFAULT_HOTKEYS, preset_action

from .test_devices import RAW_DEVICES, RAW_HOSTAPIS

MIC = "Micrófono (ROG Delta)"
CABLE = "CABLE Input (VB-Audio Virtual Cable)"
PHONES = "Audífonos (ROG Delta)"


class FakeEngine:
    """AudioEngine falso: registra lo pedido, sin abrir audio."""

    instances: list[FakeEngine] = []
    fail_start: Exception | None = None
    fail_monitor: Exception | None = None

    def __init__(self, mic: Endpoint, outputs: list[Endpoint], sample_rate: int, blocksize: int,
                 chain: Any, monitor_device: Endpoint | None = None) -> None:
        self.mic, self.outputs, self.chain = mic, outputs, chain
        self.sample_rate, self.blocksize = sample_rate, blocksize
        self.monitor_device = monitor_device
        self.chains: list[Any] = [chain]
        self.bypass_calls: list[bool] = []
        self.monitor_calls: list[Endpoint | None] = []
        self.started = self.stopped = False
        self.health: str | None = None
        self.monitor_error: str | None = None
        self.failed_switches = 0
        self.levels = (-20.0, -26.5)
        FakeEngine.instances.append(self)

    def start(self) -> None:
        if FakeEngine.fail_start is not None:
            raise FakeEngine.fail_start
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def set_chain(self, chain: Any) -> None:
        self.chains.append(chain)

    def set_bypass(self, enabled: bool) -> None:
        self.bypass_calls.append(enabled)

    def set_monitor(self, endpoint: Endpoint | None) -> None:
        if FakeEngine.fail_monitor is not None:
            raise FakeEngine.fail_monitor
        self.monitor_calls.append(endpoint)
        self.monitor_device = endpoint

    def read_levels_db(self) -> tuple[float, float]:
        return self.levels

    def latency_report(self) -> LatencyReport:
        return LatencyReport(22.0, 22.0, 5.3, 10.7, 16.0)

    def check_health(self) -> str | None:
        return self.health


class FakeTimer:
    def __init__(self, delay: float, fn: Callable[[], None]) -> None:
        self.delay, self.fn, self.cancelled = delay, fn, False

    def cancel(self) -> None:
        self.cancelled = True


class FakeScheduler:
    def __init__(self) -> None:
        self.timers: list[FakeTimer] = []

    def __call__(self, delay: float, fn: Callable[[], None]) -> FakeTimer:
        timer = FakeTimer(delay, fn)
        self.timers.append(timer)
        return timer

    def fire_pending(self) -> None:
        for timer in [t for t in self.timers if not t.cancelled]:
            timer.cancelled = True
            timer.fn()


class FakeListener:
    def __init__(self) -> None:
        self.bindings: list[dict[str, str]] = []

    def start(self, bindings: dict[str, str]) -> bool:
        self.bindings.append(dict(bindings))
        return True

    def rebind(self, bindings: dict[str, str]) -> bool:
        self.bindings.append(dict(bindings))
        return True

    def stop(self) -> None:
        pass


def _devices(without: str | None = None) -> list[DeviceInfo]:
    raw = [d for d in RAW_DEVICES if without is None or without not in d["name"]]
    return parse_devices(raw, RAW_HOSTAPIS)


@pytest.fixture(autouse=True)
def _reset_engine() -> None:
    FakeEngine.instances = []
    FakeEngine.fail_start = None
    FakeEngine.fail_monitor = None


@pytest.fixture
def cfg_file(tmp_path: Path) -> Path:
    return tmp_path / "voicemod" / "config.json"


@pytest.fixture
def scheduler() -> FakeScheduler:
    return FakeScheduler()


def make(cfg_file: Path, scheduler: FakeScheduler, devices: Callable[[], list[DeviceInfo]] = _devices,
         **kwargs: Any) -> Controller:
    return Controller(engine_factory=FakeEngine, list_devices=devices, config_file=cfg_file,
                      scheduler=scheduler, **kwargs)


def _engine() -> FakeEngine:
    return FakeEngine.instances[-1]


# --- estado ----------------------------------------------------------------------------


def test_get_state_is_json_serializable_with_contract_keys(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    state = ctl.get_state()
    json.dumps(state)
    assert {"running", "status", "latency_ms", "devices", "presets", "selected_preset", "params", "bypass",
            "hotkeys", "error", "settings", "translucent_supported"} <= set(state)
    assert state["running"] is False and state["latency_ms"] is None and state["error"] is None
    devices = state["devices"]
    assert devices["inputs"] == [MIC]
    assert devices["outputs"] == [CABLE, PHONES]
    assert (devices["input"], devices["output"], devices["monitor"]) == (MIC, CABLE, PHONES)
    assert devices["monitor_enabled"] is False
    assert [p["slug"] for p in state["presets"]] == list(PRESETS)
    robot = next(p for p in state["presets"] if p["slug"] == "robot")
    assert robot["label"] == "Robot"
    assert robot["params"][0] == {"name": "frecuencia", "label": "Frecuencia", "min": 30.0, "max": 200.0,
                                  "default": 80.0, "step": 10.0, "unit": "Hz"}
    assert state["selected_preset"] == "grave" and state["params"] == {"semitonos": -5.0}
    assert state["hotkeys"] == DEFAULT_HOTKEYS
    assert state["settings"] == {"translucent": False, "blocksize": 256}
    assert state["translucent_supported"] is False


def test_start_opens_selected_devices_and_saves_them(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    assert ctl.start() == {"ok": True, "error": None}
    engine = _engine()
    assert engine.started and engine.mic.name == MIC and [o.name for o in engine.outputs] == [CABLE]
    assert engine.monitor_device is None
    state = ctl.get_state()
    assert state["running"] is True and state["latency_ms"] == pytest.approx(76.0)
    assert "Grave" in state["status"]
    cfg = load_config(cfg_file)
    assert (cfg.input_device, cfg.output_device, cfg.preset) == (MIC, CABLE, "grave")


def test_get_levels(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    assert ctl.get_levels() == {"input_db": SILENCE_DB, "output_db": SILENCE_DB}
    ctl.start()
    assert ctl.get_levels() == {"input_db": -20.0, "output_db": -26.5}
    json.dumps(ctl.get_levels())


# --- errores ---------------------------------------------------------------------------


def test_missing_vb_cable_is_an_error_and_retry_recovers(cfg_file: Path, scheduler: FakeScheduler) -> None:
    devices = [_devices(without="CABLE")]
    ctl = make(cfg_file, scheduler, devices=lambda: devices[0])
    result = ctl.start()
    assert result["ok"] is False
    error = ctl.get_state()["error"]
    assert error["code"] == "vbcable_missing"
    assert "VB-Cable" in error["message"] and "https://vb-audio.com/Cable/" in error["message"]
    error["message"].encode("cp1252")
    assert FakeEngine.instances == [] and ctl.get_state()["running"] is False
    assert not cfg_file.exists()

    devices[0] = _devices()  # el usuario instaló VB-Cable
    assert ctl.retry() == {"ok": True, "error": None}
    state = ctl.get_state()
    assert state["running"] is True and state["error"] is None


def test_missing_microphone_error(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler, devices=lambda: _devices(without="Micr"))
    assert ctl.start()["ok"] is False
    error = ctl.get_state()["error"]
    assert error["code"] == "mic_missing" and "micrófono" in error["message"]
    error["message"].encode("cp1252")


def test_audio_open_failure_error(cfg_file: Path, scheduler: FakeScheduler) -> None:
    FakeEngine.fail_start = AudioEngineError("No se pudo abrir el audio (PortAudioError: ocupado).")
    ctl = make(cfg_file, scheduler)
    assert ctl.start()["ok"] is False
    state = ctl.get_state()
    assert state["running"] is False
    assert state["error"] == {"code": "audio_open_failed",
                              "message": "No se pudo abrir el audio (PortAudioError: ocupado)."}


def test_disconnect_while_running_stops_and_reports(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    engine = _engine()
    engine.health = ("Se interrumpió el audio de 'Micrófono (ROG Delta)'. ¿Se desconectó el dispositivo? "
                     "Vuelve a conectarlo y ejecuta el programa de nuevo.")
    state = ctl.get_state()
    assert state["running"] is False and engine.stopped
    assert state["error"]["code"] == "device_lost"
    assert "Micrófono (ROG Delta)" in state["error"]["message"]
    assert "Reintentar" in state["error"]["message"]
    assert "ejecuta el programa" not in state["error"]["message"]
    assert ctl.retry()["ok"] is True
    assert len(FakeEngine.instances) == 2 and ctl.get_state()["error"] is None


def test_devices_query_failure(cfg_file: Path, scheduler: FakeScheduler) -> None:
    def broken() -> list[DeviceInfo]:
        raise RuntimeError("PortAudio no disponible")

    ctl = make(cfg_file, scheduler, devices=broken)
    assert ctl.start()["ok"] is False
    assert ctl.get_state()["error"]["code"] == "devices_query_failed"


# --- presets, parámetros y bypass ---------------------------------------------------------


def test_select_preset_switches_chain_turns_bypass_off_and_persists(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    ctl.set_bypass(True)
    assert ctl.select_preset("robot") == {"ok": True, "error": None}
    engine = _engine()
    assert len(engine.chains) == 2 and engine.bypass_calls == [True, False]
    state = ctl.get_state()
    assert state["selected_preset"] == "robot" and state["bypass"] is False
    assert state["params"] == {"frecuencia": 80.0, "intensidad": 1.0}
    assert load_config(cfg_file).preset == "robot"


def test_select_unknown_preset_is_rejected(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    result = ctl.select_preset("gato")
    assert result["ok"] is False and "Preset desconocido 'gato'" in result["error"]
    assert ctl.get_state()["selected_preset"] == "grave"


def test_set_param_is_debounced(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    ctl.select_preset("robot")
    engine = _engine()
    for value in (90, 100, 110):
        assert ctl.set_param("frecuencia", value) == {"ok": True, "error": None}
    assert len(engine.chains) == 2  # todavía no se reconstruyó
    assert ctl.get_state()["params"]["frecuencia"] == 110.0  # el estado ya muestra el valor
    assert [t.delay for t in scheduler.timers] == [PARAM_DEBOUNCE_S] * 3
    assert [t.cancelled for t in scheduler.timers] == [True, True, False]
    assert PARAM_DEBOUNCE_S == pytest.approx(0.1)
    scheduler.fire_pending()
    assert len(engine.chains) == 3
    assert load_config(cfg_file).preset_params == {"frecuencia": 110.0, "intensidad": 1.0}


def test_set_param_out_of_range_is_rejected_without_scheduling(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    result = ctl.set_param("semitonos", 3)
    assert result["ok"] is False and "'semitonos'" in result["error"] and "-12 y -1" in result["error"]
    result = ctl.set_param("volumen", 1)
    assert result["ok"] is False and "'volumen'" in result["error"]
    assert scheduler.timers == []
    assert ctl.get_state()["params"] == {"semitonos": -5.0}


def test_selecting_a_preset_cancels_a_pending_param_rebuild(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    ctl.set_param("semitonos", -8)
    ctl.select_preset("aguda")
    scheduler.fire_pending()
    engine = _engine()
    assert len(engine.chains) == 2  # inicial + aguda; el rebuild de grave no llegó a aplicarse
    assert ctl.get_state()["selected_preset"] == "aguda"
    ctl.select_preset("grave")  # vuelve con el valor que se ajustó
    assert ctl.get_state()["params"] == {"semitonos": -8.0}


def test_set_bypass(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    assert ctl.set_bypass(True) == {"ok": True, "error": None}
    assert _engine().bypass_calls == [True]
    state = ctl.get_state()
    assert state["bypass"] is True and "Bypass" in state["status"]


def test_bypass_set_before_start_applies_on_start(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.set_bypass(True)
    ctl.start()
    assert _engine().bypass_calls == [True]


def test_failed_switch_restores_previous_preset(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    engine = _engine()
    first_chain = engine.chains[0]
    ctl.select_preset("robot")
    engine.failed_switches = 1  # el hilo de audio abandonó la cadena de Robot
    state = ctl.get_state()
    assert state["selected_preset"] == "grave"
    assert engine.chains[-1] is first_chain
    assert "Robot" in state["status"]
    assert load_config(cfg_file).preset == "grave"


# --- dispositivos y monitoreo ---------------------------------------------------------------


def test_set_device_output_while_running_restarts_and_persists(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    first = _engine()
    assert ctl.set_device("output", PHONES) == {"ok": True, "error": None}
    assert first.stopped and _engine() is not first and _engine().started
    assert [o.name for o in _engine().outputs] == [PHONES]
    assert load_config(cfg_file).output_device == PHONES


@pytest.mark.parametrize(("kind", "name"), [("output", "No existe"), ("altavoz", CABLE), ("input", CABLE)])
def test_set_device_rejects_unknown(cfg_file: Path, scheduler: FakeScheduler, kind: str, name: str) -> None:
    ctl = make(cfg_file, scheduler)
    result = ctl.set_device(kind, name)
    assert result["ok"] is False and result["error"]
    result["error"].encode("cp1252")


_SPEAKERS = {"name": "Altavoces (Realtek(R) Audio)", "hostapi": 1, "max_input_channels": 0,
             "max_output_channels": 2, "default_samplerate": 48000.0}


def _devices_with_speakers() -> list[DeviceInfo]:
    return parse_devices([*RAW_DEVICES, _SPEAKERS], RAW_HOSTAPIS)


def test_monitor_toggle_while_running_uses_engine_set_monitor(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler, devices=_devices_with_speakers)
    ctl.start()
    engine = _engine()
    assert ctl.set_monitor_enabled(True) == {"ok": True, "error": None}
    assert [m.name if m else None for m in engine.monitor_calls] == [PHONES]
    assert ctl.set_device("monitor", _SPEAKERS["name"])["ok"] is True
    assert ctl.set_monitor_enabled(False)["ok"] is True
    assert [m.name if m else None for m in engine.monitor_calls] == [PHONES, _SPEAKERS["name"], None]
    assert len(FakeEngine.instances) == 1  # nunca se reinició el camino principal
    cfg = load_config(cfg_file)
    assert cfg.monitor_device == _SPEAKERS["name"] and cfg.monitor_enabled is False


def test_monitor_enabled_is_restored_on_start(cfg_file: Path, scheduler: FakeScheduler) -> None:
    save_config(AppConfig(monitor_device=PHONES, monitor_enabled=True), cfg_file)
    ctl = make(cfg_file, scheduler)
    ctl.start()
    assert _engine().monitor_device is not None and _engine().monitor_device.name == PHONES
    assert ctl.get_state()["devices"]["monitor_enabled"] is True


def test_monitor_failure_reports_error_and_keeps_running(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    FakeEngine.fail_monitor = AudioEngineError("No se pudo abrir 'Audífonos (ROG Delta)'.")
    result = ctl.set_monitor_enabled(True)
    assert result["ok"] is False
    state = ctl.get_state()
    assert state["running"] is True and state["devices"]["monitor_enabled"] is False
    assert state["error"]["code"] == "monitor_failed"


def test_monitor_lost_while_running_is_reported(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    ctl.set_monitor_enabled(True)
    _engine().monitor_error = "Se interrumpió el audio de 'Audífonos (ROG Delta)'."
    state = ctl.get_state()
    assert state["running"] is True
    assert state["error"]["code"] == "monitor_failed"


# --- atajos, translúcido y acciones ---------------------------------------------------------


def test_set_hotkey_validates_persists_and_rebinds(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    listener = FakeListener()
    ctl.attach_hotkey_listener(listener)
    assert listener.bindings == [DEFAULT_HOTKEYS]
    assert ctl.set_hotkey(BYPASS_ACTION, "alt+f9") == {"ok": True, "error": None}
    assert ctl.get_state()["hotkeys"][BYPASS_ACTION] == "Alt+F9"
    assert listener.bindings[-1][BYPASS_ACTION] == "Alt+F9"
    assert load_config(cfg_file).hotkeys[BYPASS_ACTION] == "Alt+F9"

    dup = ctl.set_hotkey(BYPASS_ACTION, "Ctrl+Alt+2")
    assert dup["ok"] is False and "Aguda" in dup["error"]
    bad = ctl.set_hotkey(BYPASS_ACTION, "Shift+X")
    assert bad["ok"] is False and "Ctrl o Alt" in bad["error"]
    assert ctl.get_state()["hotkeys"][BYPASS_ACTION] == "Alt+F9"
    assert len(listener.bindings) == 2


def test_saved_hotkeys_are_loaded(cfg_file: Path, scheduler: FakeScheduler) -> None:
    save_config(AppConfig(hotkeys={BYPASS_ACTION: "Alt+B"}), cfg_file)
    ctl = make(cfg_file, scheduler)
    assert ctl.get_state()["hotkeys"][BYPASS_ACTION] == "Alt+B"


def test_set_translucent(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    result = ctl.set_translucent(True)
    assert result["ok"] is False and "Windows 11" in result["error"]

    applied: list[bool] = []
    ctl = make(cfg_file, scheduler, translucent_supported=True, on_translucent=applied.append)
    assert ctl.get_state()["translucent_supported"] is True
    assert ctl.set_translucent(True) == {"ok": True, "error": None}
    assert applied == [True] and ctl.get_state()["settings"]["translucent"] is True
    assert load_config(cfg_file).translucent is True


def test_hotkey_actions_are_queued_and_only_run_by_the_dispatcher(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    engine = _engine()
    ctl.enqueue_action(BYPASS_ACTION)
    ctl.enqueue_action(preset_action("robot"))
    assert engine.bypass_calls == [] and len(engine.chains) == 1  # el hilo del listener no toca el motor
    ctl.process_pending_actions()
    assert engine.bypass_calls == [True, False]  # bypass y luego Robot lo quita
    assert ctl.get_state()["selected_preset"] == "robot"
    ctl.enqueue_action(BYPASS_ACTION)
    ctl.process_pending_actions()
    assert ctl.get_state()["bypass"] is True


def test_old_config_resumes_saved_preset_and_params(cfg_file: Path, scheduler: FakeScheduler) -> None:
    cfg_file.parent.mkdir(parents=True)
    cfg_file.write_text('{"input_device": "Micrófono (ROG Delta)", "preset": "robot", '
                        '"preset_params": {"frecuencia": 120}}', encoding="utf-8")
    ctl = make(cfg_file, scheduler)
    state = ctl.get_state()
    assert state["selected_preset"] == "robot"
    assert state["params"] == {"frecuencia": 120.0, "intensidad": 1.0}


def test_shutdown_stops_engine_and_flushes_pending_params(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    ctl.set_param("semitonos", -9)
    ctl.shutdown()
    assert _engine().stopped
    assert load_config(cfg_file).preset_params == {"semitonos": -9.0}
    assert ctl.get_state()["running"] is False


def test_python_only_helpers_are_hidden_from_javascript(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    exposed = {name for name in dir(ctl) if not name.startswith("_")
               and getattr(getattr(ctl, name), "_serializable", True)}
    assert exposed == {"get_state", "get_levels", "start", "stop", "retry", "set_device", "set_monitor_enabled",
                       "select_preset", "set_param", "set_bypass", "set_hotkey", "set_translucent",
                       "window_minimize", "window_toggle_maximize", "window_close"}


def test_bypass_observer_is_notified_on_every_bypass_change(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    seen: list[bool] = []
    ctl.set_bypass_observer(seen.append)
    ctl.start()
    ctl.set_bypass(True)
    ctl.set_bypass(True)  # sin cambio: sin aviso
    ctl.select_preset("robot")  # elegir un preset quita el bypass
    ctl.enqueue_action(BYPASS_ACTION)
    ctl.process_pending_actions()
    assert seen == [True, False, True]


@pytest.mark.parametrize("outcome", ["false", "raise"])
def test_set_translucent_rolls_back_when_applying_fails(
    cfg_file: Path, scheduler: FakeScheduler, outcome: str
) -> None:
    def applier(_enabled: bool) -> bool:
        if outcome == "raise":
            raise RuntimeError("sin DWM")
        return False

    save_config(AppConfig(preset="robot"), cfg_file)
    before = cfg_file.read_text(encoding="utf-8")
    ctl = make(cfg_file, scheduler, translucent_supported=True, on_translucent=applier)
    result = ctl.set_translucent(True)
    assert result["ok"] is False and "translúcido" in result["error"]
    result["error"].encode("cp1252")
    assert ctl.get_state()["settings"]["translucent"] is False
    assert load_config(cfg_file).translucent is False
    assert json.loads(cfg_file.read_text(encoding="utf-8"))["translucent"] is False
    assert load_config(cfg_file) == AppConfig(**{**json.loads(before), "translucent": False})


@pytest.mark.parametrize("combo", [None, 5, ["Ctrl+Alt+X"]])
def test_set_hotkey_rejects_non_string(cfg_file: Path, scheduler: FakeScheduler, combo: Any) -> None:
    ctl = make(cfg_file, scheduler)
    result = ctl.set_hotkey(BYPASS_ACTION, combo)
    assert result["ok"] is False and result["error"]
    assert ctl.get_state()["hotkeys"][BYPASS_ACTION] == "Ctrl+Alt+B"


def test_bypass_observer_runs_without_the_controller_lock(cfg_file: Path, scheduler: FakeScheduler) -> None:
    import threading

    ctl = make(cfg_file, scheduler)
    free: list[bool] = []

    def observer(_enabled: bool) -> None:
        def probe() -> None:
            got = ctl._lock.acquire(blocking=False)
            if got:
                ctl._lock.release()
            free.append(got)

        t = threading.Thread(target=probe)
        t.start()
        t.join()

    ctl.set_bypass_observer(observer)
    ctl.start()
    ctl.set_bypass(True)
    ctl.select_preset("robot")
    ctl.enqueue_action(BYPASS_ACTION)
    ctl.process_pending_actions()
    assert free == [True, True, True]


def test_retry_with_only_monitor_error_reapplies_monitor_without_restart(
    cfg_file: Path, scheduler: FakeScheduler
) -> None:
    ctl = make(cfg_file, scheduler)
    ctl.start()
    ctl.set_monitor_enabled(True)
    engine = _engine()
    engine.monitor_error = "Se interrumpió la salida de monitoreo 'Audífonos (ROG Delta)'."
    assert ctl.get_state()["error"]["code"] == "monitor_failed"
    engine.monitor_error = None  # el monitor reabierto ya no falla
    assert ctl.retry() == {"ok": True, "error": None}
    assert len(FakeEngine.instances) == 1 and not engine.stopped
    assert [m.name if m else None for m in engine.monitor_calls] == [PHONES, PHONES]
    state = ctl.get_state()
    assert state["running"] is True and state["error"] is None


# --- lista de monitoreo (sin cables virtuales) ----------------------------------------------

_CABLE16 = {"name": "CABLE In 16ch (VB-Audio Virtual Cable)", "hostapi": 1, "max_input_channels": 0,
            "max_output_channels": 16, "default_samplerate": 48000.0}


def _devices_with_cable16() -> list[DeviceInfo]:
    return parse_devices([*RAW_DEVICES, _CABLE16], RAW_HOSTAPIS)


def test_monitor_list_excludes_virtual_cables_and_the_discord_output(cfg_file: Path,
                                                                     scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler, devices=_devices_with_cable16)
    devices = ctl.get_state()["devices"]
    assert devices["monitors"] == [PHONES]
    assert _CABLE16["name"] in devices["outputs"]


def test_virtual_cable_cannot_be_chosen_as_monitor(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler, devices=_devices_with_cable16)
    result = ctl.set_device("monitor", _CABLE16["name"])
    assert result["ok"] is False and "monitoreo" in result["error"]
    assert ctl.get_state()["devices"]["monitor"] == PHONES


def test_saved_virtual_cable_monitor_is_cleared(cfg_file: Path, scheduler: FakeScheduler) -> None:
    save_config(AppConfig(monitor_device=_CABLE16["name"], monitor_enabled=True), cfg_file)
    ctl = make(cfg_file, scheduler, devices=_devices_with_cable16)
    assert ctl.get_state()["devices"]["monitor"] in (None, PHONES)
    assert ctl.get_state()["devices"]["monitor"] != _CABLE16["name"]
    ctl.start()
    monitor = _engine().monitor_device
    assert monitor is None or "CABLE" not in monitor.name


# --- barra de título propia (ventana sin marco) ------------------------------------------------


class FakeWindowControls:
    """Adaptador de ventana falso: registra las operaciones que pide la barra de título HTML."""

    def __init__(self, native_drag: bool = True, fail: Exception | None = None) -> None:
        self.calls: list[str] = []
        self.maximized = False
        self._native_drag = native_drag
        self.fail = fail

    def _do(self, name: str) -> None:
        if self.fail is not None:
            raise self.fail
        self.calls.append(name)

    def minimize(self) -> None:
        self._do("minimize")

    def toggle_maximize(self) -> None:
        self._do("toggle_maximize")
        self.maximized = not self.maximized

    def close(self) -> None:
        self._do("close")

    def is_maximized(self) -> bool:
        return self.maximized

    def native_drag(self) -> bool:
        return self._native_drag


def test_window_buttons_delegate_to_the_window_adapter(cfg_file: Path, scheduler: FakeScheduler) -> None:
    window = FakeWindowControls()
    ctl = make(cfg_file, scheduler, window_controls=window)
    assert ctl.get_state()["window"] == {"maximized": False, "native_drag": True}
    assert ctl.window_minimize() == {"ok": True, "error": None}
    assert ctl.window_toggle_maximize() == {"ok": True, "error": None}
    assert ctl.get_state()["window"] == {"maximized": True, "native_drag": True}
    assert ctl.window_toggle_maximize() == {"ok": True, "error": None}
    assert ctl.get_state()["window"]["maximized"] is False
    assert ctl.window_close() == {"ok": True, "error": None}
    assert window.calls == ["minimize", "toggle_maximize", "toggle_maximize", "close"]
    json.dumps(ctl.get_state())


def test_window_state_reports_the_fallback_drag(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler, window_controls=FakeWindowControls(native_drag=False))
    assert ctl.get_state()["window"] == {"maximized": False, "native_drag": False}


def test_window_buttons_without_adapter_fail_cleanly(cfg_file: Path, scheduler: FakeScheduler) -> None:
    ctl = make(cfg_file, scheduler)
    for method in (ctl.window_minimize, ctl.window_toggle_maximize, ctl.window_close):
        assert method() == {"ok": False, "error": "La ventana todavía no está lista."}
    state = ctl.get_state()
    assert state["window"] == {"maximized": False, "native_drag": False}
    json.dumps(state)


@pytest.mark.parametrize(("method", "message"), [
    ("window_minimize", "No se pudo minimizar la ventana: sin Invoke"),
    ("window_toggle_maximize", "No se pudo maximizar o restaurar la ventana: sin Invoke"),
    ("window_close", "No se pudo cerrar la ventana: sin Invoke"),
])
def test_window_button_errors_are_returned_not_raised(cfg_file: Path, scheduler: FakeScheduler, method: str,
                                                      message: str) -> None:
    window = FakeWindowControls(fail=RuntimeError("sin Invoke"))
    ctl = make(cfg_file, scheduler, window_controls=window)
    assert getattr(ctl, method)() == {"ok": False, "error": message}
    assert window.calls == [] and window.maximized is False


def test_window_state_survives_a_broken_adapter(cfg_file: Path, scheduler: FakeScheduler) -> None:
    class Broken(FakeWindowControls):
        def is_maximized(self) -> bool:
            raise OSError("ventana destruida")

    ctl = make(cfg_file, scheduler, window_controls=Broken())
    assert ctl.get_state()["window"] == {"maximized": False, "native_drag": True}
