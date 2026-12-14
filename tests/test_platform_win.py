"""Tests de platform_win.py con un winreg y una versión de Windows falsos."""

from __future__ import annotations

import types
from typing import Any

import pytest

from voicemod import platform_win
from voicemod.platform_win import (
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
