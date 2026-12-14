"""Comprobaciones estáticas de la interfaz web (src/voicemod/ui), sin navegador.

- La página existe, se empaqueta (package-data) y sólo carga recursos locales relativos.
- No hay URLs externas salvo enlaces de ayuda de Microsoft / VB-Cable.
- Cada método que el JS llama en `pywebview.api` existe en `Controller` y está expuesto a JS,
  y la página usa toda la API de la ventana.
"""

from __future__ import annotations

import fnmatch
import json
import re
import shutil
import subprocess
import tomllib
from html.parser import HTMLParser
from pathlib import Path

import pytest

from voicemod.controller import Controller

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "src" / "voicemod" / "ui"
INDEX = UI_DIR / "index.html"
TEXT_SUFFIXES = {".html", ".css", ".js"}
ALLOWED_URL_HOSTS = ("vb-audio.com", "www.vb-audio.com", "microsoft.com", "go.microsoft.com",
                     "developer.microsoft.com", "support.microsoft.com")
URL_RE = re.compile(r"https?://[^\s\"'<>)`]+", re.IGNORECASE)
API_CALL_RE = re.compile(r"pywebview\s*\.\s*api\s*\.\s*([A-Za-z_]\w*)\s*\(")


def _ui_files() -> list[Path]:
    return sorted(p for p in UI_DIR.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def _text_files() -> list[Path]:
    return [p for p in _ui_files() if p.suffix in TEXT_SUFFIXES]


def _js_sources() -> str:
    """Todo el JS de la interfaz: archivos .js y bloques <script> en línea."""
    parts = [p.read_text(encoding="utf-8") for p in _ui_files() if p.suffix == ".js"]
    for page in (p for p in _ui_files() if p.suffix == ".html"):
        parts += re.findall(r"<script\b[^>]*>(.*?)</script>", page.read_text(encoding="utf-8"), re.S | re.I)
    return "\n".join(parts)


def _js_exposed_methods() -> set[str]:
    """Métodos públicos de Controller que pywebview expone (no marcados con @python_only)."""
    return {
        name for name, value in vars(Controller).items()
        if callable(value) and not name.startswith("_") and getattr(value, "_serializable", True) is not False
    }


class _RefCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.refs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if value is None:
                continue
            if name in ("src", "srcset") or (name == "href" and tag in ("link", "script", "img")):
                self.refs.append(value)


def test_index_exists() -> None:
    assert INDEX.is_file()


def test_all_ui_files_are_package_data() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = data["tool"]["setuptools"]["package-data"]["voicemod"]
    package_dir = UI_DIR.parent
    for path in _ui_files():
        rel = path.relative_to(package_dir).as_posix()
        assert any(fnmatch.fnmatchcase(rel, pat) and rel.count("/") == pat.count("/") for pat in patterns), (
            f"{rel} no queda cubierto por package-data {patterns}"
        )


def test_page_loads_only_relative_local_assets() -> None:
    collector = _RefCollector()
    collector.feed(INDEX.read_text(encoding="utf-8"))
    assert collector.refs, "index.html debería cargar app.css/app.js"
    for ref in collector.refs:
        assert not re.match(r"^[a-z][a-z0-9+.-]*:", ref, re.I), f"Recurso no local: {ref}"
        assert not ref.startswith(("/", "\\")), f"Recurso no relativo: {ref}"
        assert (UI_DIR / ref.split("?")[0].split("#")[0]).is_file(), f"No existe: {ref}"
    for css in (p for p in _ui_files() if p.suffix == ".css"):
        for ref in re.findall(r"url\(\s*['\"]?([^'\")]+)", css.read_text(encoding="utf-8")):
            assert ref.startswith("data:") or (css.parent / ref).is_file(), f"{css.name}: url({ref})"
        assert "@import" not in css.read_text(encoding="utf-8")


def test_no_external_urls_except_help_links() -> None:
    for path in _text_files():
        for url in URL_RE.findall(path.read_text(encoding="utf-8")):
            host = url.split("://", 1)[1].split("/", 1)[0].lower()
            assert host in ALLOWED_URL_HOSTS, f"{path.name}: URL externa no permitida {url}"


def test_js_calls_only_exposed_controller_methods() -> None:
    js = _js_sources()
    called = set(API_CALL_RE.findall(js))
    assert called, "la página no llama a window.pywebview.api"
    exposed = _js_exposed_methods()
    assert called <= exposed, f"Métodos inexistentes o no expuestos: {sorted(called - exposed)}"
    # Sin accesos dinámicos que esta comprobación no pueda ver.
    assert not re.search(r"pywebview\s*\.\s*api\s*\[", js)


def test_page_uses_the_whole_window_api() -> None:
    called = set(API_CALL_RE.findall(_js_sources()))
    assert _js_exposed_methods() <= called, f"La página no usa: {sorted(_js_exposed_methods() - called)}"


def test_page_waits_for_pywebview_and_has_no_mockup_leftovers() -> None:
    page = INDEX.read_text(encoding="utf-8")
    js = _js_sources()
    assert "pywebviewready" in js
    assert 'lang="es"' in page
    for leftover in ("Maqueta", "Interfaz en construcción", "Marcador provisional"):
        assert leftover not in page and leftover not in js
    css = "\n".join(p.read_text(encoding="utf-8") for p in _ui_files() if p.suffix in (".css", ".html"))
    assert "prefers-reduced-motion" in css
    assert ":focus-visible" in css


# --- Ajustes de diseño (feedback de la ventana real) -------------------------------------------

DEVICES_JS = UI_DIR / "devices.js"
LONG_MIC = "Microphone Array (Intel® Smart Sound Technology for Digital Microphones)"
CABLE = "CABLE Input (VB-Audio Virtual Cable)"
CABLE16 = "CABLE In 16ch (VB-Audio Virtual Cable)"
AIRPODS = "Headset (AirPods Pro de Jose - Find My)"


def _css() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in _ui_files() if p.suffix == ".css")


def _monitor_choices(devices: dict) -> dict:
    """Ejecuta monitorChoices() de ui/devices.js con Node (se omite si Node no está instalado)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js no está instalado")
    script = (
        "const m = require(process.argv[1]);"
        "process.stdout.write(JSON.stringify(m.monitorChoices(JSON.parse(process.argv[2]))));"
    )
    done = subprocess.run([node, "-e", script, str(DEVICES_JS), json.dumps(devices)],
                          capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_devices_js_is_loaded_before_app_js() -> None:
    page = INDEX.read_text(encoding="utf-8")
    assert DEVICES_JS.is_file()
    assert page.index('src="devices.js"') < page.index('src="app.js"')


def test_monitor_list_excludes_virtual_cables_and_selected_output() -> None:
    outputs = [CABLE, CABLE16, "Voicemeeter Input (VB-Audio Voicemeeter VAIO)", AIRPODS, "Altavoces (Realtek(R) Audio)",
               "Mezcla vb-audio point"]
    result = _monitor_choices({"outputs": outputs, "output": "Altavoces (Realtek(R) Audio)", "monitor": AIRPODS})
    assert result == {"names": [AIRPODS], "selected": AIRPODS}


def test_saved_virtual_monitor_is_cleared() -> None:
    result = _monitor_choices({"outputs": [CABLE, CABLE16, AIRPODS], "output": CABLE, "monitor": CABLE16})
    assert result == {"names": [AIRPODS], "selected": None}


def test_monitor_list_prefers_controller_monitors_when_present() -> None:
    result = _monitor_choices({"outputs": [CABLE, AIRPODS], "monitors": [AIRPODS], "output": CABLE, "monitor": AIRPODS})
    assert result == {"names": [AIRPODS], "selected": AIRPODS}
    # Aun con la lista del controlador, una selección guardada que no está en ella no se muestra.
    result = _monitor_choices({"outputs": [CABLE, AIRPODS], "monitors": [AIRPODS], "output": CABLE, "monitor": CABLE})
    assert result == {"names": [AIRPODS], "selected": None}


def test_scrollbars_are_styled_not_native() -> None:
    css = _css()
    # scrollbar-width/-color hacen que Chromium ignore ::-webkit-scrollbar y dibuje barras nativas.
    assert "scrollbar-width" not in css and "scrollbar-color" not in css
    assert "::-webkit-scrollbar" in css and "::-webkit-scrollbar-thumb" in css
    assert re.search(r"overflow-x\s*:\s*hidden", css)


def test_selects_and_status_truncate_instead_of_overflowing() -> None:
    css = _css()
    select_rule = re.search(r"(?m)^select\{([^}]*)\}", css)
    assert select_rule, "falta la regla select{...}"
    for decl in ("min-width:0", "width:100%", "text-overflow:ellipsis"):
        assert decl in select_rule.group(1), decl
    assert re.search(r"\.status \.status-text\{[^}]*text-overflow:ellipsis", css)
    js = _js_sources()
    assert ".title =" in js   # nombre completo en el tooltip (selects y estado)


def test_responsive_layout_for_small_windows() -> None:
    css = _css()
    assert re.search(r"@media[^{]*max-width:\s*759px", css)
    assert re.search(r"@media[^{]*max-height:\s*599px", css)
