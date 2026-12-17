import wave

import numpy as np

from claudeedita.analise.pausas import detectar, sonoridade
from claudeedita.transcricao import Palavra, Segmento, Transcricao

SR = 16000


def _wav(tmp_path, onda):
    f = tmp_path / "a.wav"
    with wave.open(str(f), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(onda, -1, 1) * 32767).astype(np.int16).tobytes())
    return f


def test_sonoridade_voz_x_ruido():
    t = np.arange(SR) / SR
    voz = 0.3 * np.sin(2 * np.pi * 150 * t)  # tom de 150 Hz (como voz)
    ruido = 0.3 * np.random.default_rng(0).standard_normal(SR)  # como respiração
    assert sonoridade(voz, 0, 1) > 0.9 and sonoridade(ruido, 0, 1) < 0.2


def test_detecta_hesitacao_nao_transcrita_e_pausa(tmp_path):
    t = np.arange(4 * SR) / SR
    onda = np.zeros_like(t)
    for a, b in [(0.2, 0.8), (1.5, 1.9), (2.8, 3.4)]:  # fala, "ééé" sem texto, fala
        m = (t >= a) & (t < b)
        onda[m] = 0.3 * np.sin(2 * np.pi * 140 * t[m])
    tr = Transcricao("x", "pt", 4, 0, [Segmento("a b", 0, 4, [Palavra("Então", 0.2, 0.8),
                                                                Palavra("isso.", 2.8, 3.4)])])
    oc = detectar(tr, _wav(tmp_path, onda))
    assert any(o.tipo == "fala_nao_transcrita" and o.classe == "sonora"
               and 1.4 < o.inicio < 1.6 for o in oc)
    assert any(o.tipo == "pausa" and o.classe == "excessiva" for o in oc)


def test_detecta_voz_antes_da_primeira_e_depois_da_ultima_palavra(tmp_path):
    """O motor às vezes perde o começo ou o fim inteiro da fala: isso também é marcado."""
    t = np.arange(10 * SR) / SR
    onda = np.zeros_like(t)
    for a, b in [(0.3, 1.2), (3.0, 3.6), (4.0, 4.6), (6.0, 9.5)]:  # voz no começo e no fim
        m = (t >= a) & (t < b)
        onda[m] = 0.3 * np.sin(2 * np.pi * 140 * t[m])
    tr = Transcricao("x", "pt", 10, 0, [Segmento("a b", 3, 5, [Palavra("Então", 3.0, 3.6),
                                                                Palavra("isso.", 4.0, 4.6)])])
    oc = [o for o in detectar(tr, _wav(tmp_path, onda)) if o.tipo == "fala_nao_transcrita"]
    assert any(o.inicio < 0.5 and o.fim > 1.0 for o in oc)  # antes da 1ª palavra
    assert any(o.inicio > 5.5 and o.fim > 9.0 for o in oc)  # depois da última


def test_silencio_nas_bordas_nao_vira_fala(tmp_path):
    t = np.arange(6 * SR) / SR
    onda = np.zeros_like(t)
    m = (t >= 2.0) & (t < 3.0)
    onda[m] = 0.3 * np.sin(2 * np.pi * 140 * t[m])
    tr = Transcricao("x", "pt", 6, 0, [Segmento("a", 2, 3, [Palavra("Então.", 2.0, 3.0)])])
    assert not [o for o in detectar(tr, _wav(tmp_path, onda)) if o.tipo == "fala_nao_transcrita"]
