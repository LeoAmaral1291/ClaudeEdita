"""Downloads conferidos, retomáveis e atômicos.

Regras:
1. O SHA-256 esperado vem do manifesto ANTES do download.
2. O arquivo é gravado como `.parcial`; o hash é calculado durante o download
   (numa retomada, o trecho já baixado é medido primeiro).
3. Só um arquivo que confere é movido para o destino (os.replace = atômico).
4. Arquivo que não confere é apagado e baixado de novo uma vez; se falhar de
   novo, erro — nunca é usado.
5. Um arquivo `.ok` ao lado guarda (sha, tamanho, data) para não reler 3 GB a
   cada execução; `conferir_tudo=True` força a releitura.
"""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from .manifesto import Item

BLOCO = 1 << 20
Progresso = Callable[[int, int], None]  # (bytes prontos, total)


class FalhaDownload(RuntimeError):
    """Rede indisponível depois de todas as tentativas."""


class ArquivoNaoConfere(RuntimeError):
    """O arquivo baixado não tem a impressão digital esperada."""


def _marcador(destino: Path) -> Path:
    return destino.with_name(destino.name + ".ok")


def _assinatura(destino: Path, sha: str) -> str:
    st = destino.stat()
    return f"{sha} {st.st_size} {st.st_mtime_ns}"


def sha256_arquivo(caminho: Path, h=None):
    h = h or hashlib.sha256()
    with open(caminho, "rb") as f:
        while bloco := f.read(BLOCO):
            h.update(bloco)
    return h


def ja_instalado(destino: Path, sha: str, conferir_tudo: bool = False) -> bool:
    if not destino.is_file():
        return False
    marc = _marcador(destino)
    if not conferir_tudo and marc.is_file():
        try:
            if marc.read_text().strip() == _assinatura(destino, sha):
                return True
        except OSError:
            pass
    if sha256_arquivo(destino).hexdigest() == sha:
        marc.write_text(_assinatura(destino, sha))
        return True
    return False


def _transferir(cliente: httpx.Client, it: Item, parcial: Path, progresso: Progresso | None):
    """Baixa (ou continua) para `parcial`; devolve o hash do arquivo inteiro."""
    h = hashlib.sha256()
    ja = parcial.stat().st_size if parcial.exists() else 0
    if ja > it.tamanho:  # parcial maior que o esperado: recomeça
        parcial.unlink()
        ja = 0
    if ja:
        sha256_arquivo(parcial, h)
    cab = {"Range": f"bytes={ja}-"} if ja else {}
    with cliente.stream("GET", it.url, headers=cab) as r:
        if r.status_code == 416:  # nada a continuar: confere o que já existe
            return h
        if r.status_code >= 500 or r.status_code == 429:
            raise httpx.TransportError(f"servidor respondeu {r.status_code}")
        r.raise_for_status()
        if ja and r.status_code != 206:  # servidor ignorou a retomada
            ja, h = 0, hashlib.sha256()
        with open(parcial, "ab" if ja else "wb") as f:
            n = ja
            for bloco in r.iter_bytes():  # sem acumular: nada se perde numa queda
                n += len(bloco)
                if n > it.tamanho:
                    raise ArquivoNaoConfere(f"{it.destino}: maior que o esperado")
                f.write(bloco)
                h.update(bloco)
                if progresso:
                    progresso(n, it.tamanho)
    return h


def baixar(it: Item, pasta_dados: Path, cliente: httpx.Client | None = None,
           progresso: Progresso | None = None, tentativas: int = 5,
           esperar: Callable[[float], None] = time.sleep,
           conferir_tudo: bool = False) -> str:
    """Garante `pasta_dados/it.destino` íntegro. Devolve 'ja_instalado' ou 'baixado'."""
    destino = pasta_dados / it.destino
    if ja_instalado(destino, it.sha256, conferir_tudo):
        if progresso:
            progresso(it.tamanho, it.tamanho)
        return "ja_instalado"
    destino.parent.mkdir(parents=True, exist_ok=True)
    parcial = destino.with_name(destino.name + ".parcial")
    proprio = cliente is None
    cliente = cliente or httpx.Client(timeout=httpx.Timeout(60, read=120), follow_redirects=True)
    try:
        for rodada in range(2):  # 2ª rodada só se o arquivo não conferir
            for tentativa in range(tentativas):
                try:
                    h = _transferir(cliente, it, parcial, progresso)
                    break
                except (httpx.TransportError, httpx.TimeoutException) as e:
                    if tentativa == tentativas - 1:
                        raise FalhaDownload(
                            f"{it.destino}: sem conexão depois de {tentativas} tentativas ({e})"
                        ) from e
                    esperar(min(2 ** tentativa * 2, 60))
            if parcial.exists() and parcial.stat().st_size == it.tamanho \
                    and h.hexdigest() == it.sha256:
                os.replace(parcial, destino)
                _marcador(destino).write_text(_assinatura(destino, it.sha256))
                return "baixado"
            parcial.unlink(missing_ok=True)  # não confere: descarta e tenta do zero
        raise ArquivoNaoConfere(
            f"{it.destino}: o arquivo baixado não confere com a impressão digital esperada "
            "(falha de rede ou adulteração). Ele foi descartado e não será usado.")
    finally:
        if proprio:
            cliente.close()
