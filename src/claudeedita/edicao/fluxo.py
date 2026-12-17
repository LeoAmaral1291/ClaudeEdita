"""Comandos do fluxo de edição (chamados pela linha de comando e pelo plugin).

    preparar VIDEO     projeto + transcrição + roteiro numerado
    roteiro  [PASTA]   refaz o roteiro a partir da transcrição do projeto
    plano    [PASTA]   confere trabalho/edicao.json (escrito pelo Claude)
    previa   [PASTA]   prévia 540x960 + folha de quadros (para aprovação)
    exportar [PASTA]   vídeo final 1080x1920; só a partir de uma prévia do MESMO plano

Sem PASTA, usa o projeto mais recente.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from ..projeto import OriginalAlterado, Projeto, pasta_base
from ..transcricao import Transcricao
from . import plano as mplano
from . import duvidas, escuta, render, roteiro


class ErroFluxo(RuntimeError):
    pass


def resolver_projeto(pasta: str | None, base: Path | None = None) -> Projeto:
    if pasta:
        p = Path(pasta)
        if not (p / "projeto.json").is_file():
            candidato = (base or pasta_base()) / pasta
            if (candidato / "projeto.json").is_file():
                p = candidato
            else:
                raise ErroFluxo(f"não é uma pasta de projeto: {pasta}")
        return Projeto.abrir(p)
    raiz = base or pasta_base()
    projetos = sorted((d for d in raiz.glob("*") if (d / "projeto.json").is_file()),
                      key=lambda d: (d / "projeto.json").stat().st_mtime, reverse=True)
    if not projetos:
        raise ErroFluxo(f"nenhum projeto em {raiz}. Comece com: preparar \"<vídeo>\"")
    return Projeto.abrir(projetos[0])


def listar(base: Path | None = None) -> list[tuple[Path, dict]]:
    raiz = base or pasta_base()
    saida = []
    pastas = [d for d in raiz.glob("*") if (d / "projeto.json").is_file()]
    for d in sorted(pastas, key=lambda d: (d / "projeto.json").stat().st_mtime, reverse=True):
        arq = d / "projeto.json"
        if arq.is_file():
            try:
                saida.append((d, json.loads(arq.read_text(encoding="utf-8"))))
            except ValueError:
                continue
    return saida


def _transcricao(p: Projeto) -> Transcricao:
    arq = p.trabalho / "transcricao.json"
    if not arq.is_file():
        raise ErroFluxo("o projeto ainda não tem transcrição (use 'preparar')")
    return Transcricao.carregar(arq)


def _correcoes(p: Projeto) -> list:
    try:
        return duvidas.carregar(p.trabalho)
    except duvidas.CorrecaoInvalida as e:
        raise ErroFluxo(str(e)) from None


def gerar_roteiro(p: Projeto) -> Path:
    t = _transcricao(p)
    audio = p.audio if p.audio.is_file() else None
    r, _ = roteiro.gerar(t, audio, p.trabalho, _correcoes(p))
    return r


def corrigir(p: Projeto, de: int, ate: int, texto: str | None) -> tuple:
    """Correção (ou confirmação, texto None) do TEXTO de #de–#ate; refaz o roteiro."""
    t = _transcricao(p)
    try:
        c, fora = duvidas.registrar(p.trabalho, t.palavras, de, ate, texto)
    except duvidas.CorrecaoInvalida as e:
        raise ErroFluxo(str(e)) from None
    gerar_roteiro(p)
    return c, fora


def _plano(p: Projeto):
    from ..transcricao.faster_whisper_motor import carregar_wav

    if not p.audio.is_file():
        _conferir_original(p)  # o áudio sai do original: ele precisa existir
    t = _transcricao(p)
    ed = mplano.ler_edicao(p.trabalho / "edicao.json", len(t.palavras))
    marcas = []
    analise = p.trabalho / "analise.json"
    if analise.is_file():
        marcas = json.loads(analise.read_text(encoding="utf-8")).get("marcas", [])
    correcoes = _correcoes(p)
    onda = carregar_wav(p.extrair_audio())
    pl = mplano.calcular(t, onda, ed, marcas, correcoes)
    if pl.ok:
        escuta.aplicar(pl, escuta.carregar(p.trabalho))
    pl.salvar(p.trabalho / "plano.json")
    (p.trabalho / "plano.txt").write_text(mplano.resumo(pl), encoding="utf-8")
    return pl, t, onda, correcoes


def conferir_plano(p: Projeto) -> mplano.Plano:
    return _plano(p)[0]


def _nome_final(titulo: str, sufixo: str = "9x16") -> str:
    base = re.sub(r"[^\w-]+", "_", titulo.strip())[:50].strip("_") or "video"
    return f"{base}_{sufixo}.mp4"


def _conferir_original(p: Projeto) -> None:
    """O original ainda está lá e igual? (a transcrição e os cortes dependem dele)"""
    if not p.original.is_file():
        raise ErroFluxo(f"o vídeo original não está mais em {p.original}. Volte o arquivo "
                        "para esse lugar (com o mesmo nome) ou comece de novo com 'preparar'.")
    p.conferir_original()


def _renderizar(p: Projeto, pl: mplano.Plano, perfil, destino: Path, avisar):
    import subprocess

    try:
        return render.renderizar(p.original, pl, perfil, p.trabalho, destino, avisar,
                                 palavras=_transcricao(p).palavras)
    except (subprocess.CalledProcessError, ValueError) as e:
        raise ErroFluxo(f"não consegui ler o vídeo original com o FFmpeg ({e}); confira se o "
                        "arquivo abre num reprodutor de vídeo") from None


def previa(p: Projeto, avisar=print, ouvir: bool = True) -> render.Resultado:
    import time

    comeco = time.perf_counter()
    _conferir_original(p)  # o original mudou? a transcrição não vale mais: para já
    pl, t, onda, correcoes = _plano(p)
    if not pl.ok:
        raise ErroFluxo("o plano tem falhas:\n" + "\n".join(f"FALHA {e}" for e in pl.erros))
    perfil = render.perfis(pl.formato)[0]
    destino = p.caminho_seguro(f"saida/previa_{perfil.sufixo}.mp4")
    res = _renderizar(p, pl, perfil, destino, avisar)
    esc = None
    if ouvir:
        vis = duvidas.textos(t.palavras, correcoes)
        cort = mplano.Cortador(t, onda)
        esc = escuta.ouvir(destino, pl, res.mapa, res.fps, vis, cort, avisar)
        if esc.novos:  # som a mais na borda de um corte: acerta e refaz a prévia uma vez
            escuta.salvar(p.trabalho, escuta.juntar(escuta.carregar(p.trabalho), esc.novos))
            for a in esc.novos:
                avisar(f"  acertando o corte {'depois' if a.lado == 'fim' else 'antes'} de "
                       f"#{a.palavra}: tinha \"{a.ouvido}\" a mais")
            pl = _plano(p)[0]
            res = _renderizar(p, pl, perfil, destino, avisar)
            esc2 = escuta.ouvir(destino, pl, res.mapa, res.fps, vis, cort, avisar)
            esc2.avisos += [f"ainda há \"{a.ouvido}\" na borda de #{a.palavra}: ouça"
                            for a in esc2.novos]
            esc2.novos = esc.novos
            esc2.infos = list(dict.fromkeys(esc.infos + esc2.infos))
            esc = esc2
    res.escuta = esc
    res.segundos = time.perf_counter() - comeco  # tudo: montagem, escuta e acertos
    (p.saida / "previa.json").write_text(json.dumps({
        "plano": render.assinatura(pl), "duracao": round(res.duracao, 2),
        "formato": pl.formato, "arquivo": destino.name,
        "criada": datetime.now().isoformat(timespec="seconds"),
        "escuta": None if esc is None else {
            "ouviu": esc.ouviu, "motor": esc.motor, "avisos": esc.avisos, "ouvido": esc.infos,
            "cortes_acertados": len(esc.novos)}}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    try:
        render.folha_de_quadros(destino, p.caminho_seguro("saida/previa_quadros.jpg"),
                                res.duracao, vertical=perfil.vertical)
    except Exception as e:  # a prévia está pronta; só a imagem de conferência falhou
        avisar(f"AVISO não consegui gerar a folha de quadros ({type(e).__name__}); "
               "confira o enquadramento assistindo à prévia")
    _conferir_original(p)
    return res


def exportar(p: Projeto, avisar=print) -> render.Resultado:
    _conferir_original(p)
    pl = conferir_plano(p)
    if not pl.ok:
        raise ErroFluxo("o plano tem falhas:\n" + "\n".join(f"FALHA {e}" for e in pl.erros))
    try:
        feita = json.loads((p.saida / "previa.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ErroFluxo("ainda não há prévia deste plano. Gere a prévia, mostre ao usuário e só "
                        "exporte depois que ele aprovar.") from None
    if feita.get("plano") != render.assinatura(pl):
        raise ErroFluxo("o plano mudou depois da última prévia. Gere uma prévia nova e peça a "
                        "aprovação do usuário antes de exportar.")
    perfil = render.perfis(pl.formato)[1]
    destino = p.caminho_seguro(f"saida/{_nome_final(pl.titulo, perfil.sufixo)}")
    res = _renderizar(p, pl, perfil, destino, avisar)
    _conferir_original(p)
    return res


__all__ = ["ErroFluxo", "OriginalAlterado", "conferir_plano", "corrigir", "exportar", "gerar_roteiro",
           "listar", "previa", "resolver_projeto"]
