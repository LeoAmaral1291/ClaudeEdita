"""Alinhamento forçado de palavras com wav2vec2 (etapa do WhisperX).

Recebe a transcrição de QUALQUER motor e recalcula o início e o fim de cada
palavra diretamente no áudio. É o que permite cortar sem comer pedaços de
palavras, e por isso roda sempre localmente, mesmo quando a transcrição veio
da nuvem.
"""

from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path

from .modelo import Palavra, Segmento, Transcricao


def _device() -> str:
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"


@lru_cache(maxsize=2)
def _modelo_alinhamento(idioma: str, device: str):
    import whisperx

    return whisperx.load_align_model(language_code=idioma, device=device)


def _preencher_lacunas(palavras: list[dict], ini_seg: float, fim_seg: float) -> list[Palavra]:
    """Palavras sem tempo (ex.: números) recebem tempo interpolado dos vizinhos."""
    saida: list[Palavra] = []
    for i, w in enumerate(palavras):
        ini, fim = w.get("start"), w.get("end")
        if ini is None or fim is None:
            anterior = saida[-1].fim if saida else ini_seg
            proxima = next(
                (p["start"] for p in palavras[i + 1 :] if p.get("start") is not None), fim_seg
            )
            ini, fim = anterior, max(anterior, proxima)
        saida.append(Palavra(w["word"].strip(), float(ini), float(fim), w.get("score")))
    return saida


def alinhar(transcricao: Transcricao, audio: Path) -> Transcricao:
    """Devolve uma nova Transcricao com os tempos de palavra realinhados."""
    import whisperx

    t0 = time.perf_counter()
    device = _device()
    modelo, meta = _modelo_alinhamento(transcricao.idioma, device)
    onda = whisperx.load_audio(str(audio))
    entrada = [
        {"text": s.texto, "start": s.inicio, "end": s.fim} for s in transcricao.segmentos
    ]
    resultado = whisperx.align(
        entrada, modelo, meta, onda, device, return_char_alignments=False
    )
    segmentos = [
        Segmento(
            texto=s["text"].strip(),
            inicio=float(s["start"]),
            fim=float(s["end"]),
            palavras=_preencher_lacunas(s.get("words", []), s["start"], s["end"]),
            falante=s.get("speaker"),
        )
        for s in resultado["segments"]
    ]
    return Transcricao(
        motor=transcricao.motor + "+alinhado",
        idioma=transcricao.idioma,
        duracao_audio=transcricao.duracao_audio,
        tempo_processamento=transcricao.tempo_processamento + (time.perf_counter() - t0),
        segmentos=segmentos,
        alinhada=True,
        observacoes=transcricao.observacoes
        + [f"alinhamento wav2vec2: {time.perf_counter() - t0:.1f}s em {device}"],
    )
