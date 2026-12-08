"""Detecção da placa NVIDIA e decisão CPU/GPU, SEM instalar nada.

Lê o `nvidia-smi` (vem com o driver). A decisão aqui é só a "pré-seleção" da
variante do PyTorch; a aprovação final da GPU vem do teste real (passo 6).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import dataclass

# Driver mínimo para CUDA 12.x (compatibilidade de versão menor da NVIDIA).
DRIVER_MINIMO = {"win32": (528, 33), "linux": (525, 60)}
CAPACIDADE_MINIMA = (7, 0)  # float16 eficiente no CTranslate2 (Turing = 7.5)
VRAM_MINIMA_MB = 4500  # large-v3 em float16 + margem

# Para drivers antigos que não informam compute_cap.
CAPACIDADE_POR_NOME = [
    (r"RTX\s*50", (12, 0)), (r"RTX\s*40", (8, 9)), (r"RTX\s*A\d", (8, 6)),
    (r"RTX\s*30", (8, 6)), (r"RTX\s*20|GTX\s*16|TITAN\s*RTX|Quadro\s*RTX", (7, 5)),
    (r"GTX\s*10|TITAN\s*X", (6, 1)), (r"GTX\s*9\d\d", (5, 2)),
]


@dataclass
class Placa:
    nome: str
    driver: str
    vram_mb: int
    capacidade: tuple[int, int] | None


@dataclass
class Decisao:
    variante: str  # "cu126" ou "cpu"
    dispositivo: str  # "cuda" ou "cpu"
    precisao: str  # "float16" ou "int8"
    motivo: str
    placa: Placa | None = None
    aviso: str = ""


def _versao(txt: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", txt)[:2])


def capacidade_pelo_nome(nome: str) -> tuple[int, int] | None:
    for padrao, cap in CAPACIDADE_POR_NOME:
        if re.search(padrao, nome, re.I):
            return cap
    return None


def interpretar(saida: str) -> list[Placa]:
    """Saída de `nvidia-smi --query-gpu=name,driver_version,memory.total[,compute_cap]
    --format=csv,noheader,nounits`."""
    placas = []
    for linha in saida.strip().splitlines():
        partes = [p.strip() for p in linha.split(",")]
        if len(partes) < 3 or not partes[2].isdigit():
            continue
        cap = None
        if len(partes) >= 4 and re.match(r"^\d+\.\d+$", partes[3]):
            cap = tuple(int(x) for x in partes[3].split("."))
        placas.append(Placa(partes[0], partes[1], int(partes[2]),
                            cap or capacidade_pelo_nome(partes[0])))
    return placas


def _executar(campos: str) -> str | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, f"--query-gpu={campos}", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def detectar() -> list[Placa]:
    saida = _executar("name,driver_version,memory.total,compute_cap")
    if saida is None:  # driver antigo sem o campo compute_cap
        saida = _executar("name,driver_version,memory.total")
    return interpretar(saida) if saida else []


def decidir(placas: list[Placa], plataforma: str = sys.platform) -> Decisao:
    cpu = dict(variante="cpu", dispositivo="cpu", precisao="int8")
    if not placas:
        return Decisao(**cpu, motivo="nenhuma placa NVIDIA com driver encontrada")
    p = max(placas, key=lambda x: x.vram_mb)  # a maior, se houver várias
    minimo = DRIVER_MINIMO.get(plataforma, DRIVER_MINIMO["linux"])
    if _versao(p.driver) < minimo:
        return Decisao(**cpu, placa=p,
                       motivo=f"driver {p.driver} é anterior ao mínimo {minimo[0]}.{minimo[1]:02d}",
                       aviso="Atualize o driver em nvidia.com/drivers para usar a placa de vídeo "
                             "e rode 'ClaudeEdita – Diagnóstico'.")
    if p.capacidade is None:
        return Decisao(**cpu, placa=p, motivo=f"não foi possível identificar a geração de {p.nome}")
    if p.capacidade < CAPACIDADE_MINIMA:
        return Decisao(**cpu, placa=p,
                       motivo=f"{p.nome} (capacidade {p.capacidade[0]}.{p.capacidade[1]}) é antiga "
                              "demais para float16")
    if p.vram_mb < VRAM_MINIMA_MB:
        return Decisao(**cpu, placa=p,
                       motivo=f"{p.nome} tem {p.vram_mb} MB de memória (mínimo {VRAM_MINIMA_MB} MB)")
    return Decisao("cu126", "cuda", "float16", placa=p,
                   motivo=f"{p.nome}, {p.vram_mb // 1024} GB, driver {p.driver}, capacidade "
                          f"{p.capacidade[0]}.{p.capacidade[1]}: compatível (confirmação no teste real)")
