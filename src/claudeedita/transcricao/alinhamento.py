"""Alinhamento forçado de palavras com wav2vec2 (etapa do WhisperX).

Recebe a transcrição de QUALQUER motor e recalcula o início e o fim de cada
palavra diretamente no áudio. É o que permite cortar sem comer pedaços de
palavras, e por isso roda sempre localmente, mesmo quando a transcrição veio
da nuvem.
"""

from __future__ import annotations

import os
import time
from functools import lru_cache
from pathlib import Path

from .modelo import Palavra, Segmento, Transcricao


def _device() -> str:
    from .. import config

    if config.carregar().get("dispositivo") == "cpu":  # GPU reprovada no teste real
        return "cpu"
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"


URL_PUNKT = "https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/tokenizers/punkt_tab.zip"


def pasta_dados() -> Path:
    """Dados auxiliares do editor: na pasta escolhida na instalação, se houver."""
    from .. import config

    if (inst := config.pasta_instalacao()) is not None:
        return inst / "dados"
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "ClaudeEdita" / "dados"


def _garantir_nltk() -> None:
    """O WhisperX divide frases com o pacote 'punkt_tab' do NLTK.

    Baixamos o pacote nós mesmos (uma única vez): o downloader do NLTK se
    recusa a funcionar atrás de proxies, comuns em redes corporativas.
    """
    import io
    import zipfile

    import httpx
    import nltk

    pasta = pasta_dados() / "nltk"
    if str(pasta) not in nltk.data.path:
        nltk.data.path.insert(0, str(pasta))
    try:
        nltk.data.find("tokenizers/punkt_tab")
        return
    except LookupError:
        pass
    resp = httpx.get(URL_PUNKT, follow_redirects=True, timeout=120)
    resp.raise_for_status()
    destino = pasta / "tokenizers"
    destino.mkdir(parents=True, exist_ok=True)
    zipfile.ZipFile(io.BytesIO(resp.content)).extractall(destino)


@lru_cache(maxsize=2)
def _modelo_alinhamento(idioma: str, device: str):
    import whisperx

    from .. import config

    local = config.modelo_local("wav2vec2-pt") if idioma == "pt" else None
    if local:  # o mesmo modelo, instalado e conferido pelo instalador
        return whisperx.load_align_model(language_code=idioma, device=device,
                                         model_name=str(local))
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

    _garantir_nltk()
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
