"""Etapas 2–4: roteiro, plano de edição, enquadramento e montagem do vídeo 9:16."""

import json
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from claudeedita import cli
from claudeedita.edicao import duvidas, fluxo, plano, render, rosto, roteiro
from claudeedita.projeto import Projeto
from claudeedita.transcricao.modelo import Palavra, Segmento, Transcricao

SR = 16000
TEM_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
precisa_ffmpeg = pytest.mark.skipif(not TEM_FFMPEG, reason="FFmpeg não instalado")


def fala_sintetica(n_palavras=120, pausa_longa_em=20, pausa_longa=1.6, textos=None,
                   confiancas=None):
    """Palavras = 0,3 s de 'voz' (tom com harmônicos); silêncio entre elas.

    Frases de 8 palavras terminadas em ponto, com 0,5 s de pausa entre frases
    (com `textos`, a frase termina onde o texto tem . ? !).
    Devolve (onda float32, Transcricao com os tempos exatos).
    """
    if textos is not None:
        n_palavras = len(textos)
    t, palavras, blocos = 0.25, [], []
    for k in range(n_palavras):
        if textos is None:
            fim_frase = k % 8 == 7
            texto = ("Começo" if k % 8 == 0 else f"p{k}") + ("." if fim_frase else "")
        else:
            texto = textos[k]
            fim_frase = texto.endswith((".", "?", "!"))
        conf = confiancas.get(k, 0.9) if confiancas else 0.9
        palavras.append(Palavra(texto, round(t, 3), round(t + 0.3, 3), conf))
        blocos.append((t, t + 0.3))
        t += 0.3 + (0.5 if fim_frase else 0.08)
        if k == pausa_longa_em:
            t += pausa_longa
    onda = np.zeros(int((t + 0.5) * SR), np.float32)
    for a, b in blocos:
        i, j = int(a * SR), int(b * SR)
        x = np.arange(j - i) / SR
        onda[i:j] = 0.3 * (np.sin(2 * np.pi * 180 * x) + 0.5 * np.sin(2 * np.pi * 360 * x))
    segs, atual = [], []
    for p in palavras:
        atual.append(p)
        if p.texto.endswith((".", "?", "!")):
            segs.append(Segmento(" ".join(w.texto for w in atual), atual[0].inicio,
                                 atual[-1].fim, atual))
            atual = []
    if atual:
        segs.append(Segmento(" ".join(w.texto for w in atual), atual[0].inicio,
                             atual[-1].fim, atual))
    return onda, Transcricao("teste", "pt", len(onda) / SR, 0.0, segs, alinhada=True)


def gravar_wav(onda, arq: Path):
    with wave.open(str(arq), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(onda, -1, 1) * 32767).astype("<i2").tobytes())


def ed(*trechos, **extra):
    """edicao.json dos testes antigos: estilo natural (o comportamento validado nas Etapas 2–4)."""
    return {"estilo": "natural", "pergunta": "teste",
            "trechos": [{"de": a, "ate": b} for a, b in trechos], **extra}


@pytest.fixture(scope="module")
def fala():
    return fala_sintetica()


# ---------- roteiro ----------


def test_roteiro_numera_cada_palavra_e_mostra_pausas(fala, tmp_path):
    onda, t = fala
    gravar_wav(onda, tmp_path / "audio.wav")
    r, a = roteiro.gerar(t, tmp_path / "audio.wav", tmp_path)
    texto = r.read_text(encoding="utf-8")
    assert "0:Começo 1:p1 2:p2" in texto
    assert "119:p119." in texto
    assert "20:p20 ⏸1.7" in texto  # pausa longa entre #20 e #21
    marcas = json.loads(a.read_text(encoding="utf-8"))["marcas"]
    pausa = [m for m in marcas if m["tipo"] == "pausa" and m["classe"] == "excessiva"]
    assert pausa and pausa[0]["depois_da_palavra"] == 20


def test_roteiro_mostra_texto_exato_e_marcacoes():
    ps = [Palavra(w, i * 0.4, i * 0.4 + 0.3) for i, w in enumerate(
        "a gente tava tava indo pra lá, né?".split())]
    t = Transcricao("teste", "pt", 5.0, 0.0, [Segmento("x", 0, 3, ps)])
    texto = roteiro.texto_roteiro(t, roteiro.analisar(t, None))
    assert "2:tava 3:tava 4:indo 5:pra 6:lá, 7:né?" in texto
    assert "#7–#7 marcador (né)" in texto and "→ manter" in texto


# ---------- plano ----------


def test_cortes_ficam_no_silencio_e_nao_engolem_palavras(fala):
    onda, t = fala
    pl = plano.calcular(t, onda, ed((0, 7), (16, 90)))
    ps = t.palavras
    assert pl.ok, pl.erros
    for p in pl.pedacos:
        assert p.inicio <= ps[p.de].inicio and p.fim >= ps[p.ate].fim
        assert p.inicio >= (ps[p.de - 1].fim if p.de else 0)
        if p.ate + 1 < len(ps):
            assert p.fim <= ps[p.ate + 1].inicio
    assert not [a for a in pl.avisos if "sobre som de voz" in a]


def test_pausa_excessiva_encurtada_nunca_zerada(fala):
    onda, t = fala
    pl = plano.calcular(t, onda, ed((16, 100)))
    assert pl.ok
    assert len(pl.pedacos) == 2 and pl.pedacos[0].ate == 20 and pl.pedacos[1].de == 21
    mantida = (pl.pedacos[0].fim - t.palavras[20].fim) + (t.palavras[21].inicio
                                                         - pl.pedacos[1].inicio)
    assert abs(mantida - plano.PAUSA_MANTIDA) < 0.02
    assert pl.pausas_encurtadas and "1.68s → 0.50s" in pl.pausas_encurtadas[0]
    sem = plano.calcular(t, onda, ed((16, 100), encurtar_pausas=False))
    assert len(sem.pedacos) == 1 and not sem.pausas_encurtadas


def test_trechos_contiguos_viram_um_so_corte(fala):
    onda, t = fala
    pl = plano.calcular(t, onda, ed((0, 15), (16, 19), (22, 90)))
    assert [(p.de, p.ate) for p in pl.pedacos][:1] == [(0, 19)]


def test_duracao_e_repeticao_sao_conferidas(fala):
    onda, t = fala
    curto = plano.calcular(t, onda, ed((0, 30)))
    assert not curto.ok and "mínimo é 30s" in curto.erros[0]
    longo = plano.calcular(t, onda, ed((0, 119)))
    assert longo.duracao < 90 or not longo.ok
    rep = plano.calcular(t, onda, ed((0, 60), (50, 100)))
    assert any("#50" in e and "só pode entrar uma vez" in e for e in rep.erros)


def test_plano_lista_o_que_sai_e_avisa(fala):
    onda, t = fala
    pl = plano.calcular(t, onda, ed((40, 100), (0, 10), (12, 30)))
    assert pl.ok, pl.erros
    assert any("ordem alterada" in a for a in pl.avisos)
    assert any(r.startswith("corte dentro da fala: #11–#11") for r in pl.removidos)
    assert any("sai sem estar marcado como tropeço" in a for a in pl.avisos)
    assert any(r.startswith("trecho omitido: #31–#39") for r in pl.removidos)
    assert "✂" in pl.texto_final
    meio = plano.calcular(t, onda, ed((1, 60)))
    assert any("começa no meio de uma frase" in a for a in meio.avisos)
    assert any("termina sem fechar a frase" in a for a in meio.avisos)
    texto = plano.resumo(pl)
    assert "O QUE SAI DO ORIGINAL" in texto and "TEXTO FALADO NO VÍDEO" in texto


def test_tirar_marcador_da_fala_pede_confirmacao():
    ps = [Palavra(w, i * 0.5, i * 0.5 + 0.3) for i, w in enumerate(
        ("Eu acho né que " + "isso " * 70 + "fim.").split())]
    onda = np.zeros(int((len(ps) * 0.5 + 1) * SR), np.float32)
    for p in ps:
        onda[int(p.inicio * SR):int(p.fim * SR)] = 0.3
    t = Transcricao("teste", "pt", len(onda) / SR, 0.0, [Segmento("x", 0, 1, ps)])
    pl = plano.calcular(t, onda, ed((0, 1), (3, len(ps) - 1)))
    assert any("sai um marcador da fala (né)" in a for a in pl.avisos)


@pytest.mark.parametrize("conteudo, msg", [
    ("{", "não é um JSON válido"),
    ('{"trechos": []}', "precisa de"),
    ('{"trechos": [{"de": "1", "ate": 3}]}', "números de palavra"),
    ('{"trechos": [{"de": 5, "ate": 3}]}', "fora do roteiro"),
    ('{"trechos": [{"de": 0, "ate": 999}]}', "fora do roteiro"),
    ('{"trechos": [{"de": true, "ate": 3}]}', "números de palavra"),
    ('{"trechos": [{"de": 2.5, "ate": 3}]}', "números de palavra"),
])
def test_edicao_json_com_erro_explica_o_que_corrigir(tmp_path, conteudo, msg):
    arq = tmp_path / "edicao.json"
    arq.write_text(conteudo, encoding="utf-8")
    with pytest.raises(plano.PlanoInvalido, match=msg):
        plano.ler_edicao(arq, 120)


def test_edicao_ausente(tmp_path):
    with pytest.raises(plano.PlanoInvalido, match="Escreva o plano"):
        plano.ler_edicao(tmp_path / "edicao.json", 10)


def test_plano_salva_e_carrega(fala, tmp_path):
    onda, t = fala
    pl = plano.calcular(t, onda, ed((0, 60), titulo="Meu título"))
    pl.salvar(tmp_path / "p.json")
    de_novo = plano.Plano.carregar(tmp_path / "p.json")
    assert de_novo == pl and render.assinatura(de_novo) == render.assinatura(pl)


# ---------- enquadramento ----------


def test_recorte_9x16():
    assert rosto.recorte_9x16(rosto.Fonte(1920, 1080, 30, 1, True)) == (608, 1080)
    assert rosto.recorte_9x16(rosto.Fonte(3840, 2160, 30, 1, True)) == (1216, 2160)
    assert rosto.recorte_9x16(rosto.Fonte(1080, 1920, 30, 1, True)) == (1080, 1920)
    assert rosto.recorte_9x16(rosto.Fonte(1080, 2400, 30, 1, True)) == (1080, 1920)


def test_cache_sabe_o_que_falta():
    c = rosto.Cache(30, 640, 360)
    c.marcar(10, 20)
    c.marcar(30, 40)
    assert c.faltando(0, 50) == [(0, 9), (21, 29), (41, 50)]
    c.marcar(21, 29)
    assert c.intervalos == [[10, 40]] and c.faltando(15, 35) == []


def _analisador_falso(tmp_path, rostos, cenas=()):
    fonte = rosto.Fonte(1920, 1080, 30.0, 60.0, True)
    an = rosto.Analisador(tmp_path / "v.mp4", fonte, tmp_path / "rostos.json")
    an.cache.rostos = rostos
    an.cache.cenas = set(cenas)
    return an


def test_trajetoria_segue_o_rosto_e_salta_no_corte_de_camera(tmp_path):
    # rosto em 25% da largura até o corte de câmera (amostra 90 = 3 s); depois em 75%
    rostos = {k: [[0.25 if k < 90 else 0.75, 0.4, 0.1, 0.9]] for k in range(0, 181)}
    an = _analisador_falso(tmp_path, rostos, cenas=[90])
    xs = an.trajetoria([(0.0, 6.0)], 30.0, 608)
    assert len(xs) == 180
    assert abs(xs[30] - (0.25 * 1920 - 304)) <= 2
    assert abs(xs[150] - (0.75 * 1920 - 304)) <= 2
    assert abs(xs[91] - xs[88]) > 800  # salto no corte, sem deslizar


def test_trajetoria_suave_sem_tremer_e_sem_rosto_fica_no_centro(tmp_path):
    rng = np.random.default_rng(1)
    rostos = {k: [[0.5 + rng.normal(0, 0.01), 0.4, 0.1, 0.9]] for k in range(0, 181)}
    rostos[60] = [[0.9, 0.4, 0.02, 0.8]]  # falso positivo pequeno e isolado
    an = _analisador_falso(tmp_path, rostos)
    xs = np.array(an.trajetoria([(0.0, 6.0)], 30.0, 608))
    assert np.abs(np.diff(xs)).max() <= 6
    vazio = _analisador_falso(tmp_path, {})
    assert set(vazio.trajetoria([(0.0, 2.0)], 30.0, 608)) == {(1920 - 608) // 2 // 2 * 2}


def test_plano_aberto_fica_numa_pessoa_so(tmp_path):
    # duas pessoas; a da esquerda é maior: o quadro fica nela, sem pular entre as duas
    rostos = {k: [[0.2, 0.5, 0.08, 0.9], [0.8, 0.5, 0.05, 0.9]] for k in range(0, 91)}
    an = _analisador_falso(tmp_path, rostos)
    xs = an.trajetoria([(0.0, 3.0)], 30.0, 608)
    assert max(xs) - min(xs) <= 4 and xs[0] < 300


def test_pedacos_vizinhos_seguem_sem_pulinhos_e_corte_de_camera_ainda_salta(tmp_path):
    """Estilo enxuto: muitos pedaços colados no original não fazem o quadro pular."""
    # pessoa andando devagar de 30% a 50% em 6 s; pedaços com pausas de 0,4 s tiradas
    rostos = {k: [[0.30 + 0.20 * k / 180, 0.4, 0.1, 0.9]] for k in range(0, 181)}
    an = _analisador_falso(tmp_path, rostos)
    pedacos = [(0.0, 1.0), (1.4, 2.4), (2.8, 3.8), (4.2, 5.2)]
    xs = np.array(an.trajetoria(pedacos, 30.0, 608))
    assert len(xs) == 120
    assert np.abs(np.diff(xs)).max() <= 30  # nas emendas o quadro anda só o que a pessoa andou
    # com troca de plano entre dois pedaços, o quadro salta (não desliza)
    rostos2 = {k: [[0.25 if k < 60 else 0.75, 0.4, 0.1, 0.9]] for k in range(0, 181)}
    an2 = _analisador_falso(tmp_path / "b", rostos2, cenas=[60])
    xs2 = an2.trajetoria([(0.0, 1.8), (2.2, 4.0)], 30.0, 608)
    assert abs(xs2[54] - xs2[53]) > 800 and abs(xs2[52] - (0.25 * 1920 - 304)) <= 2


def test_comandos_de_recorte_so_quando_muda():
    assert rosto.comandos_recorte([10, 10, 12, 12, 12, 14], 30.0) == (
        "0.0000 crop@quadro x 10;\n0.0667 crop@quadro x 12;\n0.1667 crop@quadro x 14;\n")


def test_sem_modelo_de_rosto_avisa(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDEEDITA_MODELO_ROSTO", raising=False)
    monkeypatch.delenv("CLAUDEEDITA_DADOS", raising=False)
    an = _analisador_falso(tmp_path, {})
    assert an.aviso == "modelo de rosto (YuNet) não encontrado"
    an.analisar([(0, 5)])  # não faz nada, não quebra


# ---------- montagem de verdade (FFmpeg) ----------


@pytest.fixture(scope="module")
def projeto_sintetico(tmp_path_factory, fala):
    """Projeto com vídeo 16:9 sintético (o 'original') e a fala sintética."""
    if not TEM_FFMPEG:
        pytest.skip("FFmpeg não instalado")
    onda, t = fala
    raiz = tmp_path_factory.mktemp("edição ação")  # acento e espaço no caminho
    wav = raiz / "fala.wav"
    gravar_wav(onda, wav)
    video = raiz / "Vídeo original.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=s=640x360:r=15:d={len(onda) / SR:.2f}", "-i", str(wav),
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                    str(video)], check=True)
    p = Projeto.criar(video, raiz / "Projetos")
    p.extrair_audio()
    t.salvar(p.trabalho / "transcricao.json")
    fluxo.gerar_roteiro(p)
    return p


def _hash(arq: Path) -> str:
    import hashlib

    return hashlib.sha256(arq.read_bytes()).hexdigest()


@precisa_ffmpeg
def test_previa_e_exportacao_de_ponta_a_ponta(projeto_sintetico, monkeypatch):
    p = projeto_sintetico
    monkeypatch.delenv("CLAUDEEDITA_MODELO_ROSTO", raising=False)
    antes = _hash(p.original)
    (p.trabalho / "edicao.json").write_text(json.dumps(
        {"titulo": "Teste: ponta a ponta", **ed((0, 15), (24, 90))}), encoding="utf-8")
    with pytest.raises(fluxo.ErroFluxo, match="ainda não há prévia"):
        fluxo.exportar(p, avisar=lambda m: None)
    res = fluxo.previa(p, avisar=lambda m: None)
    f = rosto.sondar(res.arquivo)
    assert (f.largura, f.altura, f.tem_audio) == (540, 960, True)
    pl = plano.Plano.carregar(p.trabalho / "plano.json")
    assert abs(f.duracao - res.duracao) < 0.15
    # cortes alinhados ao quadro, sempre para fora da palavra: até 1 quadro por ponta
    assert 0 <= res.duracao - pl.duracao <= 2 * len(pl.pedacos) / 15 + 0.01
    assert (p.saida / "previa_quadros.jpg").stat().st_size > 1000
    assert "quadro central" in res.rosto  # sem modelo: centro, com aviso
    final = fluxo.exportar(p, avisar=lambda m: None)
    g = rosto.sondar(final.arquivo)
    assert final.arquivo.name == "Teste_ponta_a_ponta_9x16.mp4"
    assert (g.largura, g.altura, g.tem_audio) == (1080, 1920, True)
    assert abs(g.duracao - final.duracao) < 0.15
    assert not list(p.saida.glob("*.parcial.mp4"))
    assert _hash(p.original) == antes  # o original nunca muda


@precisa_ffmpeg
def test_exportar_recusa_plano_mudado_depois_da_previa(projeto_sintetico):
    p = projeto_sintetico
    (p.trabalho / "edicao.json").write_text(json.dumps(ed((0, 15), (24, 90))), encoding="utf-8")
    fluxo.previa(p, avisar=lambda m: None)
    (p.trabalho / "edicao.json").write_text(json.dumps(ed((0, 15), (24, 95))), encoding="utf-8")
    with pytest.raises(fluxo.ErroFluxo, match="mudou depois da última prévia"):
        fluxo.exportar(p, avisar=lambda m: None)


@precisa_ffmpeg
def test_previa_recusa_plano_com_falha(projeto_sintetico):
    p = projeto_sintetico
    (p.trabalho / "edicao.json").write_text(json.dumps(ed((0, 10))), encoding="utf-8")
    with pytest.raises(fluxo.ErroFluxo, match="mínimo é 30s"):
        fluxo.previa(p, avisar=lambda m: None)


@precisa_ffmpeg
def test_som_e_imagem_sem_estalo_nos_cortes(projeto_sintetico):
    """O som do vídeo final bate com os pedaços do plano (nada engolido no corte)."""
    p = projeto_sintetico
    (p.trabalho / "edicao.json").write_text(json.dumps(ed((0, 15), (24, 90))), encoding="utf-8")
    res = fluxo.previa(p, avisar=lambda m: None)
    bruto = subprocess.run(["ffmpeg", "-v", "error", "-i", str(res.arquivo), "-ac", "1", "-ar",
                            str(SR), "-f", "s16le", "-"], capture_output=True, check=True).stdout
    x = np.frombuffer(bruto, "<i2").astype(np.float32) / 32768
    pl = plano.Plano.carregar(p.trabalho / "plano.json")
    t = Transcricao.carregar(p.trabalho / "transcricao.json")
    ps = t.palavras
    # cada palavra do vídeo tem som onde o plano diz que ela está
    deslocamento = 0.0
    for ped in pl.pedacos:
        for w in range(ped.de, ped.ate + 1):
            a = deslocamento + ps[w].inicio - ped.inicio + 0.05
            b = deslocamento + ps[w].fim - ped.inicio - 0.05
            trecho = x[int(a * SR):int(b * SR)]
            assert len(trecho) and np.sqrt(np.mean(trecho ** 2)) > 0.02, f"palavra #{w} muda"
        deslocamento += ped.duracao


@precisa_ffmpeg
def test_cli_fluxo_completo(projeto_sintetico, capsys):
    p = projeto_sintetico
    base = ["--pasta-projetos", str(p.pasta.parent)]
    assert cli.main(base + ["roteiro", str(p.pasta)]) == 0
    (p.trabalho / "edicao.json").write_text(json.dumps(ed((0, 5))), encoding="utf-8")
    assert cli.main(base + ["plano", str(p.pasta)]) == 1
    assert "FALHA o vídeo teria" in capsys.readouterr().out
    (p.trabalho / "edicao.json").write_text(json.dumps(ed((0, 15), (24, 90))), encoding="utf-8")
    assert cli.main(base + ["plano"]) == 0  # sem pasta: o projeto mais recente
    assert "OK plano válido" in capsys.readouterr().out
    assert cli.main(base + ["previa", p.pasta.name]) == 0
    saida = capsys.readouterr().out
    assert "OK Prévia:" in saida and "exporte só depois que ele aprovar" in saida
    assert cli.main(base + ["projetos"]) == 0
    estado = capsys.readouterr().out  # outro teste do módulo pode já ter exportado
    assert "[prévia feita]" in estado or "[final pronto]" in estado
    assert cli.main(base + ["exportar", "nao-existe"]) == 1
    assert "FALHA não é uma pasta de projeto" in capsys.readouterr().out


def test_resolver_projeto_sem_projetos(tmp_path):
    with pytest.raises(fluxo.ErroFluxo, match="nenhum projeto"):
        fluxo.resolver_projeto(None, tmp_path)
    with pytest.raises(fluxo.ErroFluxo, match="não é uma pasta de projeto"):
        fluxo.resolver_projeto("qualquer", tmp_path)


def test_falha_no_alinhamento_nao_perde_a_transcricao(monkeypatch, tmp_path):
    """Achado no teste real: sem acesso ao modelo de alinhamento, o comando quebrava
    no fim e jogava fora minutos de transcrição."""
    from claudeedita import transcricao
    from claudeedita.transcricao import alinhamento
    from claudeedita.transcricao.base import Motor

    class Ok(Motor):
        nome = "ok"
        def disponivel(self): return True, "ok"
        def transcrever(self, audio, idioma="pt"):
            return Transcricao("ok", "pt", 1.0, 0.0, [Segmento("oi", 0, 1, [Palavra("oi", 0, 1)])])

    def quebra(t, audio):
        raise ValueError("modelo de alinhamento inacessível")

    monkeypatch.setitem(transcricao.MOTORES, "ok", lambda **kw: Ok())
    monkeypatch.setattr(alinhamento, "alinhar", quebra)
    t = transcricao.transcrever(tmp_path / "x.wav", ["ok"], alinhar=True, refinar_bordas=False)
    assert t.texto == "oi" and not t.alinhada
    assert any("alinhamento fino falhou (ValueError)" in o for o in t.observacoes)
    onda = np.zeros(SR * 2, np.float32)
    assert any("não tem o alinhamento fino" in a
               for a in plano.calcular(t, onda, ed((0, 0))).avisos)


YUNET = __import__("os").environ.get("CLAUDEEDITA_YUNET_TESTE", "")


@precisa_ffmpeg
@pytest.mark.skipif(not Path(YUNET or "/nao/existe").is_file(),
                    reason="modelo YuNet de teste não disponível (CLAUDEEDITA_YUNET_TESTE)")
def test_modelo_de_rosto_em_pasta_com_acento(projeto_sintetico, tmp_path, monkeypatch):
    """No Windows a OpenCV não abre caminhos com acento: o modelo é lido pela memória."""
    pasta = tmp_path / "Edição Ação" / "modelos"
    pasta.mkdir(parents=True)
    modelo = pasta / rosto.ARQUIVO_MODELO
    shutil.copy(YUNET, modelo)
    monkeypatch.setenv("CLAUDEEDITA_MODELO_ROSTO", str(modelo))
    p = projeto_sintetico
    fonte = rosto.sondar(p.original)
    an = rosto.Analisador(p.original, fonte, p.trabalho / "rostos_teste.json")
    assert an.aviso == ""
    an.analisar([(1.0, 4.0)])
    assert an.cache.intervalos == [[an.amostra(1.0), an.amostra(4.0)]]
    assert (p.trabalho / "rostos_teste.json").is_file()
    frac, _ = an.resumo_rostos([(1.0, 4.0)])
    assert frac == 0.0  # imagem de teste sem rosto: nenhum falso positivo


def test_roteiro_alerta_fala_nao_transcrita():
    """Muita voz entre duas palavras (fala que o motor pulou) vira ALERTA no topo."""
    _, t = fala_sintetica(16, pausa_longa_em=7, pausa_longa=6.0)
    k = 7
    marcas = [{"tipo": "fala_nao_transcrita", "inicio": t.palavras[k].fim + 0.6 + i,
               "fim": t.palavras[k].fim + 1.4 + i, "depois_da_palavra": k} for i in range(4)]
    txt = roteiro.texto_roteiro(t, marcas)
    assert txt.splitlines()[4].startswith("ALERTA")
    assert f"entre #{k} e #{k + 1}" in txt and "fala não transcrita?" in txt
    assert "♪0.8" not in txt  # os sons viram um único resumo
    poucas = roteiro.texto_roteiro(t, marcas[:1])
    assert "ALERTA" not in poucas and "♪0.8" in poucas


def test_roteiro_alerta_fala_nao_transcrita_no_fim_e_no_comeco():
    """Voz depois da última palavra (ou antes da primeira) também vira ALERTA:
    é onde a conclusão do vídeo some sem ninguém perceber."""
    _, t = fala_sintetica(16)
    u = len(t.palavras) - 1
    fim = [{"tipo": "fala_nao_transcrita", "inicio": t.palavras[u].fim + 0.5 + i,
            "fim": t.palavras[u].fim + 1.4 + i, "depois_da_palavra": u} for i in range(4)]
    txt = roteiro.texto_roteiro(t, fim)
    assert txt.splitlines()[4].startswith("ALERTA")
    assert f"depois de #{u}" in txt and "FIM do vídeo" in txt
    assert "depois da última palavra: fala não transcrita?" in txt
    comeco = [{"tipo": "fala_nao_transcrita", "inicio": 0.0, "fim": 3.5, "depois_da_palavra": None}]
    txt = roteiro.texto_roteiro(t, comeco)
    assert "antes de #0" in txt and "COMEÇO do vídeo" in txt
    assert "ALERTA" not in roteiro.texto_roteiro(t, fim[:1])  # pouca voz: sem alarme
    assert "--motor groq" in txt  # sugere o OUTRO motor
    t.motor = "groq:whisper-large-v3"
    assert "--motor whisperx-turbo" in roteiro.texto_roteiro(t, comeco)


def test_grade_nao_invade_a_palavra_vizinha():
    """Alinhar o corte ao quadro vai para fora, mas nunca para dentro de outra palavra."""
    fps = 24.0
    assert render._grade(1.01, fps, +1) == pytest.approx(25 / 24)  # livre: para frente
    # a palavra seguinte começa 10 ms depois do corte: para frente a invadiria
    assert render._grade(1.01, fps, +1, limite=1.02) == pytest.approx(24 / 24)
    assert render._grade(1.03, fps, -1) == pytest.approx(24 / 24)  # livre: para trás
    assert render._grade(1.03, fps, -1, limite=1.02) == pytest.approx(25 / 24)


@precisa_ffmpeg
def test_original_sumido_explica_o_que_fazer(projeto_sintetico, monkeypatch, capsys):
    """Original movido depois do 'preparar': mensagem clara, sem traceback."""
    p = projeto_sintetico
    (p.trabalho / "edicao.json").write_text(json.dumps(ed((0, 15), (24, 90))), encoding="utf-8")
    escondido = p.original.with_name("movido.mp4")
    p.original.rename(escondido)
    try:
        with pytest.raises(fluxo.ErroFluxo, match="não está mais em"):
            fluxo.previa(p, avisar=lambda m: None)
        codigo = cli.main(["exportar", str(p.pasta)])
        assert codigo == 1 and "FALHA o vídeo original não está mais em" in capsys.readouterr().out
    finally:
        escondido.rename(p.original)


@precisa_ffmpeg
def test_folha_de_quadros_falhando_nao_perde_a_previa(projeto_sintetico, monkeypatch):
    p = projeto_sintetico
    (p.trabalho / "edicao.json").write_text(json.dumps(ed((0, 15), (24, 90))), encoding="utf-8")

    def quebra(*a, **k):
        raise subprocess.CalledProcessError(1, "ffmpeg")

    monkeypatch.setattr(render, "folha_de_quadros", quebra)
    avisos = []
    fluxo.previa(p, avisar=avisos.append)
    assert any("folha de quadros" in a for a in avisos)
    pl = plano.Plano.carregar(p.trabalho / "plano.json")
    feita = json.loads((p.saida / "previa.json").read_text(encoding="utf-8"))
    assert feita["plano"] == render.assinatura(pl)  # exportar continua liberado


def test_numero_de_palavra_gravado_como_decimal_inteiro(tmp_path):
    """O PowerShell (e outros) gravam 131.0: é o mesmo número de palavra."""
    arq = tmp_path / "edicao.json"
    arq.write_text('{"trechos": [{"de": 0.0, "ate": 119.0}]}', encoding="utf-8")
    ed = plano.ler_edicao(arq, 120)
    assert ed["trechos"][0] == {"de": 0, "ate": 119}
    assert all(type(v) is int for v in ed["trechos"][0].values())



# ---------- estilo enxuto, sentido, duvidosas e correções ----------


def _gaps_no_video(pl, cort):
    """Silêncio deixado em cada emenda: depois da palavra + antes da seguinte."""
    ps = cort.ps
    return [(p.fim - ps[p.ate].fim) + (q_ps.inicio - q.inicio)
            for p, q in zip(pl.pedacos, pl.pedacos[1:])
            for q_ps in [ps[q.de]]]


def test_estilo_enxuto_e_o_padrao_e_deixa_respiros_curtos(fala):
    onda, t = fala
    pl = plano.calcular(t, onda, {"pergunta": "x", "trechos": [{"de": 16, "ate": 100}]})
    assert pl.ok and pl.estilo == "enxuto"
    cort = plano.Cortador(t, onda)
    gaps = _gaps_no_video(pl, cort)
    # pausa longa (1,7 s no meio da frase) e pausas entre frases (0,5 s): todas encurtadas
    assert len(gaps) == len(pl.pausas_encurtadas) >= 10
    assert all(0.15 <= g <= 0.40 for g in gaps), gaps
    assert max(gaps) <= plano.PAUSA_ENXUTA_FRASE + 0.01
    # nunca zera e o corte fica no silêncio
    for p in pl.pedacos:
        assert not cort.sobre_voz(p.inicio) and not cort.sobre_voz(p.fim)
    # pausas curtas entre palavras (0,08 s) ficam como estão
    assert not [x for x in pl.pausas_encurtadas if ": 0.08s" in x]
    natural = plano.calcular(t, onda, {"estilo": "natural", "trechos": [{"de": 16, "ate": 100}]})
    assert len(natural.pedacos) == 2 and pl.duracao < natural.duracao - 1.5


def test_enxuto_corta_dentro_da_frase_sem_pedir_confirmacao_de_muleta():
    textos = "Era uma classe, já, de pequenos burgueses, né? Pequenos comerciantes e uma indústria nascente.".split()
    onda, t = fala_sintetica(textos=textos * 12)
    n = len(textos)
    tr = []
    for r in range(12):  # em cada repetição: tira "burgueses, né? Pequenos" (#6–#8)
        tr += [{"de": r * n, "ate": r * n + 5}, {"de": r * n + 9, "ate": r * n + n - 1}]
    pl = plano.calcular(t, onda, {"pergunta": "x", "trechos": tr})
    assert pl.ok, pl.erros
    assert not [a for a in pl.avisos if "marcador" in a or "sem estar marcado" in a]
    assert any("burgueses, né? Pequenos" in r for r in pl.removidos)
    assert ("Era uma classe, já, de pequenos comerciantes e uma indústria nascente."
            in pl.texto_final.replace(" ✂", ""))
    natural = plano.calcular(t, onda, {"estilo": "natural", "trechos": tr})
    assert any("marcador" in a for a in natural.avisos)  # no natural, tirar "né" pede confirmação


def test_enxuto_mantem_muleta_sozinha_e_avisa_se_ela_sair():
    """Muletas ("né", "cara", "e aí") ficam para o usuário decidir na edição dele."""
    textos = "A gente tava, cara, exportando algodão, né? Pra eles, e era isso mesmo.".split()
    onda, t = fala_sintetica(textos=textos * 12)
    n = len(textos)
    tr = []
    for r in range(12):  # tira só "cara," (#3) e "né?" (#6)
        tr += [{"de": r * n, "ate": r * n + 2}, {"de": r * n + 4, "ate": r * n + 5},
               {"de": r * n + 7, "ate": r * n + n - 1}]
    pl = plano.calcular(t, onda, {"pergunta": "x", "trechos": tr})
    assert pl.ok, pl.erros  # não bloqueia: é aviso para o Claude e o usuário
    muletas = [a for a in pl.avisos if "sai só muleta" in a]
    assert any('"cara,"' in a for a in muletas) and any('"né?"' in a for a in muletas)
    inteiro = plano.calcular(t, onda, {"pergunta": "x", "trechos": [
        {"de": r * n, "ate": r * n + n - 1} for r in range(12)]})
    assert not [a for a in inteiro.avisos if "muleta" in a]


def test_cortar_nao_pode_inverter_o_sentido():
    textos = ("Eles não, eles não queriam depender da Inglaterra. "
              "Eu não acho que foi assim. Foram dois milhões de escravos. " * 6).split()
    onda, t = fala_sintetica(textos=textos)
    base = len("Eles não, eles não queriam depender da Inglaterra.".split())  # 8
    frase2 = len("Eu não acho que foi assim.".split())  # 6
    bloco = base + frase2 + len("Foram dois milhões de escravos.".split())
    gaguejo = [{"de": 2, "ate": len(textos) - 1}]  # tira "Eles não," (o "não" se repete logo)
    ok = plano.calcular(t, onda, {"pergunta": "x", "trechos": gaguejo})
    assert ok.ok, ok.erros
    inverte = [{"de": 0, "ate": base}, {"de": base + 2, "ate": len(textos) - 1}]  # tira "não"
    ruim = plano.calcular(t, onda, {"pergunta": "x", "trechos": inverte})
    assert any('tirar "não" pode inverter o sentido' in e for e in ruim.erros)
    k = base + frase2 + 1  # "dois"
    sem_numero = [{"de": 0, "ate": k - 1}, {"de": k + 1, "ate": len(textos) - 1}]
    pn = plano.calcular(t, onda, {"pergunta": "x", "trechos": sem_numero})
    assert any("sai um número (dois)" in a for a in pn.avisos)
    assert bloco == 19


def _fala_duvidosa():
    frase = "Eles tão exportando produto do Mato Grosso do Turado, a gente tava exportando algodão.".split()
    resto = ("Começo p1 p2 p3 p4 p5 p6 p7." .split()) * 12
    textos = frase + resto
    conf = {5: 0.32, 6: 0.20, 8: 0.42}
    return fala_sintetica(textos=textos, confiancas=conf), len(frase)


def test_duvidosa_importante_exige_confirmacao_e_correcao_muda_so_o_texto(tmp_path):
    (onda, t), nf = _fala_duvidosa()
    ds = duvidas.detectar(t.palavras)
    assert [(d.de, d.ate, d.importante) for d in ds] == [(5, 8, True)]
    assert set(ds[0].motivos) >= {"nome", "frase"}
    ed_ = {"pergunta": "x", "trechos": [{"de": 0, "ate": len(t.palavras) - 1}]}
    pl = plano.calcular(t, onda, ed_)
    assert any("é duvidosa" in e and "corrigir" in e for e in pl.erros)
    # o usuário diz o que foi falado: "produto manufaturado" (#4–#8)
    c, fora = duvidas.registrar(tmp_path, t.palavras, 4, 8, "manufaturado")
    assert fora == [] and c.tipo == "correção" and c.original == "do Mato Grosso do Turado,"
    assert c.inicio == t.palavras[4].inicio and c.fim == t.palavras[8].fim
    cs = duvidas.carregar(tmp_path)
    pl2 = plano.calcular(t, onda, ed_, correcoes=cs)
    assert pl2.ok, pl2.erros
    assert "exportando produto manufaturado a gente" in pl2.texto_final
    assert "Mato" not in pl2.texto_final
    assert any('"do Mato Grosso do Turado," → "manufaturado"' in x for x in pl2.correcoes_usadas)
    # os cortes (tempos) são os mesmos: a correção não mexe no áudio
    pl_sem = plano.calcular(t, onda, {**ed_, "trechos": ed_["trechos"]},
                            correcoes=[duvidas.Correcao(5, 8, "x", "y", 0, 0, [], "confirmação", "")])
    assert [(p.inicio, p.fim) for p in pl_sem.pedacos] == [(p.inicio, p.fim) for p in pl2.pedacos]
    # correção usada pela metade: recusa
    meio = plano.calcular(t, onda, {"pergunta": "x", "trechos": [
        {"de": 0, "ate": 5}, {"de": nf, "ate": len(t.palavras) - 1}]}, correcoes=cs)
    assert any("precisa entrar inteira" in e for e in meio.erros)
    # roteiro: correção visível com o original; sem correção, (?) e seção de duvidosas
    txt = roteiro.texto_roteiro(t, [], cs)
    assert "4–8:«manufaturado»" in txt and '"do Mato Grosso do Turado," → "manufaturado"' in txt
    cru = roteiro.texto_roteiro(t, [], [])
    assert "5:Mato(?)" in cru and "6:Grosso(?)" in cru and "IMPORTANTE" in cru


def test_confirmacao_e_substituicao_de_correcao(tmp_path):
    (onda, t), _ = _fala_duvidosa()
    c, _ = duvidas.registrar(tmp_path, t.palavras, 5, 8, None)
    assert c.tipo == "confirmação" and c.texto == c.original
    c2, fora = duvidas.registrar(tmp_path, t.palavras, 4, 8, "manufaturado")
    assert [x.de for x in fora] == [5]
    assert [(x.de, x.ate) for x in duvidas.carregar(tmp_path)] == [(4, 8)]
    with pytest.raises(duvidas.CorrecaoInvalida, match="vazio"):
        duvidas.registrar(tmp_path, t.palavras, 1, 1, "   ")
    with pytest.raises(duvidas.CorrecaoInvalida, match="fora do roteiro"):
        duvidas.registrar(tmp_path, t.palavras, 1, 9999, "x")


@pytest.mark.parametrize("conteudo, msg", [
    ('{"estilo": "rapido", "trechos": [{"de": 0, "ate": 3}]}', '"estilo" deve ser'),
    ('{"encurtar_pausas": "false", "trechos": [{"de": 0, "ate": 3}]}', "true ou false"),
])
def test_edicao_json_estilo_invalido(tmp_path, conteudo, msg):
    arq = tmp_path / "edicao.json"
    arq.write_text(conteudo, encoding="utf-8")
    with pytest.raises(plano.PlanoInvalido, match=msg):
        plano.ler_edicao(arq, 120)


def test_plano_pede_pergunta_central_e_conclusao(fala):
    onda, t = fala
    pl = plano.calcular(t, onda, {"trechos": [{"de": 0, "ate": 40, "papel": "gancho"},
                                              {"de": 48, "ate": 95, "papel": "contexto"}]})
    assert any("pergunta central" in a for a in pl.avisos)
    assert any("mudança de assunto não é conclusão" in a for a in pl.avisos)
    ok = plano.calcular(t, onda, {"pergunta": "Por quê?", "trechos": [
        {"de": 0, "ate": 40, "papel": "gancho"}, {"de": 48, "ate": 95, "papel": "conclusão"}]})
    assert not [a for a in ok.avisos if "pergunta central" in a or "conclusão" in a]
    assert "Pergunta central: Por quê?" in plano.resumo(ok)


@precisa_ffmpeg
def test_cli_corrigir(projeto_sintetico, capsys):
    p = projeto_sintetico
    base = ["--pasta-projetos", str(p.pasta.parent)]
    assert cli.main(base + ["corrigir", str(p.pasta), "--de", "1", "--ate", "2",
                            "--texto", "palavra certa"]) == 0
    out = capsys.readouterr().out
    assert 'OK texto corrigido: #1–#2 "p1 p2" → "palavra certa"' in out
    assert "1–2:«palavra certa»" in (p.trabalho / "roteiro.txt").read_text(encoding="utf-8")
    assert cli.main(base + ["corrigir", str(p.pasta), "--de", "1", "--ate", "2"]) == 1
    assert cli.main(base + ["corrigir", str(p.pasta), "--de", "1", "--ate", "999",
                            "--confirmar"]) == 1
    assert "FALHA" in capsys.readouterr().out
    duvidas.arquivo(p.trabalho).unlink()
    fluxo.gerar_roteiro(p)


@precisa_ffmpeg
def test_previa_no_estilo_enxuto(projeto_sintetico):
    p = projeto_sintetico
    (p.trabalho / "edicao.json").write_text(json.dumps(
        {"titulo": "Enxuto", "pergunta": "x", "trechos": [{"de": 0, "ate": 15},
                                                           {"de": 24, "ate": 100}]}),
        encoding="utf-8")
    res = fluxo.previa(p, avisar=lambda m: None)
    pl = plano.Plano.carregar(p.trabalho / "plano.json")
    assert pl.estilo == "enxuto" and len(pl.pedacos) > 5
    f = rosto.sondar(res.arquivo)
    assert abs(f.duracao - res.duracao) < 0.15
    assert 0 <= res.duracao - pl.duracao <= 2 * len(pl.pedacos) / 15 + 0.01


# --- som sem palavra nas bordas, pausa com voz e escuta da prévia (17/12) ---

def _tom(onda, a, b, amp=0.3):
    i, j = int(a * SR), int(b * SR)
    x = np.arange(j - i) / SR
    onda[i:j] = amp * np.sin(2 * np.pi * 220 * x)


def test_som_sem_palavra_grudado_no_fim_do_trecho_entra_no_corte():
    onda, t = fala_sintetica(n_palavras=40, pausa_longa_em=99)
    ps = t.palavras
    a, b = ps[7].fim + 0.01, ps[7].fim + 0.26  # "eles" que o motor não escreveu
    onda = onda.copy()
    _tom(onda, a, b)
    marcas = [{"tipo": "fala_nao_transcrita", "classe": "sonora", "inicio": a, "fim": b,
               "depois_da_palavra": 7}]
    edj = {"pergunta": "x", "trechos": [{"de": 0, "ate": 7, "papel": "gancho"},
                                        {"de": 16, "ate": 31, "papel": "conclusão"}]}
    pl = plano.calcular(t, onda, edj, marcas)
    assert pl.pedacos[0].fim >= b and pl.pedacos[0].fim < ps[8].inicio
    assert pl.sons_incluidos == [[7, "fim"]]
    assert any("som sem palavra" in x for x in pl.avisos)
    # grudado também na palavra que sai: não dá para saber de quem é; nada muda
    marcas2 = [dict(marcas[0], fim=ps[8].inicio - 0.02)]
    pl2 = plano.calcular(t, onda, edj, marcas2)
    assert pl2.pedacos[0].fim < a + 0.1 and not pl2.sons_incluidos


def test_pausa_com_voz_no_meio_nao_e_encurtada():
    onda, t = fala_sintetica(n_palavras=40, pausa_longa_em=20, pausa_longa=1.6)
    ps = t.palavras
    onda = onda.copy()
    meio = (ps[20].fim + ps[21].inicio) / 2
    _tom(onda, meio - 0.15, meio + 0.15)  # alguém fala no meio da "pausa"
    pl = plano.calcular(t, onda, {"pergunta": "x", "trechos": [{"de": 16, "ate": 31,
                                                                "papel": "conclusão"}]})
    assert not [x for x in pl.pausas_encurtadas if "depois de #20 " in x]
    assert any("depois de #20" in x and "som no meio" in x for x in pl.avisos)
    assert any(p.inicio < meio < p.fim for p in pl.pedacos)  # a voz não foi cortada


def _escuta_cenario():
    """Fala com a palavra #7 'esticada' pelo motor por cima de um 'aham' que ele não escreveu."""
    onda, t = fala_sintetica(n_palavras=40, pausa_longa_em=99)
    ps = t.palavras
    verdadeiro_fim = ps[7].fim
    onda = onda.copy()
    _tom(onda, verdadeiro_fim + 0.12, verdadeiro_fim + 0.40)  # o "aham"
    ps[7].fim = round(verdadeiro_fim + 0.40, 3)  # o motor esticou a palavra
    edj = {"pergunta": "x", "estilo": "natural",
           "trechos": [{"de": 0, "ate": 7, "papel": "gancho"},
                       {"de": 16, "ate": 31, "papel": "conclusão"}]}
    pl = plano.calcular(t, onda, edj)
    assert pl.ok
    mapa = [(k, p.inicio, p.fim) for k, p in enumerate(pl.pedacos)]
    fps = 30.0
    vis = [w.texto for w in ps]
    ouvidas, t0 = [], 0.0
    for k, a, b in mapa:
        q = pl.pedacos[k]
        for w in range(q.de, q.ate + 1):
            fim = verdadeiro_fim if w == 7 else ps[w].fim
            ouvidas.append(Palavra(ps[w].texto, round(t0 + ps[w].inicio - a, 3),
                                   round(t0 + fim - a, 3), 0.9))
        t0 += render.quadros(b - a, fps) / fps
    return onda, t, pl, mapa, fps, vis, ouvidas, verdadeiro_fim


def test_escuta_acerta_corte_com_som_a_mais_na_borda():
    from claudeedita.edicao import escuta

    onda, t, pl, mapa, fps, vis, ouvidas, vfim = _escuta_cenario()
    i7 = next(i for i, w in enumerate(ouvidas) if w.texto == t.palavras[7].texto)
    base = ouvidas[i7].fim
    ouvidas.insert(i7 + 1, Palavra("Aham.", round(base + 0.12, 3), round(base + 0.40, 3), 0.7))
    esc = escuta.comparar(pl, mapa, fps, vis, ouvidas, plano.Cortador(t, onda))
    assert len(esc.novos) == 1 and not esc.avisos, esc
    aj = esc.novos[0]
    assert (aj.palavra, aj.lado, aj.ouvido) == (7, "fim", "Aham.")
    assert vfim - 0.06 <= aj.tempo <= vfim + 0.12  # no silêncio entre a palavra e o "aham"
    antes = pl.pedacos[0].fim
    escuta.aplicar(pl, [aj])
    assert pl.pedacos[0].fim == aj.tempo < antes and pl.ajustes_escuta
    # um ajuste que não serve mais (borda mudou) é ignorado
    pl2 = plano.calcular(t, onda, {"pergunta": "x", "trechos": [{"de": 0, "ate": 9},
                                                                {"de": 16, "ate": 31}]})
    escuta.aplicar(pl2, [aj])
    assert not pl2.ajustes_escuta


def test_escuta_avisa_som_no_meio_e_palavra_sumida_na_borda():
    from claudeedita.edicao import escuta

    onda, t, pl, mapa, fps, vis, ouvidas, _ = _escuta_cenario()
    meio = ouvidas[3]
    ouvidas.insert(4, Palavra("hum", meio.fim + 0.01, meio.fim + 0.05, 0.5))
    primeira_2o = 8 + 1  # 8 palavras do 1º pedaço (#0–#7) + o "hum"
    assert ouvidas[primeira_2o].texto == t.palavras[16].texto
    del ouvidas[primeira_2o]
    esc = escuta.comparar(pl, mapa, fps, vis, ouvidas, plano.Cortador(t, onda))
    assert not esc.novos
    assert any("no meio do pedaço" in a for a in esc.avisos)
    assert any("não ouvi" in a and "#16" in a for a in esc.avisos)


def test_escuta_reconhece_o_som_sem_palavra_incluido():
    from claudeedita.edicao import escuta

    onda, t, pl, mapa, fps, vis, ouvidas, _ = _escuta_cenario()
    pl.sons_incluidos = [[31, "fim"]]
    ouvidas.append(Palavra("eles.", ouvidas[-1].fim + 0.02, ouvidas[-1].fim + 0.05, 0.6))
    esc = escuta.comparar(pl, mapa, fps, vis, ouvidas, plano.Cortador(t, onda))
    assert not esc.novos and not esc.avisos
    assert esc.infos == ['o som sem palavra depois de #31 é "eles." (confira na prévia)']


def test_juntar_ajustes_so_aperta():
    from claudeedita.edicao.escuta import Ajuste, juntar

    velho = [Ajuste(7, "fim", 10.0, "a"), Ajuste(9, "inicio", 20.0, "b")]
    novo = [Ajuste(7, "fim", 10.5, "c"), Ajuste(9, "inicio", 20.2, "d")]
    j = {(a.palavra, a.lado): a.tempo for a in juntar(velho, novo)}
    assert j == {(7, "fim"): 10.0, (9, "inicio"): 20.2}


@precisa_ffmpeg
def test_previa_ouve_acerta_o_corte_e_exporta_o_mesmo_plano(projeto_sintetico, monkeypatch):
    from claudeedita.edicao import escuta

    p = projeto_sintetico
    (p.trabalho / "edicao.json").write_text(json.dumps(
        {"titulo": "Escuta", "pergunta": "x", "trechos": [{"de": 0, "ate": 40},
                                                           {"de": 48, "ate": 100}]}),
        encoding="utf-8")
    escuta.arquivo(p.trabalho).unlink(missing_ok=True)
    chamadas = []

    def ouvir_falso(video, pl, mapa, fps, vis, cort, avisar=print):
        chamadas.append(len(pl.ajustes_escuta))
        esc = escuta.Escuta(motor="falso", ouviu=True)
        if len(chamadas) == 1:
            q = next(x for x in pl.pedacos if x.ate == 40)
            esc.novos.append(escuta.Ajuste(40, "fim", round(q.fim - 0.05, 3), "aham"))
        return esc

    monkeypatch.setattr(escuta, "ouvir", ouvir_falso)
    res = fluxo.previa(p, avisar=lambda m: None)
    assert chamadas == [0, 1] and len(res.escuta.novos) == 1
    pl = plano.Plano.carregar(p.trabalho / "plano.json")
    assert pl.ajustes_escuta and "aham" in pl.ajustes_escuta[0]
    feita = json.loads((p.saida / "previa.json").read_text(encoding="utf-8"))
    assert feita["escuta"]["cortes_acertados"] == 1
    assert feita["plano"] == render.assinatura(fluxo.conferir_plano(p))  # exportar aceita
    escuta.arquivo(p.trabalho).unlink()


# --- formato horizontal: a mesma edição, 16:9, sem rastreio (17/12) ---

def test_formato_horizontal_e_validado_e_mantem_as_regras(fala):
    onda, t = fala
    edj = {"pergunta": "x", "formato": "horizontal", "trechos": [{"de": 16, "ate": 100}]}
    h = plano.calcular(t, onda, edj)
    v = plano.calcular(t, onda, dict(edj, formato="vertical"))
    assert h.formato == "horizontal" and plano.calcular(t, onda, {"trechos": [{"de": 16, "ate": 100}]}).formato == "vertical"
    # mesma edição: mesmos cortes, mesmas pausas; só a assinatura muda (pede prévia nova)
    assert [(p.de, p.ate, p.inicio, p.fim) for p in h.pedacos] == \
        [(p.de, p.ate, p.inicio, p.fim) for p in v.pedacos]
    assert render.assinatura(h) != render.assinatura(v)
    assert "Formato: horizontal 16:9" in plano.resumo(h)


@pytest.mark.parametrize("valor", ["quadrado", 16, None])
def test_formato_invalido(tmp_path, valor):
    arq = tmp_path / "edicao.json"
    arq.write_text(json.dumps({"formato": valor, "trechos": [{"de": 0, "ate": 3}]}),
                   encoding="utf-8")
    with pytest.raises(plano.PlanoInvalido, match="formato"):
        plano.ler_edicao(arq, 10)


@precisa_ffmpeg
def test_previa_e_final_horizontal_sem_rastreio(projeto_sintetico, monkeypatch):
    p = projeto_sintetico
    antes = _hash(p.original)
    (p.trabalho / "edicao.json").write_text(json.dumps(
        {"titulo": "Horizontal", "pergunta": "x", "formato": "horizontal",
         "trechos": [{"de": 0, "ate": 40}, {"de": 48, "ate": 100}]}), encoding="utf-8")

    def nao_rastreia(*a, **k):
        raise AssertionError("o horizontal não procura rosto")

    monkeypatch.setattr(rosto.Analisador, "analisar", nao_rastreia)
    res = fluxo.previa(p, avisar=lambda m: None)
    assert res.arquivo.name == "previa_16x9.mp4" and "sem recorte" in res.rosto
    f = rosto.sondar(res.arquivo)
    assert (f.largura, f.altura) == (960, 540) and abs(f.duracao - res.duracao) < 0.15
    feita = json.loads((p.saida / "previa.json").read_text(encoding="utf-8"))
    assert feita["formato"] == "horizontal"
    final = fluxo.exportar(p, avisar=lambda m: None)
    assert final.arquivo.name == "Horizontal_16x9.mp4"
    g = rosto.sondar(final.arquivo)
    assert (g.largura, g.altura) == (1920, 1080)
    assert _hash(p.original) == antes
    # trocar para vertical depois da prévia horizontal: o final é recusado
    ed = json.loads((p.trabalho / "edicao.json").read_text(encoding="utf-8"))
    (p.trabalho / "edicao.json").write_text(json.dumps(dict(ed, formato="vertical")),
                                            encoding="utf-8")
    with pytest.raises(fluxo.ErroFluxo, match="mudou"):
        fluxo.exportar(p, avisar=lambda m: None)
