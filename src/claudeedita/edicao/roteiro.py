"""Etapa 2a: roteiro numerado para o Claude escolher os trechos.

Cada palavra recebe um número fixo (a posição na transcrição). O Claude
escolhe os trechos citando esses números; assim não há ambiguidade de texto
nem de tempo. As marcações da Etapa 1A (repetições, hesitações, pausas, fala
não transcrita) aparecem ao lado, só como informação: nada é removido aqui.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from ..analise import disfluencias, pausas
from ..transcricao import Transcricao
from . import duvidas as mduvidas

VOZ_SEM_TEXTO_ALERTA = 3.0  # segundos de voz sem palavra entre duas palavras

ROTULOS = {
    "candidato_a_corte": "candidato a corte",
    "avaliar": "avaliar",
    "manter": "manter",
}


def indice_por_tempo(t: Transcricao, inicio: float, fim: float) -> tuple[int, int] | None:
    """Primeira e última palavra que se sobrepõem ao intervalo [inicio, fim]."""
    ps = t.palavras
    idx = [k for k, p in enumerate(ps) if p.fim > inicio + 0.005 and p.inicio < fim - 0.005]
    if not idx:  # intervalo de duração ~zero: a palavra que o contém
        idx = [k for k, p in enumerate(ps) if p.inicio <= inicio <= p.fim]
    return (idx[0], idx[-1]) if idx else None


def analisar(t: Transcricao, audio: Path | None) -> list[dict]:
    """Ocorrências da Etapa 1A com os números das palavras envolvidas."""
    oc = disfluencias.detectar(t)
    if audio is not None:
        oc += pausas.detectar(t, audio)
    saida = []
    for o in sorted(oc, key=lambda o: o.inicio):
        d = asdict(o)
        faixa = indice_por_tempo(t, o.inicio, o.fim)
        d["palavras"] = list(faixa) if faixa and o.tipo not in ("pausa", "fala_nao_transcrita") else None
        # pausas e sons sem texto ficam ENTRE palavras: guarda a palavra anterior
        if o.tipo in ("pausa", "fala_nao_transcrita"):
            antes = [k for k, p in enumerate(t.palavras) if p.fim <= o.inicio + 0.02]
            d["depois_da_palavra"] = antes[-1] if antes else None
        saida.append(d)
    return saida


def _mmss(s: float) -> str:
    m, r = divmod(s, 60)
    return f"{int(m):02d}:{r:04.1f}"


def texto_roteiro(t: Transcricao, marcas: list[dict], correcoes: list | None = None) -> str:
    ps = t.palavras
    correcoes = correcoes or []
    corr_em = {c.de: c for c in correcoes}
    cobertas = mduvidas.cobertas(correcoes)
    duvs = mduvidas.detectar(ps)
    duvidosa = {w for d in duvs for w in range(d.de, d.ate + 1)
                if ps[w].confianca is not None and ps[w].confianca < mduvidas.CONFIANCA_DUVIDOSA
                and mduvidas._conteudo(ps[w])} - cobertas
    linhas = [
        "ROTEIRO NUMERADO (cada palavra tem um número; escolha os trechos por número)",
        f"Motor: {t.motor} | duração do áudio: {t.duracao_audio:.0f} s | {len(ps)} palavras",
        "Legenda: ⏸ = pausa (segundos) | ♪ = som de voz sem palavra (hesitação omitida?) | "
        "(?) = palavra duvidosa | «…» = texto corrigido pelo usuário",
        "",
    ]
    pausas_depois: dict[int, list[str]] = {}
    voz_depois: dict[int, float] = {}
    voz_antes = 0.0  # som de voz antes da primeira palavra
    for m in marcas:
        k = m.get("depois_da_palavra")
        if k is None:
            if m["tipo"] == "fala_nao_transcrita":
                voz_antes += m["fim"] - m["inicio"]
            continue
        if m["tipo"] == "pausa":
            pausas_depois.setdefault(k, []).append(f"⏸{m['fim'] - m['inicio']:.1f}")
        else:
            pausas_depois.setdefault(k, []).append(f"♪{m['fim'] - m['inicio']:.1f}")
            voz_depois[k] = voz_depois.get(k, 0.0) + m["fim"] - m["inicio"]
    # muito som de voz entre duas palavras = provavelmente fala que o motor não transcreveu
    alertas = []
    if ps and voz_antes >= VOZ_SEM_TEXTO_ALERTA:
        alertas.append(f"- antes de #0 (00:00.0–{_mmss(ps[0].inicio)}): "
                       f"{voz_antes:.1f}s de voz sem nenhuma palavra transcrita (COMEÇO do vídeo)")
    for k, voz in sorted(voz_depois.items()):
        if voz < VOZ_SEM_TEXTO_ALERTA or k >= len(ps):
            continue
        if k + 1 >= len(ps):  # depois da última palavra: o FIM da fala pode ter sumido
            pausas_depois[k] = [f"⚠[{voz:.1f}s de voz depois da última palavra: fala não transcrita?]"]
            fim = max(m["fim"] for m in marcas if m.get("depois_da_palavra") == k)
            alertas.append(f"- depois de #{k} ({_mmss(ps[k].fim)}–{_mmss(fim)}): {voz:.1f}s de voz "
                           "sem nenhuma palavra transcrita (FIM do vídeo; a conclusão pode estar aí)")
            continue
        vao = ps[k + 1].inicio - ps[k].fim
        pausas_depois[k] = [f"⚠[{vao:.1f}s sem texto, {voz:.1f}s com voz: fala não transcrita?]"]
        alertas.append(f"- entre #{k} e #{k + 1} ({_mmss(ps[k].fim)}–{_mmss(ps[k + 1].inicio)}): "
                       f"{voz:.1f}s de voz sem nenhuma palavra transcrita")
    if alertas:
        linhas += ["ALERTA: o motor pode ter deixado fala sem transcrever (o roteiro não a mostra).",
                   "Avise o usuário; transcrever de novo com outro motor (ex.: "
                   f"--motor {'whisperx-turbo' if t.motor.startswith('groq') else 'groq'}) "
                   "pode recuperar essa parte.", *alertas, ""]
    k = 0
    for s in t.segmentos:
        if not s.palavras:
            continue
        a, b = k, k + len(s.palavras) - 1
        partes = []
        for p in s.palavras:
            c = corr_em.get(k)
            if c is not None:
                partes.append(f"{k}–{c.ate}:«{c.texto}»" if c.ate > k else f"{k}:«{c.texto}»")
            elif k not in cobertas:
                partes.append(f"{k}:{p.texto.strip()}" + ("(?)" if k in duvidosa else ""))
            partes += pausas_depois.get(k, [])
            k += 1
        linhas.append(f"[{_mmss(s.palavras[0].inicio)}–{_mmss(s.palavras[-1].fim)}] "
                      f"(#{a}–#{b}) " + " ".join(partes))
    pendentes = [d for d in duvs if not set(range(d.de, d.ate + 1)) <= cobertas]
    linhas += ["", "TRECHOS DUVIDOSOS (o motor pode ter ouvido outra coisa; NÃO presuma o que foi "
                   "dito: pergunte ao usuário antes de usar os IMPORTANTES)"]
    if not pendentes:
        linhas.append("- nenhum")
    for d in pendentes:
        ctx = " ".join(x.texto.strip() for x in ps[max(d.de - 4, 0):d.ate + 5])
        rot = f"IMPORTANTE ({', '.join(d.motivos)})" if d.importante else "conferir"
        linhas.append(f"- #{d.de}–#{d.ate} \"{d.texto}\" {rot}; confiança "
                      f"{', '.join(f'{x:.2f}' for x in d.confiancas)}; contexto: \"…{ctx}…\"")
    if correcoes:
        linhas += ["", "CORREÇÕES DO USUÁRIO (só o texto; o áudio é o original)"]
        for c in sorted(correcoes, key=lambda c: c.de):
            linhas.append(f"- {c.descrever()}")
    linhas += ["", "MARCAÇÕES DA FALA (o estilo enxuto tira tropeços e mantém as muletas; o natural "
               "mantém tudo)"]
    for m in marcas:
        if m["tipo"] in ("pausa", "fala_nao_transcrita") or not m.get("palavras"):
            continue
        a, b = m["palavras"]
        linhas.append(f"- #{a}–#{b} {m['tipo']} ({m['classe']}): \"{m['texto']}\" → "
                      f"{ROTULOS.get(m['sugestao'], m['sugestao'])}; {m['motivo']}")
    return "\n".join(linhas) + "\n"


def gerar(t: Transcricao, audio: Path | None, trabalho: Path,
          correcoes: list | None = None) -> tuple[Path, Path]:
    """Grava trabalho/analise.json e trabalho/roteiro.txt."""
    marcas = analisar(t, audio)
    analise = trabalho / "analise.json"
    analise.write_text(json.dumps({
        "palavras": len(t.palavras), "marcas": marcas,
        "duvidosas": [asdict(d) | {"importante": d.importante}
                      for d in mduvidas.detectar(t.palavras)]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    roteiro = trabalho / "roteiro.txt"
    roteiro.write_text(texto_roteiro(t, marcas, correcoes), encoding="utf-8")
    return roteiro, analise
