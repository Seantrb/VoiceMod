# voicemod

Real-time voice modulator for Windows: captures your microphone, applies voice effects and
sends the result to a virtual microphone ([VB-Cable](https://vb-audio.com/Cable/)) that you
select in Discord as "CABLE Output".

> Status: **Phase 3 — desktop window (backend ready, UI in progress)**: window (pywebview),
> global hotkeys, tray icon, live monitoring, optional Windows 11 translucent background, plus the
> Phase 2 console with presets (`--cli`). The `.exe` release comes in a later phase.

## Requirements
- Windows 10/11, Python 3.12
- VB-Cable installed (https://vb-audio.com/Cable/ — install as administrator, then reboot)
- For the window: Microsoft Edge **WebView2 Runtime**. It ships with Windows 11 and with most
  up-to-date Windows 10 PCs. If it is missing, VoiceMod shows a message with Microsoft's official
  download page (https://developer.microsoft.com/microsoft-edge/webview2/ — "Evergreen
  Bootstrapper") and exits; install it and open VoiceMod again. The console (`--cli`) does not need it.

## Setup (development)
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
pip install -e .
```

## Usage

### Window (default)
```powershell
python -m voicemod                         # opens the VoiceMod window
```
Running without arguments opens the window (900x640) and starts the audio with the remembered
devices (defaults: microphone containing "ROG Delta" -> "CABLE Input"). The window is a single
"liquid glass" screen (Spanish UI, built from `design/voicemod-gui/04-liquid-glass.html`; the page
lives in `src/voicemod/ui/` and only uses local files):

- **Top bar**: status chip (Activo / Bypass / Detenido / Error, plus the estimated latency), live
  **Entrada** / **Salida** level meters (dBFS), **Atajos** (hotkeys sheet) and **Iniciar / Detener**.
- **Dispositivos** card: **Micrófono (entrada)**, **Salida a Discord** (pick "CABLE Input"; in Discord
  choose "CABLE Output") and **Monitor (te escuchas)** lists (long names are shortened with "…"; hover
  for the full name). The monitor list never offers virtual cables (names with CABLE, VB-Audio or
  Voicemeeter) nor the Discord output; if one was saved, the list asks you to pick again. Below, the
  options: **Escucharme** (monitoring on/off), the block size (**Bloque**, read-only here) and, only
  on Windows 11, **Fondo translúcido (Windows 11)**.
- **BYPASS**: amber button; when on, Discord hears your normal voice (shows its hotkey). A one-line
  hint below it reminds that closing the window keeps VoiceMod in the tray.
- **Presets**: the 8 presets with their hotkeys; the selected one is highlighted (dashed while bypass
  is on). Switching is instant and click-free.
- **Ajustes · <preset>**: one slider per parameter of the selected preset (ranges, steps and units
  come from the app; 0-1 values are shown as %). **Restablecer valores** restores the defaults.
- **Atajos globales** sheet: every action with its hotkey; **Cambiar** records a new combination
  (press it; `Esc` cancels; invalid or duplicated combinations show the reason and keep recording),
  **Quitar** clears it, **Listo** closes the sheet.
- If VB-Cable or the microphone is missing (or gets disconnected) a red banner explains it, with a
  **Reintentar** (retry) button. A failed action shows its reason for a few seconds at the bottom.
- Animations are disabled when Windows asks for reduced motion; everything is keyboard-reachable
  with a visible focus ring.
- Layout follows the window width (no horizontal scrolling at any size):
  - **Narrow** (< 640 px): the top bar keeps VoiceMod, the status, **Atajos** (keyboard icon) and
    **Iniciar / Detener**, with the meters below; two tabs, **Efectos y Ajustes** (BYPASS with a
    switch, presets in 2 columns, sliders stacked) and **Dispositivos** (devices and options), switch
    with a click or the arrow keys. The page scrolls vertically if needed.
  - **Medium** (640-1099 px, e.g. the default 900x640): left column with Dispositivos, BYPASS and the
    tray hint; right column with the presets (2 x 4) and Ajustes (2 x 2). The page scrolls
    vertically if it does not fit.
  - **Wide / maximized** (>= 1100 px): the content spans the whole window (no width cap, no scaling);
    wider left column, wide preset cards (2 x 4) and the Ajustes card stretches to the bottom with one
    full-width slider per row (it scrolls inside if the window is short).

- **Closing the window hides it to the tray** (notification area); the audio keeps running. The tray
  icon menu has **Mostrar** (show the window), **Bypass** (toggle normal voice) and **Salir** (stop
  the audio, the hotkeys and the tray, and exit).
- **Monitoring**: hear yourself on a second output (e.g. the ROG Delta headphones) while the
  processed voice keeps going to CABLE Input. Turning it on/off or changing its device never
  interrupts the audio sent to Discord.
- **Global hotkeys** (work even when the window is hidden), configurable from the window:

  | Default | Action |
  | --- | --- |
  | `Ctrl+Alt+B` | Toggle bypass (normal voice) |
  | `Ctrl+Alt+1` ... `Ctrl+Alt+8` | Select preset 1-8 (same order as the table below) |

  A hotkey must include `Ctrl` or `Alt` plus one key (A-Z, 0-9, F1-F24, Space, Tab, Insert, Delete,
  Home, End, PageUp, PageDown, arrows, Pause); duplicates are rejected. Note: on keyboards where
  `Ctrl+Alt` acts as `AltGr` (e.g. Spanish layout), `Ctrl+Alt+1` may also type a character (`|`)
  in the focused app; pick another combination if that bothers you.
- **Fondo translúcido (Windows 11)**: optional, off by default and only offered on Windows 11. It
  shows the system Mica material behind the window; on Windows 10 (or if it fails) the app keeps
  its own background.

Everything (devices, preset and sliders, monitoring, hotkeys, translucent background) is saved to
`%APPDATA%\voicemod\config.json`, shared with the console.

### Console (`--cli`)
Any option (or `--cli`) runs the Phase 2 console instead of the window; behavior is unchanged.
```powershell
python -m voicemod --cli --yes             # console with the remembered devices and preset
python -m voicemod --list-devices          # list WASAPI inputs and outputs
python -m voicemod --pitch 5               # interactive device selection, +5 semitones
python -m voicemod --pitch -4 --yes        # use preselected devices ("ROG Delta" -> "CABLE Input")
python -m voicemod --input 26 --output "CABLE Input" --pitch 7 --blocksize 256
python -m voicemod --list-presets          # presets with their parameters and ranges
python -m voicemod --preset robot --yes    # robot voice with default parameters
python -m voicemod --preset grave --param semitonos=-8 --yes
python -m voicemod --preset eco --param tamano=0.9 --param mezcla=0.5 --yes
python -m voicemod --preset femenina --param formantes=18 --param brillo=60 --param aire=30 --yes
```

| Option | Meaning |
| --- | --- |
| `--cli` | Use the console instead of the window (without arguments the window opens) |
| `--list-devices` | List devices and exit |
| `--input`, `--output` | Device index or part of its name (defaults: `ROG Delta`, `CABLE Input`) |
| `--pitch` | Pitch shift in semitones, -24..24 (0 = original voice); cannot be combined with `--preset` |
| `--preset` | Voice preset: `grave`, `aguda`, `robot`, `radio`, `eco`, `demonio`, `ardilla`, `femenina`; cannot be combined with `--pitch` |
| `--param` | Preset parameter as `nombre=valor` (repeatable), e.g. `--param semitonos=-5` |
| `--list-presets` | List presets with their parameters and ranges, and exit |
| `--blocksize` | Audio block size in samples (default 256) |
| `--samplerate` | Sample rate (default 48000) |
| `--host-api` | Audio host API (default `Windows WASAPI`) |
| `-y`, `--yes` | Do not ask; use the preselected devices |
| `-v`, `--verbose` | Debug output (buffer underruns/overruns on exit) |

Press **Ctrl+C** to stop. The last selection (devices, block size, pitch or preset and its
parameters) is saved to `%APPDATA%\voicemod\config.json`; running without `--pitch`/`--preset`
resumes it, including the saved parameters. An explicit `--preset NAME` always starts from that
preset's default parameters (plus any `--param`). Invalid values (unknown preset or parameter, out-of-range value, `--preset` together
with `--pitch`) exit with code 2 and a message, without touching the config.

### Presets

| Key | `--preset` | Name | Parameters (range, default) | Chain |
| --- | --- | --- | --- | --- |
| 1 | `grave` | Grave | `semitonos` -12..-1 (-5) | pitch down + gentle low-pass (4.5 kHz) |
| 2 | `aguda` | Aguda | `semitonos` 1..12 (4) | pitch up |
| 3 | `robot` | Robot | `frecuencia` 30..200 Hz (80), `intensidad` 0..1 (1) | ring modulator (sine carrier, dry/wet) |
| 4 | `radio` | Radio/Teléfono | `intensidad` 0..1 (0.5) | 300-3400 Hz band-pass + distortion + gain compensation |
| 5 | `eco` | Eco/Cueva | `tamano` 0..1 (0.6), `mezcla` 0..1 (0.4) | delay + reverb |
| 6 | `demonio` | Demonio | `semitonos` -12..-4 (-7), `intensidad` 0..1 (0.5) | pitch down + distortion + low-pass (3 kHz) |
| 7 | `ardilla` | Ardilla | `semitonos` 6..12 (9) | pitch up + high-pass (200 Hz) |
| 8 | `femenina` | Voz femenina | `tono` 3..8 st (5), `formantes` 0..25 % (15), `brillo` 0..100 (50), `aire` 0..100 (20) | pitch up with independent formant shift + soft breath noise (2-8 kHz, follows your voice, by `aire`) + high-pass (130 Hz) + soft cut at 300 Hz + presence boost 3-6 kHz (0 to +6 dB by `brillo`) |

#### Voz femenina: tuning

`tono` raises the pitch (semitones). `formantes` moves the spectral envelope (the vocal tract
"size") up independently of the pitch: `0` keeps your own formants, `15` (default) sounds like a
shorter vocal tract. `brillo` adds presence at 3-6 kHz. `aire` adds a soft breath noise in the
highs (2-8 kHz) whose level follows your voice: it is silent when you are silent (no constant
hiss), `0` adds nothing and `100` sits about 15 dB below the voice. Pitch and formants run in the
same phase vocoder as the other pitch presets, and the breath adds no delay, so the preset adds
the same 16 ms (768 samples at 48 kHz).

- Sounds like a chipmunk ("ardilla") -> lower `formantes` (e.g. 8-10) and/or `tono` (4).
- Sounds like a man speaking high ("hombre agudo") -> raise `formantes` (18-22), keep `tono` at 5-6.
- Too dull or muffled -> raise `brillo`; harsh "s" sounds -> lower it.
- Still sounds male or harsh -> `aire` 20-40 softens the voice (suaviza); higher values sound
  whispered (susurrado).

Try it: `python -m voicemod --preset femenina --yes`, speak, then press `+`/`-` to step `tono`.

### Hotkeys (while running, in the console window)

| Key | Action |
| --- | --- |
| `1`-`8` | Switch to that preset (default parameters) — also turns bypass off |
| `b` or `0` | Toggle bypass (normal voice); turning it off restores the last preset |
| `+` / `-` | Step the preset's first parameter (stays within its range) |
| `Ctrl+C` | Stop |

Every change crossfades over ~30 ms (no clicks, no audio gap) and is logged. If a change cannot
be applied (the new effect fails to build or to run, or the config cannot be saved), a warning is
logged and the current effect keeps playing; the session never stops because of a hotkey. If the
new effect fails while running, the previous preset (and bypass state) is restored: `+`/`-` step
that preset again and it is what gets saved for the next start.

The pitch presets (`grave`, `aguda`, `demonio`, `ardilla`, `femenina`) include a fixed level
compensation so that, with default parameters, speech comes out at about the same loudness as it
goes in (within ±1.5 dB on a synthetic speech test signal). Other parameter values can still be
somewhat louder or quieter; there is no automatic gain control.

In Discord: *User Settings → Voice & Video → Input Device → CABLE Output (VB-Audio Virtual Cable)*.

## Compilar el .exe
Build `dist\VoiceMod.exe` (single file, no console window, own icon) with PyInstaller:
```powershell
.venv\Scripts\activate
pip install -r requirements-dev.txt
python tools/build_exe.py                  # prints the .exe path and size when done
```
- The PyInstaller options come from `tools/build_exe.py` (no `.spec` is committed; the generated one
  stays in `build/`). `dist/`, `build/`, `*.exe` and `*.spec` are git-ignored: **never commit the .exe**.
- The icon `assets/voicemod.ico` (16-256 px) is generated from the tray icon drawing with
  `python tools/make_icon.py`; regenerate it only if that drawing changes.
- The build puts `C:\Windows\System32` first on `PATH`, so PyInstaller copies the system C++ runtime
  (`MSVCP140.dll`) instead of an older copy from another folder on `PATH` (an old one made the .exe
  crash inside pedalboard).
- The .exe opens the window directly (it has no console, so `--cli` is only available with
  `python -m voicemod --cli`).

### Logs
The window (and the .exe) log to `%APPDATA%\voicemod\logs\voicemod.log` (rotating: 1 MB x 3 backups),
including unhandled errors with their traceback. A native crash (e.g. inside an audio DLL) leaves the
Python stack in `%APPDATA%\voicemod\logs\voicemod-crash.log` (normally empty). Attach both files when
reporting a problem. The configuration stays in `%APPDATA%\voicemod\config.json`.

### Windows SmartScreen
The .exe is not code-signed, so the first time Windows may show "Windows protegió su PC". Click
**Más información → Ejecutar de todas formas** ("More info → Run anyway").

## Tests
```powershell
python -m pytest -q
```
