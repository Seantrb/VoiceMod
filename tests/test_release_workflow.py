"""Comprueba el workflow de release (Fase 5) con aserciones de texto (sin PyYAML)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

import voicemod

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"


@pytest.fixture(scope="module")
def workflow() -> str:
    assert WORKFLOW.is_file(), f"falta {WORKFLOW}"
    return WORKFLOW.read_text(encoding="utf-8")


def test_se_dispara_con_tags_v(workflow: str) -> None:
    assert re.search(r"^on:\s*$", workflow, re.M)
    assert re.search(r"tags:\s*\n\s*-\s*[\"']v\*[\"']", workflow)
    assert "workflow_dispatch" in workflow


def test_corre_en_windows_latest_con_python_312(workflow: str) -> None:
    assert re.search(r"runs-on:\s*windows-latest", workflow)
    assert re.search(r"uses:\s*actions/setup-python@v\d+", workflow)
    assert re.search(r"python-version:\s*[\"']?3\.12[\"']?", workflow)


def test_permiso_contents_write(workflow: str) -> None:
    assert re.search(r"permissions:\s*\n\s*contents:\s*write", workflow)


def test_instala_dependencias(workflow: str) -> None:
    assert "requirements.txt" in workflow
    assert "requirements-dev.txt" in workflow


def test_tests_antes_de_compilar(workflow: str) -> None:
    tests = workflow.find("pytest -q")
    build = workflow.find("python tools/build_exe.py")
    assert tests != -1, "falta 'pytest -q'"
    assert build != -1, "falta 'python tools/build_exe.py'"
    assert tests < build


def test_adjunta_el_exe(workflow: str) -> None:
    assert re.search(r"Test-Path\s+dist[\\/]VoiceMod\.exe", workflow), "no verifica que exista el .exe"
    assert re.search(r"uses:\s*actions/upload-artifact@v\d+", workflow)
    assert re.search(r"uses:\s*softprops/action-gh-release@v\d+", workflow)
    assert re.search(r"files:\s*dist/VoiceMod\.exe", workflow)
    assert "startsWith(github.ref, 'refs/tags/v')" in workflow
    assert "name: VoiceMod ${{ github.ref_name }}" in workflow
    assert "generate_release_notes: true" in workflow


def test_verifica_version_del_tag(workflow: str) -> None:
    assert "__version__" in workflow
    assert "pyproject.toml" in workflow
    assert "GITHUB_REF_NAME" in workflow
    # La verificación va antes de compilar.
    assert workflow.find("GITHUB_REF_NAME") < workflow.find("python tools/build_exe.py")


def test_acciones_fijadas_a_version_mayor(workflow: str) -> None:
    usos = re.findall(r"uses:\s*(\S+)", workflow)
    assert usos
    for uso in usos:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@v\d+", uso), uso


def test_version_del_paquete() -> None:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == voicemod.__version__ == "0.1.0"
