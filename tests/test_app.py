"""Tests de app.py: ventana sin marco con barra de título propia, con pywebview y Windows falsos."""

from __future__ import annotations

import types
from collections.abc import Callable
from typing import Any

import pytest

from voicemod.app import App, WindowControls

HWND = 4242
TRAY_NOTICE = "VoiceMod sigue funcionando en la bandeja. Usa Salir para cerrarlo."


class FakeEvent:
    def __init__(self) -> None:
        self.handlers: list[Callable[..., Any]] = []

    def __iadd__(self, handler: Callable[..., Any]) -> FakeEvent:
        self.handlers.append(handler)
        return self

    def fire(self) -> list[Any]:
        return [handler() for handler in self.handlers]


class FakeWindow:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.events = types.SimpleNamespace(closing=FakeEvent(), shown=FakeEvent(), before_show=FakeEvent())
        self.calls: list[str] = []
        self.native = object()

    def hide(self) -> None:
        self.calls.append("hide")

    def show(self) -> None:
        self.calls.append("show")

    def restore(self) -> None:
        self.calls.append("restore")

    def maximize(self) -> None:
        self.calls.append("maximize")

    def minimize(self) -> None:
        self.calls.append("minimize")

    def destroy(self) -> None:
        self.calls.append("destroy")


class FakeWebview:
    def __init__(self) -> None:
        self.windows: list[FakeWindow] = []
        self.during_gui: Callable[[], None] | None = None
        self.start_kwargs: dict[str, Any] = {}

    def create_window(self, title: str, **kwargs: Any) -> FakeWindow:
        window = FakeWindow(title=title, **kwargs)
        self.windows.append(window)
        return window

    def start(self, func: Callable[[], None] | None = None, **kwargs: Any) -> None:
        self.start_kwargs = kwargs
        self.windows[0].events.before_show.fire()  # pywebview lo dispara en el hilo de la interfaz
        if func is not None:
            func()
        if self.during_gui is not None:
            self.during_gui()


class FakeController:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.shut = False

    def start(self) -> dict[str, Any]:
        return {"ok": True, "error": None}

    def attach_hotkey_listener(self, _listener: object) -> None:
        pass

    def start_dispatcher(self) -> None:
        pass

    def enqueue_action(self, _action: str) -> None:
        pass

    def translucent_enabled(self) -> bool:
        return False

    def bypass_enabled(self) -> bool:
        return False

    def shutdown(self) -> None:
        self.shut = True


class FakeTray:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.notices: list[str] = []

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def notify(self, message: str) -> None:
        self.notices.append(message)


class FakeListener:
    def __init__(self, *_args: object) -> None:
        pass

    def start(self, *_args: object) -> bool:
        return True

    def stop(self) -> None:
        pass


class FakePlatform:
    def __init__(self, resize_ok: bool = True, drag_native: bool | None = True, raise_in: str = "") -> None:
        self.resize_ok = resize_ok
        self.drag_native = drag_native
        self.raise_in = raise_in
        self.calls: list[tuple[Any, ...]] = []
        self.maximized = False
        self.minimized = False

    def webview2_installed(self) -> bool:
        return True

    def show_webview2_missing(self) -> None:
        raise AssertionError("no debería llamarse")

    def translucent_supported(self) -> bool:
        return False

    def window_handle(self, _window: object) -> int:
        return HWND

    def apply_translucent(self, *_args: object, **_kwargs: object) -> bool:
        return True

    def webview_surface_setter(self, *_args: object) -> Callable[[bool], None]:
        return lambda _transparent: None

    def enable_frame_resize(self, hwnd: int, client_size: tuple[int, int] | None = None) -> bool:
        self.calls.append(("resize", hwnd, client_size))
        if self.raise_in == "resize":
            raise OSError("sin user32")
        return self.resize_ok

    def enable_drag_regions(self, window: object, on_result: Callable[[bool], None]) -> bool:
        self.calls.append(("drag", window))
        if self.raise_in == "drag":
            raise OSError("sin WebView2")
        if self.drag_native is not None:
            on_result(self.drag_native)
        return True

    def window_is_maximized(self, hwnd: int | None) -> bool:
        self.calls.append(("is_maximized", hwnd))
        return self.maximized

    def window_is_minimized(self, hwnd: int | None) -> bool:
        self.calls.append(("is_minimized", hwnd))
        return self.minimized


def run_app(platform: FakePlatform, during_gui: Callable[[App, FakeWindow, FakeController], None]) -> App:
    web = FakeWebview()
    app = App(controller_factory=FakeController, webview_module=web, platform=platform,
              tray_factory=FakeTray, listener_factory=FakeListener)

    def check() -> None:
        window = web.windows[0]
        during_gui(app, window, window.kwargs["js_api"])

    web.during_gui = check
    assert app.run() == 0
    return app


def test_window_is_frameless_without_drag_anywhere() -> None:
    def check(_app: App, window: FakeWindow, _controller: FakeController) -> None:
        assert window.kwargs["frameless"] is True
        assert window.kwargs["easy_drag"] is False  # sólo se arrastra desde la barra de título
        assert window.kwargs["min_size"] == (760, 560)

    run_app(FakePlatform(), check)


def test_window_loads_ui_and_app_icon_from_resources(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from voicemod import resources

    icon = tmp_path / "voicemod.ico"
    monkeypatch.setattr(resources, "app_icon_path", lambda: icon)
    web = FakeWebview()
    app = App(controller_factory=FakeController, webview_module=web, platform=FakePlatform(),
              tray_factory=FakeTray, listener_factory=FakeListener)
    assert app.run() == 0
    assert web.windows[0].kwargs["url"] == str(resources.ui_index())
    assert web.start_kwargs["icon"] == str(icon)  # icono de la ventana y de la barra de tareas


def test_window_without_icon_file_starts_without_icon(monkeypatch: pytest.MonkeyPatch) -> None:
    from voicemod import resources

    monkeypatch.setattr(resources, "app_icon_path", lambda: None)
    web = FakeWebview()
    app = App(controller_factory=FakeController, webview_module=web, platform=FakePlatform(),
              tray_factory=FakeTray, listener_factory=FakeListener)
    assert app.run() == 0
    assert web.start_kwargs.get("icon") is None


def test_before_show_restores_resize_border_and_native_drag_regions() -> None:
    platform = FakePlatform()

    def check(_app: App, window: FakeWindow, controller: FakeController) -> None:
        # El área visible queda del tamaño pedido (900 x 640): el borde de tamaño es invisible.
        assert ("resize", HWND, (900, 640)) in platform.calls and ("drag", window) in platform.calls
        controls = controller.kwargs["window_controls"]
        assert isinstance(controls, WindowControls)
        assert controls.native_drag() is True

    run_app(platform, check)


@pytest.mark.parametrize("platform", [
    FakePlatform(resize_ok=False, drag_native=False),
    FakePlatform(raise_in="resize"),
    FakePlatform(raise_in="drag"),
])
def test_frame_setup_failures_keep_the_app_running(platform: FakePlatform) -> None:
    def check(_app: App, _window: FakeWindow, controller: FakeController) -> None:
        controls = controller.kwargs["window_controls"]
        if platform.raise_in != "resize":
            assert controls.native_drag() is (platform.raise_in == "" and platform.drag_native is True)
        else:
            assert controls.native_drag() is True  # las zonas de arrastre no dependen del borde

    run_app(platform, check)


def test_drag_regions_unavailable_report_fallback() -> None:
    def check(_app: App, _window: FakeWindow, controller: FakeController) -> None:
        assert controller.kwargs["window_controls"].native_drag() is False

    run_app(FakePlatform(drag_native=None), check)  # WebView2 nunca confirmó: arrastre por JS


def test_minimize_and_toggle_maximize_use_the_window_state() -> None:
    platform = FakePlatform()

    def check(_app: App, window: FakeWindow, controller: FakeController) -> None:
        controls = controller.kwargs["window_controls"]
        controls.minimize()
        assert controls.is_maximized() is False
        controls.toggle_maximize()
        platform.maximized = True
        assert controls.is_maximized() is True
        controls.toggle_maximize()
        assert window.calls == ["minimize", "maximize", "restore"]
        assert ("is_maximized", HWND) in platform.calls

    run_app(platform, check)


def test_close_button_hides_to_tray_like_the_native_close() -> None:
    def check(app: App, window: FakeWindow, controller: FakeController) -> None:
        controls = controller.kwargs["window_controls"]
        controls.close()
        assert window.calls == ["hide"]
        assert app.tray.notices == [TRAY_NOTICE]  # aviso sólo la primera vez
        assert window.events.closing.fire() == [False]  # Alt+F4: también a la bandeja
        controls.close()
        assert window.calls == ["hide", "hide", "hide"]
        assert app.tray.notices == [TRAY_NOTICE]
        assert controller.shut is False
        app.quit()
        assert window.calls[-1] == "destroy" and window.events.closing.fire() == [True]

    app = run_app(FakePlatform(), check)
    assert app.controller.shut is True


@pytest.mark.parametrize(("maximized", "minimized", "expected"), [
    (True, False, ["show"]),  # oculta estando maximizada: vuelve maximizada
    (False, False, ["show"]),
    (False, True, ["show", "restore"]),  # minimizada: se restaura
])
def test_tray_show_keeps_the_maximized_state(maximized: bool, minimized: bool, expected: list[str]) -> None:
    platform = FakePlatform()

    def check(app: App, window: FakeWindow, controller: FakeController) -> None:
        if maximized:
            controller.kwargs["window_controls"].toggle_maximize()
            platform.maximized = True
        controller.kwargs["window_controls"].close()
        platform.minimized = minimized
        window.calls.clear()
        app.tray.kwargs["on_show"]()
        assert window.calls == expected

    run_app(platform, check)


def test_tray_show_without_window_handle_restores_as_before() -> None:
    class NoHandle(FakePlatform):
        def window_handle(self, _window: object) -> None:  # type: ignore[override]
            return None

    def check(app: App, window: FakeWindow, _controller: FakeController) -> None:
        app.tray.kwargs["on_show"]()
        assert window.calls == ["show", "restore"]

    run_app(NoHandle(), check)


def test_window_controls_before_the_window_exists_fail_clearly() -> None:
    app = App(controller_factory=FakeController, webview_module=FakeWebview(), platform=FakePlatform(),
              tray_factory=FakeTray, listener_factory=FakeListener)
    controls = WindowControls(app)
    with pytest.raises(RuntimeError, match="La ventana todavía no está lista."):
        controls.minimize()
    assert controls.is_maximized() is False and controls.native_drag() is False
