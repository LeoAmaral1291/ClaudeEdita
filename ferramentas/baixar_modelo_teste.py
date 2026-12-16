"""Baixa UM modelo do manifesto (com conferência do SHA-256) para os testes do CI.

Uso: python ferramentas/baixar_modelo_teste.py yunet-rosto PASTA_DESTINO
Imprime o caminho do arquivo baixado.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import httpx

from claudeedita.instalacao import manifesto


def main() -> None:
    nome, destino = sys.argv[1], Path(sys.argv[2])
    modelo = next(m for m in manifesto.carregar().modelos if m.nome == nome)
    destino.mkdir(parents=True, exist_ok=True)
    for item in modelo.arquivos:
        arq = destino / Path(item.destino).name
        dados = httpx.get(item.url, follow_redirects=True, timeout=120).raise_for_status().content
        if hashlib.sha256(dados).hexdigest() != item.sha256:
            raise SystemExit(f"{arq.name}: SHA-256 não confere")
        arq.write_bytes(dados)
        print(arq)


if __name__ == "__main__":
    main()
