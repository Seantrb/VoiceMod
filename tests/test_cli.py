"""Tests de la CLI de las Fases 1 y 2 (main.py) sin abrir dispositivos reales."""

from __future__ import annotations

import json
import types
from collections.abc import Callable
from pathlib import Path

import pytest

from voicemod import main as cli
from voicemod.audio_engine import LatencyReport
from voicemod.devices import DeviceInfo, parse_devices
from voicemod.effects import PRESETS

from .test_devices import RAW_DEVICES, RAW_HOSTAPIS


def _no_cable() -> list[DeviceInfo]:
    raw = [d for d in RAW_DEVICES if "CABLE" not in d["name"]]
    return parse_devices(raw, RAW_HOSTAPIS)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(cli, "query_devices", lambda: parse_devices(RAW_DEVICES, RAW_HOSTAPIS))

    def _forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("no debe abrirse audio en este test")

    monkeypatch.setattr(cli, "AudioEngine", _forbidden)


def test_list_devices_shows_wasapi_inputs_and_outputs(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--list-devices"]) == 0
    out = capsys.readouterr().out
    assert "[2] Micrófono (ROG Delta)" in out
    assert "[3] CABLE Input (VB-Audio Virtual Cable)" in out
    assert "[4] Audífonos (ROG Delta)" in out
    assert "VB-Audio Virtual C\n" not in out  # el duplicado MME truncado no se lista


def test_missing_vb_cable_gives_clear_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(cli, "query_devices", _no_cable)
    assert cli.main(["--yes"]) == 2
    out = capsys.readouterr().out
    assert "VB-Cable" in out
    assert "https://vb-audio.com/Cable/" in out
    assert not (tmp_path / "voicemod" / "config.json").exists()


def test_missing_microphone_gives_clear_message(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--yes", "--input", "Yeti"]) == 2
    assert "No se encontró el micrófono 'Yeti'" in capsys.readouterr().out


def test_invalid_pitch_is_rejected(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--yes", "--pitch", "40"]) == 2
    assert "semitonos" in capsys.readouterr().out


# --- Fase 2: presets, --param, --list-presets y teclas ------------------------------------


class FakeEngine:
    """AudioEngine falso: registra las cadenas y el bypass pedidos, sin abrir audio."""

    instances: list[FakeEngine] = []

    def __init__(self, mic: object, outputs: object, sample_rate: int, blocksize: int, chain: object) -> None:
        self.chain = chain
        self.chains: list[object] = [chain]
        self.bypass_calls: list[bool] = []
        self.failed_switches = 0
        self.fail_next_switch = False
        self.underruns = self.overruns = self.callback_errors = self.status_flags = 0
        FakeEngine.instances.append(self)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def set_chain(self, chain: object) -> None:
        self.chains.append(chain)
        if self.fail_next_switch:  # simula que el hilo de audio descartó la cadena nueva (una vez)
            self.fail_next_switch = False
            self.failed_switches += 1

    def set_bypass(self, enabled: bool) -> None:
        self.bypass_calls.append(enabled)

    def latency_report(self) -> LatencyReport:
        return LatencyReport(22.0, 22.0, 5.3, 10.7, 16.0)

    def check_health(self) -> str | None:
        return None


class ScriptedKeys:
    """Lector de teclas falso: entrega una tecla por vuelta del bucle y luego simula Ctrl+C."""

    def __init__(self, keys: list[str]) -> None:
        self._keys = list(keys)

    def read_keys(self) -> list[str]:
        if not self._keys:
            raise KeyboardInterrupt
        return [self._keys.pop(0)]


@pytest.fixture
def fake_engine(monkeypatch: pytest.MonkeyPatch) -> type[FakeEngine]:
    FakeEngine.instances = []
    monkeypatch.setattr(cli, "AudioEngine", FakeEngine)
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)
    monkeypatch.setattr(cli, "KeyReader", lambda: ScriptedKeys([]))
    return FakeEngine


def _config(tmp_path: Path) -> dict[str, object]:
    return json.loads((tmp_path / "voicemod" / "config.json").read_text(encoding="utf-8"))


def test_list_presets_shows_labels_params_and_ranges(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert cli.main(["--list-presets"]) == 0
    out = capsys.readouterr().out
    for slug, spec in PRESETS.items():
        assert slug in out and spec.label in out
        for p in spec.params:
            assert f"{p.name}: {p.minimum:g} a {p.maximum:g}" in out
    assert "por defecto -5" in out
    assert not (tmp_path / "voicemod" / "config.json").exists()


@pytest.mark.parametrize(
    ("argv", "needle"),
    [
        (["--preset", "grave", "--param", "semitonos=3"], "'semitonos'"),
        (["--preset", "robot", "--param", "volumen=1"], "'volumen'"),
        (["--preset", "robot", "--param", "frecuencia"], "nombre=valor"),
        (["--preset", "robot", "--param", "frecuencia=rapido"], "nombre=valor"),
        (["--preset", "gato"], "Preset desconocido 'gato'"),
        (["--preset", "grave", "--pitch", "3"], "--preset y --pitch"),
        (["--param", "semitonos=-3"], "--param"),
        (["--preset", "femenina", "--param", "formantes=30"], "'formantes'"),
        (["--preset", "femenina", "--param", "aire=150"], "'aire'"),
    ],
)
def test_invalid_preset_usage_exits_2_without_writing_config(
    argv: list[str], needle: str, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert cli.main(["--yes", *argv]) == 2
    assert needle in capsys.readouterr().out
    assert not (tmp_path / "voicemod" / "config.json").exists()


def test_pitch_still_works_without_preset(fake_engine: type[FakeEngine], tmp_path: Path) -> None:
    assert cli.main(["--yes", "--pitch", "5"]) == 0
    engine = fake_engine.instances[0]
    assert engine.chain.latency_samples > 0  # cadena de tono de la Fase 1
    cfg = _config(tmp_path)
    assert cfg["pitch_semitones"] == 5 and cfg["preset"] is None


def test_preset_with_params_runs_and_is_remembered(
    fake_engine: type[FakeEngine], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--yes", "--preset", "robot", "--param", "frecuencia=120"]) == 0
    assert "Preset: Robot (frecuencia=120 Hz, intensidad=1)" in capsys.readouterr().out
    cfg = _config(tmp_path)
    assert cfg["preset"] == "robot"
    assert cfg["preset_params"] == {"frecuencia": 120.0, "intensidad": 1.0}
    # Sin argumentos se retoma el preset recordado.
    assert cli.main(["--yes"]) == 0
    assert "Preset: Robot (frecuencia=120 Hz, intensidad=1)" in capsys.readouterr().out


def test_femenina_preset_runs_with_four_params_and_is_remembered(
    fake_engine: type[FakeEngine], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--yes", "--preset", "femenina", "--param", "formantes=10", "--param", "brillo=80", "--param", "aire=35"]
    assert cli.main(argv) == 0
    assert "Preset: Voz femenina (tono=5 st, formantes=10 %, brillo=80, aire=35)" in capsys.readouterr().out
    assert _config(tmp_path)["preset_params"] == {"tono": 5.0, "formantes": 10.0, "brillo": 80.0, "aire": 35.0}


def test_list_presets_shows_aire_param(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--list-presets"]) == 0
    assert "aire: 0 a 100 (por defecto 20)" in capsys.readouterr().out


def test_hotkeys_switch_preset_step_param_and_toggle_bypass(
    fake_engine: type[FakeEngine], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], tmp_path: Path,
) -> None:
    monkeypatch.setattr(cli, "KeyReader", lambda: ScriptedKeys(["3", "+", "b", "b", "x"]))
    assert cli.main(["--yes", "--preset", "grave"]) == 0
    engine = fake_engine.instances[0]
    assert len(engine.chains) == 3  # inicial + tecla 3 + tecla +
    assert engine.bypass_calls == [True, False]
    out = capsys.readouterr().out
    assert "Preset: Robot (frecuencia=80 Hz, intensidad=1)" in out
    assert "Preset: Robot (frecuencia=90 Hz, intensidad=1)" in out
    assert "Bypass: activado" in out and "Bypass: desactivado" in out
    assert _config(tmp_path)["preset_params"] == {"frecuencia": 90.0, "intensidad": 1.0}


def test_invalid_preset_is_reported_even_if_portaudio_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def _broken() -> list[DeviceInfo]:
        raise RuntimeError("PortAudio no disponible")

    monkeypatch.setattr(cli, "query_devices", _broken)
    assert cli.main(["--yes", "--preset", "gato"]) == 2
    assert "Preset desconocido 'gato'" in capsys.readouterr().out
    assert cli.main(["--yes", "--pitch", "40"]) == 2
    assert not (tmp_path / "voicemod" / "config.json").exists()


def test_explicit_preset_starts_from_defaults_but_resume_keeps_saved_params(
    fake_engine: type[FakeEngine], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--yes", "--preset", "robot", "--param", "frecuencia=120"]) == 0
    capsys.readouterr()
    assert cli.main(["--yes", "--preset", "robot"]) == 0
    assert "Preset: Robot (frecuencia=80 Hz, intensidad=1)" in capsys.readouterr().out
    assert _config(tmp_path)["preset_params"] == {"frecuencia": 80.0, "intensidad": 1.0}
    cli.main(["--yes", "--preset", "robot", "--param", "frecuencia=120"])
    capsys.readouterr()
    assert cli.main(["--yes"]) == 0
    assert "Preset: Robot (frecuencia=120 Hz, intensidad=1)" in capsys.readouterr().out


def test_preset_key_during_bypass_turns_bypass_off(
    fake_engine: type[FakeEngine], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "KeyReader", lambda: ScriptedKeys(["b", "2", "b"]))
    assert cli.main(["--yes", "--preset", "grave"]) == 0
    engine = fake_engine.instances[0]
    # b activa, 2 lo desactiva al elegir Aguda, y el siguiente b vuelve a activarlo (el estado quedó apagado).
    assert engine.bypass_calls == [True, False, True]
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines.index("Bypass: desactivado") < lines.index("Preset: Aguda (semitonos=4 st)")


def test_failed_switch_on_audio_thread_is_logged(
    fake_engine: type[FakeEngine], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def keys() -> ScriptedKeys:
        fake_engine.instances[0].fail_next_switch = True
        return ScriptedKeys(["3", "x"])

    monkeypatch.setattr(cli, "KeyReader", keys)
    assert cli.main(["--yes", "--preset", "grave"]) == 0
    out = capsys.readouterr().out
    assert "No se pudo aplicar el cambio de efecto" in out
    out.encode("cp1252")


def _fail_on_next_switch(fake_engine: type[FakeEngine], keys: list[str]) -> ScriptedKeys:
    fake_engine.instances[0].fail_next_switch = True
    return ScriptedKeys(keys)


def test_failed_switch_restores_previous_preset_state_and_config(
    fake_engine: type[FakeEngine], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], tmp_path: Path,
) -> None:
    saved: list[dict[str, object]] = []
    real_save = cli.save_config

    def spy_save(cfg: object, path: object = None) -> None:
        real_save(cfg)
        saved.append(_config(tmp_path))

    monkeypatch.setattr(cli, "save_config", spy_save)
    monkeypatch.setattr(cli, "KeyReader", lambda: _fail_on_next_switch(fake_engine, ["3", "x"]))
    assert cli.main(["--yes", "--preset", "grave", "--param", "semitonos=-6"]) == 0
    engine = fake_engine.instances[0]
    out = capsys.readouterr().out
    assert "No se pudo aplicar el cambio de efecto: Robot" in out
    assert "se vuelve a Preset: Grave (semitonos=-6 st)" in out
    out.encode("cp1252")
    # Se vuelve a pedir la cadena que sigue sonando (la misma, sin reconstruirla).
    assert engine.chains[-1] is engine.chains[0]
    assert saved[-1]["preset"] == "grave" and saved[-1]["preset_params"] == {"semitonos": -6.0}
    assert saved[-2]["preset"] == "robot"  # el pedido fallido se había guardado antes de fallar


def test_after_failed_switch_plus_steps_the_previous_preset(
    fake_engine: type[FakeEngine], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], tmp_path: Path,
) -> None:
    monkeypatch.setattr(cli, "KeyReader", lambda: _fail_on_next_switch(fake_engine, ["3", "+"]))
    assert cli.main(["--yes", "--preset", "grave"]) == 0
    assert "Preset: Grave (semitonos=-4 st)" in capsys.readouterr().out
    cfg = _config(tmp_path)
    assert cfg["preset"] == "grave" and cfg["preset_params"] == {"semitonos": -4.0}


def test_failed_switch_restores_bypass_state(
    fake_engine: type[FakeEngine], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def keys() -> ScriptedKeys:
        engine = fake_engine.instances[0]
        real_set_chain = engine.set_chain

        def set_chain(chain: object) -> None:
            engine.fail_next_switch = len(engine.chains) == 1  # sólo falla la tecla 3
            real_set_chain(chain)

        engine.set_chain = set_chain  # type: ignore[method-assign]
        return ScriptedKeys(["b", "3", "b"])

    monkeypatch.setattr(cli, "KeyReader", keys)
    assert cli.main(["--yes", "--preset", "grave"]) == 0
    engine = fake_engine.instances[0]
    # b activa; 3 lo quita pero falla -> se restaura activado; el último b lo desactiva.
    assert engine.bypass_calls == [True, False, True, False]
    assert _config(tmp_path)["preset"] == "grave"


def test_failed_switch_restores_pitch_mode(
    fake_engine: type[FakeEngine], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(cli, "KeyReader", lambda: _fail_on_next_switch(fake_engine, ["3", "+"]))
    assert cli.main(["--yes", "--pitch", "5"]) == 0
    cfg = _config(tmp_path)
    # '+' no hace nada en modo tono: la selección restaurada sigue siendo el tono de la Fase 1.
    assert cfg["preset"] is None and cfg["pitch_semitones"] == 5


def test_config_save_error_during_hotkey_does_not_end_session(
    fake_engine: type[FakeEngine], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    real_save = cli.save_config
    calls = [0]

    def flaky_save(cfg: object, path: object = None) -> None:
        calls[0] += 1
        if calls[0] > 1:
            raise OSError("disco lleno")
        real_save(cfg)

    monkeypatch.setattr(cli, "save_config", flaky_save)
    monkeypatch.setattr(cli, "KeyReader", lambda: ScriptedKeys(["3", "+"]))
    assert cli.main(["--yes", "--preset", "grave"]) == 0
    assert len(fake_engine.instances[0].chains) == 3  # la segunda tecla también se aplicó
    assert "No se pudo guardar la configuración: disco lleno" in capsys.readouterr().out


def test_chain_build_error_during_hotkey_keeps_current_preset(
    fake_engine: type[FakeEngine], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    real_build = cli.build_preset
    calls = [0]

    def flaky_build(*args: object) -> object:
        calls[0] += 1
        if calls[0] > 1:
            raise ImportError("pedalboard no disponible")
        return real_build(*args)

    monkeypatch.setattr(cli, "build_preset", flaky_build)
    monkeypatch.setattr(cli, "KeyReader", lambda: ScriptedKeys(["3", "+", "b"]))
    assert cli.main(["--yes", "--preset", "grave"]) == 0
    engine = fake_engine.instances[0]
    assert len(engine.chains) == 1 and engine.bypass_calls == [True]
    out = capsys.readouterr().out
    assert "No se pudo aplicar el preset Robot: pedalboard no disponible" in out
    # '+' sigue actuando sobre Grave (el preset vigente), no sobre Robot.
    assert "No se pudo aplicar el preset Grave: pedalboard no disponible" in out


# --- Fase 3: entrada GUI por defecto, --cli y la app ------------------------------------------


def test_no_args_launches_gui_and_cli_flag_keeps_console(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    launched: list[bool] = []

    def fake_gui() -> int:
        launched.append(True)
        return 0

    monkeypatch.setattr(cli, "launch_gui", fake_gui)
    assert cli.main([]) == 0
    assert launched == [True]
    capsys.readouterr()
    assert cli.main(["--cli", "--list-presets"]) == 0
    assert launched == [True]  # --cli no abre la ventana
    assert "Presets disponibles" in capsys.readouterr().out


def test_launch_gui_sets_up_file_logging_before_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    import voicemod.app as app_module
    import voicemod.logging_setup as logging_setup

    calls: list[str] = []
    monkeypatch.setattr(logging_setup, "setup_gui_logging", lambda: calls.append("logging"))
    monkeypatch.setattr(app_module, "run_gui", lambda: calls.append("gui") or 0)
    assert cli.launch_gui() == 0
    assert calls == ["logging", "gui"]


def test_cli_help_mentions_cli_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--cli", "--help"])
    assert "--cli" in capsys.readouterr().out


def test_cli_run_keeps_gui_settings_in_config(fake_engine: type[FakeEngine], tmp_path: Path) -> None:
    from voicemod.config import AppConfig, save_config

    save_config(AppConfig(hotkeys={"bypass": "Alt+B"}, monitor_device="Audífonos (ROG Delta)",
                          monitor_enabled=True, translucent=True), tmp_path / "voicemod" / "config.json")
    assert cli.main(["--cli", "--yes", "--preset", "robot"]) == 0
    cfg = _config(tmp_path)
    assert cfg["preset"] == "robot"
    assert cfg["hotkeys"] == {"bypass": "Alt+B"} and cfg["translucent"] is True
    assert cfg["monitor_device"] == "Audífonos (ROG Delta)" and cfg["monitor_enabled"] is True


class _FakeEvent:
    def __init__(self) -> None:
        self.handlers: list[object] = []

    def __iadd__(self, handler: object) -> _FakeEvent:
        self.handlers.append(handler)
        return self


class _FakeWindow:
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.events = types.SimpleNamespace(closing=_FakeEvent(), shown=_FakeEvent())
        self.hidden = self.destroyed = False
        self.native = None

    def hide(self) -> None:
        self.hidden = True

    def show(self) -> None:
        self.hidden = False

    def restore(self) -> None:
        pass

    def destroy(self) -> None:
        self.destroyed = True


class _FakeWebview:
    def __init__(self) -> None:
        self.windows: list[_FakeWindow] = []
        self.on_start: Callable[[], None] | None = None

    def create_window(self, title: str, **kwargs: object) -> _FakeWindow:
        window = _FakeWindow(title=title, **kwargs)
        self.windows.append(window)
        return window

    def start(self, func: Callable[[], None] | None = None, **_kwargs: object) -> None:
        if func is not None:
            func()
        if self.on_start is not None:
            self.on_start()


class _FakeController:
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.started = self.shut = self.dispatching = False
        self.listener: object = None
        self.actions: list[str] = []

    def start(self) -> dict[str, object]:
        self.started = True
        return {"ok": True, "error": None}

    def attach_hotkey_listener(self, listener: object) -> None:
        self.listener = listener

    def start_dispatcher(self) -> None:
        self.dispatching = True

    def enqueue_action(self, action: str) -> None:
        self.actions.append(action)

    def translucent_enabled(self) -> bool:
        return False

    def bypass_enabled(self) -> bool:
        return False

    def shutdown(self) -> None:
        self.shut = True


class _FakePart:
    def __init__(self, *args: object, **kwargs: object) -> None:
        self.args, self.kwargs = args, kwargs
        self.started = self.stopped = False

    def start(self, *_args: object) -> bool:
        self.started = True
        return True

    def stop(self) -> None:
        self.stopped = True


def _app(webview2: bool = True) -> tuple[object, _FakeWebview, types.SimpleNamespace]:
    from voicemod.app import App

    shown: list[bool] = []
    platform = types.SimpleNamespace(
        webview2_installed=lambda: webview2,
        show_webview2_missing=lambda: shown.append(True),
        translucent_supported=lambda: False,
        window_handle=lambda _w: None,
        apply_translucent=lambda *_a, **_k: True,
        shown=shown,
    )
    web = _FakeWebview()
    app = App(controller_factory=_FakeController, webview_module=web, platform=platform,
              tray_factory=_FakePart, listener_factory=_FakePart)
    return app, web, platform


def test_app_without_webview2_shows_message_and_exits() -> None:
    from voicemod.app import EXIT_WEBVIEW2_MISSING

    app, web, platform = _app(webview2=False)
    assert app.run() == EXIT_WEBVIEW2_MISSING  # type: ignore[attr-defined]
    assert platform.shown == [True] and web.windows == []


def test_app_close_hides_to_tray_and_quit_stops_everything() -> None:
    app, web, _platform = _app()

    def during_gui() -> None:
        window = web.windows[0]
        assert window.kwargs["width"] == 900 and window.kwargs["height"] == 640
        assert str(window.kwargs["url"]).endswith("index.html")
        assert isinstance(window.kwargs["js_api"], _FakeController)
        controller = window.kwargs["js_api"]
        assert controller.started and controller.dispatching
        assert isinstance(controller.listener, _FakePart)
        assert controller.listener.args[0] == controller.enqueue_action  # sólo encola acciones
        closing = window.events.closing.handlers[0]
        assert closing() is False and window.hidden  # cerrar = ocultar en la bandeja
        assert controller.shut is False
        app.quit()  # type: ignore[attr-defined]  # "Salir" de la bandeja
        assert window.destroyed and closing() is True

    web.on_start = during_gui
    assert app.run() == 0  # type: ignore[attr-defined]
    controller = web.windows[0].kwargs["js_api"]
    assert controller.shut is True
    assert app.tray.started and app.tray.stopped  # type: ignore[attr-defined]
    assert controller.listener.stopped
