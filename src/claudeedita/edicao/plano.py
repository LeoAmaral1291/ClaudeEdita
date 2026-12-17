"""Etapa 2b: confere o plano de edição escrito pelo Claude.

O Claude grava `trabalho/edicao.json`:

    {"titulo": "...", "pergunta": "...", "estilo": "enxuto",
     "trechos": [{"de": 16, "ate": 42, "papel": "gancho", "motivo": "..."}, ...]}

Os números são os do roteiro (`roteiro.txt`). A ordem da lista é a ordem do
vídeo final. Aqui o programa:

- calcula onde cortar (no ponto mais silencioso perto da palavra, como na 1A),
  para nunca engolir o começo ou o fim de uma palavra;
- encurta as pausas conforme o estilo (nunca zera):
  enxuto (padrão) = ~0,2 s entre palavras e ~0,3 s entre frases;
  natural = só pausas de 1 s ou mais, que viram 0,5 s;
- recusa cortes que mudam o sentido (tirar um "não" que não se repete) e o uso
  de palavra duvidosa importante sem a confirmação do usuário;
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
from . import duvidas as mduvidas

DURACAO_MIN = 30.0
DURACAO_MAX = 90.0
PAUSA_EXCESSIVA = 1.0  # s; igual à classificação da Etapa 1A (estilo natural)
PAUSA_MANTIDA = 0.5  # s que ficam quando uma pausa excessiva é encurtada (natural)
ESTILOS = ("enxuto", "natural")
ESTILO_PADRAO = "enxuto"
# a mesma edição nos dois; muda só o quadro: vertical = 9:16 seguindo o rosto,
# horizontal = 16:9 com o quadro inteiro, sem recorte nem rastreio
FORMATOS = ("vertical", "horizontal")
FORMATO_PADRAO = "vertical"
FORMATO_TEXTO = {"vertical": "vertical 9:16 (1080x1920), o quadro segue o rosto",
                 "horizontal": "horizontal 16:9 (1920x1080), o quadro inteiro, sem recorte nem "
                               "rastreio do rosto"}
PAUSA_ENXUTA = 0.20  # s mantidos entre palavras (enxuto)
PAUSA_ENXUTA_FRASE = 0.30  # s mantidos depois de . ? ! (respiro entre frases)
SOBRA_MINIMA = 0.10  # só encurta se a pausa passar do alvo por pelo menos isso
FINAIS = {"conclusao", "conclusão", "fecho", "resposta", "encerramento"}
BUSCA = 0.30  # s procurados fora da palavra para achar o silêncio
FOLGA = 0.10  # s de "respiro" preferidos entre a palavra e o corte
COLADO = 0.05  # s: som sem palavra a até isto de uma palavra está "grudado" nela
SEPARADO = 0.15  # s: e precisa estar pelo menos isto longe da palavra que sai
MARCADORES = {"né", "tipo", "tá", "então", "assim", "sabe", "bom", "olha", "aí", "daí"}
# muletas que o usuário costuma decidir sozinho na edição dele (o enxuto as mantém)
MULETAS = MARCADORES | {"cara", "e", "mas", "meu", "velho", "ó", "pô", "mano"}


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
    estilo: str = ESTILO_PADRAO
    pergunta: str = ""
    pausas_mantidas: list[str] = field(default_factory=list)
    correcoes_usadas: list[str] = field(default_factory=list)
    duvidosas_usadas: list[str] = field(default_factory=list)
    ajustes_escuta: list[str] = field(default_factory=list)  # bordas acertadas ao ouvir a prévia
    sons_incluidos: list = field(default_factory=list)  # [palavra, "inicio"|"fim"]: som sem palavra
    formato: str = FORMATO_PADRAO  # "vertical" (9:16, rosto) ou "horizontal" (16:9, sem rastreio)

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
    estilo = ed.get("estilo", ESTILO_PADRAO)
    if estilo not in ESTILOS:
        raise PlanoInvalido(f'"estilo" deve ser "enxuto" (padrão) ou "natural", não {estilo!r}')
    formato = ed.get("formato", FORMATO_PADRAO)
    if formato not in FORMATOS:
        raise PlanoInvalido(f'"formato" deve ser "vertical" (9:16 seguindo o rosto, padrão) ou '
                            f'"horizontal" (16:9, sem recorte nem rastreio), não {formato!r}')
    if "encurtar_pausas" in ed and not isinstance(ed["encurtar_pausas"], bool):
        raise PlanoInvalido('"encurtar_pausas" deve ser true ou false (sem aspas)')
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

    def tem_voz(self, a: float, b: float) -> bool:
        """Há som de voz em algum ponto entre a e b?"""
        ia, ib = int(round(a / QUADRO)), int(round(b / QUADRO))
        return ib > ia and bool((self.db[max(ia, 0):ib] > self.limiar + 6).any())

    def silencioso(self, t: float) -> bool:
        k = min(max(int(round(t / QUADRO)), 0), len(self.db) - 1)
        return bool(self.db[max(k - 2, 0):k + 3].max() <= self.limiar)


def _frase(vis: list[str], a: int, b: int, maximo: int = 12) -> str:
    textos = [x for x in vis[a:b + 1] if x]
    if len(textos) > maximo:
        textos = textos[:maximo // 2] + ["…"] + textos[-maximo // 2:]
    return " ".join(textos)


def calcular(t: Transcricao, onda: np.ndarray, ed: dict, marcas: list[dict] | None = None,
             correcoes: list | None = None) -> Plano:
    ps = t.palavras
    cort = Cortador(t, onda)
    estilo = ed.get("estilo", ESTILO_PADRAO)
    enxuto = estilo == "enxuto"
    encurtar = ed.get("encurtar_pausas", True) is not False
    correcoes = correcoes or []
    vis = mduvidas.textos(ps, correcoes)  # texto de referência (com as correções)
    plano = Plano(titulo=str(ed.get("titulo") or "").strip(), pedacos=[], duracao=0.0,
                  estilo=estilo, pergunta=str(ed.get("pergunta") or "").strip(),
                  formato=ed.get("formato", FORMATO_PADRAO))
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

    # 1b) correções entram inteiras; duvidosas importantes só com confirmação do usuário
    for c in correcoes:
        dentro = [w for w in range(c.de, c.ate + 1) if w in usadas]
        if dentro and len(dentro) != c.ate - c.de + 1:
            plano.erros.append(f"a correção #{c.de}–#{c.ate} (\"{c.texto}\") precisa entrar "
                               "inteira ou ficar inteira de fora")
        elif dentro:
            plano.correcoes_usadas.append(c.descrever())
    confirmadas = mduvidas.cobertas(correcoes)
    for d in mduvidas.detectar(ps):
        usadas_d = [w for w in range(d.de, d.ate + 1) if w in usadas and w not in confirmadas]
        if not usadas_d:
            continue
        if d.importante:
            plano.erros.append(
                f"#{d.de}–#{d.ate} \"{d.texto}\" é duvidosa ({', '.join(d.motivos)}; confiança "
                f"{min(d.confiancas):.2f}): pergunte ao usuário o que foi dito e registre com "
                f"'corrigir' antes de usar")
        else:
            plano.duvidosas_usadas.append(f"#{d.de}–#{d.ate} \"{d.texto}\" "
                                          f"(confiança {min(d.confiancas):.2f})")

    # 2) pedaços: trechos, partidos nas pausas encurtadas
    partidos: set[int] = set()  # palavras depois das quais uma pausa foi encurtada

    def encurtar_pausa(w: int) -> tuple[float, float] | None:
        """Pontos de corte que deixam só o respiro do estilo depois de #w (ou None)."""
        pausa = ps[w + 1].inicio - ps[w].fim
        if not encurtar:
            return None
        if enxuto:
            fim_frase = (vis[w] or ps[w].texto).rstrip().endswith((".", "?", "!"))
            alvo = PAUSA_ENXUTA_FRASE if fim_frase else PAUSA_ENXUTA
            if pausa < alvo + SOBRA_MINIMA:
                return None
        else:
            alvo = PAUSA_MANTIDA
            if pausa < PAUSA_EXCESSIVA:
                return None
        meio = (ps[w].fim + ps[w + 1].inicio) / 2
        fim_a = min(ps[w].fim + alvo / 2, meio)
        ini_b = max(ps[w + 1].inicio - alvo / 2, meio)
        if not (cort.silencioso(fim_a) and cort.silencioso(ini_b)) or cort.tem_voz(fim_a, ini_b):
            msg = (f"pausa de {pausa:.1f}s depois de #{w} não foi encurtada: há som no meio "
                   "dela (respiração ou voz; ouça antes de decidir)")
            if pausa >= PAUSA_EXCESSIVA:
                plano.avisos.append(msg)
            else:
                plano.pausas_mantidas.append(f"depois de #{w}: {pausa:.2f}s (som no meio)")
            return None
        plano.pausas_encurtadas.append(
            f"depois de #{w} \"{vis[w] or ps[w].texto.strip()}\": {pausa:.2f}s → {alvo:.2f}s")
        return round(fim_a, 3), round(ini_b, 3)

    # som sem palavra colado na borda de um trecho (palavra que o motor não transcreveu,
    # como o "eles" de "algodão pra eles"): entra no corte em vez de ser cortado ao meio.
    # Só quando o som está grudado na palavra que fica e separado da que sai; se estiver
    # grudado nas duas, não dá para saber de quem é, e o corte fica onde estava.
    marcas = marcas or []
    sem_palavra: dict[int, list[dict]] = {}
    for m in marcas:
        if m.get("tipo") == "fala_nao_transcrita" and m.get("depois_da_palavra") is not None:
            sem_palavra.setdefault(m["depois_da_palavra"], []).append(m)

    def _avisar_som(onde: str, m: dict) -> None:
        plano.avisos.append(f"{onde} há {m['fim'] - m['inicio']:.2f}s de som sem palavra (talvez "
                            "uma palavra que o motor não transcreveu): entrou no corte; ouça na "
                            "prévia")

    def inicio_trecho(i: int) -> float:
        if i == 0 or (i - 1) in usadas or not sem_palavra.get(i - 1):
            return cort.antes(i)
        m = max(sem_palavra[i - 1], key=lambda x: x["fim"])  # o mais perto da palavra i
        if ps[i].inicio - m["fim"] > COLADO or m["inicio"] - ps[i - 1].fim < SEPARADO:
            return cort.antes(i)
        _avisar_som(f"antes de #{i}", m)
        plano.sons_incluidos.append([i, "inicio"])
        a = max(ps[i - 1].fim, m["inicio"] - BUSCA)
        return cort._vale(a, m["inicio"], max(a, m["inicio"] - FOLGA)) if a < m["inicio"] \
            else round(m["inicio"], 3)

    def fim_trecho(j: int) -> float:
        if j + 1 >= len(ps) or (j + 1) in usadas or not sem_palavra.get(j):
            return cort.depois(j)
        m = min(sem_palavra[j], key=lambda x: x["inicio"])  # o mais perto da palavra j
        if m["inicio"] - ps[j].fim > COLADO or ps[j + 1].inicio - m["fim"] < SEPARADO:
            return cort.depois(j)
        _avisar_som(f"depois de #{j}", m)
        plano.sons_incluidos.append([j, "fim"])
        b = min(ps[j + 1].inicio, m["fim"] + BUSCA)
        return cort._vale(m["fim"], b, min(b, m["fim"] + FOLGA)) if b > m["fim"] \
            else round(m["fim"], 3)

    for tr in ed["trechos"]:
        a, papel = tr["de"], str(tr.get("papel") or "")
        inicio = inicio_trecho(a)
        for w in range(tr["de"], tr["ate"]):
            pontos = encurtar_pausa(w)
            if pontos is None:
                continue
            fim_a, ini_b = pontos
            plano.pedacos.append(Pedaco(a, w, inicio, fim_a, papel))
            partidos.add(w)
            a, inicio = w + 1, ini_b
        plano.pedacos.append(Pedaco(a, tr["ate"], inicio, fim_trecho(tr["ate"]), papel))

    # 3) pedaços contínuos no original viram um só (sem corte desnecessário); entre
    #    trechos vizinhos, a pausa também segue o estilo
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
                plano.removidos.append(f"corte dentro da fala: #{a}–#{b} \"{_frase(vis, a, b)}\""
                                       + (f" — marcado como {nota}" if nota else ""))
                _conferir_sentido(plano, vis, g, usadas)
                tirados = {mduvidas.norm(vis[w]) for w in g}
                if enxuto and tirados - {""} and tirados - {""} <= MULETAS:
                    plano.avisos.append(f"#{a}–#{b}: sai só muleta (\"{_frase(vis, a, b)}\"); "
                                        "a regra é deixar as muletas para o usuário decidir: "
                                        "mantenha, a não ser que ele tenha pedido para tirar")
                if not enxuto and tirados & MARCADORES:
                    plano.avisos.append(f"#{a}–#{b}: sai um marcador da fala "
                                        f"({', '.join(sorted(tirados & MARCADORES))}); "
                                        "a regra é manter: confirme com o usuário")
                if not enxuto and not sobre:
                    plano.avisos.append(f"#{a}–#{b} sai sem estar marcado como tropeço de fala: "
                                        "confirme que não muda o sentido")
            else:
                plano.removidos.append(f"trecho omitido: #{a}–#{b} ({len(g)} palavras, {dur:.0f}s) "
                                       f"\"{_frase(vis, a, b)}\"")

        if incluidas[0] > 0:
            plano.removidos.append(f"antes do primeiro trecho: #0–#{incluidas[0] - 1} "
                                   f"({incluidas[0]} palavras) não entram")
        if incluidas[-1] < len(ps) - 1:
            plano.removidos.append(f"depois do último trecho: #{incluidas[-1] + 1}–#{len(ps) - 1} "
                                   f"({len(ps) - 1 - incluidas[-1]} palavras) não entram")

    # 7) história: pergunta central, começo e fim
    if not plano.pergunta:
        plano.avisos.append("faltou a pergunta central (campo \"pergunta\" do edicao.json): "
                            "diga qual pergunta ou ideia o vídeo responde")
    papeis = [str(tr.get("papel") or "").strip().lower() for tr in ed["trechos"]]
    if any(papeis) and papeis[-1] not in FINAIS:
        plano.avisos.append("o último trecho não está marcado como conclusão/resposta: confira "
                            "se o vídeo fecha o raciocínio (mudança de assunto não é conclusão)")
    if plano.pedacos:
        primeira = next((x for x in vis[plano.pedacos[0].de:] if x), "")
        ultima = next((x for x in reversed(vis[:plano.pedacos[-1].ate + 1]) if x), "")
        if primeira[:1].islower():
            plano.avisos.append(f"o vídeo começa no meio de uma frase (\"{primeira}\")")
        if not ultima.endswith((".", "!", "?")):
            plano.avisos.append(f"o vídeo termina sem fechar a frase (\"{ultima}\")")

    plano.texto_final = " ✂ ".join(" ".join(x for x in vis[p.de:p.ate + 1] if x)
                                   for p in plano.pedacos)
    return plano


def _conferir_sentido(plano: Plano, vis: list[str], g: list[int], usadas: dict) -> None:
    """Cortar palavras nunca pode mudar o sentido: negação e número que somem."""
    a, b = g[0], g[-1]
    tirados = [mduvidas.norm(vis[w]) for w in g]
    depois = [mduvidas.norm(vis[w]) for w in sorted(usadas) if w > b][:6]
    for neg in sorted(set(tirados) & mduvidas.NEGACOES):
        if neg not in depois:  # "eles não, eles não queriam": o "não" continua logo depois
            plano.erros.append(f"#{a}–#{b}: tirar \"{neg}\" pode inverter o sentido "
                               f"(\"{_frase(vis, max(a - 4, 0), b + 4)}\"): mantenha a palavra")
    numeros = [x for x in tirados if x in mduvidas.NUMEROS or any(c.isdigit() for c in x)]
    if numeros and not set(numeros) <= set(depois):
        plano.avisos.append(f"#{a}–#{b}: sai um número ({', '.join(numeros)}): confirme que o "
                            "sentido continua o mesmo")


def resumo(plano: Plano) -> str:
    pausa = ("enxuto: ~0,2 s entre palavras, ~0,3 s entre frases" if plano.estilo == "enxuto"
             else "natural: só pausas de 1 s ou mais viram 0,5 s")
    linhas = [f"PLANO DE EDIÇÃO{': ' + plano.titulo if plano.titulo else ''}",
              f"Pergunta central: {plano.pergunta or '(não informada)'}",
              f"Formato: {FORMATO_TEXTO.get(plano.formato, plano.formato)}",
              f"Estilo: {pausa}",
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
    papel_ant = None
    for p in plano.pedacos:
        rotulo = p.papel if p.papel and p.papel != papel_ant else ""
        papel_ant = p.papel
        linhas.append(f"  {t:5.1f}s → #{p.de}–#{p.ate} ({p.duracao:.1f}s)"
                      f"{' ' + rotulo if rotulo else ''}")
        t += p.duracao
    if plano.correcoes_usadas:
        linhas += ["", "CORREÇÕES DE TRANSCRIÇÃO NO VÍDEO (só o texto; o áudio é o original):"]
        linhas += [f"  {x}" for x in plano.correcoes_usadas]
    if plano.duvidosas_usadas:
        linhas += ["", "PALAVRAS DUVIDOSAS USADAS (confira ao ouvir a prévia):"]
        linhas += [f"  {x}" for x in plano.duvidosas_usadas]
    if plano.ajustes_escuta:
        linhas.append("")
        linhas.append("CORTES ACERTADOS AO OUVIR A PRÉVIA (só a borda do corte):")
        linhas += [f"  {a}" for a in plano.ajustes_escuta]
    if plano.pausas_encurtadas:
        economia = 0.0
        for x in plano.pausas_encurtadas:
            m = re.search(r"([\d.]+)s → ([\d.]+)s$", x)
            if m:
                economia += float(m.group(1)) - float(m.group(2))
        linhas += ["", f"PAUSAS ENCURTADAS: {len(plano.pausas_encurtadas)} (−{economia:.1f} s; "
                       "nunca zeradas)"]
        linhas += [f"  {x}" for x in plano.pausas_encurtadas[:12]]
        if len(plano.pausas_encurtadas) > 12:
            linhas.append(f"  … e mais {len(plano.pausas_encurtadas) - 12}")
    if plano.pausas_mantidas:
        linhas += ["", f"PAUSAS MANTIDAS (respiração ou som no meio): "
                       f"{len(plano.pausas_mantidas)}"]
        linhas += [f"  {x}" for x in plano.pausas_mantidas[:6]]
    if plano.removidos:
        linhas += ["", "O QUE SAI DO ORIGINAL:"] + [f"  {x}" for x in plano.removidos]
    linhas += ["", "TEXTO FALADO NO VÍDEO (✂ = corte):", plano.texto_final]
    return "\n".join(linhas) + "\n"
