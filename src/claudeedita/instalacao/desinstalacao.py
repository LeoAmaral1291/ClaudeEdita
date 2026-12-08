"""Desinstalação que preserva o que é do usuário.

Apaga SÓ uma lista fixa de itens da pasta de instalação. Nunca apaga:
- a pasta Projetos (nem nada que não esteja na lista);
- vídeos: se aparecer um vídeo dentro de algo da lista, aquele item é mantido;
- a chave da Groq, a menos que o usuário peça;
- os modelos, a menos que o usuário peça (são 4,4 GB para baixar de novo).
Nada fora da pasta de instalação é tocado. A pasta "programa" (onde roda o
próprio Python) é apagada depois pelo desinstalador do Windows.
"""

from __future__ import annotations

import logging
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("claudeedita.desinstalacao")

ITENS = ("dados", "registros", "config-backups", "config.json", "config.json.tmp")
MODELOS = "modelos"
NUNCA = {"projetos"}  # comparado sem maiúsculas/minúsculas
EXTENSOES_VIDEO = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm", ".mts", ".m2ts", ".wmv",
                   ".flv", ".3gp", ".mpg", ".mpeg"}


class ErroDesinstalacao(Exception):
    pass


@dataclass
class Resultado:
    apagados: list[str] = field(default_factory=list)
    mantidos: list[str] = field(default_factory=list)  # com o motivo
    chave_apagada: bool = False
    plugin: str = ""


def parece_instalacao(inst: Path) -> bool:
    return (inst / "programa").is_dir() or (inst / "config.json").is_file()


def videos_em(pasta: Path) -> list[Path]:
    if pasta.is_file():
        return [pasta] if pasta.suffix.lower() in EXTENSOES_VIDEO else []
    achados = []
    for raiz, dirs, arquivos in os.walk(pasta):  # não segue atalhos/junções
        achados += [Path(raiz) / a for a in arquivos
                    if Path(a).suffix.lower() in EXTENSOES_VIDEO]
    return achados


def planejar(inst: Path, remover_modelos: bool = False,
             incluir_programa: bool = False) -> list[Path]:
    nomes = list(ITENS) + ([MODELOS] if remover_modelos else []) + (
        ["programa", "claudeedita.cmd"] if incluir_programa else [])
    plano = []
    for nome in nomes:
        if nome.lower() in NUNCA:  # defesa extra: a lista acima nunca deve conter isso
            raise ErroDesinstalacao(f"recusado: {nome} é protegido")
        alvo = inst / nome
        if alvo.exists() or alvo.is_symlink():
            plano.append(alvo)
    return plano


def _apagar(alvo: Path) -> None:
    if alvo.is_symlink() or getattr(alvo, "is_junction", lambda: False)():
        alvo.unlink()  # só o atalho; o destino dele fica intacto
    elif alvo.is_dir():
        shutil.rmtree(alvo)
    else:
        alvo.unlink()


def executar(inst: Path, remover_modelos: bool = False, remover_chave: bool = False,
             incluir_programa: bool = False, apagar_chave=None,
             remover_plugin=None) -> Resultado:
    inst = Path(inst)
    if not parece_instalacao(inst):
        raise ErroDesinstalacao(f"{inst} não parece uma instalação do ClaudeEdita; nada "
                                "foi apagado.")
    res = Resultado()
    if remover_plugin is None:
        from . import plugin

        remover_plugin = plugin.remover
    try:  # o plugin some do Claude Code antes dos arquivos
        res.plugin = remover_plugin().mensagem
    except Exception as e:
        res.plugin = f"plugin do Claude Code não removido: {e}"
    for alvo in planejar(inst, remover_modelos, incluir_programa):
        videos = [] if alvo.is_symlink() else videos_em(alvo)
        if videos:
            res.mantidos.append(f"{alvo.name} (contém vídeo: {videos[0].name})")
            continue
        try:
            _apagar(alvo)
            res.apagados.append(alvo.name)
        except OSError as e:
            res.mantidos.append(f"{alvo.name} (não foi possível apagar: {e.strerror or e})")
    if remover_chave:
        if apagar_chave is None:
            from .. import segredos

            apagar_chave = segredos.apagar
        try:
            apagar_chave("GROQ_API_KEY")
            res.chave_apagada = True
        except Exception as e:  # chave já ausente, cofre indisponível
            log.info("chave da Groq não apagada: %s", e)
    projetos = [p.name for p in inst.iterdir() if p.name.lower() in NUNCA] if inst.exists() else []
    if projetos:
        res.mantidos.append("Projetos (seus projetos e vídeos ficam guardados)")
    return res
