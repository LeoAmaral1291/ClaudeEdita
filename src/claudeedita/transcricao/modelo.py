"""Formato padronizado de transcrição, comum a todos os motores.

Todo motor (Groq, faster-whisper, WhisperX...) devolve uma `Transcricao`.
O resto do editor só conhece este formato, por isso trocar de motor não
exige mudar nada nas etapas seguintes.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Palavra:
    texto: str
    inicio: float  # segundos
    fim: float  # segundos
    confianca: float | None = None  # 0..1, quando o motor informa


@dataclass
class Segmento:
    texto: str
    inicio: float
    fim: float
    palavras: list[Palavra] = field(default_factory=list)
    falante: str | None = None  # preenchido pela separação de interlocutores


@dataclass
class Transcricao:
    motor: str  # ex.: "groq:whisper-large-v3"
    idioma: str
    duracao_audio: float  # segundos de áudio
    tempo_processamento: float  # segundos gastos
    segmentos: list[Segmento] = field(default_factory=list)
    alinhada: bool = False  # True depois do alinhamento wav2vec2
    observacoes: list[str] = field(default_factory=list)

    @property
    def palavras(self) -> list[Palavra]:
        return [p for s in self.segmentos for p in s.palavras]

    @property
    def texto(self) -> str:
        return " ".join(s.texto.strip() for s in self.segmentos).strip()

    def salvar(self, caminho: Path) -> None:
        caminho.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=1), encoding="utf-8"
        )

    @classmethod
    def carregar(cls, caminho: Path) -> "Transcricao":
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        segmentos = [
            Segmento(
                texto=s["texto"],
                inicio=s["inicio"],
                fim=s["fim"],
                palavras=[Palavra(**p) for p in s["palavras"]],
                falante=s.get("falante"),
            )
            for s in dados.pop("segmentos")
        ]
        return cls(segmentos=segmentos, **dados)
