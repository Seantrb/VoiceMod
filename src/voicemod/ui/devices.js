// Reglas puras sobre dispositivos (sin DOM): las usa app.js y los tests las ejecutan con Node.
"use strict";

// Los cables virtuales no son audífonos: nunca se ofrecen como salida de monitoreo.
const VIRTUAL_DEVICE_RE = /cable|vb-audio|voicemeeter/i;

function isVirtualDevice(name) {
  return VIRTUAL_DEVICE_RE.test(String(name || ""));
}

// Lista y selección para "Monitor (te escuchas)".
// Usa devices.monitors si el controlador la envía; si no, filtra devices.outputs: fuera los cables
// virtuales y la salida elegida para Discord. Si el monitor guardado quedó fuera, no hay selección
// (la página muestra la opción guía).
function monitorChoices(devices) {
  const d = devices || {};
  const output = d.output || null;
  const base = Array.isArray(d.monitors) ? d.monitors : (d.outputs || []);
  const names = base.filter((name) => !isVirtualDevice(name) && name !== output);
  const selected = d.monitor && names.includes(d.monitor) ? d.monitor : null;
  return { names, selected };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { isVirtualDevice, monitorChoices };
}
