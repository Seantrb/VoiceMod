# ProjectVoice — Modulador de voz en tiempo real para Discord

App de escritorio para Windows que modula la voz en tiempo real y la envía a Discord.

## Objetivo
App que captura el micrófono, aplica efectos de voz en tiempo real y envía el audio procesado a un micrófono virtual (VB-Cable). En Discord se selecciona "CABLE Output" como micrófono. Se distribuye como .exe descargable desde GitHub Releases.

## Entorno del usuario
- Windows 11, Python 3.12, Git, cuenta de GitHub.
- Micrófono: audífonos ASUS ROG Delta (USB). Aparecen como dispositivo de audio con "ROG Delta" en el nombre. Puede que tenga activa la cancelación de ruido de Armoury Crate.
- VB-Cable instalado: la app debe escribir en "CABLE Input".
- Usa los mismos ROG Delta como salida para escuchar.

## Stack
- Audio: pedalboard (Spotify) para efectos. Streaming en tiempo real: **sounddevice + numpy** (ver "Decisión de audio").
- GUI (fase 3): **pywebview** (ventana nativa con HTML/CSS/JS sobre Edge WebView2) — cambio decidido por el
  usuario para lograr el estilo "liquid glass" real con CSS `backdrop-filter` (customtkinter no puede: Tk no
  tiene transparencia por widget ni desenfoque de fondo). Funciona en Windows 10 y 11; si falta el runtime de
  WebView2, la app debe avisar con un mensaje claro y el enlace oficial de Microsoft. El vidrio desenfoca el
  fondo propio de la app (no el escritorio) para verse igual en W10 y W11. El motor de audio no cambia: la
  GUI habla con un controlador Python (expuesto a JS con la API de pywebview).
- Atajo de teclado global (fase 3): pynput.
- Empaquetado (fase 4): PyInstaller, modo onefile, sin consola.
- CI (fase 5): GitHub Actions en windows-latest que compile el .exe al hacer push de un tag v* y lo adjunte a un GitHub Release.

## Decisión de audio: sounddevice + numpy (no pedalboard.io.AudioStream)
- `pedalboard.io.AudioStream` sólo abre **un** dispositivo de entrada y **uno** de salida. El monitoreo
  (escucharse en los ROG Delta además de mandar a CABLE Input) necesita **dos salidas simultáneas**,
  así que AudioStream no alcanza.
- Con sounddevice (PortAudio) se abre un `InputStream` (micrófono) y N `OutputStream` (CABLE Input, monitor).
  El callback de entrada procesa el bloque con la cadena de pedalboard (`board(x, sr, reset=False)`) y lo
  copia a un ring buffer preasignado por cada salida; cada callback de salida lee de su ring buffer.
- Por qué no un único stream dúplex: el micrófono USB y VB-Cable tienen relojes distintos (deriva de clock);
  el ring buffer absorbe la deriva (descarta lo más viejo si sobra, rellena con silencio si falta) a costa de
  ~1 bloque de latencia extra (≈5 ms con 256 muestras a 48 kHz). Además, permite agregar el monitor sin
  tocar el camino principal.
- Host API preferida: WASAPI (menor latencia que MME y nombres completos; MME trunca a 31 caracteres),
  con `auto_convert` para tolerar diferencias de sample rate en modo compartido.

## Hallazgos medidos (Fase 1) — no volver a tropezar
- **`pedalboard.PitchShift` no sirve en tiempo real**: con `reset=False` acumula ~51 700 muestras
  (~1,08 s a 48 kHz) antes de emitir salida. El cambio de tono usa `effects.PitchShifter`, un phase
  vocoder propio (Bernsee; frame 1024, hop 256 → 16 ms de latencia, ~0,1 ms de CPU por bloque).
  Se descartó también el shifter por líneas de retardo: reparte la energía en bandas laterales ("trémolo").
- Ojo en Fase 2: los plugins de pedalboard con latencia interna pueden devolver **menos muestras**
  que las recibidas en streaming; envolverlos para garantizar largo de bloque constante.
- **WASAPI entrega callbacks en ráfagas** (~2 bloques de 256 juntos cada ~10,6 ms). El `RingBuffer`
  es un jitter buffer: priming a 2 bloques, re-priming tras underrun, recorte por high-water (6 bloques).
  Con un ring "tonto" de 3 bloques hubo ~90 underruns en 4 s; con el jitter buffer, 0 en 10 s.
- WASAPI compartido no baja de ~22 ms por lado (pedir `latency=0.003` no cambia nada). Presupuesto
  medido con bloque 256: 22 + 5,3 + 16 + 10,7 + 22 ≈ 76 ms (< 80 ms). El modo exclusivo bajaría la
  latencia pero bloquea el dispositivo para otras apps.
- Fase 2: los cambios de preset/bypass pasan por `ChainSwitcher` (crossfade equal-power ~30 ms, la rampa
  de entrada espera la latencia de la cadena nueva). Toda cadena que vuelve a sonar se resetea **en el hilo
  de audio** antes del fade (si no, Eco reproduce cola vieja). Nunca procesar/resetear una cadena desde el
  hilo principal mientras el de audio pueda usarla; las cadenas se construyen fuera del callback.
- El phase vocoder da niveles distintos para senos puros según frecuencia/desplazamiento (220 Hz +5 st
  ≈ -8 dB); con voz real debería promediarse. Revisar si el usuario reporta saltos de volumen.
- Formantes (preset "Voz femenina"): pedalboard.PitchShift no controla formantes; pylibrb (Rubber Band R3)
  agrega 45-95 ms y pyworld no es streaming (>=40-50 ms, 2,8 ms CPU/bloque). Se usa el phase vocoder propio
  con envolvente cepstral (lifter 3 ms) y `formant_ratio`: 16 ms, sin dependencias nuevas. El lifter de 3 ms
  vale para voces con fundamental < ~330 Hz; el pasa-altos va después del vocoder (antes, movía F1).
- La consola de Windows puede ser cp1252: no usar caracteres fuera de cp1252 en mensajes (stdout
  se reconfigura con `errors="replace"`).

## Arquitectura
```
src/voicemod/
  audio_engine.py   # captura, procesamiento y salida; hilo de audio separado de la GUI
  effects.py        # presets como funciones/objetos que construyen una cadena de pedalboard
  devices.py        # listar dispositivos, buscar por nombre, recordar selección
  config.py         # guardar/cargar config en %APPDATA%\voicemod\config.json
  gui.py
  main.py
tests/
.github/workflows/release.yml
requirements.txt, .gitignore, README.md
```

## Requisitos clave
- Latencia objetivo: menos de 80 ms de punta a punta. El tamaño de buffer debe ser configurable.
- Nada de trabajo pesado ni allocations innecesarias dentro del callback de audio.
- Cambiar de preset en caliente sin cortar el audio ni generar clics.
- Botón/estado de bypass (voz normal).
- Manejar con un mensaje claro si VB-Cable no está instalado o si se desconecta el micrófono.
- El .exe NUNCA se commitea: .gitignore debe excluir dist/, build/, *.exe, *.spec generados y venv.
- Código con type hints, logging en lugar de prints, y comentarios en español.

## Presets (fase 2)
Grave, Aguda, Robot, Radio/Teléfono, Eco/Cueva, Demonio, Ardilla. Cada uno con 1-2 parámetros ajustables (p. ej. semitonos, intensidad).

## Roadmap
1. Prototipo de consola: listar dispositivos, elegir entrada (preseleccionar el que contenga "ROG Delta") y salida (preseleccionar "CABLE Input"), aplicar cambio de tono configurable por argumento, reportar la latencia estimada. Ctrl+C para salir limpio.
2. Presets de efectos.
3. GUI: selección de dispositivos, botones de presets, sliders, bypass, monitoreo on/off, atajo de teclado.
4. Empaquetado con PyInstaller y prueba del .exe.
5. GitHub Actions + README (instalación de VB-Cable con enlace oficial, configuración en Discord incluyendo apagar Krisp y la cancelación de eco, aviso de SmartScreen) + primer Release v0.1.0.

## Forma de trabajar
- Entorno virtual en `.venv`; instalar dependencias sólo ahí. Pedir confirmación antes de instalar algo fuera del venv.
- Al terminar cada fase: detenerse, explicar exactamente cómo probarla (comandos y qué se debe escuchar) y esperar confirmación antes de seguir.
- Un commit por fase, en formato Conventional Commits.
- Seguimiento de tareas: `odd/tasks/voice-modulator.md`.

## Comandos útiles
```powershell
.venv\Scripts\activate
python -m pytest -q                      # tests
pip install -r requirements-dev.txt; pip install -e .
python -m voicemod --list-devices
python -m voicemod --pitch 5 -v          # -v muestra underruns/overruns al salir
```
