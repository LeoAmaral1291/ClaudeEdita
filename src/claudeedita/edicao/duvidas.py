"""Palavras duvidosas da transcrição e correções de texto feitas pelo usuário.

Duvidosa = palavra com conteúdo (não artigo/preposição) cujo som não bateu bem
com o texto no alinhamento (confiança baixa). É o sinal de que o motor pode ter
ouvido outra coisa: no vídeo de teste, "produto manufaturado" virou "produto do
Mato Grosso do Turado", com confiança 0,2–0,4.

"Importante" = nome próprio, número ou várias duvidosas seguidas (frase que
provavelmente saiu trocada). Antes de usar uma importante, o Claude pergunta ao
usuário; a resposta vira uma CORREÇÃO (ou confirmação) em trabalho/correcoes.json.

Uma correção muda só o TEXTO de referência (roteiro, plano, texto falado). O
áudio, os tempos e os cortes continuam os do original. Cada correção guarda o
texto original, os tempos e a confiança: dá para saber sempre de onde veio.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from ..transcricao import Palavra

CONFIANCA_DUVIDOSA = 0.45
JUNTAR = 2  # duvidosas a até 2 palavras de distância formam um só trecho
NEGACOES = {"não", "nunca", "nem", "jamais", "nada", "ninguém", "nenhum", "nenhuma", "sem"}
NUMEROS = {"zero", "um", "dois", "duas", "três", "quatro", "cinco", "seis", "sete", "oito",
           "nove", "dez", "onze", "doze", "vinte", "trinta", "cem", "cento", "mil", "milhão",
           "milhões", "bilhão", "bilhões", "metade", "dobro", "primeiro", "primeira", "segundo",
           "segunda", "terceiro", "terceira"}
FUNCIONAIS = set(
    "a o as os um uma uns umas de do da dos das no na nos nas em e é que se ao aos à às por "
    "pelo pela pra pro para com mas ou eu ele ela eles elas você vocês gente isso esse essa "
    "este esta lá aí né tá então assim tipo mais muito já só também porque quando como onde "
    "ter tem tinha era foi são está estava tava vai me te lhe nós meu minha seu sua".split())


def norm(t: str) -> str:
    return re.sub(r"[^\w]+", "", t.lower())


@dataclass
class Duvida:
    de: int
    ate: int
    texto: str
    confiancas: list[float]
    motivos: list[str] = field(default_factory=list)  # nome, número, frase

    @property
    def importante(self) -> bool:
        return bool(self.motivos)


def _conteudo(p: Palavra) -> bool:
    n = norm(p.texto)
    return bool(n) and (any(c.isdigit() for c in n) or (n not in FUNCIONAIS and len(n) >= 4)
                        or n in NUMEROS)


def detectar(ps: list[Palavra]) -> list[Duvida]:
    marcadas = [i for i, p in enumerate(ps)
                if p.confianca is not None and p.confianca < CONFIANCA_DUVIDOSA and _conteudo(p)]
    grupos: list[list[int]] = []
    for i in marcadas:
        if grupos and i - grupos[-1][-1] <= JUNTAR:
            grupos[-1].append(i)
        else:
            grupos.append([i])
    saida = []
    for g in grupos:
        motivos = set()
        for i in g:
            t = ps[i].texto.strip()
            inicio_frase = i == 0 or ps[i - 1].texto.strip().endswith((".", "?", "!"))
            if t[:1].isupper() and not inicio_frase:
                motivos.add("nome")
            n = norm(t)
            if any(c.isdigit() for c in n) or n in NUMEROS:
                motivos.add("número")
        if len(g) >= 2:
            motivos.add("frase")
        a, b = g[0], g[-1]
        saida.append(Duvida(a, b, " ".join(p.texto.strip() for p in ps[a:b + 1]),
                            [round(ps[i].confianca, 2) for i in g], sorted(motivos)))
    return saida


# ---------- correções ----------


class CorrecaoInvalida(ValueError):
    pass


@dataclass
class Correcao:
    de: int
    ate: int
    texto: str  # o que foi dito (confirmado pelo usuário)
    original: str  # o que o motor transcreveu
    inicio: float
    fim: float
    confiancas: list[float | None]
    tipo: str  # "correção" | "confirmação"
    quando: str


    def descrever(self) -> str:
        """Linha para o roteiro e o plano: o que o motor ouviu e o que o usuário disse."""
        if self.tipo == "confirmação":
            return (f"#{self.de}–#{self.ate}: \"{self.original}\" confirmado pelo usuário "
                    f"({self.quando})")
        return (f"#{self.de}–#{self.ate}: \"{self.original}\" → \"{self.texto}\" "
                f"(corrigido pelo usuário, {self.quando})")


def arquivo(trabalho: Path) -> Path:
    return trabalho / "correcoes.json"


def carregar(trabalho: Path) -> list[Correcao]:
    arq = arquivo(trabalho)
    if not arq.is_file():
        return []
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
        return [Correcao(**c) for c in dados.get("correcoes", [])]
    except (ValueError, TypeError) as e:
        raise CorrecaoInvalida(f"correcoes.json ilegível: {e}") from None


def salvar(trabalho: Path, cs: list[Correcao]) -> None:
    arq = arquivo(trabalho)
    tmp = arq.with_suffix(".tmp")
    tmp.write_text(json.dumps({
        "explicacao": "Correções do TEXTO da transcrição confirmadas pelo usuário. O áudio e "
                      "os cortes continuam os do original; 'original' é o que o motor escreveu.",
        "correcoes": [asdict(c) for c in sorted(cs, key=lambda c: c.de)]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, arq)


def registrar(trabalho: Path, ps: list[Palavra], de: int, ate: int, texto: str | None
              ) -> tuple[Correcao, list[Correcao]]:
    """Grava a correção (texto) ou confirmação (texto None) de #de–#ate.

    Devolve (nova, substituídas): correções antigas que se sobrepõem saem.
    """
    if not 0 <= de <= ate < len(ps):
        raise CorrecaoInvalida(f"#{de}–#{ate} fora do roteiro (vai de #0 a #{len(ps) - 1})")
    original = " ".join(p.texto.strip() for p in ps[de:ate + 1])
    novo = original if texto is None else " ".join(texto.split())
    if not novo:
        raise CorrecaoInvalida("o texto corrigido está vazio (para tirar palavras do vídeo, "
                               "deixe-as fora dos trechos; a correção só muda o texto)")
    c = Correcao(de, ate, novo, original, round(ps[de].inicio, 3), round(ps[ate].fim, 3),
                 [None if p.confianca is None else round(p.confianca, 2) for p in ps[de:ate + 1]],
                 "confirmação" if novo == original else "correção",
                 datetime.now().isoformat(timespec="seconds"))
    atuais = carregar(trabalho)
    fora = [x for x in atuais if x.ate >= de and x.de <= ate]
    salvar(trabalho, [x for x in atuais if x not in fora] + [c])
    return c, fora


def textos(ps: list[Palavra], cs: list[Correcao]) -> list[str]:
    """Texto de referência por palavra: a correção vai na 1ª palavra; as outras ficam vazias."""
    t = [p.texto.strip() for p in ps]
    for c in cs:
        if 0 <= c.de <= c.ate < len(t):
            t[c.de] = c.texto
            for i in range(c.de + 1, c.ate + 1):
                t[i] = ""
    return t


def cobertas(cs: list[Correcao]) -> set[int]:
    return {i for c in cs for i in range(c.de, c.ate + 1)}
