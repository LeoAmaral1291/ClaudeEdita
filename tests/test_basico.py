import subprocess

import pytest

from claudeedita import comparar, transcricao
from claudeedita.projeto import OriginalAlterado, Projeto
from claudeedita.transcricao import Palavra, Segmento, Transcricao
from claudeedita.transcricao.base import Motor, MotorIndisponivel
from claudeedita.transcricao.cota import Cota, Limites
from claudeedita.transcricao.groq_motor import _converter


def _t(motor, palavras):
    ps = [Palavra(w, i * 0.5, i * 0.5 + 0.4) for i, w in enumerate(palavras)]
    return Transcricao(motor, "pt", 10.0, 2.0, [Segmento(" ".join(palavras), 0, 10, ps)])


def test_cota_bloqueia_antes_do_limite(tmp_path):
    c = Cota(tmp_path / "c.json", Limites(segundos_por_hora=100, segundos_por_dia=1000))
    assert c.cabe(50)[0]
    c.registrar(50)
    assert not c.cabe(50)[0]  # 100 > 90% de 100
    assert c.cabe(5)[0]  # conta como 10 s (mínimo por pedido): 60 <= 90
    c.registrar(1)  # também conta como 10 s -> 60 usados
    c.registrar(25)  # 85 usados
    assert not c.cabe(1)[0]  # 85 + 10 > 90


def test_metricas_hesitacoes_e_repeticoes():
    m = comparar.metricas(_t("a", ["ãh", "eu", "eu", "acho", "hum", "que", "um", "dia"]))
    assert m.hesitacoes == 2 and m.repeticoes == 1 and m.palavras == 8
    assert comparar.contar_repeticoes("a segunda a segunda dica".split()) == 1


def test_concordancia():
    a = _t("a", ["o", "gato", "subiu", "no", "telhado"])
    b = _t("b", ["o", "gato", "desceu", "no", "telhado"])
    conc, dif, divs = comparar.concordancia(a, b)
    assert conc == pytest.approx(0.8) and dif == 0 and len(divs) == 1
    assert "subiu" in comparar.relatorio([a, b])


def test_converter_groq_distribui_palavras():
    dados = {
        "segments": [{"start": 0, "end": 1, "text": "olá"}, {"start": 1, "end": 2, "text": "mundo"}],
        "words": [{"word": "olá", "start": 0.1, "end": 0.5}, {"word": "mundo", "start": 1.1, "end": 1.6}],
    }
    t = _converter(dados, "groq", "pt", 2.0, 0.5)
    assert [len(s.palavras) for s in t.segmentos] == [1, 1]


def test_converter_groq_ignora_texto_corrompido():
    dados = {"segments": [{"start": 0, "end": 2, "text": "o sul n algod"}],
             "words": [{"word": "o", "start": 0, "end": .2}, {"word": "sul,", "start": .3, "end": .6},
                       {"word": "não.", "start": .7, "end": 1}, {"word": "algodão", "start": 1.1, "end": 1.8}]}
    assert _converter(dados, "groq", "pt", 2, 0).segmentos[0].texto == "o sul, não. algodão"


def test_fallback_automatico(monkeypatch, tmp_path):
    class Falha(Motor):
        nome, nuvem = "falha", True
        def disponivel(self): return True, "ok"
        def transcrever(self, audio, idioma="pt"): raise MotorIndisponivel("sem cota")

    class Quebra(Motor):
        nome = "quebra"
        def disponivel(self): return True, "ok"
        def transcrever(self, audio, idioma="pt"): raise TypeError("bug")

    class Ok(Motor):
        nome = "ok"
        def disponivel(self): return True, "ok"
        def transcrever(self, audio, idioma="pt"): return _t("ok", ["oi"])

    monkeypatch.setitem(transcricao.MOTORES, "falha", lambda **kw: Falha())
    monkeypatch.setitem(transcricao.MOTORES, "ok", lambda **kw: Ok())
    monkeypatch.setitem(transcricao.MOTORES, "quebra", lambda **kw: Quebra())
    t = transcricao.transcrever(tmp_path / "x.wav", ["falha", "quebra", "ok"], alinhar=False,
                                refinar_bordas=False)
    assert t.motor == "ok" and any("sem cota" in o for o in t.observacoes)
    assert any("TypeError" in o for o in t.observacoes)


def test_original_protegido(tmp_path):
    video = tmp_path / "bruto.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", "-f", "lavfi",
                    "-i", "color=s=64x36:d=1", "-shortest", str(video)], check=True)
    p = Projeto.criar(video, tmp_path / "projetos")
    assert p.extrair_audio().exists()
    p.conferir_original()
    with pytest.raises(ValueError):
        p.caminho_seguro(str(video))  # nunca escrever sobre o original
    with pytest.raises(ValueError):
        p.caminho_seguro("../../fora.txt")
    video.write_bytes(b"alterado")
    with pytest.raises(OriginalAlterado):
        p.conferir_original()


def test_bordas_aparam_silencio(tmp_path):
    import numpy as np
    import wave
    from claudeedita.transcricao.bordas import refinar
    sr = 16000
    onda = np.zeros(sr * 3, dtype=np.float32)
    onda[int(0.5 * sr):int(1.0 * sr)] = 0.3 * np.sin(np.arange(int(0.5 * sr)) * 0.2)  # fala 0.5–1.0 s
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((onda * 32767).astype(np.int16).tobytes())
    t = Transcricao("x", "pt", 3, 0, [Segmento("oi", 0.3, 2.5, [Palavra("oi", 0.3, 2.5)])])
    p = refinar(t, wav).palavras[0]
    assert p.inicio == pytest.approx(0.5, abs=0.02) and p.fim == pytest.approx(1.0, abs=0.02)


def test_vazamento_do_prompt():
    from claudeedita.transcricao.base import vazamentos_do_prompt
    assert vazamentos_do_prompt("E a gente tava indo pra lá, tá?")  # copiado do prompt
    assert not vazamentos_do_prompt("a gente tava exportando algodão pra Inglaterra")  # fala real
