"""Leitura do manifesto de componentes (componentes.toml).

O manifesto é a ÚNICA fonte de confiança das impressões digitais: cada
arquivo tem um SHA-256 conhecido antes do download. Um manifesto sem hash
válido é rejeitado inteiro.
"""

from __future__ import annotations

import re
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
    if ".." in Path(it.destino).parts or Path(it.destino).is_absolute():
        raise ManifestoInvalido(f"{it.destino}: destino fora da pasta de dados")


def carregar(caminho: Path = ARQUIVO_PADRAO) -> Manifesto:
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
                         tamanho=int(a.get("tamanho", 0)), grupo=a["nome"])
                    for a in d.get("arquivo", []))
    man = Manifesto(int(d.get("versao_manifesto", 0)), tuple(modelos), avulsos)
    for it in man.itens():
        _validar_item(it)
    return man
