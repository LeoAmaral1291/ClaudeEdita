"""Leitura do manifesto de componentes (componentes.toml).

O manifesto é a ÚNICA fonte de confiança das impressões digitais: cada
arquivo tem um SHA-256 conhecido antes do download. Um manifesto sem hash
válido é rejeitado inteiro.
"""

from __future__ import annotations

import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

ARQUIVO_PADRAO = Path(__file__).with_name("componentes.toml")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_REV = re.compile(r"^[0-9a-f]{40}$")


class ManifestoInvalido(ValueError):
    pass


@dataclass(frozen=True)
class Item:
    """Um arquivo a baixar: URL, onde gravar (relativo à pasta de dados) e hash."""

    url: str
    destino: str
    sha256: str
    tamanho: int
    grupo: str  # nome do modelo ou do arquivo avulso
    # Ferramentas compactadas (ex.: FFmpeg): arquivos a extrair do .zip e para onde
    extrair: tuple[str, ...] = ()
    pasta_extracao: str = ""


@dataclass(frozen=True)
class Modelo:
    nome: str
    descricao: str
    repositorio: str
    revisao: str
    arquivos: tuple[Item, ...]

    @property
    def pasta(self) -> str:
        return f"modelos/{self.nome}"

    @property
    def tamanho(self) -> int:
        return sum(a.tamanho for a in self.arquivos)


@dataclass(frozen=True)
class Manifesto:
    versao: int
    modelos: tuple[Modelo, ...]
    avulsos: tuple[Item, ...]

    def itens(self) -> list[Item]:
        return [a for m in self.modelos for a in m.arquivos] + list(self.avulsos)

    @property
    def tamanho_total(self) -> int:
        return sum(i.tamanho for i in self.itens())


def _validar_item(it: Item) -> None:
    if not _SHA.match(it.sha256):
        raise ManifestoInvalido(f"{it.destino}: SHA-256 ausente ou inválido")
    if not it.url.startswith("https://"):
        raise ManifestoInvalido(f"{it.destino}: só downloads por HTTPS")
    if it.tamanho <= 0:
        raise ManifestoInvalido(f"{it.destino}: tamanho inválido")
    for caminho in (it.destino, it.pasta_extracao):
        if ".." in Path(caminho).parts or Path(caminho).is_absolute():
            raise ManifestoInvalido(f"{caminho}: destino fora da pasta de dados")
    if it.extrair and not it.pasta_extracao:
        raise ManifestoInvalido(f"{it.destino}: falta pasta_extracao")


def carregar(caminho: Path = ARQUIVO_PADRAO, plataforma: str = sys.platform) -> Manifesto:
    """Itens com `plataforma` (ex.: "win32") só entram nessa plataforma."""
    try:
        d = tomllib.loads(Path(caminho).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ManifestoInvalido(f"manifesto ilegível: {e}") from e
    modelos = []
    for m in d.get("modelo", []):
        if not _REV.match(m.get("revisao", "")):
            raise ManifestoInvalido(f"{m.get('nome')}: revisão fixa (commit) obrigatória")
        pasta = f"modelos/{m['nome']}"
        arquivos = tuple(
            Item(url=f"https://huggingface.co/{m['repositorio']}/resolve/{m['revisao']}/{a['caminho']}",
                 destino=f"{pasta}/{a['caminho']}", sha256=a.get("sha256", ""),
                 tamanho=int(a.get("tamanho", 0)), grupo=m["nome"])
            for a in m.get("arquivo", []))
        if not arquivos:
            raise ManifestoInvalido(f"{m['nome']}: sem arquivos")
        modelos.append(Modelo(m["nome"], m.get("descricao", ""), m["repositorio"], m["revisao"],
                              arquivos))
    avulsos = tuple(Item(url=a["url"], destino=a["destino"], sha256=a.get("sha256", ""),
                         tamanho=int(a.get("tamanho", 0)), grupo=a["nome"],
                         extrair=tuple(a.get("extrair", ())),
                         pasta_extracao=a.get("pasta_extracao", ""))
                    for a in d.get("arquivo", [])
                    if a.get("plataforma", plataforma) == plataforma)
    man = Manifesto(int(d.get("versao_manifesto", 0)), tuple(modelos), avulsos)
    for it in man.itens():
        _validar_item(it)
    return man
