"""Escuta da prévia: o editor transcreve de novo o vídeo gerado e compara com o plano.

O motor de transcrição às vezes estica o tempo de uma palavra por cima de um som que
ele não escreveu (um "aham" do entrevistador colado no fim de "Inglaterra"). Pelo
roteiro não há como ver isso; ouvindo a prévia, sim. A escuta:

- transcreve o áudio da prévia com um motor LOCAL (nada sai do computador);
- compara palavra a palavra com o texto que o plano manda falar;
- palavra a mais na BORDA de um pedaço (no fim ou no começo do corte): ajusta o ponto
  de corte para o silêncio antes dela (ajustes_corte.json) e a prévia é refeita;
- palavra a mais no MEIO de um pedaço, ou palavra do plano que não se ouve na borda de
  um corte: vira AVISO para ouvir (o editor não mexe sozinho).

Os ajustes só mexem nas bordas dos cortes, nunca no texto, nunca no original.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import duvidas as mduvidas

log = logging.getLogger(__name__)

ARQUIVO = "ajustes_corte.json"
SOM_MINIMO = 0.15  # s: palavra a mais mais curta que isso não move corte (pode ser ruído)
AJUSTE_MAXIMO = 1.2  # s: o ajuste nunca tira mais do que isso de um pedaço
SOBRA_PEDACO = 0.25  # s: o pedaço precisa continuar com pelo menos isso
FOLGA = 0.05  # s de tolerância nos tempos ouvidos (o vale de silêncio pode estar logo ao lado)
MOTORES_LOCAIS = ["whisperx-turbo", "local-turbo", "local-large"]


@dataclass
class Ajuste:
    palavra: int  # a palavra da borda do pedaço
    lado: str  # "fim" (corte depois da palavra) ou "inicio" (antes)
    tempo: float  # novo ponto de corte, em s do original
    ouvido: str  # o que se ouviu a mais


@dataclass
class Escuta:
    motor: str = ""
    novos: list[Ajuste] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    infos: list[str] = field(default_factory=list)  # o que se ouviu e era esperado
    ouviu: bool = False


def arquivo(trabalho: Path) -> Path:
    return trabalho / ARQUIVO


def carregar(trabalho: Path) -> list[Ajuste]:
    try:
        dados = json.loads(arquivo(trabalho).read_text(encoding="utf-8"))
        return [Ajuste(**a) for a in dados.get("ajustes", [])]
    except FileNotFoundError:
        return []
    except (ValueError, TypeError, AttributeError) as e:
        log.warning("ajustes de corte ilegíveis (%s): ignorados", e)
        return []


def salvar(trabalho: Path, ajustes: list[Ajuste]) -> None:
    dados = {"explicacao": "pontos de corte ajustados ao ouvir a prévia (só as bordas dos "
                           "cortes; o texto e o original não mudam)",
             "ajustes": [asdict(a) for a in ajustes]}
    destino = arquivo(trabalho)
    temp = destino.with_suffix(".tmp")
    temp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(destino)


def juntar(antigos: list[Ajuste], novos: list[Ajuste]) -> list[Ajuste]:
    """Um ajuste por borda; o mais novo vale (e só aperta: nunca devolve som cortado)."""
    porborda = {(a.palavra, a.lado): a for a in antigos}
    for a in novos:
        velho = porborda.get((a.palavra, a.lado))
        if velho is None or (a.tempo < velho.tempo if a.lado == "fim" else a.tempo > velho.tempo):
            porborda[(a.palavra, a.lado)] = a
    return sorted(porborda.values(), key=lambda a: (a.palavra, a.lado))


def aplicar(plano, ajustes: list[Ajuste]) -> None:
    """Aplica os ajustes que ainda servem (o pedaço continua com a mesma borda)."""
    for a in ajustes:
        for p in plano.pedacos:
            if a.lado == "fim" and p.ate == a.palavra and \
                    p.inicio + SOBRA_PEDACO <= a.tempo < p.fim and p.fim - a.tempo <= AJUSTE_MAXIMO:
                plano.ajustes_escuta.append(f"fim de #{a.palavra}: {p.fim:.2f}s → {a.tempo:.2f}s "
                                            f"(tirou \"{a.ouvido}\")")
                p.fim = a.tempo
            elif a.lado == "inicio" and p.de == a.palavra and \
                    p.inicio < a.tempo <= p.fim - SOBRA_PEDACO and a.tempo - p.inicio <= AJUSTE_MAXIMO:
                plano.ajustes_escuta.append(f"início de #{a.palavra}: {p.inicio:.2f}s → "
                                            f"{a.tempo:.2f}s (tirou \"{a.ouvido}\")")
                p.inicio = a.tempo
    plano.duracao = round(sum(p.duracao for p in plano.pedacos), 2)


def _motores() -> list[str]:
    from .. import config

    ordem = [m for m in config.carregar().get("ordem_auto", []) if not m.startswith("groq")]
    return list(dict.fromkeys(ordem + MOTORES_LOCAIS))


def _transcrever(video: Path):
    from ..transcricao import transcrever

    with tempfile.TemporaryDirectory(prefix="claudeedita_escuta_") as d:
        wav = Path(d) / "previa.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(video), "-vn", "-ac", "1",
                        "-ar", "16000", "-c:a", "pcm_s16le", str(wav)], check=True)
        return transcrever(wav, _motores(), alinhar=True)


def _esperado(plano, mapa, fps, vis):
    """Palavras que o plano manda falar, com o pedaço e o tempo esperado no vídeo gerado."""
    from .render import quadros

    itens = []  # (texto normalizado, palavra, k do pedaço, tempo no vídeo)
    t0 = 0.0
    for k, a, b in mapa:
        p = plano.pedacos[k]
        for w in range(p.de, p.ate + 1):
            for tok in (vis[w] or "").split():
                n = mduvidas.norm(tok)
                if n:
                    itens.append((n, w, k, t0))
        t0 += quadros(b - a, fps) / fps
    return itens


def _no_original(t_video: float, mapa, fps) -> tuple[int, float] | None:
    """Pedaço e tempo no original de um instante do vídeo gerado."""
    from .render import quadros

    t0 = 0.0
    for k, a, b in mapa:
        dur = quadros(b - a, fps) / fps
        if t_video < t0 + dur:
            return k, a + (t_video - t0)
        t0 += dur
    return None


def comparar(plano, mapa, fps, vis, ouvidas, cortador) -> Escuta:
    """Compara o que se ouviu (lista de Palavra com tempos no vídeo) com o plano."""
    esc = Escuta(ouviu=True)
    esp = _esperado(plano, mapa, fps, vis)
    ouv = [(mduvidas.norm(w.texto), w) for w in ouvidas]
    ouv = [(n, w) for n, w in ouv if n]
    sm = difflib.SequenceMatcher(None, [e[0] for e in esp], [o[0] for o in ouv], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "insert":
            _palavra_a_mais(esc, plano, mapa, fps, esp, ouv, i1, j1, j2, cortador)
        elif op == "delete":
            _palavra_sumida(esc, plano, esp, i1, i2)
    return esc


def _palavra_a_mais(esc, plano, mapa, fps, esp, ouv, i1, j1, j2, cortador) -> None:
    extra = [w for _n, w in ouv[j1:j2]]
    texto = " ".join(w.texto.strip() for w in extra)
    ini_x, fim_x = extra[0].inicio, extra[-1].fim
    meio = _no_original((ini_x + fim_x) / 2, mapa, fps)
    if meio is None:
        return
    k, _t = meio
    p = plano.pedacos[k]
    antes = esp[i1 - 1] if i1 > 0 else None  # palavra do plano ouvida logo antes
    depois = esp[i1] if i1 < len(esp) else None
    no_fim = antes is not None and antes[2] == k and (depois is None or depois[2] != k)
    no_inicio = depois is not None and depois[2] == k and (antes is None or antes[2] != k)
    longe = fim_x - ini_x >= SOM_MINIMO
    incluidos = {(w, lado) for w, lado in getattr(plano, "sons_incluidos", [])}
    if (no_fim and (p.ate, "fim") in incluidos) or (no_inicio and (p.de, "inicio") in incluidos):
        onde = f"depois de #{p.ate}" if no_fim else f"antes de #{p.de}"
        esc.infos.append(f"o som sem palavra {onde} é \"{texto}\" (confira na prévia)")
        return
    ajuste = None
    if no_fim and longe and antes[1] == p.ate:
        fim_ouvida = ouv[j1 - 1][1].fim if j1 > 0 else None
        if fim_ouvida is not None:
            ok_a = _no_original(max(fim_ouvida - FOLGA, 0.0), mapa, fps)
            ok_b = _no_original(min(ini_x + FOLGA, fim_x), mapa, fps)
            if ok_a and ok_b and ok_a[0] == k == ok_b[0] and ok_b[1] > ok_a[1]:
                t = cortador._vale(ok_a[1], ok_b[1], (ok_a[1] + ok_b[1]) / 2)
                if not cortador.sobre_voz(t):
                    ajuste = Ajuste(p.ate, "fim", round(t, 3), texto)
    elif no_inicio and longe and depois[1] == p.de:
        ini_ouvida = ouv[j2][1].inicio if j2 < len(ouv) else None
        if ini_ouvida is not None:
            ok_a = _no_original(max(fim_x - FOLGA, ini_x), mapa, fps)
            ok_b = _no_original(ini_ouvida + FOLGA, mapa, fps)
            if ok_a and ok_b and ok_a[0] == k == ok_b[0] and ok_b[1] > ok_a[1]:
                t = cortador._vale(ok_a[1], ok_b[1], (ok_a[1] + ok_b[1]) / 2)
                if not cortador.sobre_voz(t):
                    ajuste = Ajuste(p.de, "inicio", round(t, 3), texto)
    if ajuste is not None:
        esc.novos.append(ajuste)
    elif no_fim or no_inicio:
        onde = f"no fim do pedaço #{p.de}–#{p.ate}" if no_fim else \
            f"no começo do pedaço #{p.de}–#{p.ate}"
        esc.avisos.append(f"a prévia tem \"{texto}\" {onde} (em {ini_x:.1f}s), que não está no "
                          "plano: ouça; se for outra voz ou um tropeço, termine o trecho em "
                          "outra palavra")
    else:
        esc.avisos.append(f"a prévia tem \"{texto}\" no meio do pedaço #{p.de}–#{p.ate} (em "
                          f"{ini_x:.1f}s), que o roteiro não mostra: pode ser outra voz por cima "
                          "da fala; ouça")


def _palavra_sumida(esc, plano, esp, i1, i2) -> None:
    faltam = esp[i1:i2]
    bordas = {p.de for p in plano.pedacos} | {p.ate for p in plano.pedacos}
    na_borda = [e for e in faltam if e[1] in bordas]
    if not na_borda:
        return  # no meio de um pedaço o áudio é contínuo: é o motor que não escreveu
    palavras = sorted({e[1] for e in na_borda})
    texto = " ".join(e[0] for e in faltam)
    esc.avisos.append(f"não ouvi \"{texto}\" (#{', #'.join(map(str, palavras))}) na prévia, "
                      f"na borda de um corte (perto de {faltam[0][3]:.1f}s): ouça se a palavra "
                      "não foi cortada")


def ouvir(video: Path, plano, mapa, fps, vis, cortador, avisar=print) -> Escuta:
    """Transcreve a prévia e compara. Se não der para ouvir, devolve Escuta(ouviu=False)."""
    if os.environ.get("CLAUDEEDITA_ESCUTA") == "0":  # desligada (testes automáticos)
        return Escuta()
    avisar("  ouvindo a prévia (transcrição local, para conferir os cortes)…")
    try:
        t = _transcrever(video)
    except Exception as e:  # a escuta ajuda, mas não pode derrubar a prévia
        log.warning("escuta falhou: %s", e)
        esc = Escuta()
        esc.avisos.append(f"não consegui ouvir a prévia para conferir os cortes "
                          f"({type(e).__name__}); ouça os cortes com atenção")
        return esc
    esc = comparar(plano, mapa, fps, vis, t.palavras, cortador)
    esc.motor = t.motor
    return esc
