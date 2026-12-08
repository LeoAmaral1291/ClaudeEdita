"""Motor na nuvem: Whisper na API gratuita da Groq.

Só o ÁUDIO sai do computador, comprimido (Opus mono). Sem chave, sem cota ou
sem internet, levanta MotorIndisponivel e o seletor usa um motor local.
A Groq não cobra sem cartão cadastrado; o editor nunca pede cartão.
"""

from __future__ import annotations

import subprocess
import tempfile
import time
from pathlib import Path

from .. import segredos
from .base import PROMPT_HESITACOES, Motor, MotorIndisponivel
from .cota import Cota, Limites
from .modelo import Palavra, Segmento, Transcricao

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
LIMITE_ARQUIVO = 24 * 1024 * 1024  # plano gratuito aceita até 25 MB

# Limites do plano Free (painel da Groq, dez/2026). Configuráveis.
LIMITES_FREE = Limites(segundos_por_hora=7200, segundos_por_dia=28800)


def _comprimir(wav: Path, destino: Path) -> None:
    """WAV -> Opus 32 kbps mono: ~14 MB por hora de fala, qualidade suficiente para ASR."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-ac", "1", "-c:a", "libopus",
         "-b:a", "32k", str(destino)],
        check=True,
    )


class GroqMotor(Motor):
    nuvem = True

    def __init__(self, modelo: str = "whisper-large-v3", arquivo_cota: Path | None = None):
        self.modelo = modelo
        self.nome = f"groq:{modelo}"
        self.cota = Cota(arquivo_cota or Path(tempfile.gettempdir()) / "claudeedita_cota_groq.json",
                         LIMITES_FREE)

    def disponivel(self) -> tuple[bool, str]:
        if not segredos.obter("GROQ_API_KEY"):
            return False, "sem chave da Groq (opcional; o editor funciona só local)"
        return True, "ok"

    def transcrever(self, audio: Path, idioma: str = "pt") -> Transcricao:
        import httpx

        chave = segredos.obter("GROQ_API_KEY")
        if not chave:
            raise MotorIndisponivel("sem chave da Groq")
        duracao = _duracao(audio)
        cabe, motivo = self.cota.cabe(duracao)
        if not cabe:
            raise MotorIndisponivel(motivo)

        t0 = time.perf_counter()
        with tempfile.TemporaryDirectory() as tmp:
            comprimido = Path(tmp) / "audio.ogg"
            _comprimir(audio, comprimido)
            if comprimido.stat().st_size > LIMITE_ARQUIVO:
                raise MotorIndisponivel("áudio grande demais para o plano gratuito (25 MB)")
            try:
                with comprimido.open("rb") as f:
                    resp = httpx.post(
                        URL,
                        headers={"Authorization": f"Bearer {chave}"},
                        files={"file": ("audio.ogg", f, "audio/ogg")},
                        data={
                            "model": self.modelo,
                            "language": idioma,
                            "prompt": PROMPT_HESITACOES,
                            "response_format": "verbose_json",
                            "timestamp_granularities[]": ["word", "segment"],
                            "temperature": "0",
                        },
                        timeout=600,
                    )
            except httpx.HTTPError as e:
                raise MotorIndisponivel(f"falha de rede com a Groq: {e}") from e

        if resp.status_code == 429:
            raise MotorIndisponivel("Groq recusou por limite de uso (429)")
        if resp.status_code in (401, 403):
            raise MotorIndisponivel(f"chave da Groq recusada ({resp.status_code})")
        if resp.status_code != 200:
            raise MotorIndisponivel(f"Groq respondeu {resp.status_code}: {resp.text[:200]}")
        self.cota.registrar(duracao)
        return _converter(resp.json(), self.nome, idioma, duracao, time.perf_counter() - t0)


def _duracao(audio: Path) -> float:
    saida = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
         str(audio)],
        capture_output=True, text=True, check=True,
    )
    return float(saida.stdout.strip())


def _converter(dados: dict, nome: str, idioma: str, duracao: float, gasto: float) -> Transcricao:
    """A Groq devolve palavras numa lista única; distribuímos pelos segmentos."""
    palavras = [
        Palavra(w["word"].strip(), float(w["start"]), float(w["end"]))
        for w in dados.get("words", [])
    ]
    segmentos = []
    meio = lambda p: (p.inicio + p.fim) / 2  # noqa: E731
    for s in dados.get("segments", []):
        ini, fim = float(s["start"]), float(s["end"])
        doseg = [p for p in palavras if ini <= meio(p) < fim]
        # Em arquivos longos a Groq às vezes devolve o TEXTO do segmento com os
        # caracteres acentuados apagados ("sul n", "algod"), enquanto a lista de
        # palavras vem correta. Por isso o texto é montado a partir das palavras.
        texto = " ".join(p.texto for p in doseg) if doseg else s["text"].strip()
        segmentos.append(Segmento(texto=texto, inicio=ini, fim=fim, palavras=doseg))
    return Transcricao(
        motor=nome, idioma=idioma, duracao_audio=duracao, tempo_processamento=gasto,
        segmentos=segmentos,
    )
