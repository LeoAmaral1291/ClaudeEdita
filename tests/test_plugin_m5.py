"""Etapa 1B / M5: plugin mínimo do Claude Code (diagnóstico e transcrição)."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from claudeedita import cli
from claudeedita.instalacao import (ambiente, atualizacao, desinstalacao, passos, plugin,
                                    versoes)
from claudeedita.transcricao.modelo import Palavra, Segmento, Transcricao

RAIZ = Path(__file__).resolve().parents[1]
CHAVE = "gsk_" + "Zz9" * 15


def inst_com_versao(tmp_path: Path, v: str = "0.1.0") -> Path:
    inst = tmp_path / "Edição do Léo"  # acento e espaço de propósito
    pv = versoes.pasta_versoes(inst) / v
    pv.mkdir(parents=True)
    (pv / "pyproject.toml").write_text(f'[project]\nname = "claudeedita"\nversion = "{v}"\n')
    versoes.marcar_completa(pv)
    versoes.ativar(inst, v)
    return inst


class Claude:
    """Simula a CLI do Claude Code e anota os comandos."""

    def __init__(self, respostas=None):
        self.cmds, self.respostas = [], respostas or {}

    def __call__(self, cmd):
        self.cmds.append(cmd[1:])
        chave = " ".join(cmd[1:3]) if cmd[2] != "marketplace" else " ".join(cmd[1:4])
        return self.respostas.get(chave, (0, "ok"))


# ---------- geração ----------


def test_plugin_gerado_na_pasta_com_os_comandos(tmp_path):
    inst = inst_com_versao(tmp_path)
    pasta = plugin.gerar(inst, "0.1.0")
    assert pasta == inst / "programa" / "plugin"
    man = json.loads((pasta / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    assert (man["name"], man["version"]) == ("claudeedita", "0.1.0")
    merc = json.loads((pasta / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    assert merc["name"] == "claudeedita-local" and merc["plugins"][0]["source"] == "./"
    assert sorted(p.stem for p in (pasta / "commands").glob("*.md")) == [
        "diagnostico", "editar", "exportar", "transcrever"]  # editar/exportar: Etapas 2–4


def test_comandos_usam_o_lancador_da_instalacao(tmp_path):
    inst = inst_com_versao(tmp_path)
    pasta = plugin.gerar(inst, "0.1.0")
    lanc = inst / "claudeedita.cmd"
    for nome in plugin.COMANDOS:
        t = (pasta / "commands" / f"{nome}.md").read_text(encoding="utf-8")
        assert t.startswith("---\ndescription: ")
        verbo = "<comando>" if nome == "editar" else nome  # editar usa vários comandos
        assert f'"{lanc.as_posix()}" {verbo}' in t  # Git Bash
        assert f'& "{lanc}" {verbo}' in t  # PowerShell
        assert "$ARGUMENTS" in t


def test_comandos_protegem_chave_e_fala_espontanea(tmp_path):
    inst = inst_com_versao(tmp_path)
    pasta = plugin.gerar(inst, "0.1.0")
    textos = {p.stem: p.read_text(encoding="utf-8") for p in (pasta / "commands").glob("*.md")}
    for t in textos.values():
        assert "Nunca peça, mostre, copie ou procure a chave da Groq" in t
        assert "não baixe modelos" in t
    tr = textos["transcrever"]
    assert "EXATAMENTE como foi transcrito" in tr and '"tava", "pra", "né"' in tr
    assert "Nunca mova, renomeie ou altere o vídeo original" in tr
    assert "Este comando só transcreve" in tr  # editar é outro comando
    ed = textos["editar"]  # regras editoriais aprovadas pelo usuário
    assert "Cortar palavras NUNCA pode mudar o sentido" in ed
    assert "PERGUNTA CENTRAL" in ed and "ANTES de escolher qualquer trecho" in ed
    assert "Mudança de" in ed and "assunto NÃO é conclusão" in ed
    assert "INTEIRO, até a última linha" in ed and "depois de um ALERTA" in ed
    assert "Estilo ENXUTO (padrão" in ed and '"estilo": "enxuto"' in ed
    assert "corte acertado" in ed and "som sem palavra" in ed  # escuta da prévia
    assert "o FORMATO" in ed and "\"formato\": \"vertical\"" in ed
    assert "ARGUMENTO ANTES DE ILUSTRAÇÃO" in ed and "mantenha a ordem lógica das ideias" in ed
    assert "MULETAS FICAM" in ed and "ENTRE DIRETO NO ASSUNTO" in ed  # regras dos pares
    assert "REAÇÃO DO ENTREVISTADOR" in ed and "QUANDO A CONCLUSÃO FECHA, O VÍDEO ACABA" in ed
    assert "abra com a frase mais forte" not in ed
    assert 'corrigir "<projeto>" --de N --ate M --texto' in ed
    assert "Não sugira a resposta como se fosse certa" in ed
    for arq in pasta.rglob("*"):
        if arq.is_file():
            assert "gsk_" not in arq.read_text(encoding="utf-8")


def test_gerar_de_novo_substitui_por_inteiro(tmp_path):
    inst = inst_com_versao(tmp_path)
    pasta = plugin.gerar(inst, "0.1.0")
    (pasta / "commands" / "velho.md").write_text("x")
    plugin.gerar(inst, "0.1.1")
    assert not (pasta / "commands" / "velho.md").exists()
    assert json.loads((pasta / ".claude-plugin/plugin.json").read_text())["version"] == "0.1.1"
    assert not pasta.with_name("plugin.novo").exists()


# ---------- registro e remoção (CLI do Claude Code simulada) ----------


def test_registrar_adiciona_e_instala(tmp_path):
    inst = inst_com_versao(tmp_path)
    c = Claude()
    res = plugin.registrar(inst, "0.1.0", "claude", rodar=c)
    assert res.ok and "/claudeedita:transcrever" in res.mensagem
    assert c.cmds[0][:3] == ["plugin", "marketplace", "add"]
    assert c.cmds[0][3] == str(inst / "programa" / "plugin")
    assert c.cmds[1][:2] == ["plugin", "install"] and "claudeedita@claudeedita-local" in c.cmds[1]


def test_registrar_de_novo_atualiza(tmp_path):
    inst = inst_com_versao(tmp_path)
    c = Claude({"plugin install": (0, '"claudeedita" is already installed (scope: user)')})
    assert plugin.registrar(inst, "0.1.1", "claude", rodar=c).ok
    assert c.cmds[-1][:2] == ["plugin", "update"]


def test_registrar_sem_claude_ou_recusado_nao_finge_sucesso(tmp_path):
    inst = inst_com_versao(tmp_path)
    assert not plugin.registrar(inst, "0.1.0", None).ok  # localizar_claude -> None
    c = Claude({"plugin marketplace add": (1, "erro"), "plugin marketplace update": (1, "x")})
    res = plugin.registrar(inst, "0.1.0", "claude", rodar=c)
    assert not res.ok and "não aceitou" in res.mensagem


def test_remover_e_idempotente_e_apaga_so_a_copia_do_nosso_plugin(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    for d in ("plugins/cache/claudeedita-local/claudeedita/0.1.0", "plugins/cache/outro/x"):
        (cfg / d).mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    assert plugin.remover("claude", rodar=Claude()).ok
    assert not (cfg / "plugins/cache/claudeedita-local").exists()
    assert (cfg / "plugins/cache/outro/x").exists()
    ja_foi = Claude({"plugin uninstall": (1, 'Plugin "claudeedita@claudeedita-local" not found'),
                     "plugin marketplace remove": (1, "Marketplace not found")})
    assert plugin.remover("claude", rodar=ja_foi).ok


# ---------- passo 8 do instalador ----------


def ctx_de(inst: Path, pasta_versao: Path) -> passos.Contexto:
    return passos.Contexto(pasta=inst, pasta_versao=pasta_versao, uv=Path("uv"))


def test_passo8_sem_claude_e_aviso(tmp_path):
    inst = inst_com_versao(tmp_path)
    with pytest.raises(passos.Aviso, match="não encontrado"):
        passos.p_claude_code(ctx_de(inst, versoes.pasta_versoes(inst) / "0.1.0"),
                             lambda *a: None)


def test_passo8_registra_no_editor_instalado(tmp_path, monkeypatch):
    inst = inst_com_versao(tmp_path)
    chamadas = []
    monkeypatch.setattr(plugin, "localizar_claude", lambda: "claude")
    monkeypatch.setattr(plugin, "registrar", lambda i, v, exe: chamadas.append((i, v)) or
                        plugin.Resultado(True, "Plugin registrado"))
    r = passos.p_claude_code(ctx_de(inst, versoes.pasta_versoes(inst) / "0.1.0"),
                             lambda *a: None)
    assert r == "Plugin registrado" and chamadas == [(inst, "0.1.0")]


def test_passo8_no_desenvolvimento_nao_mexe_no_claude_code(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin, "localizar_claude", lambda: "claude")
    monkeypatch.setattr(plugin, "registrar", lambda *a: pytest.fail("não deveria registrar"))
    r = passos.p_claude_code(ctx_de(tmp_path, RAIZ), lambda *a: None)
    assert "só é registrado no editor instalado" in r


def test_passo8_registro_recusado_vira_pendencia_honesta(tmp_path, monkeypatch):
    inst = inst_com_versao(tmp_path)
    monkeypatch.setattr(plugin, "localizar_claude", lambda: "claude")
    monkeypatch.setattr(plugin, "registrar",
                        lambda *a: plugin.Resultado(False, "O Claude Code não aceitou."))
    ins = passos.Instalacao(ctx_de(inst, versoes.pasta_versoes(inst) / "0.1.0"),
                            lambda e: None, [("Ligando ao Claude Code", passos.p_claude_code)])
    assert ins.executar()
    estado, texto = ins.resumo_final()
    assert estado == passos.AVISO and "NÃO pode ser usado pelo Claude" in texto
    assert "Instale o Claude Code" not in texto  # ele existe; só falta registrar


# ---------- atualização e desinstalação ----------


def test_falha_no_plugin_nao_desfaz_a_atualizacao(tmp_path, monkeypatch):
    inst = inst_com_versao(tmp_path)
    import zipfile
    zp = tmp_path / "claudeedita-0.2.0.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("pyproject.toml", '[project]\nname = "claudeedita"\nversion = "0.2.0"\n')
    monkeypatch.setattr(plugin, "localizar_claude", lambda: "claude")

    def quebra(*a):
        raise RuntimeError("claude travou")

    monkeypatch.setattr(plugin, "registrar", quebra)
    avisos = []
    atualizacao.instalar_pacote(inst, zp, rodar=lambda c, e: 0,
                                componentes=lambda i, p: None, avisar=avisos.append)
    assert versoes.em_uso(inst) == "0.2.0"
    assert any("plugin do Claude Code não foi atualizado" in a for a in avisos)


def test_desinstalar_tira_o_plugin_e_continua_se_falhar(tmp_path):
    inst = inst_com_versao(tmp_path)
    (inst / "dados").mkdir()
    chamado = []
    res = desinstalacao.executar(inst, apagar_chave=lambda n: None,
                                 remover_plugin=lambda: chamado.append(1) or
                                 plugin.Resultado(True, "Plugin removido do Claude Code."))
    assert chamado and res.plugin == "Plugin removido do Claude Code."

    def quebra():
        raise OSError("sem acesso")

    (inst / "dados").mkdir()
    res = desinstalacao.executar(inst, apagar_chave=lambda n: None, remover_plugin=quebra)
    assert "não removido" in res.plugin and "dados" in res.apagados


# ---------- nada fora da pasta ----------


def test_temporarios_e_caches_ficam_na_pasta(tmp_path):
    env = ambiente.ambiente_processo(tmp_path)
    for var in ("TEMP", "TMP", "TMPDIR", "XDG_CACHE_HOME", "MPLCONFIGDIR", "HF_HOME",
                "TORCH_HOME", "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "UV_PYTHON_BIN_DIR"):
        assert Path(env[var]).is_relative_to(tmp_path), var
    assert (tmp_path / "dados" / "temp").is_dir()


def test_lancador_mantem_temporarios_e_caches_na_pasta():
    t = (RAIZ / "instalador/claudeedita.cmd").read_bytes().decode("ascii")
    for var in ("TEMP", "TMP", "HF_HOME", "TORCH_HOME", "XDG_CACHE_HOME", "MPLCONFIGDIR",
                "CLAUDEEDITA_DADOS"):
        assert f'set "{var}=%CE_RAIZ%' in t, var


def test_temporarios_do_python_obedecem(tmp_path):
    env = ambiente.ambiente_processo(tmp_path)
    saida = subprocess.run([os.sys.executable, "-c", "import tempfile;print(tempfile.gettempdir())"],
                           env=env, capture_output=True, text=True, check=True).stdout.strip()
    assert Path(saida).resolve() == (tmp_path / "dados" / "temp").resolve()


# ---------- transcrição: texto fiel ----------


def test_texto_com_tempos_e_fiel_a_fala():
    fala = "a gente tava tava indo pra lá, né, é... é que"
    t = Transcricao("local:large-v3", "pt", 75.0, 3.0,
                    [Segmento("  olha", 0.0, 1.0, [Palavra("olha", 0.0, 1.0)]),
                     Segmento(fala, 61.4, 64.0)])
    txt = cli.texto_com_tempos(t)
    assert "[00:00] olha" in txt and f"[01:01] {fala}" in txt
    assert txt.startswith("Motor: local:large-v3 | duração: 75 s")


def test_cli_registrar_plugin(tmp_path, monkeypatch, capsys):
    inst = inst_com_versao(tmp_path)
    monkeypatch.setenv("CLAUDEEDITA_DADOS", str(inst))
    assert cli.main(["registrar-plugin"]) == 1  # sem Claude Code: falha honesta
    assert "FALHA Claude Code não encontrado" in capsys.readouterr().out
    monkeypatch.setattr(plugin, "localizar_claude", lambda: "claude")
    monkeypatch.setattr(plugin, "_rodar", Claude())
    monkeypatch.setattr(plugin.registrar, "__defaults__", (None, Claude()))
    assert cli.main(["registrar-plugin"]) == 0
    assert (inst / "programa/plugin/commands/transcrever.md").exists()


# ---------- integração com o Claude Code de verdade (configuração isolada) ----------


@pytest.mark.claude_real
@pytest.mark.skipif(not shutil.which("claude"), reason="Claude Code não instalado")
def test_integracao_claude_code_real(tmp_path, monkeypatch):
    casa = tmp_path / "casa"
    casa.mkdir()
    cfg = casa / ".claude"
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.setenv("USERPROFILE", str(casa))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    inst = inst_com_versao(tmp_path)
    claude = shutil.which("claude")

    def cc(*args):
        return subprocess.run([claude, *args], capture_output=True, text=True,
                              encoding="utf-8", timeout=180, stdin=subprocess.DEVNULL)

    assert plugin.registrar(inst, "0.1.0", claude).ok
    r = cc("plugin", "validate", "--strict", str(plugin.pasta_plugin(inst)))
    assert r.returncode == 0, r.stdout + r.stderr
    det = cc("plugin", "details", plugin.ID).stdout
    assert "diagnostico" in det and "transcrever" in det, det
    assert plugin.registrar(inst, "0.1.1", claude).ok  # repetir = atualizar
    assert "0.1.1" in cc("plugin", "list").stdout
    assert plugin.remover(claude).ok
    assert plugin.ID not in cc("plugin", "list").stdout
    assert not (cfg / "plugins" / "cache" / plugin.MARKETPLACE).exists()


# ---------- diagnóstico: versão e plugin ----------


def _linhas_diag(inst, monkeypatch, capsys, rodando=None):
    from claudeedita.instalacao import diagnostico
    monkeypatch.setenv("CLAUDEEDITA_DADOS", str(inst))
    monkeypatch.setattr(diagnostico, "_versao_rodando", lambda p: rodando)
    diagnostico.executar(rapido=True)
    return [l for l in capsys.readouterr().out.splitlines() if "versão" in l or "plugin" in l]


def test_diagnostico_mostra_versao_e_plugin(tmp_path, monkeypatch, capsys):
    inst = inst_com_versao(tmp_path)
    linhas = _linhas_diag(inst, monkeypatch, capsys)
    assert "OK versão em uso: 0.1.0" in linhas
    assert any(l.startswith("AVISO plugin do Claude Code ainda não registrado") for l in linhas)
    plugin.gerar(inst, "0.1.0")
    assert "OK plugin do Claude Code gerado" in _linhas_diag(inst, monkeypatch, capsys)


def test_diagnostico_no_teste_final_da_instalacao_nao_falha(tmp_path, monkeypatch, capsys):
    """O teste final roda antes de a versão ganhar a marca de completa (achado no CI)."""
    inst = tmp_path / "inst"
    (versoes.pasta_versoes(inst) / "0.1.0").mkdir(parents=True)
    linhas = _linhas_diag(inst, monkeypatch, capsys, rodando="0.1.0")
    assert "OK versão 0.1.0 em teste (ainda sem a marca de completa)" in linhas
    linhas = _linhas_diag(inst, monkeypatch, capsys, rodando=None)
    assert any(l.startswith("FALHA nenhuma versão completa") for l in linhas)


def test_versao_rodando(tmp_path):
    from claudeedita.instalacao import diagnostico
    assert diagnostico._versao_rodando(tmp_path) is None  # aqui é o modo desenvolvimento


def test_claude_code_chamado_com_temporarios_dentro_da_pasta(tmp_path, monkeypatch):
    """Achado no CI: o Claude Code criava %TEMP%\\claude no TEMP do Windows."""
    inst = inst_com_versao(tmp_path)
    envs = []

    def run(cmd, **kw):
        envs.append(kw.get("env"))
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(plugin.subprocess, "run", run)
    assert plugin.registrar(inst, "0.1.0", "claude").ok
    temp = str(inst / "dados" / "temp")
    assert envs and all(e and e["TEMP"] == e["TMP"] == temp for e in envs)


def test_preparar_mantem_temporarios_do_uv_na_pasta():
    t = (RAIZ / "instalador/preparar.cmd").read_bytes().decode("ascii")
    assert t.index('set "TEMP=%CE_RAIZ%\\dados\\temp"') < t.index("uv.exe\" python install")


def test_desinstalador_tira_a_pasta_temp_vazia_que_o_processo_deixou():
    """Achado no CI: dados\\temp (TEMP do próprio processo) ficava vazia na pasta."""
    t = (RAIZ / "instalador/claudeedita.nsi").read_text(encoding="utf-8")
    fim = t.index('desinstalar$OPCOES')
    assert t.index('RMDir "$INSTDIR\\dados\\temp" ; só se estiver vazia') > fim
    assert 'RMDir /r "$INSTDIR\\dados' not in t  # nunca recursivo fora da lista fixa
