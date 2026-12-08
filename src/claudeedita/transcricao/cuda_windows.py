"""No Windows, mostra ao faster-whisper (CTranslate2) as bibliotecas CUDA.

O PyTorch CUDA para Windows já traz cublas64_12.dll e cudnn64_9.dll em
torch/lib. O CTranslate2 precisa das mesmas, mas não sabe onde estão: aqui só
acrescentamos essa pasta à busca de DLLs do Windows. Evita baixar ~1,2 GB de
pacotes NVIDIA duplicados. Fora do Windows, não faz nada.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

_feito = False


def pasta_libs_torch() -> Path | None:
    spec = importlib.util.find_spec("torch")  # não importa o torch (é lento)
    if not spec or not spec.origin:
        return None
    pasta = Path(spec.origin).parent / "lib"
    return pasta if (pasta / "cublas64_12.dll").exists() else None


def preparar() -> bool:
    """Devolve True se a pasta foi registrada (ou já estava)."""
    global _feito
    if _feito:
        return True
    if sys.platform != "win32":
        return False
    pasta = pasta_libs_torch()
    if not pasta:
        return False
    os.add_dll_directory(str(pasta))
    os.environ["PATH"] = str(pasta) + os.pathsep + os.environ.get("PATH", "")
    _feito = True
    return True
