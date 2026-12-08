"""Validação dos tempos de palavra CONTRA O ÁUDIO ORIGINAL (ferramenta de teste).

Uso: python ferramentas/validar_tempos.py PASTA_DO_PROJETO

Para cada frase (palavras entre pausas), em cada fonte de tempos:
1. Retranscrição: corta o áudio exatamente em [início, fim] (+ margem) e
   retranscreve com outro motor (faster-whisper local, sem prompt). Se a 1ª ou a
   última palavra somem ou saem truncadas, o corte comeu fala.
2. Acústica: voz logo FORA do limite = corte prematuro; silêncio longo DENTRO
   do limite = corte tardio (folga).
"""

from __future__ import annotations

import difflib
import json
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np

from claudeedita.transcricao import Transcricao
from claudeedita.transcricao.base import PROMPT_HESITACOES
from claudeedita.transcricao.bordas import QUADRO, energia_db, limiar_silencio
from claudeedita.transcricao.faster_whisper_motor import carregar_wav

SR = 16000
EQUIV = {"para": "pra", "estava": "tava", "está": "tá", "estou": "tô", "pro": "pra"}


def norm(t: str) -> str:
    t = re.sub(r"[^\w]+", "", unicodedata.normalize("NFC", t.lower()))
    return EQUIV.get(t, t)


def unidades(ref: Transcricao, pausa: float = 0.3, minimo: int = 3) -> list[list[int]]:
    """Frases = sequências de palavras separadas por pausas >= `pausa`."""
    ps, grupos, atual = ref.palavras, [], [0]
    for i in range(1, len(ps)):
        if ps[i].inicio - ps[i - 1].fim >= pausa:
            grupos.append(atual)
            atual = []
        atual.append(i)
    grupos.append(atual)
    return [g for g in grupos if len(g) >= minimo]


def mapear(ref: Transcricao, outra: Transcricao) -> dict[int, int]:
    """Índice de palavra na referência -> índice na outra transcrição."""
    a = [norm(p.texto) for p in ref.palavras]
    b = [norm(p.texto) for p in outra.palavras]
    m = {}
    for bloco in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_matching_blocks():
        for k in range(bloco.size):
            m[bloco.a + k] = bloco.b + k
    return m


def acustica(db, limiar, ini, fim, prev_fim, prox_ini):
    """(início cortado?, fim cortado?, folga no início s, folga no fim s)."""
    ativo = db > limiar
    a, b = int(ini / QUADRO), int(fim / QUADRO)
    # voz nos 40 ms antes do início, sem ser a palavra anterior
    ini_cortado = prev_fim < ini - 0.06 and ativo[max(a - 4, 0):a].any() and ativo[a]
    fim_cortado = prox_ini > fim + 0.06 and ativo[b:b + 4].any() and ativo[max(b - 1, 0)]
    dentro = ativo[a:b]
    folga_ini = (np.argmax(dentro) if dentro.any() else len(dentro)) * QUADRO
    folga_fim = (np.argmax(dentro[::-1]) if dentro.any() else len(dentro)) * QUADRO
    return bool(ini_cortado), bool(fim_cortado), folga_ini, folga_fim


def main(pasta: Path) -> None:
    from faster_whisper import WhisperModel

    from claudeedita.transcricao.alinhamento import alinhar
    from claudeedita.transcricao.bordas import refinar
    from claudeedita.transcricao.groq_motor import _converter

    audio = pasta / "trabalho" / "audio.wav"
    onda = carregar_wav(audio)
    db = energia_db(onda)
    limiar = limiar_silencio(db)

    bruto = json.loads((pasta / "trabalho" / "groq_prompt_teste.json").read_text())["com_prompt"]
    groq = _converter(bruto, "groq", "pt", len(onda) / SR, 0)
    groq_w2v = alinhar(groq, audio)
    fontes = {
        "Groq (tempos da própria Groq)": groq,
        "Groq + wav2vec2": groq_w2v,
        "Groq + wav2vec2 + bordas por energia": refinar(groq_w2v, audio),
    }
    wx = pasta / "trabalho" / "transcricao_whisperx-turbo.json"
    if wx.exists():
        fontes["WhisperX turbo (local, completo)"] = Transcricao.carregar(wx)

    ref = fontes["Groq + wav2vec2 + bordas por energia"]
    grupos = unidades(ref)
    modelo = WhisperModel("large-v3-turbo", device="cpu", compute_type="int8")

    def reconhecer(t0: float, t1: float) -> list[str]:
        clip = onda[max(int(t0 * SR), 0):int(t1 * SR)]
        # Prompt coloquial: senão o próprio reconhecedor omite "né", "pra"... e a
        # falha seria atribuída ao corte. Vazamentos do prompt são descartados.
        segs, _ = modelo.transcribe(clip, language="pt", beam_size=5, vad_filter=False,
                                    condition_on_previous_text=False,
                                    initial_prompt=PROMPT_HESITACOES)
        return [n for s in segs for w in s.text.split() if (n := norm(w))]

    from claudeedita.transcricao.bordas import pontos_de_corte

    testes = [("Groq (tempos da própria Groq)", 0.0),
              ("Groq + wav2vec2 + bordas por energia", 0.0),
              ("Groq + wav2vec2 + bordas por energia", 0.10),
              ("Groq + wav2vec2 + bordas por energia", "vale")]
    if "WhisperX turbo (local, completo)" in fontes:
        testes.append(("WhisperX turbo (local, completo)", "vale"))
    relatorio, falhas = [], []
    for nome, margem in testes:
        fonte = fontes[nome]
        mp = mapear(ref, fonte)
        ps = fonte.palavras
        r = dict(fonte=nome, margem_ms=margem if margem == "vale" else int(margem * 1000), frases=0, ini_ok=0, fim_ok=0,
                 ini_cortado_acustico=0, fim_cortado_acustico=0, folgas=[])
        for g in grupos:
            if g[0] not in mp or g[-1] not in mp:
                continue
            i, j = mp[g[0]], mp[g[-1]]
            if margem == "vale":
                ini, fim = pontos_de_corte(fonte, audio, i, j, onda=onda)
            else:
                ini, fim = ps[i].inicio - margem, ps[j].fim + margem
            prev_fim = ps[i - 1].fim if i > 0 else -1
            prox_ini = ps[j + 1].inicio if j + 1 < len(ps) else 1e9
            rec = reconhecer(ini, fim)
            esp_ini, esp_fim = norm(ps[i].texto), norm(ps[j].texto)
            ok_ini = esp_ini in rec[:2]
            ok_fim = esp_fim in rec[-2:]
            ci, cf, fi, ff = acustica(db, limiar, ini, fim, prev_fim, prox_ini)
            # energia NO ponto de corte: cortar com voz ativa (> limiar + 6 dB) é ruim
            r.setdefault("corte_em_voz", 0)
            r["corte_em_voz"] += int(db[int(ini / QUADRO)] > limiar + 6) + int(
                db[min(int(fim / QUADRO), len(db) - 1)] > limiar + 6)
            r["frases"] += 1
            r["ini_ok"] += ok_ini
            r["fim_ok"] += ok_fim
            r["ini_cortado_acustico"] += ci
            r["fim_cortado_acustico"] += cf
            r["folgas"].append(fi + ff)
            if margem in (0, "vale") and (not ok_ini or not ok_fim or ci or cf):
                falhas.append(dict(fonte=nome, inicio=round(ini, 2), fim=round(fim, 2),
                                   esperado=" ".join(p.texto for p in ps[i:j + 1]),
                                   reconhecido=" ".join(rec), ini_ok=ok_ini, fim_ok=ok_fim,
                                   ini_cortado_acustico=ci, fim_cortado_acustico=cf))
        r["folga_media_ms"] = round(1000 * float(np.mean(r.pop("folgas"))), 0)
        relatorio.append(r)
        print(f"{nome} | margem {r['margem_ms']} ms | {r['frases']} frases | início ok "
              f"{r['ini_ok']}/{r['frases']} | fim ok {r['fim_ok']}/{r['frases']} | cortes em voz "
              f"ativa {r.get('corte_em_voz', 0)}/{2 * r['frases']}", flush=True)
    (pasta / "saida" / "validacao_tempos.json").write_text(
        json.dumps(dict(resumo=relatorio, falhas=falhas), ensure_ascii=False, indent=1),
        encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
