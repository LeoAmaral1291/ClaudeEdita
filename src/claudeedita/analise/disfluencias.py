"""Detecção e CLASSIFICAÇÃO de disfluências na transcrição.

Princípio: o detector só marca e sugere. Nada é removido aqui; a decisão de
cortar é tomada depois (pelo Claude, na montagem, e aprovada pelo usuário).

Tipos de ocorrência:
- hesitacao        "ãh", "hum", "hã"; "é" isolado entre pausas (possível)
- marcador         "né", "tipo", "tá?", "então", "assim" -> sempre "manter"
- repeticao        classificada em: involuntaria_provavel, enfase_provavel,
                   sentido (ex.: "não, não"), gramatical ("por que que"), ambigua
- reinicio         trecho de 2-3 palavras repetido ("eles não, eles não")
- falso_comeco     frase começada e logo recomeçada ("Quem que, quem foram")
- gaguejo          palavra interrompida seguida da palavra inteira ("algo- algodão")
- frase_abandonada frase que termina numa palavra de ligação e não continua
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass

from ..transcricao import Palavra, Transcricao

HESITACOES = {"ãh", "ã", "hã", "hãn", "ãhn", "ahn", "ah", "eh", "éh", "hum", "humm", "hmm",
              "hm", "uhm", "ééé", "éé", "aaa", "eee"}
MARCADORES = {"né", "tipo", "tá", "então", "assim", "sabe", "bom", "olha", "aí", "daí"}
SENTIDO = {"não", "sim", "nunca", "nada", "jamais", "nem"}
INTENSIFICADORES = {"muito", "bem", "super", "mais", "tão", "demais", "bastante", "sempre",
                    "cada", "todo", "toda", "beleza", "isso", "exatamente", "claro"}
FUNCIONAIS = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas", "de", "do", "da", "dos", "das", "em", "no",
    "na", "nos", "nas", "pra", "pro", "para", "por", "pelo", "pela", "com", "sem", "e", "mas",
    "ou", "que", "se", "porque", "quando", "como", "eu", "ele", "ela", "eles", "elas", "nós",
    "você", "vocês", "a gente", "me", "te", "lhe", "isso", "essa", "esse", "esta", "este",
    "aquele", "aquela", "meu", "minha", "seu", "sua", "é", "foi", "tem", "vai", "tava", "era",
}
# Palavras que, no fim de uma frase, indicam que a frase foi abandonada.
LIGACAO_FINAL = FUNCIONAIS - {"isso", "eu", "ele", "ela", "eles", "elas", "nós", "você",
                              "vocês", "é", "foi", "tem", "vai", "tava", "era", "me", "te"}
# "que que" é gramatical depois destas palavras ("por que que", "o que que").
ANTES_DE_QUE_QUE = {"por", "o", "é", "pra", "porque"}

PAUSA_HESITANTE = 0.35  # s; pausa que separa uma repetição involuntária
PAUSA_FRASE = 0.5  # s; pausa que fecha uma frase (para frases abandonadas)


@dataclass
class Ocorrencia:
    tipo: str
    classe: str
    inicio: float
    fim: float
    texto: str
    confianca: float  # 0..1
    sugestao: str  # "manter" | "avaliar" | "candidato_a_corte"
    motivo: str

    def dict(self) -> dict:
        return asdict(self)


def _norm(t: str) -> str:
    return re.sub(r"[^\w]+", "", unicodedata.normalize("NFC", t.lower()))


def _pontuacao_final(t: str) -> str:
    m = re.search(r"[.,?!;:…]+$", t.strip())
    return m.group(0) if m else ""


def detectar(transcricao: Transcricao) -> list[Ocorrencia]:
    ps: list[Palavra] = [p for p in transcricao.palavras if _norm(p.texto)]
    ns = [_norm(p.texto) for p in ps]
    oc: list[Ocorrencia] = []
    usados: set[int] = set()  # índices já explicados por uma repetição maior

    def gap(i: int) -> float:  # pausa antes da palavra i
        return ps[i].inicio - ps[i - 1].fim if i > 0 else 0.0

    # --- reinícios de 2-3 palavras ("eles não, eles não queriam") ---
    for n in (3, 2):
        for i in range(len(ns) - 2 * n + 1):
            if any(k in usados for k in range(i, i + 2 * n)):
                continue
            a, b = ns[i : i + n], ns[i + n : i + 2 * n]
            if a == b and not set(a) <= HESITACOES:
                texto = " ".join(p.texto for p in ps[i : i + 2 * n])
                sentido = bool(set(a) & SENTIDO) and set(a) <= SENTIDO | {"é"}
                oc.append(Ocorrencia(
                    "reinicio", "sentido" if sentido else "involuntaria_provavel",
                    ps[i].inicio, ps[i + n - 1].fim, texto, 0.6 if sentido else 0.8,
                    "avaliar" if sentido else "candidato_a_corte",
                    "trecho repetido logo em seguida; o corte removeria só a 1ª ocorrência"))
                usados.update(range(i, i + 2 * n))

    # --- repetições de 1 palavra ---
    for i in range(len(ns) - 1):
        if i in usados or i + 1 in usados or ns[i] != ns[i + 1] or ns[i] in HESITACOES:
            continue
        w, pausa = ns[i], gap(i + 1)
        texto = f"{ps[i].texto} {ps[i + 1].texto}"
        if _pontuacao_final(ps[i].texto) in (".", "?", "!"):
            classe, conf, sug, motivo = ("ambigua", 0.5, "avaliar",
                                         "duas falas curtas (ex.: concordância 'É. É.')")
        elif w == "que" and i > 0 and ns[i - 1] in ANTES_DE_QUE_QUE:
            classe, conf, sug, motivo = "gramatical", 0.9, "manter", "construção normal do português"
        elif w in SENTIDO:
            classe, conf, sug, motivo = "sentido", 0.7, "manter", "repetição que reforça o sentido"
        elif w in INTENSIFICADORES and pausa < PAUSA_HESITANTE:
            classe, conf, sug, motivo = "enfase_provavel", 0.7, "manter", "intensificador repetido sem pausa"
        elif w in INTENSIFICADORES:
            classe, conf, sug, motivo = "ambigua", 0.5, "avaliar", f"intensificador com pausa de {pausa:.1f}s"
        elif w in FUNCIONAIS:
            classe, conf, sug, motivo = ("involuntaria_provavel", 0.85, "candidato_a_corte",
                                         "palavra de ligação repetida (tropeço de fala)")
        else:
            classe, conf, sug, motivo = "ambigua", 0.5, "avaliar", "palavra de conteúdo repetida"
        oc.append(Ocorrencia("repeticao", classe, ps[i].inicio, ps[i + 1].fim, texto, conf,
                             sug, motivo))
        usados.update({i, i + 1})

    for i, (p, w) in enumerate(zip(ps, ns)):
        prox = ns[i + 1] if i + 1 < len(ns) else ""
        pont = _pontuacao_final(p.texto)

        # --- hesitações ---
        if w in HESITACOES:
            oc.append(Ocorrencia("hesitacao", "vocalizada", p.inicio, p.fim, p.texto, 0.9,
                                 "candidato_a_corte", "som de hesitação"))
        elif w == "é" and pont in (",", "...", "…") and (i == 0 or gap(i) > 0.3):
            oc.append(Ocorrencia("hesitacao", "possivel", p.inicio, p.fim, p.texto, 0.5,
                                 "avaliar", "'é' isolado entre pausas (pode ser hesitação)"))

        # --- marcadores de fala: nunca são erro ---
        elif w in MARCADORES:
            if w in ("tá", "sabe", "olha") and not pont:  # verbo: "tá exportando",
                continue                                   # "não sabe se valorizar"
            oc.append(Ocorrencia("marcador", w, p.inicio, p.fim, p.texto, 0.8, "manter",
                                 "marcador natural da fala"))

        # --- gaguejo: palavra interrompida + palavra inteira ---
        if (prox and len(w) >= 1 and len(prox) >= len(w) + 2 and prox.startswith(w)
                and w not in FUNCIONAIS and (p.texto.endswith("-") or len(w) <= 3)):
            oc.append(Ocorrencia("gaguejo", "palavra_interrompida", p.inicio, ps[i + 1].fim,
                                 f"{p.texto} {ps[i + 1].texto}", 0.6, "candidato_a_corte",
                                 "início de palavra seguido da palavra completa"))

        # --- falso começo: mesma palavra reaparece 2-3 palavras depois, após vírgula ---
        for d in (2, 3):
            j = i + d
            if (j < len(ns) and ns[j] == w and w not in HESITACOES | MARCADORES
                    and i not in usados and _pontuacao_final(ps[j - 1].texto) == ","
                    and (i == 0 or _pontuacao_final(ps[i - 1].texto) or gap(i) > 0.3)):
                oc.append(Ocorrencia(
                    "falso_comeco", "reinicio_ou_reformulacao", p.inicio, ps[j - 1].fim,
                    " ".join(x.texto for x in ps[i:j + 1]), 0.6, "avaliar",
                    "frase recomeçada com a mesma palavra e outro rumo"))
                break

        # --- frase abandonada / pausa hesitante ---
        prox_txt = ps[i + 1].texto if i + 1 < len(ps) else ""
        recomeca = not prox_txt or prox_txt[:1].isupper()
        pausa_depois = ps[i + 1].inicio - p.fim if i + 1 < len(ps) else 9.0
        if pont in ("...", "…"):
            oc.append(Ocorrencia("frase_abandonada", "provavel", p.inicio, p.fim, p.texto, 0.7,
                                 "avaliar", "frase interrompida com reticências"))
        elif not pont and w in LIGACAO_FINAL and pausa_depois >= PAUSA_FRASE:
            if recomeca:
                oc.append(Ocorrencia("frase_abandonada", "provavel", p.inicio, p.fim, p.texto,
                                     0.6, "avaliar",
                                     "frase termina numa palavra de ligação e outra começa"))
            else:
                oc.append(Ocorrencia("pausa_hesitante", "frase_continua", p.inicio,
                                     ps[i + 1].inicio, f"{p.texto} … {prox_txt}", 0.6,
                                     "avaliar", "pausa no meio da frase (hesitação)"))
        elif (not pont and prox_txt[:1].isupper() and _norm(prox_txt) in FUNCIONAIS
              and pausa_depois < PAUSA_FRASE):
            # "que eu Eles, o cara...": palavra de ligação maiúscula no meio = novo começo
            oc.append(Ocorrencia("frase_abandonada", "quebra_no_meio", p.inicio, p.fim,
                                 f"{p.texto} | {prox_txt}", 0.5, "avaliar",
                                 "frase cortada e recomeçada sem pausa"))

    return sorted(oc, key=lambda o: o.inicio)
