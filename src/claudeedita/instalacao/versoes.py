"""Versões instaladas lado a lado, com troca atômica.

    <pasta>\\programa\\versoes\\0.1.0\\   código + .venv de uma versão
    <pasta>\\programa\\versoes\\0.1.0\\.completa   marca: instalada E testada
    <pasta>\\programa\\atual.txt       nome da versão em uso
    <pasta>\\programa\\anterior.txt    a versão de antes (para "Voltar versão")

Regras que garantem que o editor nunca aponta para uma versão pela metade:
1. Uma versão nova é montada na própria pasta dela, SEM a marca `.completa`.
2. A marca só é gravada depois do autoteste aprovado.
3. Só então `atual.txt` muda — por `os.replace`, que troca o arquivo de uma
   vez (ou fica o nome antigo, ou o novo; nunca um arquivo pela metade).
4. O lançador (claudeedita.cmd) e `em_uso()` ignoram uma versão sem a marca
   e caem na anterior. Se a energia cair no meio, nada quebra.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

MARCA = ".completa"
NOME_VALIDO = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}$")


class ErroVersao(Exception):
    pass


def pasta_programa(inst: Path) -> Path:
    return inst / "programa"


def pasta_versoes(inst: Path) -> Path:
    return pasta_programa(inst) / "versoes"


def pasta_da_versao(inst: Path, versao: str) -> Path:
    if not NOME_VALIDO.match(versao):
        raise ErroVersao(f"nome de versão inválido: {versao!r}")
    return pasta_versoes(inst) / versao


def python_da_versao(pasta_versao: Path) -> Path:
    if os.name == "nt":
        return pasta_versao / ".venv" / "Scripts" / "python.exe"
    return pasta_versao / ".venv" / "bin" / "python"


def _ler(inst: Path, nome: str) -> str | None:
    try:
        valor = (pasta_programa(inst) / nome).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return valor if NOME_VALIDO.match(valor) else None


def _gravar(inst: Path, nome: str, valor: str) -> None:
    """Grava num arquivo temporário e troca de uma vez (os.replace é atômico)."""
    destino = pasta_programa(inst) / nome
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(destino.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(valor)  # sem quebra de linha: o .cmd lê com `set /p`
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, destino)


def atual(inst: Path) -> str | None:
    return _ler(inst, "atual.txt")


def anterior(inst: Path) -> str | None:
    return _ler(inst, "anterior.txt")


def completa(inst: Path, versao: str | None) -> bool:
    if not versao or not NOME_VALIDO.match(versao):
        return False
    return (pasta_versoes(inst) / versao / MARCA).is_file()


def em_uso(inst: Path) -> str | None:
    """A versão que o lançador vai usar: a atual se completa; senão a anterior."""
    for v in (atual(inst), anterior(inst)):
        if completa(inst, v):
            return v
    return None


def marcar_completa(pasta_versao: Path, info: dict | None = None) -> None:
    dados = {"data": datetime.now().isoformat(timespec="seconds"), **(info or {})}
    tmp = pasta_versao / (MARCA + ".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, pasta_versao / MARCA)


def desmarcar(pasta_versao: Path) -> None:
    (pasta_versao / MARCA).unlink(missing_ok=True)


def ativar(inst: Path, versao: str) -> None:
    """Passa a usar `versao` (que precisa estar completa); a de antes vira a anterior."""
    if not completa(inst, versao):
        raise ErroVersao(f"a versão {versao} não está completa; nada foi trocado")
    velha = em_uso(inst)
    if velha == versao:
        _gravar(inst, "atual.txt", versao)
        return
    if velha:  # se cair a energia entre as duas gravações, as duas apontam p/ a velha
        _gravar(inst, "anterior.txt", velha)
    _gravar(inst, "atual.txt", versao)


def reverter(inst: Path) -> str:
    """Volta para a versão anterior (e a atual vira a anterior). Devolve a versão em uso."""
    ant, at = anterior(inst), em_uso(inst)
    if not completa(inst, ant) or ant == at:
        raise ErroVersao("não há uma versão anterior completa para voltar")
    _gravar(inst, "atual.txt", ant)
    if at:
        _gravar(inst, "anterior.txt", at)
    return ant


def listar(inst: Path) -> list[tuple[str, bool]]:
    base = pasta_versoes(inst)
    if not base.is_dir():
        return []
    return sorted((p.name, (p / MARCA).is_file()) for p in base.iterdir() if p.is_dir())


def limpar(inst: Path, manter: tuple[str, ...] = ()) -> list[str]:
    """Apaga versões incompletas (sobras de atualizações interrompidas) e versões
    completas antigas, mantendo sempre a atual e a anterior. Nunca apaga a versão
    em uso. Se o Windows não deixar apagar algo (arquivo aberto), fica para depois."""
    protegidas = {v for v in (atual(inst), anterior(inst), em_uso(inst), *manter) if v}
    apagadas = []
    for nome, _ok in listar(inst):
        if nome in protegidas:
            continue
        shutil.rmtree(pasta_versoes(inst) / nome, ignore_errors=True)
        if not (pasta_versoes(inst) / nome).exists():
            apagadas.append(nome)
    for sobra in pasta_programa(inst).glob("*.tmp"):
        sobra.unlink(missing_ok=True)
    return apagadas
