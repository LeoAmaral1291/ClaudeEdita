"""Comparação de motores de transcrição no mesmo áudio.

Sem uma transcrição "gabarito", medimos o que é objetivo:
- velocidade (fator de tempo real);
- hesitações e repetições captadas (o editor precisa delas para cortar);
- palavras com tempo suspeito (curtas/longas demais = alinhamento ruim);
- concordância textual entre motores (1 - WER);
- diferença média nos tempos das MESMAS palavras entre motores;
- trechos divergentes, com minutagem, para o usuário ouvir e decidir.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass

from .transcricao import Palavra, Transcricao

# "um" fica de fora: em português é artigo/numeral, não hesitação.
HESITACOES = {"ãh", "ah", "ã", "hã", "hãn", "ãhn", "ahn", "eh", "éh", "hum", "hmm", "hm",
              "uhm", "humm", "ééé", "éé"}

# Marcadores de fala: nem sempre são descartáveis, mas o editor precisa vê-los.
MARCADORES = {"né", "tipo", "tá", "daí", "aí"}


def contar_repeticoes(nomes: list[str], max_n: int = 3) -> int:
    """Repetições imediatas de 1 a 3 palavras ("eu eu", "a segunda a segunda")."""
    total, i = 0, 0
    while i < len(nomes):
        for n in range(max_n, 0, -1):
            a, b = nomes[i : i + n], nomes[i + n : i + 2 * n]
            if len(a) == n and a == b and not set(a) <= HESITACOES:
                total += 1
                i += n
                break
        else:
            i += 1
    return total


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFC", texto.lower())
    return re.sub(r"[^\w]+", "", t)


def _tokens(t: Transcricao) -> list[tuple[str, Palavra]]:
    return [(n, p) for p in t.palavras if (n := normalizar(p.texto))]


def _fmt(seg: float) -> str:
    return f"{int(seg // 60):02d}:{seg % 60:05.2f}"


@dataclass
class Metricas:
    motor: str
    tempo: float
    fator_tempo_real: float
    palavras: int
    hesitacoes: int
    marcadores: int
    repeticoes: int
    tempos_suspeitos: int
    confianca_media: float | None


def metricas(t: Transcricao) -> Metricas:
    toks = _tokens(t)
    nomes = [n for n, _ in toks]
    confs = [p.confianca for _, p in toks if p.confianca is not None]
    return Metricas(
        motor=t.motor,
        tempo=t.tempo_processamento,
        fator_tempo_real=t.duracao_audio / max(t.tempo_processamento, 1e-6),
        palavras=len(toks),
        hesitacoes=sum(n in HESITACOES for n in nomes),
        marcadores=sum(n in MARCADORES for n in nomes),
        repeticoes=contar_repeticoes(nomes),
        # Palavras de uma letra ("a", "é") recebem ~20 ms do alinhador: é normal.
        tempos_suspeitos=sum(
            ((p.fim - p.inicio) < 0.03 and len(n) > 1) or (p.fim - p.inicio) > 1.5
            for n, p in toks
        ),
        confianca_media=round(sum(confs) / len(confs), 3) if confs else None,
    )


def concordancia(a: Transcricao, b: Transcricao) -> tuple[float, float | None, list[str]]:
    """(1 - WER de b em relação a a, diferença média de início em s, divergências)."""
    ta, tb = _tokens(a), _tokens(b)
    na, nb = [n for n, _ in ta], [n for n, _ in tb]
    sm = difflib.SequenceMatcher(a=na, b=nb, autojunk=False)
    erros, difs, divergencias = 0, [], []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            difs += [abs(ta[i1 + k][1].inicio - tb[j1 + k][1].inicio) for k in range(i2 - i1)]
            continue
        erros += max(i2 - i1, j2 - j1)
        ref = ta[i1:i2] or ta[max(i1 - 1, 0):i1]
        momento = ref[0][1].inicio if ref else 0.0
        txt_a = " ".join(p.texto for _, p in ta[i1:i2]) or "∅"
        txt_b = " ".join(p.texto for _, p in tb[j1:j2]) or "∅"
        divergencias.append(f"`{_fmt(momento)}` **{txt_a}** ↔ **{txt_b}**")
    wer = erros / max(len(na), 1)
    media = sum(difs) / len(difs) if difs else None
    return max(0.0, 1 - wer), media, divergencias


def relatorio(transcricoes: list[Transcricao], max_divergencias: int = 20) -> str:
    linhas = ["# Comparação de motores de transcrição", ""]
    if transcricoes:
        linhas.append(f"Duração do áudio: **{_fmt(transcricoes[0].duracao_audio)}**\n")
    linhas += [
        "| Motor | Tempo | Velocidade | Palavras | Hesitações | Marcadores (né, tipo...) "
        "| Repetições | Tempos suspeitos | Confiança |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for t in transcricoes:
        m = metricas(t)
        linhas.append(
            f"| {m.motor} | {m.tempo:.0f} s | {m.fator_tempo_real:.1f}× tempo real "
            f"| {m.palavras} | {m.hesitacoes} | {m.marcadores} | {m.repeticoes} | {m.tempos_suspeitos} "
            f"| {m.confianca_media if m.confianca_media is not None else '—'} |"
        )
    if len(transcricoes) > 1:
        ref = transcricoes[0]
        linhas += ["", f"## Concordância com `{ref.motor}` (referência)", "",
                   "| Motor | Concordância textual | Diferença média de tempo |", "|---|---|---|"]
        detalhes = []
        for t in transcricoes[1:]:
            conc, dif, divs = concordancia(ref, t)
            dif_txt = f"{dif * 1000:.0f} ms" if dif is not None else "—"
            linhas.append(f"| {t.motor} | {conc:.1%} | {dif_txt} |")
            detalhes += ["", f"### Divergências: `{ref.motor}` ↔ `{t.motor}`",
                         f"({len(divs)} no total; mostrando até {max_divergencias})", ""]
            detalhes += [f"- {d}" for d in divs[:max_divergencias]]
        linhas += detalhes
    for t in transcricoes:
        if t.observacoes:
            linhas += ["", f"_{t.motor}: {'; '.join(t.observacoes)}_"]
    return "\n".join(linhas) + "\n"
