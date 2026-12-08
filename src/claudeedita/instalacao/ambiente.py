"""Ambiente Python do editor, montado pelo `uv` a partir do uv.lock.

- Exatamente UMA variante do PyTorch: `cu126` (GPU NVIDIA) ou `cpu`.
- `--locked`: instala só as versões travadas; o uv confere o SHA-256 de cada
  pacote contra o uv.lock e recusa qualquer diferença.
- Python, cache e venv ficam na pasta escolhida (ex.: D:\\ClaudeEdita): nada
  vai para o disco C:. Cache e venv no mesmo disco = hardlinks, sem duplicar.
"""

from __future__ import annotations

import os
from pathlib import Path

VARIANTES = ("cu126", "cpu")


def variaveis(pasta_inst: Path) -> dict[str, str]:
    """Variáveis de ambiente que mantêm tudo dentro da pasta de instalação."""
    prog = pasta_inst / "programa"
    return {
        "UV_CACHE_DIR": str(prog / "cache"),
        "UV_PYTHON_INSTALL_DIR": str(prog / "python"),
        "UV_PYTHON_BIN_DIR": str(prog / "python" / "bin"),  # nada em ~/.local/bin
        "UV_PYTHON_PREFERENCE": "only-managed",  # não usa outro Python do PC
        "UV_LINK_MODE": "hardlink",
        "UV_NO_PROGRESS": "1",
        "HF_HOME": str(pasta_inst / "dados" / "hf"),  # nada de cache no C:
        "TORCH_HOME": str(pasta_inst / "dados" / "torch"),
        # temporários e caches genéricos também dentro da pasta (nada em %TEMP% ou ~)
        "TEMP": str(pasta_inst / "dados" / "temp"),
        "TMP": str(pasta_inst / "dados" / "temp"),
        "TMPDIR": str(pasta_inst / "dados" / "temp"),
        "XDG_CACHE_HOME": str(pasta_inst / "dados" / "cache"),
        "MPLCONFIGDIR": str(pasta_inst / "dados" / "matplotlib"),
        "CLAUDEEDITA_DADOS": str(pasta_inst),
    }


def comando_sync(uv: Path, pasta_versao: Path, variante: str) -> list[str]:
    if variante not in VARIANTES:
        raise ValueError(f"variante inválida: {variante} (use {' ou '.join(VARIANTES)})")
    return [str(uv), "sync", "--locked", "--no-dev", "--python", "3.12",
            "--project", str(pasta_versao), "--extra", "whisperx", "--extra", variante]


def pasta_ffmpeg(pasta_inst: Path) -> Path:
    return pasta_inst / "programa" / "ffmpeg"


def ambiente_processo(pasta_inst: Path) -> dict[str, str]:
    """Ambiente dos processos do editor: variáveis acima + FFmpeg instalado no PATH
    (só deste processo; o PATH do Windows não é alterado)."""
    env = dict(os.environ)
    env.update(variaveis(pasta_inst))
    (pasta_inst / "dados" / "temp").mkdir(parents=True, exist_ok=True)
    env["PATH"] = str(pasta_ffmpeg(pasta_inst)) + os.pathsep + env.get("PATH", "")
    return env
