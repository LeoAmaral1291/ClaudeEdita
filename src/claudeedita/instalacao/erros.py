"""Mensagens de erro em português, sempre com o que fazer."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

from .downloads import ArquivoNaoConfere, FalhaDownload
from .manifesto import ManifestoInvalido


class ErroInstalacao(RuntimeError):
    """Erro já explicado para o usuário."""

    def __init__(self, mensagem: str, acao: str = "", pode_repetir: bool = True):
        super().__init__(mensagem)
        self.mensagem, self.acao, self.pode_repetir = mensagem, acao, pode_repetir


@dataclass
class Explicacao:
    mensagem: str
    acao: str
    pode_repetir: bool = True


def explicar(e: BaseException) -> Explicacao:
    if isinstance(e, ErroInstalacao):
        return Explicacao(e.mensagem, e.acao, e.pode_repetir)
    if isinstance(e, FalhaDownload):
        return Explicacao(
            f"Não foi possível baixar um componente: a conexão com a internet falhou. ({e})",
            "Verifique a internet e clique em 'Tentar de novo'. O download continua de onde "
            "parou. Se usa antivírus ou rede de empresa, ele pode estar bloqueando o site citado.")
    if isinstance(e, ArquivoNaoConfere):
        return Explicacao(
            "Um arquivo baixado não confere com a impressão digital esperada. Ele foi "
            "descartado e NÃO será usado.",
            "Clique em 'Tentar de novo'. Se o erro continuar, pode haver interferência na rede "
            "(proxy ou antivírus). Envie o relatório de erro.")
    if isinstance(e, ManifestoInvalido):
        return Explicacao(
            f"A lista de componentes do instalador está danificada ({e}).",
            "Baixe o instalador de novo, somente da página oficial de Releases do ClaudeEdita.",
            pode_repetir=False)
    if isinstance(e, PermissionError):
        return Explicacao(f"Sem permissão para gravar: {e.filename or e}.",
                          "Escolha outra pasta de instalação (ex.: D:\\ClaudeEdita) ou feche "
                          "programas que estejam usando os arquivos.")
    if isinstance(e, OSError) and getattr(e, "errno", None) == 28:
        return Explicacao("O disco ficou sem espaço durante a instalação.",
                          "Libere espaço no disco escolhido e clique em 'Tentar de novo'.")
    if isinstance(e, subprocess.CalledProcessError):
        return Explicacao(f"Um programa auxiliar falhou (código {e.returncode}).",
                          "Clique em 'Tentar de novo'. Se repetir, envie o relatório de erro.")
    return Explicacao(f"Erro inesperado: {type(e).__name__}: {e}",
                      "Clique em 'Tentar de novo'. Se repetir, envie o relatório de erro.")
