"""Pausas e fala não transcrita, medidas no ÁUDIO (independe do motor).

- Pausas entre palavras: natural / longa / excessiva, separando pausas no meio
  da frase (hesitação) de pausas entre frases (respiração natural).
- Fala não transcrita: trechos com som de voz onde o motor não pôs nenhuma
  palavra. Revela hesitações ("ãh", "é...") que o Whisper costuma omitir,
  risos, palavras perdidas ou a fala de outra pessoa.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from ..transcricao import Transcricao
from ..transcricao.bordas import QUADRO, energia_db, limiar_silencio
from ..transcricao.faster_whisper_motor import carregar_wav
from .disfluencias import Ocorrencia

PAUSA_NATURAL = 0.25
PAUSA_LONGA = 0.6
PAUSA_EXCESSIVA = 1.0
VOZ_MINIMA = 0.15  # s de som contínuo para contar como fala não transcrita


def sonoridade(onda: np.ndarray, t0: float, t1: float, sr: int = 16000) -> float:
    """Fração de quadros de 30 ms com periodicidade de voz (75–400 Hz).

    Hesitações ("ééé", "ãh") são sonoras (têm tom); respiração e ruído não.
    """
    n, vs = int(0.03 * sr), []
    for i in range(int(t0 * sr), int(t1 * sr) - n, n // 2):
        x = onda[i : i + n] - onda[i : i + n].mean()
        ac = np.correlate(x, x, "full")[n - 1 :]
        if ac[0] < 1e-8:
            vs.append(False)
            continue
        vs.append((ac / ac[0])[sr // 400 : sr // 75].max() > 0.5)
    return float(np.mean(vs)) if vs else 0.0


def detectar(transcricao: Transcricao, audio: Path) -> list[Ocorrencia]:
    onda = carregar_wav(audio)
    db = energia_db(onda)
    limiar = limiar_silencio(db)
    # Voz "clara": exige um pouco mais que o limiar de silêncio, para não contar
    # respiração e ruído de fundo como fala.
    voz = db > limiar + 6
    ps = transcricao.palavras
    oc: list[Ocorrencia] = []
    for a, b in zip(ps, ps[1:]):
        pausa = b.inicio - a.fim
        if pausa < PAUSA_NATURAL:
            continue
        fim_frase = a.texto.rstrip().endswith((".", "?", "!"))
        lugar = "entre frases" if fim_frase else "no meio da frase"
        if pausa >= PAUSA_EXCESSIVA:
            classe, sug = "excessiva", "candidato_a_corte"
        elif pausa >= PAUSA_LONGA:
            classe, sug = "longa", "avaliar" if not fim_frase else "manter"
        else:
            classe, sug = "natural", "manter"
        if classe != "natural":
            oc.append(Ocorrencia("pausa", classe, a.fim, b.inicio, f"{pausa:.2f}s {lugar}",
                                 0.9, sug, "pode ser encurtada, nunca zerada"))

        # som de voz dentro da pausa?
        oc += _sons_sem_palavra(onda, voz, a.fim, b.inicio)
    # e antes da primeira / depois da última palavra: o motor às vezes perde o
    # começo ou o fim inteiro da fala, e isso também precisa aparecer
    total = len(voz) * QUADRO
    if ps:
        oc += _sons_sem_palavra(onda, voz, 0.0, ps[0].inicio, borda_ini=True)
        oc += _sons_sem_palavra(onda, voz, ps[-1].fim, total, borda_fim=True)
    else:
        oc += _sons_sem_palavra(onda, voz, 0.0, total, borda_ini=True, borda_fim=True)
    return oc


def _sons_sem_palavra(onda: np.ndarray, voz: np.ndarray, t_a: float, t_b: float,
                      borda_ini: bool = False, borda_fim: bool = False) -> list[Ocorrencia]:
    """Trechos de voz clara entre t_a e t_b (com 2 quadros de folga junto às palavras)."""
    i0 = int(t_a / QUADRO) + (0 if borda_ini else 2)
    i1 = min(len(voz), int(t_b / QUADRO) - (0 if borda_fim else 2))
    if i1 - i0 < VOZ_MINIMA / QUADRO:
        return []
    oc = []
    trecho = np.concatenate([[False], voz[i0:i1], [False]])
    bordas = np.flatnonzero(np.diff(trecho.astype(int)))
    for ini, fim in zip(bordas[::2], bordas[1::2]):
        if (fim - ini) * QUADRO >= VOZ_MINIMA:
            t0, t1 = (i0 + ini) * QUADRO, (i0 + fim) * QUADRO
            son = sonoridade(onda, t0, t1)
            if son >= 0.6:
                classe, motivo = "sonora", "provável hesitação omitida ('é', 'ãh'), gaguejo ou outra voz"
            else:
                classe, motivo = "pouco_sonora", "provável respiração, riso ou ruído"
            oc.append(Ocorrencia(
                "fala_nao_transcrita", classe, round(t0, 2), round(t1, 2),
                f"{t1 - t0:.2f}s de som sem palavra (sonoridade {son:.0%})",
                round(0.4 + 0.5 * son, 2), "avaliar", motivo))
    return oc
