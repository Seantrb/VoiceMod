# Feature: voice-modulator (ProjectVoice)
Real-time Windows voice modulator that sends processed audio to VB-Cable for Discord. Delivered in 5 phases; each phase stops for user confirmation.
Full context lives in `CLAUDE.md`. This document tracks tasks and evidence.

## Specs
- S1: "guárdalo en un CLAUDE.md en la raíz del repo para que persista entre sesiones"
- S2: "crea el CLAUDE.md con este contexto, la estructura base, requirements.txt, .gitignore y la Fase 1."
- S3: "El .exe NUNCA se commitea: .gitignore debe excluir dist/, build/, *.exe, *.spec generados y venv."
- S4: "Prototipo de consola: listar dispositivos, elegir entrada (preseleccionar el que contenga \"ROG Delta\") y salida (preseleccionar \"CABLE Input\"), aplicar cambio de tono configurable por argumento, reportar la latencia estimada. Ctrl+C para salir limpio."
- S5: "Para el streaming en tiempo real evalúa pedalboard.io.AudioStream vs sounddevice + numpy. Considera que quiero una opción de \"monitoreo\" (escucharme a mí mismo en los audífonos además de mandar a VB-Cable), lo que probablemente requiere dos salidas simultáneas; elige el enfoque que lo permita con menor latencia y justifícalo."
- S6: "Latencia objetivo: menos de 80 ms de punta a punta. El tamaño de buffer debe ser configurable."
- S7: "Nada de trabajo pesado ni allocations innecesarias dentro del callback de audio."
- S8: "Manejar con un mensaje claro si VB-Cable no está instalado o si se desconecta el micrófono."
- S9: "Código con type hints, logging en lugar de prints, y comentarios en español."
- S10: "Crea un entorno virtual (.venv) e instala dependencias ahí. Pídeme confirmación antes de instalar algo fuera del venv."
- S11: "Al terminar cada fase, detente, dime exactamente cómo probarla en mi PC (comandos y qué debo escuchar) y espera mi confirmación antes de seguir."
- S12: "Haz un commit por fase con mensajes en formato Conventional Commits."
- S13 (Fase 2): "Presets (fase 2) Grave, Aguda, Robot, Radio/Teléfono, Eco/Cueva, Demonio, Ardilla. Cada uno con 1-2 parámetros ajustables (p. ej. semitonos, intensidad)." / "Cambiar de preset en caliente sin cortar el audio ni generar clics." / "Botón/estado de bypass (voz normal)."
- S17 (Voz femenina): "Agrega un preset \"Voz femenina\" a effects.py. Requisitos:
  - Separar el cambio de tono del desplazamiento de formantes. Primero verifica si PitchShift de pedalboard preserva o permite controlar formantes; si no, evalúa pylibrb (Rubber Band con formantes) o pyworld y elige el de menor latencia compatible con el engine actual. Justifica la elección.
  - Parámetros ajustables: tono (+3 a +8 semitonos, default +5), formantes (0 a +25 %, default +15 %), brillo (0-100).
  - Cadena: pasa-altos ~130 Hz, recorte suave 200-400 Hz, realce 3-6 kHz controlado por \"brillo\".
  - Mide y reporta la latencia que agrega el preset comparada con los demás.
  - Dime cómo probarlo y qué valores mover si suena a \"ardilla\" (bajar formantes) o si suena a \"hombre agudo\" (subir formantes)."
- S18 (Voz femenina, aire): user chose "Sí, agrégalo" to: "¿Agrego un cuarto parámetro 'aire' (respiración suave en agudos) para que suene más femenina?" — option text: "0-100, default bajo; suma ruido de respiración filtrado siguiendo tu voz". Formant range stays 0..25 % (user: "No, primero pruebo la combinación B").
- S20 (title bar): user chose "B: Totalmente personalizada en HTML" for: "¿Cómo querés la barra de título de la ventana?" (frameless pywebview window; glass title bar in HTML with own minimize/maximize/close; known tradeoffs told to user: Windows 11 Snap layouts lost, edge resizing to be verified).
- S14 (Fase 3): "GUI: selección de dispositivos, botones de presets, sliders, bypass, monitoreo on/off, atajo de teclado." (GUI tech changed to pywebview per L17)
- S15 (Fase 4): "Empaquetado con PyInstaller y prueba del .exe."
- S16 (Fase 5): "GitHub Actions + README (instalación de VB-Cable con enlace oficial, configuración en Discord incluyendo apagar Krisp y la cancelación de eco, aviso de SmartScreen) + primer Release v0.1.0."

## Tasks
- [x] T1 — S1, S2, S3, S10: CLAUDE.md, base structure, requirements.txt, .gitignore, .venv — inline — commit: phase 1 commit
- [x] T2 — S4-S9, S11, S12: Phase 1 console prototype (devices, engine, pitch, latency, Ctrl+C, errors) + tests — inline — commit: phase 1 commit (awaiting user's on-PC confirmation)
- [x] T1/T2 pushed: branch feat/voice-modulator on github.com/Seantrb/VoiceMod (fc28a66 + merge c0e7f37)
- [x] T3 — S7, S9, S13: Phase 2 presets, hot swap with crossfade, bypass, console hotkeys — design in L8 — worker — commit: phase 2 commit
- [x] T3 follow-up: review advisories R3-001..R4-002 fixed — commit 757c166
- [x] T3b — S17: "Voz femenina" preset with separate pitch/formant control — worker — commit: own commit
- [x] T3c — S18: 'aire' breath param for femenina — worker — commit: own commit
- [x] T3d — pending analysis items (L13): #1 failed switch restores selection, #15 BreathStage empty block, #2 stale error after stop, #4/#5 per-preset level calibration, #7 startup underruns — worker — commit: own commit
- [x] T4a — S14, S19: Phase 3 backend (controller API L19, engine levels + live monitor output, hotkeys manager, tray, WebView2 check, Mica option, --cli entry, deps) — worker — commit: own commit
- [x] T4b — S14, S19: Phase 3 web UI (ui/ from artboard 04 wired to L19 API) + app smoke — worker — commit: own commit
- [x] T4c — S20: custom HTML title bar (frameless window) — worker — commit: own commit
- [x] T4 — S14: Phase 3 GUI (user confirmed, L25) — pending
- [x] T5 — S15: Phase 4 PyInstaller — pending
- [x] T6 — S16: Phase 5 CI + README + release v0.1.0 — pending

## Log
- L1 (user, original request, verbatim):
  > Vamos a construir una app de escritorio para Windows que modula la voz en tiempo real y la envía a Discord. Te doy el contexto completo; guárdalo en un CLAUDE.md en la raíz del repo para que persista entre sesiones, y luego trabaja SOLO en la Fase 1.
  >
  > ## Objetivo
  > App que captura el micrófono, aplica efectos de voz en tiempo real y envía el audio procesado a un micrófono virtual (VB-Cable). En Discord se selecciona "CABLE Output" como micrófono. Se distribuye como .exe descargable desde GitHub Releases.
  >
  > ## Mi entorno
  > - Windows 11, Python 3.12, Git, cuenta de GitHub.
  > - Micrófono: audífonos ASUS ROG Delta (USB). Aparecen como dispositivo de audio con "ROG Delta" en el nombre. Puede que tenga activa la cancelación de ruido de Armoury Crate.
  > - VB-Cable instalado: la app debe escribir en "CABLE Input".
  > - Uso los mismos ROG Delta como salida para escuchar.
  >
  > ## Stack
  > - Audio: pedalboard (Spotify) para efectos. Para el streaming en tiempo real evalúa pedalboard.io.AudioStream vs sounddevice + numpy. Considera que quiero una opción de "monitoreo" (escucharme a mí mismo en los audífonos además de mandar a VB-Cable), lo que probablemente requiere dos salidas simultáneas; elige el enfoque que lo permita con menor latencia y justifícalo.
  > - GUI (fase 3): customtkinter.
  > - Atajo de teclado global (fase 3): pynput.
  > - Empaquetado (fase 4): PyInstaller, modo onefile, sin consola.
  > - CI (fase 5): GitHub Actions en windows-latest que compile el .exe al hacer push de un tag v* y lo adjunte a un GitHub Release.
  >
  > ## Arquitectura
  > src/voicemod/ audio_engine.py (captura, procesamiento y salida; hilo de audio separado de la GUI), effects.py (presets como funciones/objetos que construyen una cadena de pedalboard), devices.py (listar dispositivos, buscar por nombre, recordar selección), config.py (guardar/cargar config en %APPDATA%\voicemod\config.json), gui.py, main.py; tests/; .github/workflows/release.yml; requirements.txt, .gitignore, README.md
  >
  > ## Requisitos clave
  > - Latencia objetivo: menos de 80 ms de punta a punta. El tamaño de buffer debe ser configurable.
  > - Nada de trabajo pesado ni allocations innecesarias dentro del callback de audio.
  > - Cambiar de preset en caliente sin cortar el audio ni generar clics.
  > - Botón/estado de bypass (voz normal).
  > - Manejar con un mensaje claro si VB-Cable no está instalado o si se desconecta el micrófono.
  > - El .exe NUNCA se commitea: .gitignore debe excluir dist/, build/, *.exe, *.spec generados y venv.
  > - Código con type hints, logging en lugar de prints, y comentarios en español.
  >
  > ## Presets (fase 2)
  > Grave, Aguda, Robot, Radio/Teléfono, Eco/Cueva, Demonio, Ardilla. Cada uno con 1-2 parámetros ajustables (p. ej. semitonos, intensidad).
  >
  > ## Roadmap
  > 1. Prototipo de consola: listar dispositivos, elegir entrada (preseleccionar el que contenga "ROG Delta") y salida (preseleccionar "CABLE Input"), aplicar cambio de tono configurable por argumento, reportar la latencia estimada. Ctrl+C para salir limpio.
  > 2. Presets de efectos.
  > 3. GUI: selección de dispositivos, botones de presets, sliders, bypass, monitoreo on/off, atajo de teclado.
  > 4. Empaquetado con PyInstaller y prueba del .exe.
  > 5. GitHub Actions + README (instalación de VB-Cable con enlace oficial, configuración en Discord incluyendo apagar Krisp y la cancelación de eco, aviso de SmartScreen) + primer Release v0.1.0.
  >
  > ## Forma de trabajar
  > - Crea un entorno virtual (.venv) e instala dependencias ahí. Pídeme confirmación antes de instalar algo fuera del venv.
  > - Al terminar cada fase, detente, dime exactamente cómo probarla en mi PC (comandos y qué debo escuchar) y espera mi confirmación antes de seguir.
  > - Haz un commit por fase con mensajes en formato Conventional Commits.
  >
  > Empieza ahora: crea el CLAUDE.md con este contexto, la estructura base, requirements.txt, .gitignore y la Fase 1.
- L3 (evidence): pedalboard.PitchShift with reset=False emits nothing for ~51,712 samples (~1.08 s) -> replaced by own phase vocoder PitchShifter (16 ms). Delay-line shifter rejected (sidebands 420/487 Hz for 440 Hz target).
- L4 (evidence): WASAPI callbacks arrive in bursts; naive 3-block ring had ~90 underruns/4 s. Jitter buffer (prime 2 blocks, high-water 6) -> 0 underruns/0 overruns in 10 s real run (Intel mic -> CABLE Input, +5 st). Estimated latency 76 ms. WASAPI shared floor 22 ms per side.
- L5 (evidence): 31 pytest tests pass; real-device smoke run exits 0 on Ctrl+C; missing ROG Delta -> exit 2 with clear message.
- L6 (evidence): independent verify (Risk item 4 concurrency): no blockers; D1 avoidable allocations in PitchShifter, D2 Ctrl+C during start leaked streams, D3 non-PortAudio errors leaked streams, A1/A2 health advisories. Fixed by worker; 39 tests pass; real runs: underruns 3/0/0 across three 8-10 s runs (intermittent, watch with -v). Native review: assess unassessable (root commit has no base).
- L7 (user, verbatim): "Bien continua con la fase 2"
- L8 (decision, phase 2 design — binding for T3):
  - effects.py: `ParamSpec(name, label, minimum, maximum, default, step, unit)`, `PresetSpec(slug, label, params, build)`, registry `PRESETS` with exactly these slugs/labels: grave/"Grave", aguda/"Aguda", robot/"Robot", radio/"Radio/Teléfono", eco/"Eco/Cueva", demonio/"Demonio", ardilla/"Ardilla"; `build_preset(slug, params: Mapping[str, float] | None, sample_rate, max_block) -> EffectChain` fills defaults, rejects unknown slug, unknown param and out-of-range values with ValueError in Spanish naming the param and its range.
  - Presets (1-2 params each): grave: semitonos -12..-1 (def -5) PitchShifter + gentle lowpass; aguda: semitonos 1..12 (def 4) PitchShifter; robot: frecuencia 30..200 Hz (def 80) + intensidad 0..1 (def 1) own RingModulator stage (phase-continuous sine carrier, dry/wet mix); radio: intensidad 0..1 (def 0.5) highpass ~300 Hz + lowpass ~3400 Hz + pedalboard Distortion scaled by intensidad + gain compensation; eco: tamano 0..1 (def 0.6) + mezcla 0..1 (def 0.4) pedalboard Delay + Reverb; demonio: semitonos -12..-4 (def -7) + intensidad 0..1 (def 0.5) PitchShifter + Distortion + lowpass; ardilla: semitonos 6..12 (def 9) PitchShifter + highpass ~200 Hz.
  - pedalboard plugins wrapped in `PedalboardStage` that always returns exactly len(block) samples (FIFO + prefill if a plugin returns fewer in streaming, reported in latency_samples); all stages clip to [-1, 1] at chain end.
  - Hot swap: `ChainSwitcher` (audio_engine.py) owned by AudioEngine; main thread calls `request(chain)` (chains are built off the audio thread); callback crossfades old->new over ~30 ms with an equal-power or linear ramp from preallocated buffers, both chains processing during the fade; requests arriving mid-fade are queued (latest wins). `AudioEngine.set_chain(chain)` and `set_bypass(bool)` (bypass = crossfade to empty chain, restoring the last chain when turned off). No allocations beyond the chains' own.
  - CLI: `--preset SLUG` (mutually exclusive with `--pitch`), repeatable `--param nombre=valor`, `--list-presets`; while running, console hotkeys via msvcrt (no-op off Windows): 1-7 select preset (default params), b/0 toggle bypass, +/- step the preset's first param; every change is logged (preset label + params, or bypass state). Pure `handle_key` mapping is unit tested.
  - config: remember `preset` slug and `preset_params`; old config files still load.
  - README/help updated for new options and hotkeys.
- L9 (evidence): T3 by worker; independent verify (Risk item 4): concurrency stress clean (20k requests vs 292k process calls), crossfade covers all paths. Fixed D1 stale Eco tail on unbypass (audio-thread reset before fade-in), D2 non-ASCII digit hotkey crash, A1 fade-in dip (ramp delayed by incoming latency, equal-power), A2 arg validation before device query. 122 tests pass; real run eco 7.5 s: 0 underruns. Known: phase vocoder output level for pure sines varies with freq/shift (220 Hz +5 st = -8 dB) — listen on real voice.
- L10 (user, verbatim): see S17 ("Bien antees de Agrega un preset \"Voz femenina\" a effects.py...").
- L11 (decision/evidence, T3b): pedalboard.PitchShift has no formant control (only semitones; 1.08 s streaming latency). pylibrb 0.1.2 R3 formants: 45-95 ms streaming latency (breaks 80 ms budget). pyworld 0.3.5: whole-signal analysis, >=40-50 ms + 2.8 ms CPU/block, no inter-window state. Chosen: own phase vocoder + cepstral envelope (3 ms lifter) with formant_ratio: 16 ms (unchanged), 0.108 ms CPU/block, no new dependency (packages uninstalled). Preset femenina (key 8): tono 3..8 (5), formantes 0..25 % (15), brillo 0..100 (50). 159 tests pass; real run 0 underruns.
- L12 (user feedback, verbatim): "Ya la probe pero no suena tan a mujer" / with defaults it sounds like: "Hombre agudo". Suggested trying formantes=25 tono=6 brillo=80 (combination B); user will report back.
- L13 (user, verbatim): "resuelvelos todos" — refers to the pending list: code-fixable items #1 (R3-001/R4-001 review 2: failed audio-thread switch leaves main selection/config on failed preset), #15 (review 3 R3-001: BreathStage ZeroDivisionError on empty block), #2 (stale _stream_error after stop), #4 (femenina ~4 dB quieter), #5 (pitch presets level varies), #7 (1-3 startup underruns). Not code-fixable here: #3 user listening test, #6 design limit, #8 WASAPI floor, #9-#11 hardware, #12 kept as intended, #13 push = user decision, #14 waits confirmation.
- L14 (evidence, T3d): A failed switch restores previous selection+config; B zero-length blocks safe in all stages; C restart clears stale error/counters/rings (session id guards late finished callbacks); D fixed makeup gain per pitch preset (grave +0.9, aguda +3.0, demonio -6.7, ardilla +5.1, femenina +6.0 dB -> within 0.05 dB on speech-like signal) + soft limiter (tanh above 0.7) when makeup > 0 dB; E underruns NOT fixed: two causes (startup output demand right after priming; mic stalls ~35 ms then bursts); extra startup priming would add ~10 ms steady latency, reverted. 195 tests pass.
- L15 (user decisions for Phase 3, verbatim answers): entry: "GUI por defecto, consola con --cli"; global hotkeys: "Configurables desde la ventana" (start Ctrl+Alt+B bypass / Ctrl+Alt+1-8 presets, changeable); design: "Sí, 2-3 direcciones visuales" (HTML mockups on the design canvas, user picks one); tray: "Sí, a la bandeja" (adds pystray). User will test Phase 2 later ("Despues los probare").
- L16 (design): design/voicemod-gui/ with artboards 01-panel-compacto.html, 02-consola-tabs.html, 03-modo-streamer.html (HTML mockups; each has a #error state); awaiting user pick.
- L17 (user, verbatim): "Si cambiemonos entonces, ahora, como seria el diseño?" — GUI stack changes from customtkinter to pywebview (HTML/CSS liquid glass via backdrop-filter on Edge WebView2; W10+W11; WebView2-missing check with clear message). Liquid-glass skills reviewed (haider-nawaz/liquid-glass-skill, affaan-m/ECC liquid-glass-design): both SwiftUI/iOS 26 only; only design principles reused (glass sparingly on controls/cards, tint, rounded/capsule, no opaque backdrop, contrast checks). Next: artboard 04-liquid-glass.html.
- L16b (correction, review R2-004/R2-005): the design set is 01-04; 04-liquid-glass.html is the only artboard targeting pywebview (01-03 were drawn for the superseded customtkinter stack).
- L18 (user, verbatim): "Es full transparente cuando se abra?" -> answer: no, opaque window with own background; glass panels blur it. Optional Windows 11 Mica/Acrylic. User: "Si incluyela". Chosen artboard: design/voicemod-gui/04-liquid-glass.html (01-03 are alternatives).
- L19 (decision, Phase 3 contract — binding for T4a/T4b):
  - Stack: pywebview (Edge WebView2) + pynput (global hotkeys) + pystray/Pillow (tray) + pywinstyles (optional Mica on Win11), all pinned in requirements.txt, installed only in .venv.
  - `python -m voicemod` opens the GUI; `python -m voicemod --cli ...` keeps the existing console behavior unchanged.
  - src/voicemod/controller.py: pure Python, no webview import, thread-safe (one lock), owns AudioEngine/config/presets; exposed to JS as `window.pywebview.api`. JSON-serializable methods: get_state(), get_levels() -> {input_db, output_db}, start(), stop(), retry(), set_device(kind: "input"|"output"|"monitor", name), set_monitor_enabled(bool), select_preset(slug), set_param(name, value) (chain rebuild debounced ~100 ms), set_bypass(bool), set_hotkey(action, combo) -> {ok, error}, set_translucent(bool). get_state() returns running, status text, latency_ms, devices (lists + selections + monitor_enabled), presets (slug, label, params with name/label/min/max/default/step/unit), selected_preset, params, bypass, hotkeys {action: combo}, error {code, message} or null, settings {translucent, blocksize}, translucent_supported. UI polls get_state ~4 Hz and get_levels ~10 Hz (no Python->JS pushes).
  - Engine: per-block input/output peak levels readable from the main thread without locks; monitor output can be added/removed while running without interrupting the CABLE Input path.
  - Hotkeys: defaults bypass Ctrl+Alt+B, presets Ctrl+Alt+1..8; configurable and persisted; invalid/duplicate combos rejected with a Spanish message; listener thread only enqueues actions into the controller.
  - Tray: closing the window hides it to the tray (audio keeps running); tray menu Mostrar / Bypass / Salir.
  - WebView2 missing: native Windows message with Microsoft's official download link, clean exit.
  - Mica (S19): setting "Fondo translucido (Windows 11)", off by default, only offered when supported; falls back to the app's own background.
  - Errors: VB-Cable missing / mic disconnected shown as the banner with Reintentar (retry()).
- S19 (user, verbatim): "Si incluyela" (include the optional Windows 11 translucent background setting).
- L20 (evidence, T4a): backend per L19 by worker; verify (Risk items 4,5): concurrency stress clean (monitor swap 2000 cycles, 6x150 controller calls), WebView2 detection correct, JS API exact; fixed B1 translucent fallback rollback, A1 non-string hotkey, A2 observers outside lock, A4 monitor-only retry; transitive deps pinned. 295 tests pass. Mica verified on build 26300.
- L21 (user disposition): native review of Phase 3 range too large (lens_context_budget_exceeded); UI commit 444ef4c review declined by user; backend commit 3e7b834 (3093 lines) left unreviewed by explicit user choice "Dejarlo sin revisar" (covered by independent verify L20 + 295 tests). GUI smoke: window ran 3.5 min, clean exit 0.
- L22 (user, layout feedback): rejected the centered capped layout ("No me gusta ese diseño en el centro"); provided canvas references (layout only, not colors): Celular (header with Detener; meters row; tabs "Efectos y Ajustes" / "Dispositivos"; BYPASS card with a switch; presets 2-col grid; sliders stacked), Tablet (header + meters row with Atajos/Detener; left column Dispositivos + BYPASS + tray note; right column presets 2-col grid + Ajustes 2x2), and for maximized the user chose "El segundo (abarca toda la pantalla)": full width, left column ~470 px (Dispositivos, BYPASS, tray note), right: presets 2 columns x 4 rows full width, Ajustes panel stretching to the bottom with full-width stacked sliders.
- L23 (user, verbatim question): "cundo se pase a un exe, la barra de arriba donde esta el el titulo y los controles de la ventana, se quedaran tal cual el diseño de ahora?" -> chose custom HTML title bar (S20).
- L24 (evidence, T4c): custom HTML title bar implemented by worker (interrupted by provider rate limit, then by user); 362 tests pass; live verification done by the user: "ya lo probe y se comporta bien".
- L25 (user, verbatim): "Continuemos con la fase 4" (Phase 3 accepted; asked why not Rust -> explained stack choice, Rust+Tauri possible v2).
- L26 (decision, Phase 4 design — binding for T5): PyInstaller (pinned in requirements-dev.txt, .venv only), onefile, windowed (no console), name VoiceMod.exe, own .ico generated from the tray icon drawing and committed under assets/; reproducible build script tools/build_exe.py (PyInstaller CLI args generated by a pure tested function; no committed .spec); bundle src/voicemod/ui/** and PortAudio/pedalboard/pythonnet/pywebview WinForms/pystray/pynput Win32 backends; resource paths via sys._MEIPASS when frozen; logging to %APPDATA%\voicemod\logs\voicemod.log (rotating) and never crash when sys.stdout/sys.stderr are None; window/taskbar icon = app icon; WebView2-missing and VB-Cable messages work in the exe; dist/ and build/ stay gitignored. Verify by building and running the real exe with a temp APPDATA.
- L27 (evidence, T5): dist/VoiceMod.exe 35 MB onefile windowed, cold start ~3.1 s; live exe test by worker (UI, audio Microphone Array->CABLE Input, presets, bypass, tray Salir exit 0, log clean). Root cause found: PyInstaller picked an old MSVCP140.dll (14.28) from the Android SDK emulator dir on PATH -> 0xC0000005 in pedalboard; build_exe.py puts System32 first on PATH. Verify (Risk item 5): all met; advisories A1 VCRUNTIME140 14.42 vs MSVCP140 14.50, A2 size bloat from collect-all. 383 tests.
- L28 (user, verbatim): "Funciona bien, ahora, como se sube a githu para que se vea el reales y se descargue el exe. Tambien actualiza el md para que refleje o mencione lo que hace, los requerimientos, como instalarlo y demas." (exe accepted -> T6 Phase 5).
- L29 (evidence, T6 code): .github/workflows/release.yml (tags v* + workflow_dispatch; windows-latest; tests -> version check -> build -> artifact -> softprops/action-gh-release@v2), tests/test_release_workflow.py, README rewritten for users. 392 tests. Release not yet published.
- L30 (delivery): user approved "Sí, publicala completa". Native review of aa0d241 (high: workflow shell) declined by user. Pushed feat/voice-modulator; origin/main had PR #1 merge (fcbff56) -> merged into branch (0f30b6f, no content change) and fast-forwarded main to 0f30b6f; annotated tag v0.1.0 -> aa0d241 pushed (triggers Release workflow). Workflow result not observable from this session (gh only has the work account; repo private). Repo is PRIVATE: release assets downloadable only by collaborators until made public.
- L31 (evidence, T6 closed): repo made public by the user; GitHub API (unauthenticated): visibility public, release "VoiceMod v0.1.0" (v0.1.0, not draft) with VoiceMod.exe 36,745,297 bytes; Actions run "Release" for v0.1.0 completed/success. Downloaded CI-built exe ran 14 s with temp APPDATA, no traceback (expected mic-missing banner on this PC). Project v0.1.0 delivered.
- L2 (decision): streaming uses sounddevice InputStream + per-output ring buffers + OutputStreams (supports monitor as 2nd output; absorbs USB/VB-Cable clock drift; ~1 block extra latency). pedalboard.io.AudioStream rejected: single output only.
