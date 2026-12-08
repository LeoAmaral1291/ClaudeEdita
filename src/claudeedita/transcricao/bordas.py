"""Refinamento das bordas das palavras pela energia do áudio.

Alinhadores às vezes "esticam" a última palavra de uma frase até o fim da
pausa seguinte (ex.: "pessoal." com 2 s). Aqui aparamos, nas pontas de cada
palavra, os quadros de 10 ms que estão em silêncio. Só encolhemos a palavra,
nunca a aumentamos — então nenhum som de fala é perdido.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np

from .faster_whisper_motor import carregar_wav
from .modelo import Segmento, Transcricao

QUADRO = 0.01  # 10 ms
DURACAO_MINIMA = 0.05


def energia_db(onda: np.ndarray, sr: int = 16000) -> np.ndarray:
    """RMS em dBFS por quadro de 10 ms."""
    n = int(sr * QUADRO)
    quadros = onda[: len(onda) // n * n].reshape(-1, n)
    rms = np.sqrt(np.mean(quadros**2, axis=1) + 1e-12)
    return 20 * np.log10(rms)


def limiar_silencio(db: np.ndarray) -> float:
    """Adaptativo: acima do ruído de fundo, bem abaixo do nível da fala."""
    piso, fala = np.percentile(db, 10), np.percentile(db, 90)
    return float(max(piso + 10, fala - 35))


def refinar(transcricao: Transcricao, audio: Path) -> Transcricao:
    db = energia_db(carregar_wav(audio))
    limiar = limiar_silencio(db)
    ativo = db > limiar
    total = len(ativo)
    ajustadas = 0

    def aparar(ini: float, fim: float) -> tuple[float, float]:
        a, b = int(ini / QUADRO), min(int(np.ceil(fim / QUADRO)), total)
        while a < b and not ativo[a]:
            a += 1
        while b > a and not ativo[b - 1]:
            b -= 1
        if (b - a) * QUADRO < DURACAO_MINIMA:  # palavra muito fraca: não mexe
            return ini, fim
        return max(ini, a * QUADRO), min(fim, b * QUADRO)

    segmentos = []
    for s in transcricao.segmentos:
        palavras = []
        for p in s.palavras:
            ini, fim = aparar(p.inicio, p.fim)
            if (ini, fim) != (p.inicio, p.fim):
                ajustadas += 1
            palavras.append(replace(p, inicio=round(ini, 3), fim=round(fim, 3)))
        segmentos.append(Segmento(s.texto, s.inicio, s.fim, palavras, s.falante))

    return replace(
        transcricao,
        segmentos=segmentos,
        observacoes=transcricao.observacoes
        + [f"bordas refinadas por energia: {ajustadas} palavras (limiar {limiar:.0f} dBFS)"],
    )
