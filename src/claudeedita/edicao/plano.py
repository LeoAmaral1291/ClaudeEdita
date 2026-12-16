"""Etapa 2b: confere o plano de edição escrito pelo Claude.

O Claude grava `trabalho/edicao.json`:

    {"titulo": "...", "encurtar_pausas": true,
     "trechos": [{"de": 16, "ate": 42, "papel": "gancho", "motivo": "..."}, ...]}

Os números são os do roteiro (`roteiro.txt`). A ordem da lista é a ordem do
vídeo final. Aqui o programa:

- calcula onde cortar (no ponto mais silencioso perto da palavra, como na 1A),
  para nunca engolir o começo ou o fim de uma palavra;
- encurta pausas excessivas DENTRO dos trechos (nunca zera: ficam 0,5 s);
- confere a duração (30 a 90 s) e se os trechos se repetem;
- lista tudo o que sai e tudo o que merece atenção, para o usuário decidir.

Nada aqui altera o vídeo: o resultado é um plano (`trabalho/plano.json`).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from ..transcricao import Transcricao
from ..transcricao.bordas import QUADRO, energia_db, limiar_silencio

DURACAO_MIN = 30.0
DURACAO_MAX = 90.0
PAUSA_EXCESSIVA = 1.0  # s; igual à classificação da Etapa 1A
PAUSA_MANTIDA = 0.5  # s que ficam quando uma pausa excessiva é encurtada
BUSCA = 0.30  # s procurados fora da palavra para achar o silêncio
FOLGA = 0.10  # s de "respiro" preferidos entre a palavra e o corte
MARCADORES = {"né", "tipo", "tá", "então", "assim", "sabe", "bom", "olha", "aí", "daí"}


class PlanoInvalido(ValueError):
    pass


@dataclass
class Pedaco:
    """Um intervalo contínuo do original que entra no vídeo."""

    de: int  # primeira palavra
    ate: int  # última palavra
    inicio: float  # s no original (ponto de corte)
    fim: float
    papel: str = ""

    @property
    def duracao(self) -> float:
        return self.fim - self.inicio


@dataclass
class Plano:
    titulo: str
    pedacos: list[Pedaco]
    duracao: float
    erros: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    removidos: list[str] = field(default_factory=list)
    pausas_encurtadas: list[str] = field(default_factory=list)
    texto_final: str = ""

    @property
    def ok(self) -> bool:
        return not self.erros

    def salvar(self, caminho: Path) -> None:
        dados = asdict(self)
        caminho.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def carregar(cls, caminho: Path) -> "Plano":
        d = json.loads(caminho.read_text(encoding="utf-8"))
        d["pedacos"] = [Pedaco(**p) for p in d["pedacos"]]
        return cls(**d)


def _norm(t: str) -> str:
    return re.sub(r"[^\w]+", "", t.lower())


def _inteiro(v) -> int | None:
    """Número de palavra: 42 (ou 42.0, como alguns programas gravam); nada mais."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


def ler_edicao(caminho: Path, n_palavras: int) -> dict:
    """Lê e confere o formato do edicao.json; mensagens claras para o Claude corrigir."""
    if not caminho.is_file():
        raise PlanoInvalido(f"não achei {caminho}. Escreva o plano de edição nesse arquivo.")
    try:
        ed = json.loads(caminho.read_text(encoding="utf-8-sig"))  # aceita o BOM do Bloco de Notas
    except json.JSONDecodeError as e:
        raise PlanoInvalido(f"edicao.json não é um JSON válido: {e}") from None
    if not isinstance(ed, dict) or not isinstance(ed.get("trechos"), list) or not ed["trechos"]:
        raise PlanoInvalido('edicao.json precisa de "trechos": [{"de": N, "ate": M}, ...]')
    for k, tr in enumerate(ed["trechos"], 1):
        if not isinstance(tr, dict):
            raise PlanoInvalido(f"trecho {k}: use {{\"de\": N, \"ate\": M}}")
        de, ate = _inteiro(tr.get("de")), _inteiro(tr.get("ate"))
        if de is None or ate is None:
            raise PlanoInvalido(f"trecho {k}: \"de\" e \"ate\" devem ser números de palavra")
        tr["de"], tr["ate"] = de, ate
        if not 0 <= de <= ate < n_palavras:
            raise PlanoInvalido(f"trecho {k}: palavras #{de}–#{ate} fora do roteiro "
                                f"(vai de #0 a #{n_palavras - 1})")
    return ed


class Cortador:
    """Pontos de corte no silêncio (mesma ideia do 'vale de energia' da Etapa 1A)."""

    def __init__(self, t: Transcricao, onda: np.ndarray):
        self.ps = t.palavras
        self.db = energia_db(onda)
        self.limiar = limiar_silencio(self.db)
        self.total = len(self.db) * QUADRO

    def _vale(self, a: float, b: float, alvo: float) -> float:
        ia, ib = int(round(a / QUADRO)), int(round(b / QUADRO))
        if ib <= ia:
            return alvo
        trecho = self.db[ia:ib]
        candidatos = np.flatnonzero(trecho <= trecho.min() + 3) + ia
        k = min(candidatos, key=lambda c: abs(c * QUADRO - alvo))
        return round(float(k * QUADRO), 3)

    def antes(self, i: int) -> float:
        """Corte antes da palavra i (começo de um pedaço)."""
        p = self.ps[i]
        limite = self.ps[i - 1].fim if i > 0 else 0.0
        a = max(limite, p.inicio - BUSCA)
        if a >= p.inicio:  # palavras coladas ou sobrepostas: corta no começo da palavra
            return round(p.inicio, 3)
        return self._vale(a, p.inicio, max(a, p.inicio - FOLGA))

    def depois(self, j: int) -> float:
        """Corte depois da palavra j (fim de um pedaço)."""
        p = self.ps[j]
        limite = self.ps[j + 1].inicio if j + 1 < len(self.ps) else self.total
        b = min(limite, p.fim + BUSCA)
        if b <= p.fim:
            return round(p.fim, 3)
        return self._vale(p.fim, b, min(b, p.fim + FOLGA))

    def sobre_voz(self, t: float) -> bool:
        k = min(max(int(round(t / QUADRO)), 0), len(self.db) - 1)
        return bool(self.db[k] > self.limiar + 6)

    def silencioso(self, t: float) -> bool:
        k = min(max(int(round(t / QUADRO)), 0), len(self.db) - 1)
        return bool(self.db[max(k - 2, 0):k + 3].max() <= self.limiar)


def _frase(ps, a: int, b: int, maximo: int = 12) -> str:
    textos = [p.texto.strip() for p in ps[a:b + 1]]
    if len(textos) > maximo:
        textos = textos[:maximo // 2] + ["…"] + textos[-maximo // 2:]
    return " ".join(textos)


def calcular(t: Transcricao, onda: np.ndarray, ed: dict, marcas: list[dict] | None = None
             ) -> Plano:
    ps = t.palavras
    cort = Cortador(t, onda)
    encurtar = ed.get("encurtar_pausas", True) is not False
    plano = Plano(titulo=str(ed.get("titulo") or "").strip(), pedacos=[], duracao=0.0)
    if not t.alinhada:
        plano.avisos.append("a transcrição não tem o alinhamento fino das palavras: os cortes "
                            "podem pegar pedaços de palavra (ouça a prévia com atenção)")

    # 1) palavras usadas mais de uma vez
    usadas: dict[int, int] = {}
    for k, tr in enumerate(ed["trechos"], 1):
        for w in range(tr["de"], tr["ate"] + 1):
            if w in usadas:
                plano.erros.append(f"a palavra #{w} está nos trechos {usadas[w]} e {k} "
                                   "(cada palavra só pode entrar uma vez)")
                break
            usadas[w] = k

    # 2) pedaços: trechos, partidos nas pausas excessivas (que viram 0,5 s)
    partidos: set[int] = set()  # palavras depois das quais uma pausa foi encurtada

    def encurtar_pausa(w: int) -> tuple[float, float] | None:
        """Pontos de corte que deixam 0,5 s da pausa depois de #w (ou None)."""
        pausa = ps[w + 1].inicio - ps[w].fim
        if not (encurtar and pausa >= PAUSA_EXCESSIVA):
            return None
        meio = (ps[w].fim + ps[w + 1].inicio) / 2
        fim_a = min(ps[w].fim + PAUSA_MANTIDA / 2, meio)
        ini_b = max(ps[w + 1].inicio - PAUSA_MANTIDA / 2, meio)
        if not (cort.silencioso(fim_a) and cort.silencioso(ini_b)):
            plano.avisos.append(f"pausa de {pausa:.1f}s depois de #{w} não foi encurtada: "
                                "há som no meio dela (ouça antes de decidir)")
            return None
        plano.pausas_encurtadas.append(
            f"depois de #{w} \"{ps[w].texto.strip()}\": {pausa:.1f}s → {PAUSA_MANTIDA:.1f}s")
        return round(fim_a, 3), round(ini_b, 3)
    for tr in ed["trechos"]:
        a, papel = tr["de"], str(tr.get("papel") or "")
        inicio = cort.antes(a)
        for w in range(tr["de"], tr["ate"]):
            pontos = encurtar_pausa(w)
            if pontos is None:
                continue
            fim_a, ini_b = pontos
            plano.pedacos.append(Pedaco(a, w, inicio, fim_a, papel))
            partidos.add(w)
            a, inicio = w + 1, ini_b
        plano.pedacos.append(Pedaco(a, tr["ate"], inicio, cort.depois(tr["ate"]), papel))

    # 3) pedaços contínuos no original viram um só (sem corte desnecessário); entre
    #    trechos vizinhos, uma pausa excessiva também é encurtada
    juntos: list[Pedaco] = []
    for p in plano.pedacos:
        q = juntos[-1] if juntos else None
        if q and p.de == q.ate + 1 and q.ate not in partidos:
            pontos = encurtar_pausa(q.ate)
            if pontos is None:
                q.ate, q.fim = p.ate, p.fim
                continue
            q.fim, p.inicio = pontos
            partidos.add(q.ate)
        juntos.append(p)
    plano.pedacos = juntos

    # 4) cortes sobre a voz e ordem
    for k, p in enumerate(plano.pedacos):
        for t_corte, onde in ((p.inicio, f"antes de #{p.de}"), (p.fim, f"depois de #{p.ate}")):
            if cort.sobre_voz(t_corte):
                plano.avisos.append(f"corte {onde} cai sobre som de voz (palavras coladas): "
                                    "ouça na prévia")
        if k and p.de < plano.pedacos[k - 1].de:
            plano.avisos.append(f"ordem alterada: #{p.de} vem depois de #{plano.pedacos[k-1].de} "
                                "(confira se a história continua fazendo sentido)")

    # 5) duração
    plano.duracao = round(sum(p.duracao for p in plano.pedacos), 2)
    falado = (ps[-1].fim - ps[0].inicio) if ps else 0.0
    if plano.duracao > DURACAO_MAX:
        plano.erros.append(f"o vídeo teria {plano.duracao:.1f}s; o máximo é {DURACAO_MAX:.0f}s")
    elif plano.duracao < DURACAO_MIN:
        if falado < DURACAO_MIN:
            plano.avisos.append(f"o original só tem {falado:.0f}s de fala; o vídeo terá "
                                f"{plano.duracao:.1f}s (abaixo de {DURACAO_MIN:.0f}s)")
        else:
            plano.erros.append(f"o vídeo teria {plano.duracao:.1f}s; o mínimo é "
                               f"{DURACAO_MIN:.0f}s")

    # 6) o que sai: dentro da fala (cortes curtos) e trechos inteiros omitidos
    incluidas = sorted(usadas)
    marcas = marcas or []
    if incluidas:
        faltam = [w for w in range(incluidas[0], incluidas[-1] + 1) if w not in usadas]
        grupos: list[list[int]] = []
        for w in faltam:
            if grupos and w == grupos[-1][-1] + 1:
                grupos[-1].append(w)
            else:
                grupos.append([w])
        for g in grupos:
            a, b = g[0], g[-1]
            dur = ps[b].fim - ps[a].inicio
            sobre = [m for m in marcas if m.get("palavras")
                     and m["palavras"][0] <= b and m["palavras"][1] >= a
                     and m["tipo"] not in ("marcador",)]
            nota = "; ".join(f"{m['tipo']} ({m['classe']})" for m in sobre)
            if len(g) <= 8:
                plano.removidos.append(f"corte dentro da fala: #{a}–#{b} \"{_frase(ps, a, b)}\""
                                       + (f" — marcado como {nota}" if nota else ""))
                tirados = {_norm(ps[w].texto) for w in g}
                if tirados & MARCADORES:
                    plano.avisos.append(f"#{a}–#{b}: sai um marcador da fala "
                                        f"({', '.join(sorted(tirados & MARCADORES))}); "
                                        "a regra é manter: confirme com o usuário")
                if not sobre:
                    plano.avisos.append(f"#{a}–#{b} sai sem estar marcado como tropeço de fala: "
                                        "confirme que não muda o sentido")
            else:
                plano.removidos.append(f"trecho omitido: #{a}–#{b} ({len(g)} palavras, {dur:.0f}s) "
                                       f"\"{_frase(ps, a, b)}\"")

        if incluidas[0] > 0:
            plano.removidos.append(f"antes do primeiro trecho: #0–#{incluidas[0] - 1} "
                                   f"({incluidas[0]} palavras) não entram")
        if incluidas[-1] < len(ps) - 1:
            plano.removidos.append(f"depois do último trecho: #{incluidas[-1] + 1}–#{len(ps) - 1} "
                                   f"({len(ps) - 1 - incluidas[-1]} palavras) não entram")

    # 7) começo e fim da história
    if plano.pedacos:
        primeira = ps[plano.pedacos[0].de].texto.strip()
        ultima = ps[plano.pedacos[-1].ate].texto.strip()
        if primeira[:1].islower():
            plano.avisos.append(f"o vídeo começa no meio de uma frase (\"{primeira}\")")
        if not ultima.endswith((".", "!", "?")):
            plano.avisos.append(f"o vídeo termina sem fechar a frase (\"{ultima}\")")

    plano.texto_final = " ✂ ".join(" ".join(x.texto.strip() for x in ps[p.de:p.ate + 1])
                                   for p in plano.pedacos)
    return plano


def resumo(plano: Plano) -> str:
    linhas = [f"PLANO DE EDIÇÃO{': ' + plano.titulo if plano.titulo else ''}",
              f"Duração: {plano.duracao:.1f} s em {len(plano.pedacos)} pedaço(s) "
              f"(limite {DURACAO_MIN:.0f}–{DURACAO_MAX:.0f} s)"]
    for e in plano.erros:
        linhas.append(f"FALHA {e}")
    for a in plano.avisos:
        linhas.append(f"AVISO {a}")
    if plano.ok:
        linhas.append("OK plano válido")
    linhas += ["", "PEDAÇOS (na ordem do vídeo):"]
    t = 0.0
    for p in plano.pedacos:
        linhas.append(f"  {t:5.1f}s → #{p.de}–#{p.ate} ({p.duracao:.1f}s){' ' + p.papel if p.papel else ''}")
        t += p.duracao
    if plano.pausas_encurtadas:
        linhas += ["", "PAUSAS ENCURTADAS (nunca zeradas):"] + [f"  {x}" for x in plano.pausas_encurtadas]
    if plano.removidos:
        linhas += ["", "O QUE SAI DO ORIGINAL:"] + [f"  {x}" for x in plano.removidos]
    linhas += ["", "TEXTO FALADO NO VÍDEO (✂ = corte):", plano.texto_final]
    return "\n".join(linhas) + "\n"
