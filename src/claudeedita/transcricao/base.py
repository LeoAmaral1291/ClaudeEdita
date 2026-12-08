"""Interface comum dos motores de transcrição."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from .modelo import Transcricao

# O Whisper costuma "limpar" a fala: omite hesitações e troca "tava" por
# "estava", "pra" por "para". Um prompt inicial escrito do jeito que as pessoas
# falam faz o modelo transcrever a fala ORIGINAL. Validado com vídeo real
# (Etapa 1A): sem prompt a Groq formalizou 100% e apagou 26 palavras.
PROMPT_HESITACOES = (
    "Ãh, então, é... eu, eu acho que, hum, tipo assim, né? A gente tava, tava indo pra lá, tá? "
    "Ah, hã, é que, ãhn, pra mim tá bom."
)


def vazamentos_do_prompt(texto: str, n: int = 4) -> list[str]:
    """Trechos de n+ palavras copiados do prompt (alucinação em áudio confuso)."""
    import re

    def palavras(t: str) -> list[str]:
        return re.findall(r"\w+", t.lower())

    p, t = palavras(PROMPT_HESITACOES), palavras(texto)
    gramas = {tuple(p[i : i + n]) for i in range(len(p) - n + 1)}
    return [" ".join(t[i : i + n]) for i in range(len(t) - n + 1) if tuple(t[i : i + n]) in gramas]


class MotorIndisponivel(RuntimeError):
    """O motor não pode rodar agora (sem chave, sem cota, sem internet...).

    O seletor automático captura este erro e passa para o próximo motor.
    """


class Motor(ABC):
    #: nome curto usado na configuração e na linha de comando
    nome: str = ""
    #: True se o áudio sai do computador
    nuvem: bool = False

    @abstractmethod
    def disponivel(self) -> tuple[bool, str]:
        """Diz se o motor pode rodar agora e, se não, por quê."""

    @abstractmethod
    def transcrever(self, audio: Path, idioma: str = "pt") -> Transcricao:
        """Transcreve um WAV mono 16 kHz e devolve o formato padronizado."""
