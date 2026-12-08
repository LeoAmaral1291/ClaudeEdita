"""Pastas de trabalho e proteção do vídeo original.

O original nunca é copiado, movido nem aberto para escrita. Sua impressão
digital (SHA-256) é registrada ao criar o projeto e conferida depois de cada
etapa; nenhum arquivo de saída pode apontar para o caminho do original.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


def pasta_base() -> Path:
    """<instalação>/Projetos no editor instalado; senão Documentos/ClaudeEdita/projetos."""
    from . import config

    inst = config.pasta_instalacao()
    if inst:
        return inst / "Projetos"
    return Path.home() / "Documents" / "ClaudeEdita" / "projetos"


def sha256(arquivo: Path) -> str:
    h = hashlib.sha256()
    with arquivo.open("rb") as f:  # somente leitura
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


class OriginalAlterado(RuntimeError):
    pass


@dataclass
class Projeto:
    pasta: Path
    original: Path

    @property
    def trabalho(self) -> Path:
        return self.pasta / "trabalho"

    @property
    def saida(self) -> Path:
        return self.pasta / "saida"

    @property
    def audio(self) -> Path:
        return self.trabalho / "audio.wav"

    @classmethod
    def criar(cls, original: Path, base: Path | None = None) -> "Projeto":
        original = original.resolve()
        if not original.is_file():
            raise FileNotFoundError(original)
        nome = re.sub(r"[^\w-]+", "_", original.stem)[:40]
        pasta = (base or pasta_base()) / f"{nome}_{datetime.now():%Y%m%d_%H%M%S}"
        p = cls(pasta, original)
        p.trabalho.mkdir(parents=True)
        p.saida.mkdir()
        (pasta / "projeto.json").write_text(
            json.dumps({"original": str(original), "sha256": sha256(original),
                        "criado": datetime.now().isoformat(timespec="seconds")},
                       ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        return p

    @classmethod
    def abrir(cls, pasta: Path) -> "Projeto":
        dados = json.loads((pasta / "projeto.json").read_text(encoding="utf-8"))
        return cls(pasta, Path(dados["original"]))

    def caminho_seguro(self, relativo: str) -> Path:
        """Caminho de saída dentro do projeto; nunca igual ao original."""
        destino = (self.pasta / relativo).resolve()
        if destino == self.original or self.pasta.resolve() not in destino.parents:
            raise ValueError(f"caminho de saída não permitido: {destino}")
        return destino

    def conferir_original(self) -> None:
        dados = json.loads((self.pasta / "projeto.json").read_text(encoding="utf-8"))
        if sha256(self.original) != dados["sha256"]:
            raise OriginalAlterado(f"o vídeo original mudou: {self.original}")

    def extrair_audio(self) -> Path:
        """Áudio mono 16 kHz (formato que todos os motores esperam)."""
        if not self.audio.exists():
            subprocess.run(
                ["ffmpeg", "-v", "error", "-nostdin", "-i", str(self.original), "-vn",
                 "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(self.audio)],
                check=True,
            )
        return self.audio
