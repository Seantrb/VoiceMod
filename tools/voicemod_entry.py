"""Script de entrada del .exe (PyInstaller): abre siempre la ventana.

El .exe se compila sin consola, así que no tiene sentido el modo --cli: se ignoran los argumentos
y se llama directo al lanzador de la ventana (no se usa `python -m voicemod`).
"""

import sys

from voicemod.main import launch_gui

if __name__ == "__main__":
    sys.exit(launch_gui())
