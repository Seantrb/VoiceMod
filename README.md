# VoiceMod

Cambiador de voz en tiempo real para Windows, pensado para **Discord**. VoiceMod toma tu micrófono,
le aplica un efecto de voz al instante y lo envía a un micrófono virtual
([VB-Cable](https://vb-audio.com/Cable/)). En Discord eliges ese micrófono virtual y todos te
escuchan con la voz modificada.

**Qué incluye**

- **8 voces (presets)**: Grave, Aguda, Robot, Radio/Teléfono, Eco/Cueva, Demonio, Ardilla y
  **Voz femenina** (cambia el tono y, por separado, los formantes, para que no suene a "ardilla").
- **Cambio en caliente**: pasas de una voz a otra mientras hablas, sin cortes ni clics.
- **Bypass**: un botón (o un atajo) para volver a tu voz normal al instante.
- **Escucharme**: te oyes a ti mismo en tus audífonos mientras hablas.
- **Atajos de teclado globales** configurables (funcionan aunque la ventana esté oculta).
- **Bandeja del sistema**: al cerrar la ventana sigue funcionando en segundo plano.
- Interfaz "liquid glass" en español y, en Windows 11, un **fondo translúcido** opcional.
- Todo funciona en tu PC: **no usa internet** y no envía nada a ningún sitio.

## Requisitos

- **Windows 10 u 11 de 64 bits.**
- **VB-Cable** (gratis), descargado de su sitio oficial: https://vb-audio.com/Cable/
- **Microsoft Edge WebView2 Runtime**: ya viene con Windows 11 y con la mayoría de los Windows 10
  actualizados. Si falta, VoiceMod te avisa con el enlace oficial de Microsoft:
  https://developer.microsoft.com/microsoft-edge/webview2/ (elige "Evergreen Bootstrapper").
- Un **micrófono** (USB, de audífonos, integrado...).

## Instalación paso a paso

1. **Instala VB-Cable**
   - Descarga el ZIP desde https://vb-audio.com/Cable/ y descomprímelo.
   - Clic derecho en `VBCABLE_Setup_x64.exe` → **Ejecutar como administrador** → **Install Driver**.
   - **Reinicia Windows.**
2. **Descarga VoiceMod**
   - Entra en https://github.com/Seantrb/VoiceMod/releases, abre la versión más reciente y, en
     *Assets*, descarga **VoiceMod.exe**. No necesita instalación: guárdalo donde quieras.
3. **Aviso de SmartScreen** (la primera vez)
   - Windows puede mostrar "Windows protegió su PC". Pulsa **Más información** → **Ejecutar de todas
     formas**.
   - ¿Por qué? El .exe no tiene firma digital (un certificado de firma de código es de pago), así que
     Windows no reconoce al autor. No es un aviso de virus.
4. **Primera vez que lo abres**
   - En **Dispositivos** elige tu **Micrófono (entrada)** y, en **Salida a Discord**, **CABLE Input**.
     Si no encuentra tu micrófono, verás un aviso rojo: elige el tuyo en la lista y pulsa
     **Reintentar**.
   - Elige una voz en **Presets** y habla: las barras **Entrada** / **Salida** se mueven.
   - VoiceMod recuerda todo para la próxima vez.

## Configurar Discord

En Discord: **Ajustes de usuario → Voz y vídeo**.

1. **Dispositivo de entrada**: **CABLE Output (VB-Audio Virtual Cable)**.
2. Apaga lo que "limpia" la voz, porque estropea los efectos (Robot, Eco, Voz femenina...):
   - **Supresión de ruido / Krisp**: desactivada (o "Ninguna").
   - **Cancelación de eco**: desactivada.
   - **Control automático de ganancia**: desactivado.
3. **Sensibilidad de entrada**: desactiva "Determinar automáticamente la sensibilidad de entrada" y
   ajusta la barra para que se active cuando hablas y no con el ruido de fondo. (O usa *Pulsar para
   hablar*.)
4. Usa **Prueba de micrófono** ("Vamos a comprobarlo") para oírte con el efecto.

> Si tus audífonos tienen su propia cancelación de ruido (p. ej. Armoury Crate en ASUS), también
> puede alterar los efectos; prueba a desactivarla si la voz suena rara.

## Cómo se usa

- **Dispositivos**: micrófono, **Salida a Discord** (siempre *CABLE Input*) y **Monitor** (dónde te
  escuchas).
- **Presets**: haz clic en una voz; el cambio es instantáneo.
- **Ajustes**: un deslizador por cada parámetro de la voz elegida; **Restablecer valores** vuelve a
  los valores por defecto.
- **BYPASS**: tu voz normal en Discord (sin cerrar nada). Púlsalo otra vez para volver al efecto.
- **Escucharme**: te oyes en el dispositivo **Monitor** (tus audífonos). La lista no ofrece cables
  virtuales ni la salida de Discord, para no crear eco. Activarlo o cambiarlo no corta el audio que
  llega a Discord.
- **Iniciar / Detener**: arranca o para el audio.

### Las 8 voces

| # | Voz | Parámetros (rango, valor por defecto) |
| --- | --- | --- |
| 1 | Grave | Semitonos -12..-1 (-5) |
| 2 | Aguda | Semitonos 1..12 (4) |
| 3 | Robot | Frecuencia 30..200 Hz (80), Intensidad 0..100 % (100 %) |
| 4 | Radio/Teléfono | Intensidad 0..100 % (50 %) |
| 5 | Eco/Cueva | Tamaño 0..100 % (60 %), Mezcla 0..100 % (40 %) |
| 6 | Demonio | Semitonos -12..-4 (-7), Intensidad 0..100 % (50 %) |
| 7 | Ardilla | Semitonos 6..12 (9) |
| 8 | Voz femenina | Tono 3..8 st (5), Formantes 0..25 % (15), Brillo 0..100 (50), Aire 0..100 (20) |

**Voz femenina, consejos**: si suena a "ardilla", baja **Formantes** (8-10) o **Tono** (4); si suena
a "hombre agudo", sube **Formantes** (18-22) con Tono 5-6; si suena apagada, sube **Brillo**; **Aire**
20-40 la suaviza (más alto suena a susurro).

### Atajos de teclado

Funcionan en cualquier programa, aunque la ventana esté oculta:

| Atajo (por defecto) | Acción |
| --- | --- |
| `Ctrl+Alt+B` | Bypass (voz normal) on/off |
| `Ctrl+Alt+1` ... `Ctrl+Alt+8` | Elegir la voz 1-8 (orden de la tabla) |

Para cambiarlos: botón **Atajos** → **Cambiar** junto a la acción → pulsa la nueva combinación
(`Esc` cancela). **Quitar** borra un atajo y **Listo** cierra el panel. Cada atajo debe llevar `Ctrl`
o `Alt` más una tecla; no se permiten repetidos.

> **Teclado en español**: `Ctrl+Alt` funciona como `AltGr`, así que `Ctrl+Alt+1` también puede
> escribir `|` en el programa activo. Si te molesta, elige otra combinación (p. ej. `Ctrl+Alt+F1`).

### Bandeja del sistema

Cerrar la ventana **no** cierra VoiceMod: se queda en la bandeja (junto al reloj) y la voz sigue
funcionando. Clic derecho en el icono: **Mostrar**, **Bypass** o **Salir** (este sí lo cierra).

### Fondo translúcido (Windows 11)

Opción en **Dispositivos**, desactivada por defecto y solo visible en Windows 11: muestra el
material Mica del sistema detrás de la ventana.

### Latencia

El retraso total es de unos **76 ms** (menos de 80 ms) con el bloque por defecto de 256 muestras.
VoiceMod usa WASAPI en modo compartido, así que otras apps pueden seguir usando tu micrófono y
audífonos; la mayor parte del retraso lo pone el propio Windows (~22 ms por dispositivo).

## Solución de problemas

- **En Discord no se oye nada**: comprueba que VoiceMod está **Activo** (no *Detenido*), que la
  **Salida a Discord** es *CABLE Input* y que en Discord la entrada es *CABLE Output*. Revisa la
  sensibilidad de entrada de Discord y que la barra **Salida** de VoiceMod se mueve al hablar.
- **Aviso rojo "No se encontró la salida 'CABLE Input'"**: VB-Cable no está instalado (o falta
  reiniciar). Instálalo como administrador desde https://vb-audio.com/Cable/, reinicia y pulsa
  **Reintentar**.
- **Aviso rojo de micrófono**: el micrófono no se encuentra o se desconectó. Conéctalo o elige otro
  en la lista y pulsa **Reintentar**.
- **Mensaje de WebView2 al abrir**: instala el runtime desde
  https://developer.microsoft.com/microsoft-edge/webview2/ ("Evergreen Bootstrapper") y abre
  VoiceMod otra vez.
- **AirPods u otros audífonos Bluetooth**: cuando Windows usa su micrófono, pasa a un modo de
  llamada de baja calidad (audio "de teléfono") tanto para hablar como para escuchar. Para mejor
  calidad usa un micrófono USB o con cable; si usas Bluetooth, mejor solo para escuchar.
- **Me escucho con eco o doble**: en **Monitor** elige tus audífonos (no los parlantes) o apaga
  **Escucharme**.
- **Registros (logs)**: `%APPDATA%\voicemod\logs\voicemod.log` (y `voicemod-crash.log` si hubo un
  cierre inesperado). Adjúntalos si reportas un problema.
- **Configuración**: `%APPDATA%\voicemod\config.json`. Si algo queda raro, cierra VoiceMod (Salir)
  y borra ese archivo para empezar de cero.

## Privacidad

Todo el procesamiento ocurre en tu PC. VoiceMod no se conecta a internet, no graba y no envía tu
voz ni ningún dato a ningún sitio; solo guarda su configuración y sus registros en
`%APPDATA%\voicemod`.

---

## Para desarrolladores

### Ejecutar desde el código

Requiere Python 3.12.
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
pip install -e .
python -m voicemod                         # abre la ventana
```

### Tests
```powershell
python -m pytest -q
```
No necesitan dispositivos de audio (usan dobles de prueba). Un test de `ui/devices.js` se omite si
Node.js no está instalado.

### Consola (`--cli`)

Cualquier opción (o `--cli`) usa la consola en lugar de la ventana:
```powershell
python -m voicemod --cli --yes             # dispositivos y voz recordados
python -m voicemod --list-devices          # entradas y salidas WASAPI
python -m voicemod --list-presets          # voces con sus parámetros y rangos
python -m voicemod --pitch 5 -v            # +5 semitonos; -v muestra underruns/overruns al salir
python -m voicemod --preset robot --yes
python -m voicemod --preset grave --param semitonos=-8 --yes
python -m voicemod --preset femenina --param formantes=18 --param brillo=60 --param aire=30 --yes
python -m voicemod --input 26 --output "CABLE Input" --pitch 7 --blocksize 256
```

| Opción | Significado |
| --- | --- |
| `--cli` | Consola en vez de ventana |
| `--list-devices` / `--list-presets` | Lista dispositivos / voces y sale |
| `--input`, `--output` | Índice o parte del nombre (por defecto `ROG Delta` y `CABLE Input`) |
| `--pitch` | Semitonos -24..24; no se combina con `--preset` |
| `--preset` | `grave`, `aguda`, `robot`, `radio`, `eco`, `demonio`, `ardilla`, `femenina` |
| `--param` | `nombre=valor` (repetible); los rangos de 0..1 se escriben como 0..1, no en % |
| `--blocksize` / `--samplerate` | Bloque (256 por defecto) / frecuencia de muestreo (48000) |
| `--host-api` | API de audio (por defecto `Windows WASAPI`) |
| `-y`, `--yes` | Usa los dispositivos preseleccionados sin preguntar |
| `-v`, `--verbose` | Salida de depuración |

Teclas mientras corre: `1`-`8` voz, `b` o `0` bypass, `+`/`-` primer parámetro, `Ctrl+C` salir.
Valores inválidos terminan con código 2 y un mensaje, sin tocar la configuración. La consola comparte
`%APPDATA%\voicemod\config.json` con la ventana.

### Compilar el .exe
```powershell
.venv\Scripts\activate
pip install -r requirements-dev.txt
python tools/build_exe.py                  # genera dist\VoiceMod.exe (un archivo, sin consola)
```
- Las opciones de PyInstaller están en `tools/build_exe.py` (no hay `.spec` commiteado).
- El script pone `C:\Windows\System32` primero en el `PATH` para que PyInstaller copie el
  `MSVCP140.dll` del sistema y no una copia vieja de otra carpeta del `PATH` (una vieja hacía que el
  .exe se cerrara dentro de pedalboard).
- El icono `assets/voicemod.ico` se genera con `python tools/make_icon.py`.
- `dist/`, `build/`, `*.exe` y `*.spec` están en `.gitignore`: **el .exe nunca se commitea**.

### Publicar una versión (Release)

El workflow `.github/workflows/release.yml` (GitHub Actions, `windows-latest`) corre los tests,
compila el .exe y crea el Release con `VoiceMod.exe` adjunto cuando se sube un tag `v*`. Falla si el
tag no coincide con la versión del paquete.

1. Sube la versión en **los dos** sitios: `version` en `pyproject.toml` y `__version__` en
   `src/voicemod/__init__.py` (p. ej. `0.1.0`).
2. Haz merge a `main` y sube `main`.
3. Crea y sube el tag desde `main`:
   ```powershell
   git tag v0.1.0
   git push origin v0.1.0
   ```
4. En la pestaña **Actions** del repositorio espera a que termine "Release"; el Release
   "VoiceMod v0.1.0" aparece en https://github.com/Seantrb/VoiceMod/releases con `VoiceMod.exe`.

Para una prueba sin publicar: **Actions → Release → Run workflow**; compila y deja el .exe como
artefacto (`VoiceMod-exe`) sin crear Release.
