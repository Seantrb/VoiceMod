"""Tests de platform_win.py con un winreg y una versión de Windows falsos."""

from __future__ import annotations

import ctypes
import types
from ctypes import wintypes
from typing import Any

import pytest

from voicemod import platform_win
from voicemod.platform_win import (
    FRAME_STYLES,
    GWL_STYLE,
    GWLP_WNDPROC,
    HTCAPTION,
    WEBVIEW2_CLIENT_ID,
    WEBVIEW2_DOWNLOAD_URL,
    show_webview2_missing,
    translucent_supported,
    webview2_missing_message,
    webview2_version,
)

HKLM = 0x80000002
HKCU = 0x80000001
WOW_KEY = rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_ID}"
HKLM_KEY = rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_ID}"
HKCU_KEY = rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT_ID}"


def fake_winreg(values: dict[tuple[int, str], Any]) -> types.SimpleNamespace:
    """winreg falso: {(raíz, ruta): valor de 'pv'}; las claves ausentes lanzan OSError."""
    opened: list[tuple[int, str]] = []

    def open_key(root: int, path: str, _reserved: int = 0, _access: int = 0) -> tuple[int, str]:
        if (root, path) not in values:
            raise FileNotFoundError(path)
        opened.append((root, path))
        return (root, path)

    def query_value_ex(key: tuple[int, str], name: str) -> tuple[Any, int]:
        assert name == "pv"
        value = values[key]
        if value is None:
            raise FileNotFoundError(name)
        return value, 1

    return types.SimpleNamespace(
        HKEY_LOCAL_MACHINE=HKLM, HKEY_CURRENT_USER=HKCU, KEY_READ=0x20019,
        OpenKey=open_key, QueryValueEx=query_value_ex, CloseKey=lambda _k: None, opened=opened,
    )


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({(HKLM, WOW_KEY): "120.0.2210.91"}, "120.0.2210.91"),
        ({(HKLM, HKLM_KEY): "119.0.1.2"}, "119.0.1.2"),
        ({(HKCU, HKCU_KEY): "121.0.0.0"}, "121.0.0.0"),
        ({(HKLM, WOW_KEY): "0.0.0.0", (HKCU, HKCU_KEY): "121.0.0.0"}, "121.0.0.0"),
        ({(HKLM, WOW_KEY): "0.0.0.0"}, None),
        ({(HKLM, WOW_KEY): ""}, None),
        ({(HKLM, WOW_KEY): None}, None),
        ({}, None),
    ],
)
def test_webview2_version_checks_evergreen_keys(values: dict[tuple[int, str], Any], expected: str | None) -> None:
    assert webview2_version(fake_winreg(values)) == expected


def test_webview2_installed_uses_the_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform_win, "_winreg", lambda: fake_winreg({(HKCU, HKCU_KEY): "121.0.0.0"}))
    assert platform_win.webview2_installed() is True
    monkeypatch.setattr(platform_win, "_winreg", lambda: fake_winreg({}))
    assert platform_win.webview2_installed() is False
    monkeypatch.setattr(platform_win, "_winreg", lambda: None)  # no es Windows
    assert platform_win.webview2_installed() is False


def test_webview2_missing_message_has_official_link_and_is_cp1252() -> None:
    assert WEBVIEW2_DOWNLOAD_URL.startswith("https://developer.microsoft.com/")
    message = webview2_missing_message()
    assert WEBVIEW2_DOWNLOAD_URL in message and "WebView2" in message
    message.encode("cp1252")


@pytest.mark.parametrize(("answer", "opened"), [(platform_win.IDYES, True), (platform_win.IDNO, False)])
def test_show_webview2_missing_offers_the_download(answer: int, opened: bool) -> None:
    boxes: list[tuple[str, str, int]] = []
    urls: list[str] = []

    def box(text: str, title: str, flags: int) -> int:
        boxes.append((text, title, flags))
        return answer

    show_webview2_missing(message_box=box, open_url=urls.append)
    assert len(boxes) == 1 and WEBVIEW2_DOWNLOAD_URL in boxes[0][0]
    assert urls == ([WEBVIEW2_DOWNLOAD_URL] if opened else [])


@pytest.mark.parametrize(
    ("system", "build", "expected"),
    [("win32", 22000, True), ("win32", 26100, True), ("win32", 19045, False), ("linux", 30000, False)],
)
def test_translucent_supported_needs_windows_11(system: str, build: int, expected: bool) -> None:
    assert translucent_supported(system=system, build=build, styles_available=True) is expected


def test_translucent_not_supported_without_pywinstyles() -> None:
    assert translucent_supported(system="win32", build=22631, styles_available=False) is False


class FakeStyles:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def apply_style(self, hwnd: int, style: str) -> None:
        self.calls.append(("style", hwnd, style))

    def set_backdrop(self, hwnd: int, kind: int) -> None:
        self.calls.append(("backdrop", hwnd, kind))


def test_apply_translucent_sets_transparent_webview_and_mica() -> None:
    styles = FakeStyles()
    surfaces: list[bool] = []
    assert platform_win.apply_translucent(
        1234, True, styles=styles, set_transparent_surface=surfaces.append
    ) is True
    assert surfaces == [True]
    assert ("style", 1234, "mica") in styles.calls
    assert ("backdrop", 1234, platform_win.DWMSBT_MAINWINDOW) in styles.calls

    styles.calls.clear()
    assert platform_win.apply_translucent(1234, False, styles=styles, set_transparent_surface=surfaces.append)
    assert surfaces == [True, False]
    assert ("style", 1234, "normal") in styles.calls
    assert ("backdrop", 1234, platform_win.DWMSBT_NONE) in styles.calls


def test_apply_translucent_failure_is_reported_not_raised() -> None:
    def broken(_enabled: bool) -> None:
        raise RuntimeError("sin WebView2")

    assert platform_win.apply_translucent(1, True, styles=FakeStyles(), set_transparent_surface=broken) is False


class RaisingStyles(FakeStyles):
    def apply_style(self, hwnd: int, style: str) -> None:
        self.calls.append(("style", hwnd, style))
        if style == "mica":
            raise OSError("DWM no disponible")


def test_apply_translucent_failure_restores_opaque_surface_and_normal_style() -> None:
    styles = RaisingStyles()
    surfaces: list[bool] = []
    assert platform_win.apply_translucent(7, True, styles=styles, set_transparent_surface=surfaces.append) is False
    assert surfaces == [True, False]  # la ventana no queda negra/transparente
    assert styles.calls[-1] == ("style", 7, "normal")


def test_apply_translucent_rollback_errors_are_swallowed() -> None:
    def surface(enabled: bool) -> None:
        if not enabled:
            raise RuntimeError("sin Invoke")

    assert platform_win.apply_translucent(7, True, styles=RaisingStyles(), set_transparent_surface=surface) is False


# --- ventana sin marco: borde de tamaño, Snap y zonas de arrastre ----------------------------

BASE_STYLE = 0x16000000  # WS_VISIBLE | WS_CLIPCHILDREN | WS_CLIPSIBLINGS de un Form sin marco
FRAME = 7


class FakeUser32:
    """user32 falso: guarda estilos y responde como DefWindowProc a los mensajes que se prueban."""

    def __init__(self, zoomed: bool = False, fail_subclass: bool = False) -> None:
        self.style = BASE_STYLE
        self.zoomed = zoomed
        self.fail_subclass = fail_subclass
        self.wndproc = 0
        self.set_window_pos: list[tuple[Any, ...]] = []
        self.window_rect = (100, 100, 984, 701)
        self.default_hit = platform_win.HTCLIENT
        self.dpi = 96

    def GetWindowLongPtrW(self, _hwnd: int, index: int) -> int:  # noqa: N802 - API de Windows
        return self.style if index == GWL_STYLE else 0

    def SetWindowLongPtrW(self, _hwnd: int, index: int, value: int) -> int:  # noqa: N802
        if index == GWLP_WNDPROC:
            if self.fail_subclass:
                return 0
            old, self.wndproc = self.wndproc or 0x1111, value
            return old
        old, self.style = self.style, value
        return old

    def SetWindowPos(self, *args: Any) -> int:  # noqa: N802
        self.set_window_pos.append(args)
        _hwnd, _after, x, y, cx, cy, flags = args
        left, top, right, bottom = self.window_rect
        if not flags & platform_win.SWP_NOMOVE:
            left, top, right, bottom = x, y, x + right - left, y + bottom - top
        if not flags & platform_win.SWP_NOSIZE:
            right, bottom = left + cx, top + cy
        self.window_rect = (left, top, right, bottom)
        return 1

    def GetClientRect(self, _hwnd: int, rect_ref: Any) -> int:  # noqa: N802
        # Con marco de tamaño: bordes de FRAME px a los lados y abajo (arriba lo quita WM_NCCALCSIZE).
        left, top, right, bottom = self.window_rect
        sides, below = (2 * FRAME, FRAME) if self.style & platform_win.WS_THICKFRAME else (0, 0)
        rect = rect_ref._obj
        rect.left, rect.top, rect.right, rect.bottom = 0, 0, right - left - sides, bottom - top - below
        return 1

    def GetDpiForWindow(self, _hwnd: int) -> int:  # noqa: N802
        return self.dpi

    def IsZoomed(self, _hwnd: int) -> int:  # noqa: N802
        return int(self.zoomed)

    def IsIconic(self, _hwnd: int) -> int:  # noqa: N802
        return 0

    def GetWindowRect(self, _hwnd: int, rect_ref: Any) -> int:  # noqa: N802
        rect = rect_ref._obj
        rect.left, rect.top, rect.right, rect.bottom = self.window_rect
        return 1

    def MonitorFromWindow(self, _hwnd: int, _flags: int) -> int:  # noqa: N802
        return 1

    def GetMonitorInfoW(self, _monitor: int, info_ref: Any) -> int:  # noqa: N802
        info = info_ref._obj
        info.rcMonitor = wintypes.RECT(0, 0, 1920, 1200)
        info.rcWork = wintypes.RECT(0, 0, 1920, 1152)
        return 1

    def AdjustWindowRectEx(self, rect_ref: Any, *_args: Any) -> int:  # noqa: N802
        rect = rect_ref._obj
        rect.left, rect.top, rect.right, rect.bottom = -FRAME, -FRAME, FRAME, FRAME
        return 1

    def CallWindowProcW(self, _old: int, _hwnd: int, msg: int, _wparam: int, lparam: int) -> int:  # noqa: N802
        if msg == platform_win.WM_NCHITTEST:
            return self.default_hit
        if msg == platform_win.WM_NCCALCSIZE:
            params = ctypes.cast(lparam, ctypes.POINTER(platform_win._NCCALCSIZE_PARAMS)).contents
            rect = params.rgrc[0]
            rect.left += FRAME
            rect.top += FRAME
            rect.right -= FRAME
            rect.bottom -= FRAME
        return 0


@pytest.fixture(autouse=True)
def _no_leftover_subclasses() -> Any:
    platform_win._SUBCLASSES.clear()
    yield
    platform_win._SUBCLASSES.clear()


def _subclass(user32: FakeUser32, hwnd: int = 77) -> platform_win.FrameSubclass:
    assert platform_win.enable_frame_resize(hwnd, user32=user32) is True
    return platform_win._SUBCLASSES[hwnd]


def test_enable_frame_resize_adds_sizing_border_and_snap_styles() -> None:
    user32 = FakeUser32()
    _subclass(user32)
    assert user32.style == BASE_STYLE | FRAME_STYLES
    assert FRAME_STYLES & platform_win.WS_THICKFRAME and FRAME_STYLES & platform_win.WS_MAXIMIZEBOX
    assert user32.wndproc != 0
    first = user32.set_window_pos[0]
    assert first[-1] & platform_win.SWP_FRAMECHANGED and first[-1] & platform_win.SWP_NOSIZE
    # Una segunda llamada no vuelve a subclasificar.
    calls = len(user32.set_window_pos)
    assert platform_win.enable_frame_resize(77, user32=user32) is True
    assert len(user32.set_window_pos) == calls


def _client(user32: FakeUser32) -> tuple[int, int]:
    rect = wintypes.RECT()
    user32.GetClientRect(77, ctypes.byref(rect))
    return rect.right, rect.bottom


def test_frame_resize_keeps_the_visible_size_of_the_window() -> None:
    # El borde de tamaño es invisible: el área visible (cliente) no debe achicarse al añadirlo.
    user32 = FakeUser32()
    _subclass(user32)
    assert _client(user32) == (884, 601)
    assert user32.window_rect[:2] == (100, 100)


@pytest.mark.parametrize(("dpi", "expected"), [(96, (900, 640)), (144, (1350, 960))])
def test_frame_resize_sets_the_requested_visible_size(dpi: int, expected: tuple[int, int]) -> None:
    user32 = FakeUser32()
    user32.dpi = dpi
    assert platform_win.enable_frame_resize(77, client_size=(900, 640), user32=user32) is True
    assert _client(user32) == expected
    assert user32.window_rect[:2] == (100, 100)


def test_enable_frame_resize_failure_leaves_the_window_untouched() -> None:
    user32 = FakeUser32(fail_subclass=True)
    assert platform_win.enable_frame_resize(77, user32=user32) is False
    assert user32.style == BASE_STYLE and user32.set_window_pos == []
    assert platform_win._SUBCLASSES == {}


@pytest.mark.parametrize(("x", "y", "maximized", "expected"), [
    (500, 100, False, platform_win.HTTOP),
    (500, 105, False, platform_win.HTTOP),
    (500, 106, False, platform_win.HTCAPTION),
    (101, 101, False, platform_win.HTTOPLEFT),
    (980, 101, False, platform_win.HTTOPRIGHT),
    (500, 100, True, platform_win.HTCAPTION),
    (500, 140, False, platform_win.HTCAPTION),
])
def test_top_hit_test(x: int, y: int, maximized: bool, expected: int) -> None:
    assert platform_win.top_hit_test(x, y, (100, 100, 984, 701), maximized) == expected


def _lparam_point(x: int, y: int) -> int:
    return (y & 0xFFFF) << 16 | (x & 0xFFFF)


def test_drag_region_hits_become_caption_and_borders_pass_through() -> None:
    user32 = FakeUser32()
    sub = _subclass(user32)
    assert sub._wndproc(77, platform_win.WM_NCHITTEST, 0, _lparam_point(400, 130)) == HTCAPTION
    assert sub._wndproc(77, platform_win.WM_NCHITTEST, 0, _lparam_point(400, 101)) == platform_win.HTTOP
    user32.default_hit = 11  # HTRIGHT: borde de tamaño nativo
    assert sub._wndproc(77, platform_win.WM_NCHITTEST, 0, _lparam_point(983, 300)) == 11


def _calc(sub: platform_win.FrameSubclass) -> tuple[int, int, int, int]:
    params = platform_win._NCCALCSIZE_PARAMS()
    params.rgrc[0] = wintypes.RECT(100, 100, 984, 701)
    sub._wndproc(77, platform_win.WM_NCCALCSIZE, 1, ctypes.addressof(params))
    rect = params.rgrc[0]
    return rect.left, rect.top, rect.right, rect.bottom


def test_nccalcsize_hides_the_native_top_border_only_when_not_maximized() -> None:
    user32 = FakeUser32()
    sub = _subclass(user32)
    assert _calc(sub) == (107, 100, 977, 694)  # arriba sin franja nativa
    user32.zoomed = True
    assert _calc(sub) == (107, 107, 977, 694)  # maximizada: se recorta lo que sobresale


def test_maximize_fits_the_work_area_not_the_whole_screen() -> None:
    sub = _subclass(FakeUser32())
    mmi = platform_win._MINMAXINFO()
    sub._wndproc(77, platform_win.WM_GETMINMAXINFO, 0, ctypes.addressof(mmi))
    assert (mmi.ptMaxPosition.x, mmi.ptMaxPosition.y) == (-FRAME, -FRAME)
    assert (mmi.ptMaxSize.x, mmi.ptMaxSize.y) == (1920 + 2 * FRAME, 1152 + 2 * FRAME)


def _pos_changing(sub: platform_win.FrameSubclass, cx: int, cy: int, flags: int) -> tuple[int, int]:
    pos = platform_win._WINDOWPOS(None, None, 0, 0, cx, cy, flags)
    sub._wndproc(77, platform_win.WM_WINDOWPOSCHANGING, 0, ctypes.addressof(pos))
    return pos.cx, pos.cy


def test_restore_keeps_the_window_size_instead_of_shrinking() -> None:
    user32 = FakeUser32()
    sub = _subclass(user32)
    user32.window_rect = (100, 100, 984, 701)  # 884 x 601 restaurada por Windows
    sub._wndproc(77, platform_win.WM_SIZE, 2, _lparam_point(1920, 1152))  # maximizada
    sub._wndproc(77, platform_win.WM_SIZE, platform_win.SIZE_RESTORED, _lparam_point(870, 594))
    nosize = platform_win.SWP_NOSIZE | platform_win.SWP_NOMOVE
    assert _pos_changing(sub, 0, 0, nosize) == (0, 0)
    # WinForms pide ventana = tamaño cliente: se corrige al tamaño restaurado.
    assert _pos_changing(sub, 870, 594, 0x16) == (884, 601)
    # Sólo el primer pedido tras restaurar; un redimensionado posterior no se toca.
    assert _pos_changing(sub, 870, 594, 0x16) == (870, 594)


def test_resize_while_restored_is_not_altered() -> None:
    sub = _subclass(FakeUser32())
    sub._wndproc(77, platform_win.WM_SIZE, platform_win.SIZE_RESTORED, _lparam_point(870, 594))
    assert _pos_changing(sub, 870, 594, 0x16) == (870, 594)


def test_window_is_minimized() -> None:
    class Iconic(FakeUser32):
        def IsIconic(self, _hwnd: int) -> int:  # noqa: N802
            return 1

    class Broken(FakeUser32):
        def IsIconic(self, _hwnd: int) -> int:  # noqa: N802
            raise OSError("ventana destruida")

    assert platform_win.window_is_minimized(None) is False
    assert platform_win.window_is_minimized(5, user32=Iconic()) is True
    assert platform_win.window_is_minimized(5, user32=FakeUser32()) is False
    assert platform_win.window_is_minimized(5, user32=Broken()) is False


def test_window_is_maximized() -> None:
    assert platform_win.window_is_maximized(None) is False
    assert platform_win.window_is_maximized(5, user32=FakeUser32(zoomed=True)) is True
    assert platform_win.window_is_maximized(5, user32=FakeUser32()) is False

    class Broken(FakeUser32):
        def IsZoomed(self, _hwnd: int) -> int:  # noqa: N802
            raise OSError("ventana destruida")

    assert platform_win.window_is_maximized(5, user32=Broken()) is False


class _FakeWebView2Event:
    def __init__(self) -> None:
        self.handlers: list[Any] = []

    def __iadd__(self, handler: Any) -> _FakeWebView2Event:
        self.handlers.append(handler)
        return self


def _webview_window(settings: Any) -> types.SimpleNamespace:
    control = types.SimpleNamespace(CoreWebView2InitializationCompleted=_FakeWebView2Event(),
                                    CoreWebView2=types.SimpleNamespace(Settings=settings))
    return types.SimpleNamespace(native=types.SimpleNamespace(browser=types.SimpleNamespace(webview=control)))


def test_enable_drag_regions_turns_on_webview2_non_client_regions() -> None:
    settings = types.SimpleNamespace(IsNonClientRegionSupportEnabled=False)
    window = _webview_window(settings)
    results: list[bool] = []
    assert platform_win.enable_drag_regions(window, on_result=results.append) is True
    control = window.native.browser.webview
    (handler,) = control.CoreWebView2InitializationCompleted.handlers
    handler(control, types.SimpleNamespace(IsSuccess=True))
    assert settings.IsNonClientRegionSupportEnabled is True and results == [True]


def test_enable_drag_regions_reports_old_runtimes() -> None:
    class OldSettings:
        def __setattr__(self, name: str, value: Any) -> None:
            raise AttributeError(name)

    window = _webview_window(OldSettings())
    results: list[bool] = []
    assert platform_win.enable_drag_regions(window, on_result=results.append) is True
    control = window.native.browser.webview
    control.CoreWebView2InitializationCompleted.handlers[0](control, types.SimpleNamespace(IsSuccess=True))
    assert results == [False]
    control.CoreWebView2InitializationCompleted.handlers[0](control, types.SimpleNamespace(IsSuccess=False))
    assert results == [False, False]


def test_enable_drag_regions_without_webview2_control() -> None:
    results: list[bool] = []
    assert platform_win.enable_drag_regions(types.SimpleNamespace(native=None), on_result=results.append) is False
    assert results == [False]
