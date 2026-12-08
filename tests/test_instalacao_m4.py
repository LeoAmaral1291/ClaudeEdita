"""Etapa 1B / M4: versões com troca atômica, atualização com recuperação, reversão,
desinstalação que preserva projetos/vídeos/credenciais, FFmpeg fixado e pacote."""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
import tomllib
import zipfile
from pathlib import Path

import httpx
import pytest

from claudeedita.instalacao import (atualizacao, desinstalacao, manifesto, passos,
                                    versoes)
from claudeedita.instalacao.atualizacao import ErroAtualizacao

RAIZ = Path(__file__).resolve().parents[1]


# ---------- utilidades ----------


def versao_pronta(inst: Path, v: str, completa: bool = True) -> Path:
    p = versoes.pasta_versoes(inst) / v
    p.mkdir(parents=True, exist_ok=True)
    (p / "pyproject.toml").write_text(f'[project]\nname = "claudeedita"\nversion = "{v}"\n')
    if completa:
        versoes.marcar_completa(p)
    return p


def instalacao_com(tmp_path: Path, v: str = "0.1.0") -> Path:
    inst = tmp_path / "Edição Teste"  # acento e espaço de propósito
    versao_pronta(inst, v)
    versoes.ativar(inst, v)
    (inst / "config.json").write_text(json.dumps({"dispositivo": "cpu"}), encoding="utf-8")
    return inst


def pacote(tmp_path: Path, v: str, extra: dict | None = None) -> Path:
    zp = tmp_path / f"claudeedita-{v}.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("pyproject.toml", f'[project]\nname = "claudeedita"\nversion = "{v}"\n')
        z.writestr("src/claudeedita/__init__.py", "")
        for nome, dados in (extra or {}).items():
            z.writestr(nome, dados)
    return zp


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class Rodar:
    """Simula o uv e o autoteste. `falhar`: 'sync' ou 'autoteste'."""

    def __init__(self, falhar: str | None = None):
        self.falhar, self.cmds = falhar, []

    def __call__(self, cmd, env):
        self.cmds.append(cmd)
        if "sync" in cmd:
            return 1 if self.falhar == "sync" else 0
        return 1 if self.falhar == "autoteste" else 0


def sem_componentes(inst, pasta):
    pass


# ---------- versões: troca atômica ----------


def test_ativar_exige_versao_completa_e_guarda_a_anterior(tmp_path):
    inst = instalacao_com(tmp_path)
    versao_pronta(inst, "0.2.0", completa=False)
    with pytest.raises(versoes.ErroVersao):
        versoes.ativar(inst, "0.2.0")
    assert versoes.atual(inst) == "0.1.0"
    versoes.marcar_completa(versoes.pasta_versoes(inst) / "0.2.0")
    versoes.ativar(inst, "0.2.0")
    assert (versoes.atual(inst), versoes.anterior(inst)) == ("0.2.0", "0.1.0")


def test_versao_incompleta_nunca_e_usada(tmp_path):
    inst = instalacao_com(tmp_path)
    versao_pronta(inst, "0.2.0")
    versoes.ativar(inst, "0.2.0")
    versoes.desmarcar(versoes.pasta_versoes(inst) / "0.2.0")  # ex.: reparo interrompido
    assert versoes.em_uso(inst) == "0.1.0"  # o lançador cai na anterior


def test_queda_de_energia_na_gravacao_mantem_o_arquivo_antigo(tmp_path, monkeypatch):
    inst = instalacao_com(tmp_path)
    versao_pronta(inst, "0.2.0")

    def cai(*a):
        raise OSError("energia caiu")

    monkeypatch.setattr(versoes.os, "replace", cai)
    with pytest.raises(OSError):
        versoes.ativar(inst, "0.2.0")
    monkeypatch.undo()
    assert versoes.em_uso(inst) == "0.1.0"
    assert (versoes.pasta_programa(inst) / "atual.txt").read_text() == "0.1.0"


def test_reverter_troca_atual_e_anterior_e_pode_desfazer(tmp_path):
    inst = instalacao_com(tmp_path)
    versao_pronta(inst, "0.2.0")
    versoes.ativar(inst, "0.2.0")
    assert versoes.reverter(inst) == "0.1.0"
    assert (versoes.atual(inst), versoes.anterior(inst)) == ("0.1.0", "0.2.0")
    assert versoes.reverter(inst) == "0.2.0"


def test_reverter_sem_anterior_completa_nao_muda_nada(tmp_path):
    inst = instalacao_com(tmp_path)
    with pytest.raises(versoes.ErroVersao):
        versoes.reverter(inst)
    assert versoes.atual(inst) == "0.1.0"


def test_limpar_apaga_sobras_e_versoes_velhas_mas_nunca_atual_e_anterior(tmp_path):
    inst = instalacao_com(tmp_path)
    for v in ("0.2.0", "0.3.0"):
        versao_pronta(inst, v)
        versoes.ativar(inst, v)
    versao_pronta(inst, "0.4.0", completa=False)  # atualização interrompida
    assert sorted(versoes.limpar(inst)) == ["0.1.0", "0.4.0"]
    assert [n for n, _ in versoes.listar(inst)] == ["0.2.0", "0.3.0"]


def test_nome_de_versao_malicioso_e_recusado(tmp_path):
    with pytest.raises(versoes.ErroVersao):
        versoes.pasta_da_versao(tmp_path, "../../Windows")
    (tmp_path / "programa").mkdir()
    (tmp_path / "programa" / "atual.txt").write_text("..\\..\\x")
    assert versoes.atual(tmp_path) is None


# ---------- atualização: sucesso, falhas e interrupções ----------


def test_atualizacao_completa_troca_e_guarda_config(tmp_path):
    inst = instalacao_com(tmp_path)
    zp = pacote(tmp_path, "0.2.0")
    rodar = Rodar()
    v = atualizacao.instalar_pacote(inst, zp, sha_esperado=sha(zp), rodar=rodar,
                                    componentes=sem_componentes, avisar=lambda m: None)
    assert v == "0.2.0" and versoes.em_uso(inst) == "0.2.0"
    assert versoes.anterior(inst) == "0.1.0"
    assert any("sync" in c and "--locked" in c and "cpu" in c for c in rodar.cmds)
    assert any("diagnostico" in c for c in rodar.cmds)  # autoteste da versão NOVA
    assert list((inst / "config-backups").glob("config-*-antes-de-0.2.0.json"))
    assert json.loads((inst / "config.json").read_text())["variante"] == "cpu"
    assert not (versoes.pasta_programa(inst) / "atualizacao.trava").exists()


@pytest.mark.parametrize("ponto", ["extrair", "bibliotecas", "componentes", "autoteste",
                                   "marcar"])
def test_falha_em_qualquer_etapa_mantem_a_versao_de_antes(tmp_path, monkeypatch, ponto):
    inst = instalacao_com(tmp_path)
    zp = pacote(tmp_path, "0.2.0")
    monkeypatch.setenv("CLAUDEEDITA_FALHAR_EM", ponto)
    with pytest.raises(ErroAtualizacao, match="continua na versão 0.1.0"):
        atualizacao.instalar_pacote(inst, zp, rodar=Rodar(), componentes=sem_componentes,
                                    avisar=lambda m: None)
    assert versoes.em_uso(inst) == "0.1.0" and versoes.atual(inst) == "0.1.0"
    assert not (versoes.pasta_versoes(inst) / "0.2.0").exists()
    assert not (versoes.pasta_programa(inst) / "atualizacao.trava").exists()


@pytest.mark.parametrize("falha", ["sync", "autoteste"])
def test_bibliotecas_ou_autoteste_reprovados_nao_trocam(tmp_path, falha):
    inst = instalacao_com(tmp_path)
    zp = pacote(tmp_path, "0.2.0")
    with pytest.raises(ErroAtualizacao):
        atualizacao.instalar_pacote(inst, zp, rodar=Rodar(falha), componentes=sem_componentes,
                                    avisar=lambda m: None)
    assert versoes.em_uso(inst) == "0.1.0"
    assert [n for n, _ in versoes.listar(inst)] == ["0.1.0"]


def test_ctrl_c_no_meio_limpa_a_pasta_nova(tmp_path):
    inst = instalacao_com(tmp_path)
    zp = pacote(tmp_path, "0.2.0")

    def interrompe(inst, pasta):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        atualizacao.instalar_pacote(inst, zp, rodar=Rodar(), componentes=interrompe,
                                    avisar=lambda m: None)
    assert versoes.em_uso(inst) == "0.1.0"
    assert not (versoes.pasta_versoes(inst) / "0.2.0").exists()


def test_processo_morto_no_meio_e_recuperado_na_proxima(tmp_path):
    """Simula o computador desligado no meio: pasta nova sem marca + trava velha."""
    inst = instalacao_com(tmp_path)
    sobra = versao_pronta(inst, "0.2.0", completa=False)
    (sobra / "lixo.bin").write_bytes(b"pela metade")
    trava = versoes.pasta_programa(inst) / "atualizacao.trava"
    trava.write_text(str(_pid_morto()))  # o processo dono da trava morreu
    assert versoes.em_uso(inst) == "0.1.0"  # enquanto isso, o editor funciona
    zp = pacote(tmp_path, "0.2.0")
    atualizacao.instalar_pacote(inst, zp, rodar=Rodar(), componentes=sem_componentes,
                                avisar=lambda m: None)
    assert versoes.em_uso(inst) == "0.2.0"
    assert not (versoes.pasta_versoes(inst) / "0.2.0" / "lixo.bin").exists()


def _pid_morto() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_trava_muito_antiga_e_liberada_mesmo_com_pid_vivo(tmp_path):
    inst = instalacao_com(tmp_path)
    trava = versoes.pasta_programa(inst) / "atualizacao.trava"
    trava.write_text(str(os.getpid()))
    velho = time.time() - atualizacao.TRAVA_VENCIDA_S - 60
    os.utime(trava, (velho, velho))
    atualizacao.instalar_pacote(inst, pacote(tmp_path, "0.2.0"), rodar=Rodar(),
                                componentes=sem_componentes, avisar=lambda m: None)
    assert versoes.em_uso(inst) == "0.2.0"


def test_duas_atualizacoes_ao_mesmo_tempo_sao_recusadas(tmp_path):
    inst = instalacao_com(tmp_path)
    (versoes.pasta_programa(inst) / "atualizacao.trava").write_text(str(os.getpid()))
    with pytest.raises(ErroAtualizacao, match="em andamento"):
        atualizacao.instalar_pacote(inst, pacote(tmp_path, "0.2.0"), rodar=Rodar(),
                                    componentes=sem_componentes, avisar=lambda m: None)
    assert versoes.em_uso(inst) == "0.1.0"


def test_pacote_adulterado_e_recusado_sem_mexer_em_nada(tmp_path):
    inst = instalacao_com(tmp_path)
    zp = pacote(tmp_path, "0.2.0")
    with pytest.raises(ErroAtualizacao, match="não confere"):
        atualizacao.instalar_pacote(inst, zp, sha_esperado="0" * 64, rodar=Rodar(),
                                    componentes=sem_componentes, avisar=lambda m: None)
    assert [n for n, _ in versoes.listar(inst)] == ["0.1.0"]


def test_zip_com_caminho_perigoso_e_recusado(tmp_path):
    inst = instalacao_com(tmp_path)
    zp = pacote(tmp_path, "0.2.0", {"../../fora.txt": "x"})
    with pytest.raises(ErroAtualizacao, match="perigoso"):
        atualizacao.instalar_pacote(inst, zp, rodar=Rodar(), componentes=sem_componentes,
                                    avisar=lambda m: None)
    assert not (tmp_path / "fora.txt").exists() and versoes.em_uso(inst) == "0.1.0"


def test_pacote_local_exige_sha256sums(tmp_path):
    inst = instalacao_com(tmp_path)
    zp = pacote(tmp_path, "0.2.0")
    with pytest.raises(ErroAtualizacao, match="SHA256SUMS"):
        atualizacao.atualizar(inst, zp)
    (tmp_path / "SHA256SUMS").write_text(f"{'1' * 64}  {zp.name}\n")
    with pytest.raises(ErroAtualizacao, match="não confere"):
        atualizacao.atualizar(inst, zp)
    assert versoes.em_uso(inst) == "0.1.0"


def test_reverter_depois_de_atualizar_e_reativar_sem_reinstalar(tmp_path):
    inst = instalacao_com(tmp_path)
    zp = pacote(tmp_path, "0.2.0")
    atualizacao.instalar_pacote(inst, zp, rodar=Rodar(), componentes=sem_componentes,
                                avisar=lambda m: None)
    assert versoes.reverter(inst) == "0.1.0"
    rodar = Rodar()
    atualizacao.instalar_pacote(inst, zp, rodar=rodar, componentes=sem_componentes,
                                avisar=lambda m: None)
    assert versoes.em_uso(inst) == "0.2.0" and rodar.cmds == []  # só reativou


def _github(ativos, somas, status=200):
    def resp(r):
        url = str(r.url)
        if url == atualizacao.API_ULTIMA:
            return httpx.Response(status, json={"tag_name": "v0.2.0", "assets": ativos})
        if url.endswith("SHA256SUMS"):
            return httpx.Response(200, text=somas)
        return httpx.Response(200, content=ZIP_BYTES[0])
    return httpx.Client(transport=httpx.MockTransport(resp))


ZIP_BYTES = [b""]


def test_baixar_ultima_confere_sha256sums_e_digest_do_github(tmp_path):
    inst = instalacao_com(tmp_path)
    zp = pacote(tmp_path, "0.2.0")
    ZIP_BYTES[0] = zp.read_bytes()
    h = sha(zp)
    ativos = [{"name": zp.name, "size": zp.stat().st_size, "digest": f"sha256:{h}",
               "browser_download_url": f"https://exemplo.invalid/{zp.name}"},
              {"name": "SHA256SUMS", "size": 90,
               "browser_download_url": "https://exemplo.invalid/SHA256SUMS"}]
    v, arq = atualizacao.baixar_ultima(inst, _github(ativos, f"{h}  {zp.name}\n"))
    assert v == "0.2.0" and sha(arq) == h
    ativos[0]["digest"] = "sha256:" + "f" * 64  # fontes discordam
    with pytest.raises(ErroAtualizacao, match="discordam"):
        atualizacao.baixar_ultima(inst, _github(ativos, f"{h}  {zp.name}\n"))
    with pytest.raises(ErroAtualizacao, match="Ainda não há"):
        atualizacao.baixar_ultima(inst, _github([], "", status=404))


def test_mesma_versao_nao_faz_nada(tmp_path):
    inst = instalacao_com(tmp_path)
    rodar = Rodar()
    atualizacao.instalar_pacote(inst, pacote(tmp_path, "0.1.0"), rodar=rodar,
                                componentes=sem_componentes, avisar=lambda m: None)
    assert rodar.cmds == [] and versoes.em_uso(inst) == "0.1.0"


# ---------- desinstalação ----------


def instalacao_cheia(tmp_path: Path) -> Path:
    inst = instalacao_com(tmp_path)
    for d in ("dados/hf", "registros", "config-backups", "modelos/faster-whisper-large-v3",
              "Projetos/Meu vídeo_20260101"):
        (inst / d).mkdir(parents=True, exist_ok=True)
    (inst / "modelos/faster-whisper-large-v3/model.bin").write_bytes(b"m")
    (inst / "Projetos/Meu vídeo_20260101/original.mp4").write_bytes(b"video")
    (inst / "Projetos/Meu vídeo_20260101/projeto.json").write_text("{}")
    (inst / "registros/instalacao.log").write_text("log")
    return inst


def test_desinstalar_preserva_projetos_videos_modelos_e_chave(tmp_path):
    inst = instalacao_cheia(tmp_path)
    apagadas = []
    res = desinstalacao.executar(inst, apagar_chave=apagadas.append)
    assert (inst / "Projetos/Meu vídeo_20260101/original.mp4").read_bytes() == b"video"
    assert (inst / "modelos/faster-whisper-large-v3/model.bin").exists()
    assert not (inst / "dados").exists() and not (inst / "config.json").exists()
    assert not (inst / "registros").exists()
    assert apagadas == [] and not res.chave_apagada
    assert (inst / "programa").exists()  # quem apaga é o desinstalador do Windows


def test_desinstalar_com_opcoes_apaga_modelos_e_chave_mas_nunca_projetos(tmp_path):
    inst = instalacao_cheia(tmp_path)
    apagadas = []
    res = desinstalacao.executar(inst, remover_modelos=True, remover_chave=True,
                                 incluir_programa=True, apagar_chave=apagadas.append)
    assert apagadas == ["GROQ_API_KEY"] and res.chave_apagada
    assert not (inst / "modelos").exists() and not (inst / "programa").exists()
    assert (inst / "Projetos/Meu vídeo_20260101/original.mp4").exists()


def test_video_esquecido_em_pasta_do_programa_nao_e_apagado(tmp_path):
    inst = instalacao_cheia(tmp_path)
    (inst / "dados" / "gravacao.MOV").write_bytes(b"v")
    res = desinstalacao.executar(inst, apagar_chave=lambda n: None)
    assert (inst / "dados" / "gravacao.MOV").exists()
    assert any("gravacao.MOV" in m for m in res.mantidos)


@pytest.mark.skipif(sys.platform == "win32", reason="symlink exige permissão no Windows")
def test_atalho_para_fora_apaga_so_o_atalho(tmp_path):
    inst = instalacao_cheia(tmp_path)
    fora = tmp_path / "Documentos importantes"
    fora.mkdir()
    (fora / "contrato.pdf").write_text("x")
    import shutil
    shutil.rmtree(inst / "dados")
    (inst / "dados").symlink_to(fora, target_is_directory=True)
    desinstalacao.executar(inst, apagar_chave=lambda n: None)
    assert (fora / "contrato.pdf").exists() and not (inst / "dados").exists()


def test_desinstalar_recusa_pasta_que_nao_e_instalacao(tmp_path):
    (tmp_path / "Documentos").mkdir()
    (tmp_path / "Documentos" / "dados").mkdir()
    with pytest.raises(desinstalacao.ErroDesinstalacao):
        desinstalacao.executar(tmp_path / "Documentos")
    assert (tmp_path / "Documentos" / "dados").exists()


def test_lista_de_desinstalacao_nunca_inclui_projetos():
    assert not {n.lower() for n in desinstalacao.ITENS} & desinstalacao.NUNCA


# ---------- fim da instalação: marca e ativa ----------


def test_concluir_marca_e_ativa_a_versao_instalada(tmp_path):
    inst = tmp_path / "ClaudeEdita"
    pv = versao_pronta(inst, "0.1.0", completa=False)
    ctx = passos.Contexto(pasta=inst, pasta_versao=pv, uv=Path("uv"), variante="cpu")
    passos.concluir(ctx)
    assert versoes.em_uso(inst) == "0.1.0"
    assert json.loads((inst / "config.json").read_text())["variante"] == "cpu"


def test_concluir_no_desenvolvimento_nao_cria_versoes(tmp_path):
    ctx = passos.Contexto(pasta=tmp_path, pasta_versao=RAIZ, uv=Path("uv"), variante="cpu")
    passos.concluir(ctx)
    assert not (tmp_path / "programa").exists()


# ---------- FFmpeg fixado e conferido ----------


def test_ffmpeg_fixado_so_no_windows_com_hash_publicado():
    win = {a.grupo: a for a in manifesto.carregar(plataforma="win32").avulsos}
    lin = {a.grupo: a for a in manifesto.carregar(plataforma="linux").avulsos}
    assert "ffmpeg" in win and "ffmpeg" not in lin
    f = win["ffmpeg"]
    spec = importlib.util.spec_from_file_location("g", RAIZ / "ferramentas/gerar_manifesto.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    assert (f.sha256, f.tamanho, f.url) == (g.FFMPEG["sha256"], g.FFMPEG["tamanho"],
                                           g.FFMPEG["url"])
    assert "/releases/download/9.1/" in f.url  # versão fixa, não "latest"
    assert f.extrair == ("bin/ffmpeg.exe", "bin/ffprobe.exe")
    assert f.pasta_extracao == "programa/ffmpeg"


# ---------- pacote reprodutível ----------


def test_empacotar_e_reprodutivel_e_troca_versao_no_lock(tmp_path):
    cmd = [sys.executable, str(RAIZ / "ferramentas/empacotar.py"), "--saida"]
    a = subprocess.run(cmd + [str(tmp_path / "a")], capture_output=True, text=True, check=True)
    b = subprocess.run(cmd + [str(tmp_path / "b")], capture_output=True, text=True, check=True)
    assert a.stdout.split()[1] == b.stdout.split()[1]  # mesmo SHA-256
    subprocess.run(cmd + [str(tmp_path / "c"), "--versao", "9.9.9"], check=True,
                   capture_output=True)
    with zipfile.ZipFile(tmp_path / "c" / "claudeedita-9.9.9.zip") as z:
        assert tomllib.loads(z.read("pyproject.toml").decode())["project"]["version"] == "9.9.9"
        assert 'name = "claudeedita"\nversion = "9.9.9"' in z.read("uv.lock").decode()
        assert not [n for n in z.namelist() if "__pycache__" in n]
    somas = atualizacao.ler_somas((tmp_path / "c" / "SHA256SUMS").read_text())
    assert somas["claudeedita-9.9.9.zip"] == sha(tmp_path / "c" / "claudeedita-9.9.9.zip")


# ---------- lançador e projetos ----------


def test_lancador_cmd_cai_na_anterior_e_nao_tem_caminho_fixo():
    cmd = (RAIZ / "instalador/claudeedita.cmd").read_bytes()
    assert b"\r\n" in cmd  # CRLF: o cmd.exe exige
    texto = cmd.decode("ascii")
    assert texto.count('\\.completa"') == 2 and "anterior.txt" in texto
    assert "%~dp0" in texto and ":\\" not in texto.replace("%CE_PROG%\\", "")


def test_projetos_ficam_na_pasta_da_instalacao(tmp_path, monkeypatch):
    from claudeedita import projeto

    monkeypatch.setenv("CLAUDEEDITA_DADOS", str(tmp_path))
    assert projeto.pasta_base() == tmp_path / "Projetos"
    monkeypatch.delenv("CLAUDEEDITA_DADOS")
    assert projeto.pasta_base() == Path.home() / "Documents" / "ClaudeEdita" / "projetos"


def test_cli_voltar_versao_e_versoes(tmp_path, monkeypatch, capsys):
    from claudeedita import cli

    inst = instalacao_com(tmp_path)
    versao_pronta(inst, "0.2.0")
    versoes.ativar(inst, "0.2.0")
    monkeypatch.setenv("CLAUDEEDITA_DADOS", str(inst))
    assert cli.main(["voltar-versao"]) == 0
    assert cli.main(["versoes"]) == 0
    out = capsys.readouterr().out
    assert "0.1.0 (em uso)" in out and "0.2.0 (anterior)" in out


# ---------- mensagem final honesta ----------


def _inst_com(tmp_path, lista):
    ctx = passos.Contexto(pasta=tmp_path, pasta_versao=tmp_path, uv=Path("uv"))
    return passos.Instalacao(ctx, lambda ev: None, lista)


def test_fim_sem_avisos_e_concluido(tmp_path):
    inst = _inst_com(tmp_path, [("A", lambda c, p: "ok")])
    assert inst.executar()
    estado, texto = inst.resumo_final()
    assert estado == passos.OK and "concluída" in texto


def test_fim_sem_claude_code_e_aviso_honesto(tmp_path, monkeypatch):
    monkeypatch.setattr(passos.shutil, "which", lambda n: None)
    inst = _inst_com(tmp_path, [("A", lambda c, p: "ok"),
                                ("Ligando ao Claude Code", passos.p_claude_code)])
    assert inst.executar()  # o editor está instalado: não é falha
    estado, texto = inst.resumo_final()
    assert estado == passos.AVISO
    assert "concluída" not in texto and "NÃO pode ser usado pelo Claude" in texto
    assert "ClaudeEdita – Instalador" in texto


def test_aviso_resolvido_ao_repetir_some_do_resumo(tmp_path):
    estado = {"vez": 0}

    def instavel(c, p):
        estado["vez"] += 1
        if estado["vez"] == 1:
            raise passos.Aviso("sem conexão agora")
        return "ok"

    inst = _inst_com(tmp_path, [("Groq", instavel)])
    inst.executar()
    assert inst.resumo_final()[0] == passos.AVISO
    inst.executar()
    assert inst.resumo_final()[0] == passos.OK
