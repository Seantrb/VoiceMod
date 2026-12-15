// VoiceMod: lógica de la ventana. Todos los datos vienen de window.pywebview.api (controller.py):
// - get_state() ~4 veces por segundo y get_levels() ~10 veces por segundo (sin pushes de Python).
// - Los métodos que cambian algo devuelven {ok, error}; si ok es false se muestra el error un momento.
// - Nunca se bloquea la interfaz: cada llamada es una promesa y los sondeos no se solapan.
// - La ventana no tiene marco nativo: la barra superior hace de barra de título (minimizar,
//   maximizar/restaurar y cerrar a la bandeja van por la API; el arrastre lo hace WebView2).
"use strict";

const STATE_MS = 250;
const LEVELS_MS = 100;
const EDIT_HOLD_MS = 900;      // tras mover un slider, no se pisa su valor con el del sondeo
const TOAST_MS = 5000;
const METER_FLOOR_DB = -60;    // el medidor va de -60 dBFS (vacío) a 0 dBFS (lleno)
const SILENCE_DB = -120;

// Texto de apoyo de cada preset (sólo presentación; los datos vienen de get_state().presets).
const PRESET_DESC = {
  grave: "Voz más profunda", aguda: "Voz más alta", robot: "Modulador metálico", radio: "Banda estrecha",
  eco: "Retardo + reverb", demonio: "Grave y saturada", ardilla: "Muy aguda", femenina: "Tono + formantes",
};
const PARAM_HINTS = {
  "femenina.formantes": "Sube si suena a \"hombre agudo\"; baja si suena a ardilla.",
  "femenina.aire": "Respiración suave en los agudos.",
};
const ERROR_TITLES = {
  vbcable_missing: "No se encontró VB-Cable.",
  mic_missing: "No se encontró el micrófono.",
  device_lost: "Se cortó el audio.",
  monitor_failed: "No se pudo abrir el monitoreo.",
  audio_open_failed: "No se pudo abrir el audio.",
  devices_query_failed: "No se pudieron leer los dispositivos.",
};

const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];

let S = null;                  // último estado recibido de get_state()
let presetsSig = "";
let paramsSig = "";
let hotkeysSig = "";
let capture = null;            // acción cuyo atajo se está grabando
let escCancelsCapture = false;
const editing = {};            // nombre del parámetro -> momento del último cambio local
const paramSend = {};          // nombre -> {inflight, pending}
const selectSig = {};

// ---------- utilidades ----------

function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of [].concat(children)) node.append(c);
  return node;
}

function announce(message) {
  const live = $("#live");
  live.textContent = "";
  setTimeout(() => { live.textContent = message; }, 30);
}

let toastTimer = null;
function toast(message) {
  const t = $("#toast");
  t.textContent = message;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, TOAST_MS);
}

// Ejecuta una acción de la API. Devuelve el {ok, error} recibido (o uno de fallo si la llamada falló).
// Con quiet: true no muestra el aviso (quien llama muestra el error en su sitio).
async function call(action, { quiet = false } = {}) {
  let result;
  try {
    result = await action();
    if (!result || typeof result !== "object") result = { ok: true, error: null };
  } catch (err) {
    result = { ok: false, error: "No se pudo comunicar con la app: " + (err && err.message ? err.message : err) };
  }
  if (!result.ok && !quiet) {
    toast(result.error || "No se pudo completar la acción.");
    announce(result.error || "No se pudo completar la acción.");
  }
  refreshSoon();
  return result;
}

function presetBySlug(slug) {
  return S ? S.presets.find((p) => p.slug === slug) : null;
}

function decimals(step) {
  const s = String(step);
  return s.includes(".") ? s.split(".")[1].length : 0;
}

// Formato visible de un parámetro: 0..1 sin unidad se muestra en %, semitonos con signo.
function fmt(q, v) {
  if (!q.unit && q.max <= 1) return Math.round(v * 100) + " %";
  const text = Number(v).toFixed(decimals(q.step));
  const sign = q.unit === "st" && v > 0 ? "+" : "";
  return sign + text + (q.unit ? " " + q.unit : "");
}

// ---------- sondeo ----------

let stateBusy = false;
let stateAgain = false;
async function pollState() {
  if (stateBusy) { stateAgain = true; return; }
  stateBusy = true;
  try {
    const state = await window.pywebview.api.get_state();
    if (state) { S = state; render(); }
  } catch (err) {
    console.warn("get_state falló", err);
  } finally {
    stateBusy = false;
    if (stateAgain) { stateAgain = false; pollState(); }
  }
}

function refreshSoon() { pollState(); }

let levelsBusy = false;
async function pollLevels() {
  if (levelsBusy || document.hidden) return;
  levelsBusy = true;
  try {
    const levels = await window.pywebview.api.get_levels();
    if (levels) {
      setMeter("meterIn", levels.input_db);
      setMeter("meterOut", levels.output_db);
    }
  } catch (err) {
    console.warn("get_levels falló", err);
  } finally {
    levelsBusy = false;
  }
}

function setMeter(id, db) {
  const meter = document.getElementById(id);
  const silent = typeof db !== "number" || db <= SILENCE_DB;
  const pct = silent ? 0 : Math.max(0, Math.min(100, ((db - METER_FLOOR_DB) / -METER_FLOOR_DB) * 100));
  const label = silent ? "—" : Math.round(db) + " dB";
  meter.setAttribute("aria-valuenow", String(Math.round(pct)));
  meter.setAttribute("aria-valuetext", silent ? "Sin señal" : label);
  meter.querySelector(".fill").style.setProperty("--v", pct + "%");
  meter.classList.toggle("hot", !silent && db > -3);
  document.getElementById(id + "Db").textContent = label;
}

// ---------- render ----------

function render() {
  if (!S) return;
  renderStatus();
  renderBanner();
  renderDevices();
  renderPresets();
  renderParams();
  renderBypass();
  renderHotkeys();
  renderWindow();
  const translucent = Boolean(S.translucent_supported && S.settings && S.settings.translucent);
  document.documentElement.classList.toggle("translucent", translucent);
  $("#translucentRow").hidden = !S.translucent_supported;
  $("#translucent").setAttribute("aria-checked", String(translucent));
  $("#block").textContent = S.settings ? String(S.settings.blocksize) : "—";
}

function renderStatus() {
  const chip = $("#status");
  let cls = "off";
  if (S.error) cls = "err";
  else if (S.running) cls = S.bypass ? "bp" : "on";
  let text = S.status || (S.running ? "Activo" : "Detenido");
  if (S.running && typeof S.latency_ms === "number") text += " · ~" + Math.round(S.latency_ms) + " ms";
  chip.className = "status " + cls;
  const t = chip.querySelector(".status-text");
  if (t.textContent !== text) { t.textContent = text; chip.title = text; }
  const run = $("#run");
  if (!run.dataset.busy) run.disabled = false;
  run.textContent = S.running ? "Detener" : "Iniciar";
  run.className = "btn " + (S.running ? "danger" : "primary");
}

// Botón Maximizar/Restaurar según el estado real de la ventana (también cambia por doble clic, Win+flechas
// o Snap). Si WebView2 no tiene zonas de arrastre nativas, la marca usa el arrastre por JS de pywebview.
function renderWindow() {
  const w = S.window || {};
  const maximized = Boolean(w.maximized);
  document.documentElement.classList.toggle("is-maximized", maximized);
  const button = $("#winMax");
  const label = maximized ? "Restaurar" : "Maximizar";
  if (button.getAttribute("aria-label") !== label) {
    button.setAttribute("aria-label", label);
    button.title = label;
  }
  $("#appTitle").classList.toggle("pywebview-drag-region", w.native_drag === false);
}

function renderBanner() {
  const banner = $("#banner");
  banner.hidden = !S.error;
  if (!S.error) return;
  $("#bannerTitle").textContent = ERROR_TITLES[S.error.code] || "Problema de audio.";
  $("#bannerMsg").textContent = S.error.message;
}

function fillSelect(select, names, selected, emptyText, placeholder = "Elige un dispositivo…") {
  // No se reconstruye mientras el usuario lo está usando (se cerraría la lista).
  if (document.activeElement === select || select.disabled) return;
  const sig = JSON.stringify([names, selected]);
  if (selectSig[select.id] === sig) return;
  selectSig[select.id] = sig;
  select.replaceChildren();
  for (const name of names) select.append(el("option", { value: name, text: name }));
  if (selected && !names.includes(selected)) {
    select.append(el("option", { value: selected, text: selected + " (no encontrado)" }));
  }
  if (!selected) {
    // Sin selección (p. ej. monitor aún no elegido): una opción guía que no se puede elegir.
    select.prepend(el("option", { value: "", text: names.length ? placeholder : emptyText, disabled: "" }));
  }
  select.value = selected || "";
  // Los nombres largos se recortan con "…": el nombre completo queda en el tooltip.
  select.title = selected || "";
}

function renderDevices() {
  const d = S.devices;
  const code = S.error ? S.error.code : null;
  fillSelect($("#inDev"), d.inputs, d.input, "No hay micrófonos");
  fillSelect($("#outDev"), d.outputs, d.output, "No hay salidas");
  // Monitor: sin cables virtuales ni la salida de Discord (devices.js).
  const monitors = monitorChoices(d);
  fillSelect($("#monDev"), monitors.names, monitors.selected, "No hay audífonos disponibles", "Elige dónde escucharte…");
  $("#inDev").setAttribute("aria-invalid", String(code === "mic_missing" || (!!d.input && !d.inputs.includes(d.input))));
  $("#outDev").setAttribute("aria-invalid", String(code === "vbcable_missing" || (!!d.output && !d.outputs.includes(d.output))));
  $("#monDev").setAttribute("aria-invalid", String(code === "monitor_failed"));
  $("#monitor").setAttribute("aria-checked", String(Boolean(d.monitor_enabled)));
}

function comboFor(action) {
  return (S.hotkeys && S.hotkeys[action]) || "";
}

function renderPresets() {
  const box = $("#presets");
  const sig = JSON.stringify([S.presets.map((p) => [p.slug, p.label]), S.presets.map((p) => comboFor("preset:" + p.slug))]);
  if (sig !== presetsSig) {
    presetsSig = sig;
    box.replaceChildren();
    for (const p of S.presets) {
      const combo = comboFor("preset:" + p.slug);
      // "Radio/Teléfono": se permite cortar la línea después de la barra.
      const label = el("span", { class: "pl" });
      p.label.split("/").forEach((part, i) => { if (i) label.append("/", el("wbr")); label.append(part); });
      const kids = [label, el("span", { class: "pd", text: PRESET_DESC[p.slug] || "" })];
      if (combo) kids.push(el("kbd", { text: combo }));
      box.append(el("button", { type: "button", class: "preset", "data-slug": p.slug, "aria-pressed": "false",
        onclick: () => selectPreset(p.slug) }, kids));
    }
  }
  for (const b of $$(".preset", box)) b.setAttribute("aria-pressed", String(b.dataset.slug === S.selected_preset));
}

function renderParams() {
  const preset = presetBySlug(S.selected_preset);
  if (!preset) return;
  const sig = JSON.stringify([preset.slug, preset.params]);
  if (sig !== paramsSig) {
    paramsSig = sig;
    $("#paramsTitle").textContent = "Ajustes · " + preset.label;
    const box = $("#params");
    box.replaceChildren();
    for (const q of preset.params) box.append(buildParam(preset, q));
  }
  const now = Date.now();
  for (const q of preset.params) {
    const input = document.getElementById("param-" + q.name);
    const value = S.params[q.name];
    if (!input || typeof value !== "number") continue;
    if (now - (editing[q.name] || 0) < EDIT_HOLD_MS) continue;   // el usuario lo está moviendo
    if (Number(input.value) !== value) { input.value = String(value); updateParamView(q, input); }
  }
}

function buildParam(preset, q) {
  const id = "param-" + q.name;
  const hint = PARAM_HINTS[preset.slug + "." + q.name];
  const value = typeof S.params[q.name] === "number" ? S.params[q.name] : q.default;
  const input = el("input", { type: "range", id, min: String(q.min), max: String(q.max), step: String(q.step),
    value: String(value), "aria-describedby": id + "-r" + (hint ? " " + id + "-h" : "") });
  const out = el("output", { for: id });
  const wrap = el("div", { class: "param" }, [
    el("div", { class: "ph" }, [el("label", { for: id, text: q.label }), out]),
    input,
    el("div", { class: "pr", id: id + "-r" }, [
      el("span", {}, [el("span", { class: "sr-only", text: "Mínimo " }), fmt(q, q.min)]),
      el("span", {}, [el("span", { class: "sr-only", text: "Máximo " }), fmt(q, q.max)]),
    ]),
  ]);
  if (hint) wrap.append(el("p", { id: id + "-h", class: "hint", text: hint }));
  updateParamView(q, input);
  input.addEventListener("input", () => {
    editing[q.name] = Date.now();
    updateParamView(q, input);
    sendParam(q.name, Number(input.value));
  });
  return wrap;
}

function updateParamView(q, input) {
  const v = Number(input.value);
  const text = fmt(q, v);
  input.closest(".param")?.querySelector("output")?.replaceChildren(text);
  input.setAttribute("aria-valuetext", text);
  input.style.setProperty("--fill", ((v - q.min) / (q.max - q.min || 1)) * 100 + "%");
}

function renderBypass() {
  const bp = $("#bypass");
  const preset = presetBySlug(S.selected_preset);
  bp.setAttribute("aria-pressed", String(S.bypass));
  bp.querySelector(".bp-state").textContent = S.bypass ? "ACTIVADO" : "Desactivado";
  bp.querySelector(".bp-sub").textContent = S.bypass
    ? "Discord escucha tu voz sin efecto" : "Efecto activo: " + (preset ? preset.label : "—");
  const combo = comboFor("bypass");
  const key = $("#bpKey");
  key.hidden = !combo;
  key.textContent = combo;
  document.body.classList.toggle("is-bypass", S.bypass);
  $("#bpNote").hidden = !S.bypass;
}

function renderHotkeys() {
  if (capture !== null) return;   // no se redibuja mientras se graba un atajo
  const actions = S.hotkey_actions || [];
  const sig = JSON.stringify([actions, S.hotkeys]);
  if (sig === hotkeysSig) return;
  hotkeysSig = sig;
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.hk : null;
  const box = $("#hotkeys");
  box.replaceChildren();
  for (const a of actions) {
    const combo = comboFor(a.action);
    const change = el("button", { type: "button", class: "btn ghost sm", "data-hk": "change:" + a.action,
      "aria-label": "Cambiar atajo de " + a.label, text: "Cambiar",
      onclick: () => (capture === a.action ? endCapture("Cambio cancelado.") : startCapture(a)) });
    const clear = el("button", { type: "button", class: "btn ghost sm", "data-hk": "clear:" + a.action,
      "aria-label": "Quitar atajo de " + a.label, text: "Quitar", onclick: () => clearHotkey(a) });
    if (!combo) clear.disabled = true;
    box.append(el("li", { class: "hk-row", "data-action": a.action }, [
      el("span", { class: "hk-label", text: a.label }),
      el("kbd", combo ? { text: combo } : { class: "none", text: "Sin atajo" }),
      el("span", { class: "acts" }, [change, clear]),
    ]));
  }
  if (focused) { const b = $(`[data-hk="${CSS.escape(focused)}"]`); if (b && !b.disabled) b.focus(); }
}

// ---------- acciones ----------

async function selectPreset(slug) {
  const r = await call(() => window.pywebview.api.select_preset(slug));
  const p = presetBySlug(slug);
  if (r.ok && p) announce("Preset " + p.label);
}

function sendParam(name, value) {
  const st = paramSend[name] || (paramSend[name] = { inflight: false, pending: null });
  if (st.inflight) { st.pending = value; return; }
  st.inflight = true;
  call(() => window.pywebview.api.set_param(name, value)).then((r) => {
    if (!r.ok) editing[name] = 0;   // vuelve al valor del servidor
  }).finally(() => {
    st.inflight = false;
    if (st.pending !== null) { const v = st.pending; st.pending = null; sendParam(name, v); }
  });
}

async function resetParams() {
  const preset = S && presetBySlug(S.selected_preset);
  if (!preset) return;
  for (const q of preset.params) {
    editing[q.name] = 0;
    const r = await call(() => window.pywebview.api.set_param(q.name, q.default));
    if (!r.ok) return;
  }
  announce("Valores de " + preset.label + " restablecidos");
}

async function toggleBypass() {
  if (!S) return;
  const next = !S.bypass;
  const r = await call(() => window.pywebview.api.set_bypass(next));
  if (r.ok) announce(next ? "Bypass activado: voz normal" : "Bypass desactivado");
}

async function toggleRun() {
  if (!S) return;
  const run = $("#run");
  run.disabled = true;
  run.dataset.busy = "1";
  const wasRunning = S.running;
  const r = wasRunning
    ? await call(() => window.pywebview.api.stop())
    : await call(() => window.pywebview.api.start());
  delete run.dataset.busy;
  run.disabled = false;
  if (r.ok) announce(wasRunning ? "Audio detenido" : "Audio iniciado");
}

async function retry() {
  const button = $("#retry");
  button.disabled = true;
  const r = await call(() => window.pywebview.api.retry());
  button.disabled = false;
  if (r.ok) announce("Audio activo");
}

async function changeDevice(select) {
  const kind = select.dataset.kind;
  const name = select.value;
  select.disabled = true;
  await call(() => window.pywebview.api.set_device(kind, name));
  select.disabled = false;
  delete selectSig[select.id];   // refleja lo que quedó en el servidor
  if (S) render();
}

async function toggleMonitor() {
  if (!S) return;
  const button = $("#monitor");
  button.disabled = true;
  await call(() => window.pywebview.api.set_monitor_enabled(!S.devices.monitor_enabled));
  button.disabled = false;
}

async function toggleTranslucent() {
  if (!S) return;
  const button = $("#translucent");
  button.disabled = true;
  await call(() => window.pywebview.api.set_translucent(!S.settings.translucent));
  button.disabled = false;
}

// ---------- barra de título ----------

function windowMinimize() { return call(() => window.pywebview.api.window_minimize()); }
function windowToggleMaximize() { return call(() => window.pywebview.api.window_toggle_maximize()); }
// Cerrar = ocultar en la bandeja (el audio sigue), igual que Alt+F4.
function windowClose() { return call(() => window.pywebview.api.window_close()); }

function wireTitleBar() {
  $("#winMin").addEventListener("click", windowMinimize);
  $("#winMax").addEventListener("click", windowToggleMaximize);
  $("#winClose").addEventListener("click", windowClose);
  // Con zonas de arrastre nativas, Windows maneja el doble clic; esto es sólo para el arrastre por JS.
  $("#appTitle").addEventListener("dblclick", () => {
    if (S && S.window && S.window.native_drag === false) windowToggleMaximize();
  });
  // Al cambiar el tamaño (maximizar por doble clic, Snap, Win+flechas) se refresca el icono enseguida.
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (started) refreshSoon(); }, 120);
  });
}

// ---------- atajos: grabación ----------

function hkMsg(message, isError = false) {
  const m = $("#hkMsg");
  m.textContent = message;
  m.classList.toggle("err", isError);
}

function rowFor(action) {
  return $$("#hotkeys .hk-row").find((li) => li.dataset.action === action);
}

function startCapture(a) {
  if (capture !== null) endCapture(null);
  capture = a.action;
  const li = rowFor(a.action);
  li.classList.add("capturing");
  const kbd = li.querySelector("kbd");
  kbd.className = "";
  kbd.textContent = "Presiona…";
  const b = li.querySelector('[data-hk^="change:"]');
  b.textContent = "Cancelar";
  b.setAttribute("aria-label", "Cancelar cambio de atajo de " + a.label);
  hkMsg("Presiona la nueva combinación para " + a.label + " (con Ctrl o Alt). Esc cancela.");
}

function endCapture(message, isError = false) {
  const action = capture;
  capture = null;
  hotkeysSig = "";
  if (S) renderHotkeys();
  if (message !== null) hkMsg(message, isError);
  const b = action && $(`[data-hk="${CSS.escape("change:" + action)}"]`);
  if (b) b.focus();
}

const CODE_KEYS = {
  Space: "Space", Tab: "Tab", Insert: "Insert", Delete: "Delete", Home: "Home", End: "End",
  PageUp: "PageUp", PageDown: "PageDown", ArrowUp: "Up", ArrowDown: "Down", ArrowLeft: "Left",
  ArrowRight: "Right", Pause: "Pause",
};

// Combinación en el formato del controlador ("Ctrl+Alt+B"); null si sólo hay modificadores.
function comboOf(e) {
  if (["Control", "Alt", "Shift", "Meta", "AltGraph", "OS"].includes(e.key)) return null;
  let key;
  if (/^Key[A-Z]$/.test(e.code)) key = e.code.slice(3);
  else if (/^Digit\d$/.test(e.code)) key = e.code.slice(5);
  else if (/^F\d+$/.test(e.code)) key = e.code;
  else if (CODE_KEYS[e.code]) key = CODE_KEYS[e.code];
  else key = e.key.length === 1 ? e.key.toUpperCase() : e.key;   // el controlador lo rechaza con su mensaje
  const parts = [];
  if (e.ctrlKey) parts.push("Ctrl");
  if (e.altKey) parts.push("Alt");
  if (e.shiftKey) parts.push("Shift");
  if (e.metaKey) parts.push("Win");
  parts.push(key);
  return parts.join("+");
}

async function saveCapture(combo) {
  const action = capture;
  const label = (S.hotkey_actions.find((a) => a.action === action) || {}).label || action;
  const r = await call(() => window.pywebview.api.set_hotkey(action, combo), { quiet: true });
  if (capture !== action) return;   // se canceló mientras tanto
  if (r.ok) {
    await pollState();
    endCapture("Atajo de " + label + " guardado: " + (comboFor(action) || combo) + ".");
    announce("Atajo de " + label + " guardado");
  } else {
    hkMsg(r.error || "No se pudo guardar el atajo.", true);   // sigue grabando: se puede probar otra
    announce(r.error || "No se pudo guardar el atajo.");
  }
}

async function clearHotkey(a) {
  if (capture !== null) endCapture(null);
  const r = await call(() => window.pywebview.api.set_hotkey(a.action, ""), { quiet: true });
  if (r.ok) hkMsg("Atajo de " + a.label + " quitado.");
  else hkMsg(r.error || "No se pudo quitar el atajo.", true);
}

document.addEventListener("keydown", (e) => {
  if (capture === null) return;
  e.preventDefault();
  e.stopPropagation();
  if (e.key === "Escape") {
    escCancelsCapture = true;
    setTimeout(() => { escCancelsCapture = false; }, 0);
    endCapture("Cambio cancelado.");
    return;
  }
  if (e.repeat) return;
  const combo = comboOf(e);
  if (combo) saveCapture(combo);
}, true);

// ---------- pestañas (sólo en ventanas angostas, modo Celular) ----------

// Debe coincidir con el CSS: por debajo de 640 px de ancho la página usa pestañas.
const NARROW_QUERY = "(max-width:639.98px)";
const narrowMedia = window.matchMedia(NARROW_QUERY);

function tabs() { return $$('.tabs [role="tab"]'); }

// Muestra la pestaña pedida ('fx' o 'dev'). El CSS oculta la otra sección según data-tab.
function selectTab(tab, focus = false) {
  for (const t of tabs()) {
    const on = t === tab;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
  }
  $("#body").dataset.tab = tab.id === "tabDev" ? "dev" : "fx";
  if (focus) tab.focus();
}

// En Tablet / Pantalla máxima no hay pestañas: ambas secciones se ven y dejan de ser tabpanel.
function syncTabsMode() {
  const narrow = narrowMedia.matches;
  for (const t of tabs()) {
    const panel = document.getElementById(t.getAttribute("aria-controls"));
    if (narrow) {
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", t.id);
    } else {
      panel.removeAttribute("role");
      panel.removeAttribute("aria-labelledby");
    }
  }
}

function wireTabs() {
  for (const t of tabs()) t.addEventListener("click", () => selectTab(t));
  $(".tabs").addEventListener("keydown", (e) => {
    const list = tabs();
    const i = list.indexOf(document.activeElement);
    if (i < 0) return;
    let next = null;
    if (e.key === "ArrowRight") next = list[(i + 1) % list.length];
    else if (e.key === "ArrowLeft") next = list[(i - 1 + list.length) % list.length];
    else if (e.key === "Home") next = list[0];
    else if (e.key === "End") next = list[list.length - 1];
    if (!next) return;
    e.preventDefault();
    selectTab(next, true);
  });
  narrowMedia.addEventListener("change", syncTabsMode);
  syncTabsMode();
}

// ---------- conexión de eventos ----------

function wire() {
  wireTabs();
  wireTitleBar();
  $("#run").addEventListener("click", toggleRun);
  $("#retry").addEventListener("click", retry);
  $("#bypass").addEventListener("click", toggleBypass);
  $("#monitor").addEventListener("click", toggleMonitor);
  $("#translucent").addEventListener("click", toggleTranslucent);
  $("#resetParams").addEventListener("click", resetParams);
  for (const s of $$("select[data-kind]")) s.addEventListener("change", () => changeDevice(s));

  const dlg = $("#hkDialog");
  const openHk = $("#openHk");
  openHk.addEventListener("click", () => {
    hkMsg("Usa Ctrl o Alt en cada combinación para no chocar con el juego.");
    dlg.showModal();
    document.documentElement.classList.add("modal-open");
    const b = $("#hotkeys .hk-row button");
    if (b) b.focus();
  });
  const closeSheet = () => { if (capture !== null) endCapture(null); dlg.close(); };
  $("#closeHk").addEventListener("click", closeSheet);
  // Esc durante la grabación sólo cancela la grabación; no cierra la hoja.
  dlg.addEventListener("cancel", (e) => { if (escCancelsCapture || capture !== null) e.preventDefault(); });
  dlg.addEventListener("close", () => {
    document.documentElement.classList.remove("modal-open");
    if (capture !== null) endCapture(null);
    openHk.focus();
  });
  dlg.addEventListener("click", (e) => { if (e.target === dlg) closeSheet(); });

  // Brillo "líquido" que sigue al puntero.
  document.addEventListener("pointermove", (e) => {
    const target = e.target.closest && e.target.closest(".btn,.preset,.bypass");
    if (!target) return;
    const r = target.getBoundingClientRect();
    target.style.setProperty("--mx", ((e.clientX - r.left) / r.width) * 100 + "%");
    target.style.setProperty("--my", ((e.clientY - r.top) / r.height) * 100 + "%");
  }, { passive: true });
}

let started = false;
function onReady() {
  if (started) return;
  started = true;
  pollState();
  pollLevels();
  setInterval(pollState, STATE_MS);
  setInterval(pollLevels, LEVELS_MS);
}

wire();
// La API sólo existe tras el evento pywebviewready (puede haber llegado antes de cargar este script).
if (window.pywebview && window.pywebview.api && window.pywebview.api.get_state) onReady();
else window.addEventListener("pywebviewready", onReady);
