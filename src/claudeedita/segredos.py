"""Chaves de API guardadas com segurança.

Ordem de busca: variável de ambiente (útil em testes/nuvem) e depois o cofre
do sistema via `keyring` — no Windows, o Gerenciador de Credenciais, que é
criptografado pela conta do usuário. Chaves nunca são gravadas em arquivos.
"""

from __future__ import annotations

import os

SERVICO = "ClaudeEdita"


def obter(nome: str) -> str | None:
    """`nome` ex.: 'GROQ_API_KEY'."""
    valor = os.environ.get(nome)
    if valor:
        return valor
    try:
        import keyring

        return keyring.get_password(SERVICO, nome)
    except Exception:  # cofre indisponível (ex.: Linux sem chaveiro)
        return None


def salvar(nome: str, valor: str) -> None:
    import keyring

    keyring.set_password(SERVICO, nome, valor)


def apagar(nome: str) -> None:
    import keyring

    keyring.delete_password(SERVICO, nome)
