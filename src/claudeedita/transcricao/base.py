"""Interface comum dos motores de transcrição."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from .modelo import Transcricao

# O Whisper costuma "limpar" a fala e omitir hesitações. Um prompt inicial
# cheio delas faz o modelo transcrevê-las, o que o editor precisa para cortá-las.
PROMPT_HESITACOES = (
    "Ãh, então, é... eu, eu acho que, hum, tipo assim, né? "
    "Ah, hã, a gente, a gente vai, ãhn, falar sobre isso."
)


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
