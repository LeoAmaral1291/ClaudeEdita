"""Teste no Windows LIMPO (CI, sem placa NVIDIA, sem CUDA instalado): as bibliotecas
CUDA que vêm dentro do PyTorch cu126 são encontradas e carregadas pelo editor,
sem depender de nenhuma instalação anterior do CUDA.

Sem placa, o esperado é: todas as DLLs carregam; o CTranslate2 importa e conta 0
placas; pedir CUDA dá erro de "sem placa/driver" — nunca de DLL ausente.
"""

from __future__ import annotations

import ctypes
import os
import sys

from claudeedita.transcricao import cuda_windows

DLLS = ["cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll", "cudnn64_9.dll",
        "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll"]
SINAIS_DLL = ("dll", "could not load", "cannot load", "not found", "no such file",
              "error loading", "winerror 126")


def main() -> int:
    falhas = 0
    assert sys.platform == "win32"
    sujeira = [k for k in os.environ if k.upper().startswith("CUDA_PATH")]
    path_cuda = [p for p in os.environ.get("PATH", "").split(";")
                 if "nvidia gpu computing toolkit" in p.lower() or "\\cuda\\" in p.lower()]
    print(f"CUDA instalado no sistema: variáveis={sujeira or 'nenhuma'}, PATH={path_cuda or 'nada'}")
    if sujeira or path_cuda:
        print("FALHA este computador não está limpo (tem CUDA instalado); o teste não vale")
        return 1

    pasta = cuda_windows.pasta_libs_torch()
    print(f"bibliotecas do PyTorch: {pasta}")
    if pasta is None:
        print("FALHA torch/lib com cublas64_12.dll não encontrado")
        return 1
    cuda_windows.preparar()
    for dll in DLLS:
        try:
            ctypes.WinDLL(dll)  # pelo nome: tem de achar pelo diretório registrado
            print(f"OK carregou {dll}")
        except OSError as e:
            print(f"FALHA {dll}: {e}")
            falhas += 1

    import ctranslate2

    n = ctranslate2.get_cuda_device_count()
    print(f"OK ctranslate2 {ctranslate2.__version__} importado; placas CUDA: {n}")
    try:
        tipos = ctranslate2.get_supported_compute_types("cuda")
        print(f"tipos em cuda: {tipos}")
    except Exception as e:
        msg = str(e).lower()
        if any(s in msg for s in SINAIS_DLL):
            print(f"FALHA erro de biblioteca ausente ao pedir CUDA: {e}")
            falhas += 1
        else:
            print(f"OK sem placa, erro esperado e claro: {type(e).__name__}: {e}")

    import torch

    print(f"OK torch {torch.__version__} (CUDA {torch.version.cuda}); "
          f"cuda disponível: {torch.cuda.is_available()}")
    if torch.version.cuda is None or not torch.version.cuda.startswith("12.6"):
        print("FALHA o PyTorch instalado não é a variante cu126")
        falhas += 1

    from claudeedita.transcricao.faster_whisper_motor import dispositivo

    print(f"OK o editor escolhe, sem placa: {dispositivo()}")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
