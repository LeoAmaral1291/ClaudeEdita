"""Configuração gravada pelo instalador (Etapa 1B).

O atalho do editor define CLAUDEEDITA_DADOS com a pasta escolhida na
instalação (ex.: D:\\ClaudeEdita). Sem essa variável — como no
desenvolvimento e nos testes — nada aqui muda o comportamento da Etapa 1A.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

VARIAVEL = "CLAUDEEDITA_DADOS"
NOMES_LOCAIS = {  # nome do modelo nos motores -> pasta instalada
    "large-v3": "faster-whisper-large-v3",
    "wav2vec2-pt": "wav2vec2-portugues",
}


def pasta_instalacao() -> Path | None:
    valor = os.environ.get(VARIAVEL)
    return Path(valor) if valor else None


def carregar(base: Path | None = None) -> dict:
    """Conteúdo do config.json, ou {} se não houver instalação/arquivo."""
    base = base or pasta_instalacao()
    if not base:
        return {}
    try:
        return json.loads((base / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def salvar(dados: dict, base: Path) -> Path:
    """Grava de forma atômica (o arquivo nunca fica pela metade)."""
    arq = base / "config.json"
    tmp = arq.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, arq)
    return arq


def modelo_local(nome: str) -> Path | None:
    """Pasta do modelo instalado, se existir e estiver completa; senão None."""
    base = pasta_instalacao()
    pasta_nome = NOMES_LOCAIS.get(nome)
    if not base or not pasta_nome:
        return None
    pasta = base / "modelos" / pasta_nome
    if not (pasta / "config.json").is_file() or any(pasta.glob("*.parcial")):
        return None
    return pasta
