"""Os 9 passos da instalação, sem interface gráfica (testáveis).

A janela (janela.py) só mostra os eventos emitidos aqui. Cada passo pode ser
repetido sem estragar nada: o que já está pronto é conferido e pulado.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import ambiente, downloads, manifesto, modelos, placa_video, registro, sistema
from .erros import ErroInstalacao, explicar

log = logging.getLogger("claudeedita.instalacao")

# estados de um passo
PENDENTE, EXECUTANDO, OK, AVISO, ERRO, PULADO = (
    "pendente", "executando", "ok", "aviso", "erro", "pulado")

TAMANHO_DOWNLOAD_BIBLIOTECAS = {"cu126": 3.25e9, "cpu": 0.95e9}  # bytes, aproximado


@dataclass
class Evento:
    passo: int
    estado: str
    fracao: float | None = None  # None = progresso indeterminado
    detalhe: str = ""
    acao: str = ""  # em erros: o que o usuário deve fazer


@dataclass
class Contexto:
    pasta: Path  # pasta escolhida (ex.: D:\ClaudeEdita)
    pasta_versao: Path  # pasta do código desta versão (pyproject.toml + uv.lock)
    uv: Path
    python: str = sys.executable
    chave_groq: str | None = field(default=None, repr=False)  # nunca vai para o registro
    variante: str = "cu126"
    decisao: placa_video.Decisao | None = None
    cliente: object | None = None  # httpx.Client (testes)
    arquivo_log: Path | None = None
    # executa um comando, chamando ao_ler(linha) para cada linha; devolve o código
    rodar: Callable[[list[str], dict, Callable[[str], None]], int] | None = None
    manifesto: manifesto.Manifesto | None = None

    def man(self) -> manifesto.Manifesto:
        if self.manifesto is None:
            self.manifesto = manifesto.carregar()
        return self.manifesto


Progresso = Callable[[float | None, str], None]


class Aviso(Exception):
    """O passo terminou, mas com algo que o usuário precisa saber."""


# ---------- utilidades ----------


def rodar_processo(cmd: list[str], env: dict, ao_ler: Callable[[str], None]) -> int:
    opcoes = {}
    if sys.platform == "win32":
        opcoes["creationflags"] = subprocess.CREATE_NO_WINDOW  # sem janela preta
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace", **opcoes)
    for linha in p.stdout:
        ao_ler(linha.rstrip())
    return p.wait()


def tamanho_pasta(p: Path) -> int:
    total = 0
    for raiz, _, arquivos in os.walk(p):
        for a in arquivos:
            try:
                total += os.lstat(os.path.join(raiz, a)).st_size
            except OSError:
                pass
    return total


# ---------- os passos ----------


def p_sistema(ctx: Contexto, prog: Progresso) -> str:
    ja = modelos.bytes_presentes(ctx.man(), ctx.pasta) if ctx.pasta.exists() else 0
    rel = sistema.verificar(ctx.pasta, "cu126", espaco_ja_usado=ja)  # sempre 20 GB
    for v in rel.itens:
        log.info("sistema: %s: %s (%s)", v.nome, "ok" if v.ok else "FALHOU", v.detalhe)
    falhas = [v for v in rel.itens if not v.ok and v.bloqueia]
    if falhas:
        raise ErroInstalacao("; ".join(v.detalhe for v in falhas),
                             "Libere espaço ou escolha outra pasta de instalação e clique em "
                             "'Tentar de novo'.")
    resumo = " · ".join(v.detalhe for v in rel.itens if v.nome in ("Sistema", "Espaço em disco"))
    avisos = [v.detalhe for v in rel.itens if not v.ok]
    if avisos:
        raise Aviso(resumo + " | atenção: " + "; ".join(avisos))
    return resumo


def p_gpu(ctx: Contexto, prog: Progresso) -> str:
    try:  # nvidia-smi ausente, travado ou com saída estranha NUNCA interrompe
        placas = placa_video.detectar()
    except Exception:
        log.exception("falha ao consultar o nvidia-smi; seguindo no modo processador")
        placas = []
    d = placa_video.decidir(placas)
    ctx.decisao, ctx.variante = d, d.variante
    log.info("gpu: %s -> variante %s (%s)", placas, d.variante, d.motivo)
    texto = (f"{d.placa.nome}: usar a placa de vídeo" if d.variante == "cu126"
             else f"Modo processador: {d.motivo}")
    if d.aviso:
        raise Aviso(f"{texto}. {d.aviso}")
    return texto


def p_bibliotecas(ctx: Contexto, prog: Progresso) -> str:
    env = ambiente.ambiente_processo(ctx.pasta)
    cmd = ambiente.comando_sync(ctx.uv, ctx.pasta_versao, ctx.variante)
    log.info("executando: %s", " ".join(cmd))
    cache = Path(env["UV_CACHE_DIR"])
    inicial = tamanho_pasta(cache) if cache.exists() else 0
    esperado = TAMANHO_DOWNLOAD_BIBLIOTECAS[ctx.variante]
    ultima = {"linha": "preparando..."}
    parar = threading.Event()

    def acompanhar() -> None:  # progresso aproximado pelo tamanho do cache
        while not parar.wait(1.0):
            feito = tamanho_pasta(cache) - inicial if cache.exists() else 0
            prog(min(feito / esperado, 0.99), ultima["linha"])

    def ao_ler(linha: str) -> None:
        log.debug("uv: %s", linha)
        if linha.strip():
            ultima["linha"] = linha.strip()[:90]

    t = threading.Thread(target=acompanhar, daemon=True)
    t.start()
    try:
        codigo = (ctx.rodar or rodar_processo)(cmd, env, ao_ler)
    finally:
        parar.set()
        t.join(timeout=5)
    if codigo != 0:
        raise ErroInstalacao(
            f"A instalação das bibliotecas falhou (código {codigo}): {ultima['linha']}",
            "Verifique a internet e clique em 'Tentar de novo'. O que já foi baixado é "
            "aproveitado.")
    return f"Python 3.12 e bibliotecas ({'GPU' if ctx.variante == 'cu126' else 'processador'})"


def _extrair(zip_path: Path, membros: tuple[str, ...], destino: Path) -> None:
    """Extrai só os arquivos pedidos, numa pasta temporária, e troca de uma vez."""
    tmp = destino.with_name(destino.name + ".novo")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with zipfile.ZipFile(zip_path) as z:
        nomes = z.namelist()
        for membro in membros:
            achados = [n for n in nomes if n == membro or n.endswith("/" + membro)]
            if not achados:
                raise ErroInstalacao(f"{membro} não encontrado em {zip_path.name}",
                                     "Baixe o instalador de novo.", pode_repetir=False)
            (tmp / Path(membro).name).write_bytes(z.read(achados[0]))
    if destino.exists():
        shutil.rmtree(destino)
    os.replace(tmp, destino)


def p_ffmpeg(ctx: Contexto, prog: Progresso) -> str:
    itens = [i for i in ctx.man().avulsos if i.extrair]
    if not itens:  # o FFmpeg fixado no manifesto é a versão para Windows
        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            return "Usando o FFmpeg já instalado neste sistema"
        raise Aviso("FFmpeg não encontrado. Instale-o pelo gerenciador de pacotes do sistema.")
    for it in itens:
        downloads.baixar(it, ctx.pasta, cliente=ctx.cliente,
                         progresso=lambda n, t: prog(n / t, f"{n / 1e6:.0f} de {t / 1e6:.0f} MB"))
        destino = ctx.pasta / it.pasta_extracao
        if not all((destino / Path(m).name).exists() for m in it.extrair):
            _extrair(ctx.pasta / it.destino, it.extrair, destino)
    return "FFmpeg conferido e instalado"


def p_modelos(ctx: Contexto, prog: Progresso) -> str:
    man = ctx.man()
    so_modelos = manifesto.Manifesto(man.versao, man.modelos,
                                     tuple(a for a in man.avulsos if not a.extrair))

    def cb(grupo, g_feito, g_total, feito, total):
        prog(feito / total, f"{grupo}: {g_feito / 1e9:.2f} de {g_total / 1e9:.2f} GB")

    res = modelos.instalar(so_modelos, ctx.pasta, cliente=ctx.cliente, progresso=cb)
    novos = sum(r.estado == "baixado" for r in res)
    return (f"{len(res)} arquivos conferidos ({so_modelos.tamanho_total / 1e9:.1f} GB)"
            + (f", {novos} baixados" if novos else ", nada a baixar"))


def p_teste_gpu(ctx: Contexto, prog: Progresso) -> str:
    from .. import config
    from . import teste_gpu

    if ctx.variante != "cu126":
        config.salvar({**teste_gpu.config_atual(ctx.pasta), "dispositivo": "cpu",
                       "precisao": "int8", "ordem_auto": ["groq", "local-large"]}, ctx.pasta)
        return "Sem placa compatível: configurado para o processador"
    prog(None, "transcrevendo o áudio de teste na placa de vídeo...")
    try:
        rel = teste_gpu.testar(ctx.pasta)
    except Exception:
        log.exception("teste da GPU falhou")
        config.salvar({**teste_gpu.config_atual(ctx.pasta), "dispositivo": "cpu",
                       "precisao": "int8", "ordem_auto": ["groq", "local-large"]}, ctx.pasta)
        raise Aviso("O teste da placa falhou; o editor vai usar o processador (mais lento). "
                    "Detalhes no registro.")
    if rel["escolha"]["dispositivo"] == "cuda":
        t = rel["tentativas"][-1]
        acerto = f", acerto {t['acerto']:.0%}" if t.get("acerto") is not None else ""
        return (f"Placa aprovada ({t['precisao']}): uso de pico {t['uso_pico_pct']}%, "
                f"memória {t['memoria_pico_mb']} MB, {t['fator_tempo_real']}x o tempo real"
                + acerto)
    motivos = "; ".join(m for t in rel["tentativas"] for m in t["motivos"]) or "sem áudio de teste"
    raise Aviso(f"Placa reprovada no teste ({motivos}). O editor vai usar o processador.")


def p_groq(ctx: Contexto, prog: Progresso) -> str:
    if not ctx.chave_groq:
        raise PularPasso("Não configurada (opcional; pode ser feita depois)")
    import httpx

    from .. import segredos

    chave = ctx.chave_groq.strip()
    registro.registrar_segredo(chave)
    try:  # a lista de modelos não gasta cota
        c = ctx.cliente or httpx.Client(timeout=30)
        r = c.get("https://api.groq.com/openai/v1/models",
                  headers={"Authorization": f"Bearer {chave}"})
        codigo = r.status_code
    except Exception as e:
        log.warning("Groq inacessível: %s", e)
        codigo = None
    if codigo in (401, 403):
        raise Aviso("A Groq recusou essa chave; ela não foi guardada. Você pode cadastrar "
                    "outra depois (o editor funciona sem ela).")
    segredos.salvar("GROQ_API_KEY", chave)
    if codigo != 200:
        raise Aviso("Chave guardada no cofre do Windows, mas não foi possível testá-la agora "
                    "(sem conexão com a Groq).")
    return "Chave válida, guardada no Gerenciador de Credenciais do Windows"


def versao_do_codigo(pasta_versao: Path) -> str:
    import tomllib

    try:
        dados = tomllib.loads((pasta_versao / "pyproject.toml").read_text(encoding="utf-8"))
        return dados["project"]["version"]
    except (OSError, KeyError, ValueError):
        return pasta_versao.name


def instalado(ctx: Contexto) -> bool:
    """O código roda de <pasta>/programa/versoes/<versão> (não do repositório)."""
    from . import versoes

    return ctx.pasta_versao.resolve().parent == versoes.pasta_versoes(ctx.pasta.resolve())


def p_claude_code(ctx: Contexto, prog: Progresso) -> str:
    from . import plugin

    exe = plugin.localizar_claude()
    if not exe:
        raise Aviso("Claude Code não encontrado neste computador. Instale o Claude Code e "
                    "abra o atalho 'ClaudeEdita – Instalador' para concluir.")
    if not instalado(ctx):  # desenvolvimento: não mexe no Claude Code de quem programa
        return "Claude Code encontrado (o plugin só é registrado no editor instalado)"
    prog(None, "registrando o plugin no Claude Code...")
    res = plugin.registrar(ctx.pasta, versao_do_codigo(ctx.pasta_versao), exe)
    if not res.ok:
        raise Aviso(f"{res.mensagem} Abra o atalho 'ClaudeEdita – Instalador' para tentar "
                    "de novo.")
    return res.mensagem


def p_teste_final(ctx: Contexto, prog: Progresso) -> str:
    prog(None, "rodando o diagnóstico do editor...")
    env = ambiente.ambiente_processo(ctx.pasta)
    saida: list[str] = []

    def ao_ler(linha: str) -> None:
        log.info("diagnóstico: %s", linha)
        saida.append(linha)
        prog(None, linha[:90])

    codigo = (ctx.rodar or rodar_processo)(
        [ctx.python, "-m", "claudeedita.cli", "diagnostico"], env, ao_ler)
    if codigo != 0:
        falhas = [l for l in saida if l.startswith("FALHA")] or saida[-3:]
        raise ErroInstalacao("O teste final encontrou problemas: " + " | ".join(falhas),
                             "Clique em 'Tentar de novo'. Se repetir, envie o relatório de erro.")
    transcricao = [l.split(" ", 1)[1] for l in saida if l.startswith("OK Transcrição")]
    concluir(ctx)
    return transcricao[-1] if transcricao else "Tudo funcionando"


def concluir(ctx: Contexto) -> None:
    """Depois do teste final aprovado: grava a variante, marca a versão como completa
    e passa a usá-la (troca atômica). No desenvolvimento (código fora de
    programa/versoes) só grava a variante."""
    from .. import config
    from . import versoes

    config.salvar({**config.carregar(ctx.pasta), "variante": ctx.variante}, ctx.pasta)
    pv = ctx.pasta_versao.resolve()
    if pv.parent != versoes.pasta_versoes(ctx.pasta.resolve()):
        log.info("código fora de programa/versoes (desenvolvimento): versão não ativada")
        return
    versoes.marcar_completa(pv, {"versao": pv.name, "variante": ctx.variante})
    versoes.ativar(ctx.pasta.resolve(), pv.name)
    log.info("versão %s marcada como completa e em uso", pv.name)


class PularPasso(Exception):
    pass


PASSOS: list[tuple[str, Callable[[Contexto, Progresso], str]]] = [
    ("Verificando o sistema", p_sistema),
    ("Detectando a placa de vídeo", p_gpu),
    ("Instalando o Python e as bibliotecas", p_bibliotecas),
    ("Instalando o FFmpeg", p_ffmpeg),
    ("Baixando os modelos de transcrição", p_modelos),
    ("Testando a placa de vídeo", p_teste_gpu),
    ("Chave da Groq (opcional)", p_groq),
    ("Ligando ao Claude Code", p_claude_code),
    ("Teste final", p_teste_final),
]


class Instalacao:
    def __init__(self, ctx: Contexto, emitir: Callable[[Evento], None],
                 passos: list | None = None):
        self.ctx, self.emitir = ctx, emitir
        self.passos = passos or PASSOS
        self.falhou_em: int | None = None
        self.avisos: dict[int, str] = {}  # passo -> texto do aviso (vale o último resultado)

    def executar(self, desde: int = 0) -> bool:
        if self.ctx.arquivo_log is None:
            self.ctx.arquivo_log = registro.iniciar(self.ctx.pasta)
        registro.registrar_segredo(self.ctx.chave_groq)
        log.info("instalação em %s (a partir do passo %d)", self.ctx.pasta, desde + 1)
        for i, (titulo, func) in enumerate(self.passos):
            if i < desde:
                continue
            self.emitir(Evento(i, EXECUTANDO, 0.0, ""))
            log.info("passo %d: %s", i + 1, titulo)
            t0 = time.perf_counter()
            self.avisos.pop(i, None)

            def prog(fracao, detalhe="", i=i):
                self.emitir(Evento(i, EXECUTANDO, fracao, detalhe))

            try:
                detalhe = func(self.ctx, prog)
                self.emitir(Evento(i, OK, 1.0, detalhe))
                log.info("passo %d ok em %.1fs: %s", i + 1, time.perf_counter() - t0, detalhe)
            except PularPasso as e:
                self.emitir(Evento(i, PULADO, 1.0, str(e)))
                log.info("passo %d pulado: %s", i + 1, e)
            except Aviso as e:
                self.avisos[i] = str(e)
                self.emitir(Evento(i, AVISO, 1.0, str(e)))
                log.warning("passo %d com aviso: %s", i + 1, e)
            except Exception as e:
                exp = explicar(e)
                log.exception("passo %d falhou: %s", i + 1, exp.mensagem)
                self.falhou_em = i
                self.emitir(Evento(i, ERRO, None, exp.mensagem, exp.acao))
                return False
        self.falhou_em = None
        log.info("instalação concluída%s", f" com {len(self.avisos)} aviso(s)" if self.avisos else "")
        return True

    def resumo_final(self) -> tuple[str, str]:
        """Mensagem do fim, honesta: (estado OK ou AVISO, texto)."""
        if not self.avisos:
            return OK, ("✔ Instalação concluída. Use o atalho 'ClaudeEdita – Diagnóstico' "
                        "quando quiser conferir tudo de novo.")
        linhas = []
        for i in sorted(self.avisos):
            titulo, func = self.passos[i]
            if func is p_claude_code or titulo == "Ligando ao Claude Code":
                linhas.append("• Falta ligar ao Claude Code: o editor ainda NÃO pode ser usado "
                              "pelo Claude. " + (
                                  "Instale o Claude Code e abra" if "não encontrado"
                                  in self.avisos[i] else "Abra") + " o atalho 'ClaudeEdita – "
                              "Instalador' para concluir (o que já foi baixado é aproveitado).")
            else:
                linhas.append(f"• {self.passos[i][0]}: veja o aviso em amarelo acima.")
        n = len(self.avisos)
        return AVISO, (f"⚠ Editor instalado, mas com {n} pendência{'s' if n > 1 else ''}:\n"
                       + "\n".join(linhas))
