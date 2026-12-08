"""Etapa 1B / M3: passos da instalação, erros em português, registro sem segredos, janela."""

import hashlib
import io
import logging
import os
import zipfile
from collections import namedtuple
from pathlib import Path

import httpx
import pytest

from claudeedita.instalacao import passos, placa_video, registro, sistema
from claudeedita.instalacao.erros import ErroInstalacao
from claudeedita.instalacao.manifesto import Item, Manifesto, Modelo
from claudeedita.instalacao.passos import AVISO, ERRO, OK, PULADO, Contexto, Instalacao

CHAVE = "gsk_" + "Ab3" * 15  # chave falsa no formato da Groq

# ---------- registro sem segredos ----------


def test_limpar_oculta_chaves_e_cabecalhos():
    t = registro.limpar(f"chave={CHAVE} Authorization: Bearer {CHAVE} sk-abcdefghijklmnopqrstu")
    assert "gsk_" not in t and "Ab3Ab3" not in t and "sk-abc" not in t


def test_limpar_oculta_segredo_registrado_e_usuario(monkeypatch):
    registro.registrar_segredo("minha-chave-secreta-123")
    monkeypatch.setenv("USERNAME", "Leonardo")
    t = registro.limpar(r"usando minha-chave-secreta-123 em C:\Users\Leonardo\Videos\a.mp4")
    assert "minha-chave" not in t and "Leonardo" not in t and "Videos" in t


def test_arquivo_de_registro_nunca_tem_a_chave(tmp_path):
    arq = registro.iniciar(tmp_path)
    log = logging.getLogger("claudeedita.teste")
    registro.registrar_segredo(CHAVE)
    log.info("enviando %s para a Groq", CHAVE)
    try:
        raise RuntimeError(f"falhou com {CHAVE}")
    except RuntimeError:
        log.exception("erro")
    for h in logging.getLogger("claudeedita").handlers:
        h.flush()
    conteudo = arq.read_text(encoding="utf-8")
    assert "enviando [OCULTO]" in conteudo and CHAVE not in conteudo
    assert CHAVE not in registro.relatorio_erro(arq)


# ---------- orquestração ----------


def ctx_teste(tmp_path, **kw) -> Contexto:
    return Contexto(pasta=tmp_path, pasta_versao=tmp_path, uv=Path("uv"), **kw)


def test_eventos_ok_aviso_pulado_erro_e_retomada(tmp_path):
    chamadas = []
    estado = {"falhar": True}

    def ok(ctx, prog):
        chamadas.append("ok")
        prog(0.5, "metade")
        return "feito"

    def aviso(ctx, prog):
        raise passos.Aviso("atenção")

    def pula(ctx, prog):
        raise passos.PularPasso("opcional")

    def falha_uma_vez(ctx, prog):
        chamadas.append("falha?")
        if estado["falhar"]:
            estado["falhar"] = False
            raise PermissionError(13, "negado", "D:/x")
        return "agora foi"

    evs = []
    inst = Instalacao(ctx_teste(tmp_path), evs.append,
                      [("a", ok), ("b", aviso), ("c", pula), ("d", falha_uma_vez), ("e", ok)])
    assert inst.executar() is False and inst.falhou_em == 3
    finais = {e.passo: e for e in evs if e.estado != "executando"}
    assert [finais[i].estado for i in range(4)] == [OK, AVISO, PULADO, ERRO]
    assert "permissão" in finais[3].detalhe.lower() and finais[3].acao
    assert any(e.fracao == 0.5 and e.detalhe == "metade" for e in evs)
    evs.clear()
    assert inst.executar(inst.falhou_em) is True
    assert chamadas == ["ok", "falha?", "falha?", "ok"]  # não repetiu os passos já feitos
    assert inst.ctx.arquivo_log.exists()


def test_chave_digitada_nunca_vai_para_o_registro(tmp_path):
    def vaza(ctx, prog):
        logging.getLogger("claudeedita.x").info("chave: %s", ctx.chave_groq)
        raise RuntimeError(f"erro com {ctx.chave_groq}")

    evs = []
    inst = Instalacao(ctx_teste(tmp_path, chave_groq="segredo-qualquer-999"), evs.append,
                      [("vaza", vaza)])
    inst.executar()
    for h in logging.getLogger("claudeedita").handlers:
        h.flush()
    assert "segredo-qualquer-999" not in inst.ctx.arquivo_log.read_text(encoding="utf-8")
    assert "segredo-qualquer-999" not in repr(inst.ctx)


# ---------- passo 1: 20 GB antes de começar ----------

U = namedtuple("U", "total used free")


def test_exige_20_gb_mesmo_no_modo_processador(tmp_path, monkeypatch):
    monkeypatch.setattr(sistema.shutil, "disk_usage", lambda p: U(1, 1, 15 * 1024**3))
    ctx = ctx_teste(tmp_path, manifesto=Manifesto(1, (), ()), variante="cpu")
    with pytest.raises(ErroInstalacao, match="necessário: 20 GB"):
        passos.p_sistema(ctx, lambda *a: None)


def test_20_gb_livres_libera(tmp_path, monkeypatch):
    monkeypatch.setattr(sistema.shutil, "disk_usage", lambda p: U(1, 1, 25 * 1024**3))
    ctx = ctx_teste(tmp_path, manifesto=Manifesto(1, (), ()))
    try:
        assert "25 GB livres" in passos.p_sistema(ctx, lambda *a: None)
    except passos.Aviso as e:  # memória baixa nesta máquina vira só aviso
        assert "25 GB livres" in str(e)


# ---------- passo 2: nvidia-smi nunca interrompe ----------


@pytest.mark.parametrize("falha", ["excecao", "lixo", "timeout"])
def test_nvidia_smi_com_problema_nao_interrompe(tmp_path, monkeypatch, falha):
    if falha == "excecao":
        monkeypatch.setattr(placa_video, "detectar", lambda: 1 / 0)
    elif falha == "lixo":
        monkeypatch.setattr(placa_video, "_executar", lambda campos: "NVIDIA-SMI has failed\n")
    else:
        import subprocess

        def trava(*a, **k):
            raise subprocess.TimeoutExpired("nvidia-smi", 20)

        monkeypatch.setattr(placa_video.shutil, "which", lambda _: "nvidia-smi")
        monkeypatch.setattr(placa_video.subprocess, "run", trava)
    ctx = ctx_teste(tmp_path)
    assert "processador" in passos.p_gpu(ctx, lambda *a: None).lower()
    assert ctx.variante == "cpu"


# ---------- passo 3: bibliotecas ----------


def test_bibliotecas_usa_variante_escolhida(tmp_path):
    cmds = []

    def rodar(cmd, env, ao_ler):
        cmds.append((cmd, env))
        ao_ler("Installed 130 packages")
        return 0

    ctx = ctx_teste(tmp_path, variante="cpu", rodar=rodar)
    passos.p_bibliotecas(ctx, lambda *a: None)
    cmd, env = cmds[0]
    assert cmd[-2:] == ["--extra", "cpu"] and "--locked" in cmd
    assert env["UV_CACHE_DIR"].startswith(str(tmp_path))


def test_bibliotecas_falha_explicada(tmp_path):
    ctx = ctx_teste(tmp_path, rodar=lambda cmd, env, ao_ler: (ao_ler("error: rede"), 2)[1])
    with pytest.raises(ErroInstalacao, match="código 2"):
        passos.p_bibliotecas(ctx, lambda *a: None)


# ---------- passo 4: ferramenta compactada (FFmpeg) ----------


def _zip(arquivos: dict[str, bytes]) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in arquivos.items():
            z.writestr(n, d)
    return b.getvalue()


def test_ffmpeg_baixado_conferido_e_extraido(tmp_path):
    dados = _zip({"ffmpeg-7/bin/ffmpeg.exe": b"FF", "ffmpeg-7/bin/ffprobe.exe": b"FP",
                  "ffmpeg-7/doc/x.html": b"doc"})
    it = Item("https://exemplo.test/ff.zip", "programa/downloads/ff.zip",
              hashlib.sha256(dados).hexdigest(), len(dados), "ffmpeg",
              extrair=("bin/ffmpeg.exe", "bin/ffprobe.exe"), pasta_extracao="programa/ffmpeg")
    c = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=dados)))
    ctx = ctx_teste(tmp_path, manifesto=Manifesto(1, (), (it,)), cliente=c)
    passos.p_ffmpeg(ctx, lambda *a: None)
    dest = tmp_path / "programa" / "ffmpeg"
    assert (dest / "ffmpeg.exe").read_bytes() == b"FF" and not (dest / "x.html").exists()


def test_sem_ffmpeg_no_manifesto_usa_o_do_sistema_ou_avisa(tmp_path, monkeypatch):
    # o FFmpeg fixado no manifesto é só para Windows (M4); fora dele, o do sistema
    ctx = ctx_teste(tmp_path, manifesto=Manifesto(1, (), ()))
    monkeypatch.setattr(passos.shutil, "which", lambda n: f"/usr/bin/{n}")
    assert "sistema" in passos.p_ffmpeg(ctx, lambda *a: None)
    monkeypatch.setattr(passos.shutil, "which", lambda n: None)
    with pytest.raises(passos.Aviso, match="FFmpeg não encontrado"):
        passos.p_ffmpeg(ctx, lambda *a: None)


# ---------- passo 5: modelos ----------


def test_modelos_com_progresso(tmp_path):
    dados = b"modelo" * 1000
    it = Item("https://exemplo.test/m.bin", "modelos/m/m.bin", hashlib.sha256(dados).hexdigest(),
              len(dados), "m")
    c = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=dados)))
    prog = []
    ctx = ctx_teste(tmp_path, manifesto=Manifesto(1, (Modelo("m", "", "a/b", "f" * 40, (it,)),),
                                                  ()), cliente=c)
    assert "1 baixados" in passos.p_modelos(ctx, lambda f, d="": prog.append(f))
    assert prog[-1] == 1.0
    assert "nada a baixar" in passos.p_modelos(ctx, lambda *a: None)


# ---------- passo 7: Groq ----------


def _groq(tmp_path, monkeypatch, status=None, erro=False):
    salvos = {}
    from claudeedita import segredos

    monkeypatch.setattr(segredos, "salvar", lambda n, v: salvos.__setitem__(n, v))

    def resp(req):
        if erro:
            raise httpx.ConnectError("sem rede")
        assert req.url.path.endswith("/models")  # não gasta cota
        return httpx.Response(status)

    c = httpx.Client(transport=httpx.MockTransport(resp))
    return ctx_teste(tmp_path, chave_groq=CHAVE, cliente=c), salvos


def test_groq_sem_chave_e_pulado(tmp_path):
    with pytest.raises(passos.PularPasso):
        passos.p_groq(ctx_teste(tmp_path), lambda *a: None)


def test_groq_chave_valida_guardada(tmp_path, monkeypatch):
    ctx, salvos = _groq(tmp_path, monkeypatch, 200)
    assert "Gerenciador de Credenciais" in passos.p_groq(ctx, lambda *a: None)
    assert salvos == {"GROQ_API_KEY": CHAVE}


def test_groq_chave_recusada_nao_e_guardada(tmp_path, monkeypatch):
    ctx, salvos = _groq(tmp_path, monkeypatch, 401)
    with pytest.raises(passos.Aviso, match="recusou"):
        passos.p_groq(ctx, lambda *a: None)
    assert salvos == {}


def test_groq_sem_rede_guarda_e_avisa(tmp_path, monkeypatch):
    ctx, salvos = _groq(tmp_path, monkeypatch, erro=True)
    with pytest.raises(passos.Aviso, match="não foi possível testá-la"):
        passos.p_groq(ctx, lambda *a: None)
    assert salvos == {"GROQ_API_KEY": CHAVE}


# ---------- passos 8 e 9 ----------


def test_sem_claude_code_e_aviso(tmp_path, monkeypatch):
    monkeypatch.setattr(passos.shutil, "which", lambda _: None)
    with pytest.raises(passos.Aviso, match="Claude Code não encontrado"):
        passos.p_claude_code(ctx_teste(tmp_path), lambda *a: None)


def test_teste_final_com_falha(tmp_path):
    def rodar(cmd, env, ao_ler):
        assert cmd[-1] == "diagnostico"
        ao_ler("OK pasta")
        ao_ler("FALHA ffmpeg não encontrado")
        return 1

    with pytest.raises(ErroInstalacao, match="ffmpeg não encontrado"):
        passos.p_teste_final(ctx_teste(tmp_path, rodar=rodar), lambda *a: None)


def test_teste_final_ok(tmp_path):
    def rodar(cmd, env, ao_ler):
        ao_ler("OK Transcrição (5 s, acerto 100%): texto")
        return 0

    assert passos.p_teste_final(ctx_teste(tmp_path, rodar=rodar), lambda *a: None) == \
        "Transcrição (5 s, acerto 100%): texto"


# ---------- janela (só com tela; no Linux use xvfb-run) ----------


@pytest.mark.skipif(not os.environ.get("DISPLAY") and os.name != "nt", reason="sem tela")
def test_janela_fluxo_completo(tmp_path):
    tk = pytest.importorskip("tkinter")
    from claudeedita.instalacao import janela

    raiz = tk.Tk()
    raiz.withdraw()
    lista = [("um", lambda c, p: "feito"), ("dois", lambda c, p: (_ for _ in ()).throw(
        passos.Aviso("cuidado")))]
    j = janela.Janela(raiz, lambda pasta, chave: ctx_teste(tmp_path, chave_groq=chave), lista)
    j.var_pasta.set(str(tmp_path))
    j.var_groq.set(True)
    j._alternar_groq()
    j.ent_groq.insert(0, "segredo-da-janela-123")
    j._iniciar()
    assert j.ent_groq.winfo_exists() == 0 or j.ent_groq.get() == ""  # campo limpo
    for _ in range(50):
        raiz.update()
        if not j.instalacao or j.instalacao.falhou_em is None:
            pass
        import time

        time.sleep(0.05)
    textos = [d.cget("text") for _, _, d in j.linhas]
    assert textos == ["feito", "cuidado"]
    raiz.destroy()
