# voicemod

Real-time voice modulator for Windows: captures your microphone, applies voice effects and
sends the result to a virtual microphone ([VB-Cable](https://vb-audio.com/Cable/)) that you
select in Discord as "CABLE Output".

> Status: **Phase 1 — console prototype** (pitch shift only). GUI, presets and the `.exe`
> release come in later phases.

## Requirements
- Windows 10/11, Python 3.12
- VB-Cable installed (https://vb-audio.com/Cable/ — install as administrator, then reboot)

## Setup (development)
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
pip install -e .
```

## Usage (phase 1)
```powershell
python -m voicemod --list-devices          # list WASAPI inputs and outputs
python -m voicemod --pitch 5               # interactive device selection, +5 semitones
python -m voicemod --pitch -4 --yes        # use preselected devices ("ROG Delta" -> "CABLE Input")
python -m voicemod --input 26 --output "CABLE Input" --pitch 7 --blocksize 256
```

| Option | Meaning |
| --- | --- |
| `--list-devices` | List devices and exit |
| `--input`, `--output` | Device index or part of its name (defaults: `ROG Delta`, `CABLE Input`) |
| `--pitch` | Pitch shift in semitones, -24..24 (0 = original voice) |
| `--blocksize` | Audio block size in samples (default 256) |
| `--samplerate` | Sample rate (default 48000) |
| `--host-api` | Audio host API (default `Windows WASAPI`) |
| `-y`, `--yes` | Do not ask; use the preselected devices |
| `-v`, `--verbose` | Debug output (buffer underruns/overruns on exit) |

Press **Ctrl+C** to stop. The last selection is saved to `%APPDATA%\voicemod\config.json`.

In Discord: *User Settings → Voice & Video → Input Device → CABLE Output (VB-Audio Virtual Cable)*.

## Tests
```powershell
python -m pytest -q
```
