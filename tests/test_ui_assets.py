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


# --- Diseño por ancho de ventana: Celular (< 640), Tablet (640-1099) y Pantalla máxima (>= 1100) -----

NARROW_QUERY = "(max-width:639.98px)"
WIDE_QUERY = "(min-width:1100px)"


def _css_rules(css: str) -> list[tuple[str, str, str]]:
    """(media, selector, declaraciones) de cada regla; media es '' fuera de @media."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules: list[tuple[str, str, str]] = []
    stack: list[str] = []
    for match in re.finditer(r"([^{}]*)([{}])", css):
        head, brace = match.group(1).strip(), match.group(2)
        if brace == "{":
            stack.append(head)
        elif stack:
            selector = stack.pop()
            if not selector.startswith("@"):
                media = " ".join(s for s in stack if s.startswith("@"))
                rules.append((media, selector, head))
    return rules


def test_breakpoints_are_driven_by_window_width() -> None:
    css = _css().replace(" ", "")
    assert "@media(min-width:640px)" in css, "falta el punto de quiebre Tablet"
    assert "@media" + WIDE_QUERY in css, "falta el punto de quiebre Pantalla máxima"
    # El JS de las pestañas usa la misma consulta que el CSS del modo Celular.
    assert NARROW_QUERY in _js_sources().replace(" ", "")


def test_main_layout_is_not_capped_centered_or_scaled() -> None:
    """En ventanas grandes el contenido abarca toda la ventana: sin tope de ancho ni escala."""
    for media, selector, decls in _css_rules(_css()):
        if not re.search(r"(^|[\s,>])\.(layout|body|app)\b", selector):
            continue
        compact = decls.replace(" ", "")
        assert "zoom:" not in compact, f"{media} {selector}: zoom"
        assert not re.search(r"(^|;)transform:(?!none)", compact), f"{media} {selector}: transform"
        assert "scale" not in compact, f"{media} {selector}: scale"
        assert not re.search(r"(^|;)max-width:(?!none|100%)", compact), f"{media} {selector}: max-width"
        assert "margin:0auto" not in compact, f"{media} {selector}: centrado"
    css = _css().replace(" ", "")
    assert "zoom:" not in css


def test_ajustes_card_fills_the_window_height_on_wide() -> None:
    wide = [(sel, d.replace(" ", "")) for media, sel, d in _css_rules(_css())
            if WIDE_QUERY in media.replace(" ", "")]
    assert any("#paramsCard" in sel and "flex:1" in d for sel, d in wide), "Ajustes no se estira en ancho"
    assert any("#params" in sel and "grid-template-columns:minmax(0,1fr)" in d for sel, d in wide)


class _TabCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.by_role: dict[str, list[dict[str, str | None]]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = dict(attrs)
        role = data.get("role")
        if role:
            self.by_role.setdefault(role, []).append(data)


def test_narrow_tabs_have_accessible_markup() -> None:
    tabs = _TabCollector()
    tabs.feed(INDEX.read_text(encoding="utf-8"))
    assert len(tabs.by_role.get("tablist", [])) == 1
    tab_list = tabs.by_role.get("tab", [])
    panels = {p.get("id"): p for p in tabs.by_role.get("tabpanel", [])}
    assert len(tab_list) == 2 and len(panels) == 2
    labels = {t.get("id") for t in tab_list}
    assert sum(t.get("aria-selected") == "true" for t in tab_list) == 1
    for tab in tab_list:
        assert tab.get("aria-controls") in panels, tab
        assert tab.get("tabindex") == ("0" if tab.get("aria-selected") == "true" else "-1")
        assert panels[tab.get("aria-controls")].get("aria-labelledby") in labels
    page = INDEX.read_text(encoding="utf-8")
    assert ">Efectos y Ajustes<" in page and ">Dispositivos<" in page
    js = _js_sources()
    for key in ("ArrowLeft", "ArrowRight", "Home", "End", "aria-selected"):
        assert key in js, key


# --- Barra de título propia (ventana sin marco) -----------------------------------------------


class _AttrCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.parents: dict[str, list[str]] = {}
        self._stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = dict(attrs)
        element_id = data.get("id")
        if element_id:
            self.by_id[element_id] = (tag, data)
            self.parents[element_id] = list(self._stack)
        if tag not in ("br", "img", "input", "meta", "link", "path", "rect", "wbr", "source"):
            self._stack.append(element_id or f"{tag}.{data.get('class') or ''}")

    def handle_endtag(self, tag: str) -> None:
        if self._stack and tag not in ("path", "rect"):
            self._stack.pop()


def _page() -> _AttrCollector:
    collector = _AttrCollector()
    collector.feed(INDEX.read_text(encoding="utf-8"))
    return collector


def test_title_bar_has_accessible_window_buttons() -> None:
    page = _page()
    expected = {"winMin": "Minimizar", "winMax": "Maximizar", "winClose": "Cerrar"}
    for element_id, label in expected.items():
        tag, attrs = page.by_id[element_id]
        assert tag == "button" and attrs.get("type") == "button", element_id
        assert attrs.get("aria-label") == label, element_id
        assert attrs.get("title"), element_id
        assert any("toolbar" in parent for parent in page.parents[element_id]), f"{element_id} fuera de la barra"
    html = INDEX.read_text(encoding="utf-8")
    assert 'role="group" aria-label="Controles de la ventana"' in html
    # Orden de Windows: Minimizar, Maximizar/Restaurar, Cerrar (también para el tabulador).
    assert html.index('id="winMin"') < html.index('id="winMax"') < html.index('id="winClose"')
    assert html.index('id="run"') < html.index('id="winMin"')


def test_title_is_a_drag_region_and_controls_are_not() -> None:
    page = _page()
    assert "drag" in (page.by_id["appTitle"][1].get("class") or "").split()
    rules = [(media, sel.replace(" ", ""), d.replace(" ", "")) for media, sel, d in _css_rules(_css())]
    assert any(sel == ".drag" and "app-region:drag" in d and "-webkit-app-region:drag" in d for _m, sel, d in rules)
    no_drag = [sel for _m, sel, d in rules if "app-region:no-drag" in d]
    assert any(".toolbarbutton" in sel for sel in no_drag), "los botones de la barra deben recibir clics"
    assert any("modal-open" in sel for sel in no_drag), "con la hoja de atajos abierta no se arrastra"
    js = _js_sources()
    assert "modal-open" in js
    # Sin zonas nativas (WebView2 antiguo): arrastre por JS de pywebview y doble clic propio.
    assert "pywebview-drag-region" in js and "dblclick" in js and "native_drag" in js


def test_window_buttons_never_wrap_and_close_turns_red() -> None:
    rules = [(media, sel.replace(" ", ""), d.replace(" ", "")) for media, sel, d in _css_rules(_css())]
    winctl = next(d for m, sel, d in rules if sel == ".winctl" and not m)
    assert "flex:none" in winctl and "white-space:nowrap" in winctl
    winbtn = next(d for m, sel, d in rules if sel == ".winbtn" and not m)
    assert "flex:none" in winbtn and re.search(r"(^|;)width:\d+px", winbtn)
    close_hover = next(d for m, sel, d in rules if ".winbtn.close:hover" in sel)
    assert "background:#c42b1c" in close_hover and "color:#fff" in close_hover
    assert any(".winbtn.close:focus-visible" in sel for _m, sel, _d in rules)
    # Icono Maximizar/Restaurar según el estado y etiqueta accesible que cambia con él.
    assert any("is-maximized" in sel and ".ico-restore" in sel for _m, sel, _d in rules)
    js = _js_sources()
    assert '"Restaurar"' in js and '"Maximizar"' in js and "is-maximized" in js


def test_window_buttons_stay_on_the_first_toolbar_row_at_every_breakpoint() -> None:
    areas = [(media.replace(" ", ""), d) for media, sel, d in _css_rules(_css())
             if sel.strip() == ".toolbar" and "grid-template-areas" in d]
    medias = {media for media, _d in areas}
    assert {"", "@media(min-width:640px)", "@media" + WIDE_QUERY} <= medias, medias
    for media, decls in areas:
        rows = re.findall(r'"([^"]+)"', decls.split("grid-template-areas:", 1)[1])
        assert rows and rows[0].split()[-1] == "win", f"{media or 'Celular'}: {rows}"
        assert all("win" not in row.split() for row in rows[1:]), f"{media}: botones en otra fila"
    sticky = next(d for m, sel, d in _css_rules(_css()) if sel.strip() == ".toolbar" and not m)
    assert "position:sticky" in sticky.replace(" ", ""), "la barra de título debe quedar visible al desplazar"


def test_status_is_not_squeezed_by_a_single_row_title_bar_below_wide() -> None:
    # En una sola fila (marca, estado, medidores, Atajos, Detener y botones de ventana) el estado sólo
    # tiene sitio desde Pantalla máxima; con menos ancho (p. ej. 900 px) la barra usa dos filas.
    for media, sel, decls in _css_rules(_css()):
        if sel.strip() != ".toolbar" or "grid-template-areas" not in decls:
            continue
        rows = re.findall(r'"([^"]+)"', decls.split("grid-template-areas:", 1)[1])
        single_row = any({"status", "actions"} <= set(row.split()) for row in rows)
        if single_row:
            assert media.replace(" ", "") == "@media" + WIDE_QUERY, f"una sola fila en {media or 'Celular'}"
