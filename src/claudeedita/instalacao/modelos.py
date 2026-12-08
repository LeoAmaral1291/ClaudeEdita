"""Instalação dos modelos e arquivos do manifesto na pasta de dados."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import downloads
from .manifesto import Item, Manifesto

# (grupo, bytes prontos do grupo, total do grupo, bytes prontos geral, total geral)
ProgressoGeral = Callable[[str, int, int, int, int], None]


@dataclass
class Resultado:
    item: Item
    estado: str  # "ja_instalado" | "baixado"


def faltando(man: Manifesto, pasta_dados: Path) -> list[Item]:
    """Itens ausentes ou que não conferem (usa o marcador .ok; rápido)."""
    return [i for i in man.itens()
            if not downloads.ja_instalado(pasta_dados / i.destino, i.sha256)]


def bytes_presentes(man: Manifesto, pasta_dados: Path) -> int:
    falta = {i.destino for i in faltando(man, pasta_dados)}
    return sum(i.tamanho for i in man.itens() if i.destino not in falta)


def instalar(man: Manifesto, pasta_dados: Path, cliente: httpx.Client | None = None,
             progresso: ProgressoGeral | None = None, conferir_tudo: bool = False,
             **kw) -> list[Resultado]:
    total = man.tamanho_total
    feito = 0
    resultados = []
    por_grupo: dict[str, int] = {}
    for it in man.itens():
        por_grupo[it.grupo] = por_grupo.get(it.grupo, 0) + it.tamanho
    pronto_grupo: dict[str, int] = {}
    for it in man.itens():
        base_grupo = pronto_grupo.get(it.grupo, 0)
        base_geral = feito

        def cb(n: int, _t: int, it=it, bg=base_grupo, bt=base_geral) -> None:
            if progresso:
                progresso(it.grupo, bg + n, por_grupo[it.grupo], bt + n, total)

        estado = downloads.baixar(it, pasta_dados, cliente=cliente, progresso=cb,
                                  conferir_tudo=conferir_tudo, **kw)
        feito += it.tamanho
        pronto_grupo[it.grupo] = base_grupo + it.tamanho
        resultados.append(Resultado(it, estado))
    return resultados
