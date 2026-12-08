"""Registro detalhado da instalação, SEM chaves nem dados pessoais.

Tudo que passa pelo logger "claudeedita" é filtrado antes de ir para o
arquivo: chaves da Groq (gsk_...), cabeçalhos Authorization/Bearer,
qualquer segredo registrado em tempo de execução (ex.: a chave digitada na
janela) e o nome do usuário do Windows nos caminhos.
"""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

LOGGER = "claudeedita"
MASCARA = "[OCULTO]"

_PADROES = [
    re.compile(r"gsk_[A-Za-z0-9]{8,}"),  # chave da Groq
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),  # chaves no formato sk-...
    re.compile(r"(?i)(authorization\s*[:=]\s*)(bearer\s+)?\S+"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)((?:api[_-]?key|token|senha|password|secret)\s*[:=]\s*)\S+"),
]
_segredos: set[str] = set()


def registrar_segredo(valor: str | None) -> None:
    """Passa a ocultar este valor em todo registro (ex.: a chave digitada)."""
    if valor and len(valor) >= 6:
        _segredos.add(valor)


def _usuario() -> str | None:
    nome = os.environ.get("USERNAME") or os.environ.get("USER")
    return nome if nome and len(nome) >= 3 else None


def limpar(texto: str) -> str:
    for s in sorted(_segredos, key=len, reverse=True):
        texto = texto.replace(s, MASCARA)
    for p in _PADROES:
        texto = p.sub(lambda m: (m.group(1) if m.groups() and m.group(1) else "") + MASCARA,
                      texto)
    home = str(Path.home())
    if len(home) > 3:
        texto = texto.replace(home, "%USERPROFILE%")
    if (u := _usuario()):
        texto = re.sub(rf"(?i)([\\/]Users[\\/]){re.escape(u)}\b", r"\1%USUARIO%", texto)
    return texto


class FiltroSegredos(logging.Filter):
    def filter(self, registro: logging.LogRecord) -> bool:
        registro.msg = limpar(registro.getMessage())
        registro.args = ()
        if registro.exc_info and not registro.exc_text:
            registro.exc_text = limpar(logging.Formatter().formatException(registro.exc_info))
        elif registro.exc_text:
            registro.exc_text = limpar(registro.exc_text)
        return True


def iniciar(pasta_inst: Path) -> Path:
    """Cria registros/instalacao-AAAA-MM-DD_HHMMSS.log e liga o filtro."""
    pasta = pasta_inst / "registros"
    pasta.mkdir(parents=True, exist_ok=True)
    arq = pasta / f"instalacao-{time.strftime('%Y-%m-%d_%H%M%S')}.log"
    log = logging.getLogger(LOGGER)
    log.setLevel(logging.DEBUG)
    for h in list(log.handlers):
        if getattr(h, "_claudeedita", False):
            log.removeHandler(h)
            h.close()
    h = logging.FileHandler(arq, encoding="utf-8")
    h._claudeedita = True
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
    h.addFilter(FiltroSegredos())
    log.addHandler(h)
    return arq


def relatorio_erro(arquivo_log: Path, linhas: int = 80) -> str:
    """Resumo para o usuário copiar e enviar: últimas linhas, já filtradas."""
    try:
        conteudo = arquivo_log.read_text(encoding="utf-8").splitlines()[-linhas:]
    except OSError:
        conteudo = ["(registro indisponível)"]
    import platform
    import sys

    cab = [f"ClaudeEdita — relatório de erro ({time.strftime('%Y-%m-%d %H:%M')})",
           f"Sistema: {platform.platform()} | Python {sys.version.split()[0]}", "-" * 60]
    return limpar("\n".join(cab + conteudo))
