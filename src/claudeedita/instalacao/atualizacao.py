"""Atualização segura do editor.

Ordem (cada etapa pode falhar ou ser interrompida sem estragar a versão em uso):
 1. trava: só uma atualização por vez;
 2. pacote conferido: SHA-256 do .zip contra o SHA256SUMS da versão publicada
    (e contra a impressão digital que o próprio GitHub mostra do arquivo);
 3. cópia de segurança do config.json;
 4. extração numa pasta NOVA (programa/versoes/<versão>), sem a marca .completa;
 5. bibliotecas (uv sync --locked, mesma variante CPU/GPU já instalada);
 6. componentes que a versão nova pedir (modelos/FFmpeg, conferidos por hash);
 7. autoteste: o diagnóstico da versão NOVA precisa passar;
 8. marca .completa e troca atômica de atual.txt (a de antes vira a anterior).
Se algo falhar, a pasta nova é apagada e o editor continua na versão de antes.
Projetos, vídeos, modelos e a chave da Groq não são tocados.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import time
import tomllib
import zipfile
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path, PurePosixPath

from .. import config
from . import ambiente, downloads, manifesto, versoes

log = logging.getLogger("claudeedita.atualizacao")

REPOSITORIO = "LeoAmaral1291/ClaudeEdita"
API_ULTIMA = f"https://api.github.com/repos/{REPOSITORIO}/releases/latest"
NOME_PACOTE = re.compile(r"^claudeedita-([0-9A-Za-z.+_-]+)\.zip$")
TRAVA_VENCIDA_S = 6 * 3600
BACKUPS_MANTIDOS = 10


class ErroAtualizacao(Exception):
    pass


def _ponto(nome: str) -> None:
    """Falha simulada (só para testes): CLAUDEEDITA_FALHAR_EM=<etapa>."""
    if os.environ.get("CLAUDEEDITA_FALHAR_EM") == nome:
        raise RuntimeError(f"falha simulada em '{nome}'")


def processo_vivo(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":  # os.kill no Windows ENCERRA o processo; aqui só consulta
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5  # acesso negado = existe
        try:
            codigo = ctypes.c_ulong()
            k32.GetExitCodeProcess(h, ctypes.byref(codigo))
            return codigo.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _trava_abandonada(arq: Path) -> bool:
    """Sobra de uma atualização interrompida: o processo dono não existe mais
    (ou a trava é muito antiga)."""
    try:
        idade = time.time() - arq.stat().st_mtime
        pid = int(arq.read_text().strip() or 0)
    except (OSError, ValueError):
        return False
    return idade > TRAVA_VENCIDA_S or not processo_vivo(pid)


@contextmanager
def trava(inst: Path):
    arq = versoes.pasta_programa(inst) / "atualizacao.trava"
    arq.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(arq, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if not _trava_abandonada(arq):
                raise ErroAtualizacao(
                    "Já há uma atualização em andamento. Espere ela terminar e tente de novo.")
            log.info("trava abandonada removida (atualização interrompida antes)")
            arq.unlink(missing_ok=True)
    else:
        raise ErroAtualizacao("não foi possível criar a trava da atualização")
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield
    finally:
        arq.unlink(missing_ok=True)


# ---------- conferência do pacote ----------


def ler_somas(texto: str) -> dict[str, str]:
    """Formato do sha256sum: '<64 hex>  nome' ou '<64 hex> *nome'."""
    somas = {}
    for linha in texto.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(\S.*)$", linha.strip())
        if m:
            somas[m.group(2).strip()] = m.group(1).lower()
    return somas


def conferir_pacote(arquivo: Path, sha_esperado: str) -> None:
    obtido = downloads.sha256_arquivo(arquivo).hexdigest()
    if obtido != sha_esperado.lower():
        raise ErroAtualizacao(
            f"O pacote {arquivo.name} não confere com a impressão digital publicada "
            "(pode estar corrompido ou adulterado). Nada foi alterado.")


def versao_do_pacote(arquivo: Path) -> str:
    with zipfile.ZipFile(arquivo) as z:
        try:
            dados = tomllib.loads(z.read("pyproject.toml").decode("utf-8"))
        except KeyError:
            raise ErroAtualizacao(f"{arquivo.name} não é um pacote do ClaudeEdita") from None
    versao = dados.get("project", {}).get("version", "")
    if not versoes.NOME_VALIDO.match(versao):
        raise ErroAtualizacao(f"versão inválida no pacote: {versao!r}")
    return versao


def extrair_seguro(arquivo: Path, destino: Path) -> None:
    """Extrai recusando caminhos absolutos ou com '..' (zip malicioso)."""
    with zipfile.ZipFile(arquivo) as z:
        for info in z.infolist():
            p = PurePosixPath(info.filename.replace("\\", "/"))
            if p.is_absolute() or ".." in p.parts or (p.parts and ":" in p.parts[0]):
                raise ErroAtualizacao(f"caminho perigoso no pacote: {info.filename}")
        destino.mkdir(parents=True, exist_ok=True)
        z.extractall(destino)


def baixar_ultima(inst: Path, cliente=None) -> tuple[str, Path]:
    """Baixa o pacote da última versão publicada no GitHub, conferido. -> (versão, zip)."""
    import httpx

    c = cliente or httpx.Client(timeout=60, follow_redirects=True)
    r = c.get(API_ULTIMA, headers={"Accept": "application/vnd.github+json"})
    if r.status_code == 404:
        raise ErroAtualizacao("Ainda não há nenhuma versão publicada para atualizar.")
    r.raise_for_status()
    rel = r.json()
    ativos = {a["name"]: a for a in rel.get("assets", [])}
    pacotes = [n for n in ativos if NOME_PACOTE.match(n)]
    if len(pacotes) != 1 or "SHA256SUMS" not in ativos:
        raise ErroAtualizacao("A versão publicada não tem o pacote e o SHA256SUMS esperados.")
    nome = pacotes[0]
    somas = ler_somas(c.get(ativos["SHA256SUMS"]["browser_download_url"]).text)
    sha = somas.get(nome)
    if not sha:
        raise ErroAtualizacao(f"{nome} não está no SHA256SUMS publicado.")
    digest = (ativos[nome].get("digest") or "").removeprefix("sha256:")
    if digest and digest.lower() != sha:  # duas fontes têm de concordar
        raise ErroAtualizacao("O SHA256SUMS e o GitHub discordam sobre o pacote. Nada foi "
                              "alterado; avise o desenvolvedor.")
    item = manifesto.Item(url=ativos[nome]["browser_download_url"],
                          destino=f"programa/downloads/{nome}", sha256=sha,
                          tamanho=int(ativos[nome]["size"]), grupo="atualização")
    downloads.baixar(item, inst, cliente=c)
    return NOME_PACOTE.match(nome).group(1), inst / item.destino


# ---------- montagem e troca ----------


def copiar_config(inst: Path, motivo: str) -> Path | None:
    arq = inst / "config.json"
    if not arq.is_file():
        return None
    pasta = inst / "config-backups"
    pasta.mkdir(exist_ok=True)
    copia = pasta / f"config-{datetime.now():%Y%m%d_%H%M%S}-{motivo}.json"
    shutil.copy2(arq, copia)
    for velho in sorted(pasta.glob("config-*.json"))[:-BACKUPS_MANTIDOS]:
        velho.unlink(missing_ok=True)
    return copia


def variante_instalada(inst: Path) -> str:
    cfg = config.carregar(inst)
    v = cfg.get("variante") or ("cu126" if cfg.get("dispositivo") == "cuda" else "cpu")
    return v if v in ambiente.VARIANTES else "cpu"


def localizar_uv(inst: Path) -> Path:
    for c in (os.environ.get("CLAUDEEDITA_UV"), versoes.pasta_programa(inst) / "uv.exe",
              versoes.pasta_programa(inst) / "uv", shutil.which("uv")):
        if c and Path(c).is_file():
            return Path(c)
    raise ErroAtualizacao("O programa 'uv' não foi encontrado na pasta do editor. "
                          "Rode o instalador de novo.")


def _rodar(cmd: list[str], env: dict) -> int:
    opcoes = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", **opcoes)
    for linha in (r.stdout + r.stderr).splitlines():
        log.info("  %s", linha)
    return r.returncode


def instalar_pacote(inst: Path, pacote: Path, *, sha_esperado: str | None = None,
                    rodar: Callable[[list[str], dict], int] = _rodar,
                    componentes: Callable[[Path, Path], None] | None = None,
                    avisar: Callable[[str], None] = print) -> str:
    """Instala a versão do `pacote` ao lado da atual e troca só se o autoteste passar."""
    inst = inst.resolve()
    with trava(inst):
        if sha_esperado:
            conferir_pacote(pacote, sha_esperado)
        nova = versao_do_pacote(pacote)
        velha = versoes.em_uso(inst)
        if nova == velha:
            avisar(f"O editor já está na versão {nova}.")
            return nova
        sobras = versoes.limpar(inst)
        if sobras:
            log.info("sobras de atualizações anteriores apagadas: %s", sobras)
        destino = versoes.pasta_da_versao(inst, nova)
        if versoes.completa(inst, nova):  # já montada e testada antes (ex.: a anterior)
            versoes.ativar(inst, nova)
            avisar(f"Versão {nova} reativada.")
            return nova
        try:
            avisar(f"Montando a versão {nova} (a {velha or 'atual'} continua funcionando)...")
            copiar_config(inst, f"antes-de-{nova}")
            shutil.rmtree(destino, ignore_errors=True)
            extrair_seguro(pacote, destino)
            _ponto("extrair")
            env = ambiente.ambiente_processo(inst)
            variante = variante_instalada(inst)
            avisar(f"Instalando as bibliotecas ({variante})...")
            if rodar(ambiente.comando_sync(localizar_uv(inst), destino, variante), env) != 0:
                raise ErroAtualizacao("A instalação das bibliotecas da versão nova falhou.")
            _ponto("bibliotecas")
            avisar("Conferindo modelos e ferramentas pedidos pela versão nova...")
            (componentes or instalar_componentes)(inst, destino)
            _ponto("componentes")
            avisar("Autoteste da versão nova...")
            cmd = [str(versoes.python_da_versao(destino)), "-m", "claudeedita.cli",
                   "diagnostico", "--rapido"]
            if rodar(cmd, env) != 0:
                raise ErroAtualizacao("A versão nova não passou no autoteste.")
            _ponto("autoteste")
            versoes.marcar_completa(destino, {"versao": nova, "variante": variante})
            _ponto("marcar")
            versoes.ativar(inst, nova)
        except BaseException as e:  # inclui Ctrl+C: nunca deixa a pasta nova pela metade
            if nova not in (versoes.atual(inst), versoes.anterior(inst)):
                shutil.rmtree(destino, ignore_errors=True)
            log.exception("atualização para %s falhou", nova)
            if isinstance(e, ErroAtualizacao):
                raise ErroAtualizacao(f"{e} O editor continua na versão {velha}.") from e
            if isinstance(e, Exception):
                raise ErroAtualizacao(f"A atualização falhou ({e}). O editor continua na "
                                      f"versão {velha}.") from e
            raise
        config.salvar({**config.carregar(inst), "variante": variante}, inst)
        versoes.limpar(inst)
        atualizar_plugin(inst, nova, avisar)
        avisar(f"Pronto: versão {nova} em uso. Para voltar, use 'Voltar versão anterior'.")
        return nova


def atualizar_plugin(inst: Path, versao: str, avisar: Callable[[str], None] = print) -> None:
    """Regera e re-registra o plugin do Claude Code (se o Claude Code existir).
    Uma falha aqui não desfaz a atualização: o editor já está funcionando."""
    from . import plugin

    if not plugin.localizar_claude():
        return
    try:
        res = plugin.registrar(inst, versao)
    except Exception as e:  # nunca derruba uma atualização já concluída
        log.exception("plugin não atualizado")
        res = plugin.Resultado(False, str(e))
    if not res.ok:
        avisar(f"Atenção: o plugin do Claude Code não foi atualizado ({res.mensagem}). "
               "Rode 'claudeedita.cmd registrar-plugin' ou o atalho 'ClaudeEdita – Instalador'.")


def instalar_componentes(inst: Path, pasta_versao: Path) -> None:
    """Modelos e FFmpeg do manifesto da versão NOVA (o que já existe e confere é pulado)."""
    from . import modelos, passos

    man = manifesto.carregar(pasta_versao / "src" / "claudeedita" / "instalacao"
                             / "componentes.toml")
    so_modelos = manifesto.Manifesto(man.versao, man.modelos,
                                     tuple(a for a in man.avulsos if not a.extrair))
    modelos.instalar(so_modelos, inst)
    ctx = passos.Contexto(pasta=inst, pasta_versao=pasta_versao, uv=Path("uv"), manifesto=man)
    try:
        passos.p_ffmpeg(ctx, lambda *_: None)
    except passos.Aviso:
        pass


def atualizar(inst: Path, arquivo: Path | None = None, sha: str | None = None,
              cliente=None) -> str:
    """Atualiza a partir do GitHub (padrão) ou de um pacote local conferido."""
    if arquivo is None:
        _versao, arquivo = baixar_ultima(inst, cliente)
        return instalar_pacote(inst, arquivo)
    if not sha:  # pacote local: exige o SHA256SUMS ao lado dele
        somas = arquivo.with_name("SHA256SUMS")
        if not somas.is_file():
            raise ErroAtualizacao(f"Falta o arquivo SHA256SUMS ao lado de {arquivo.name}; sem "
                                  "ele não dá para conferir o pacote. Nada foi alterado.")
        sha = ler_somas(somas.read_text(encoding="utf-8")).get(arquivo.name)
        if not sha:
            raise ErroAtualizacao(f"{arquivo.name} não está no SHA256SUMS. Nada foi alterado.")
    return instalar_pacote(inst, arquivo, sha_esperado=sha)
