"""Etapa 1B / M2: variantes do PyTorch, configuração, CUDA no Windows e teste da GPU."""

import tomllib
from pathlib import Path

import pytest

from claudeedita import config
from claudeedita.instalacao import ambiente, teste_gpu
from claudeedita.instalacao.teste_gpu import Medicao
from claudeedita.transcricao import cuda_windows

RAIZ = Path(__file__).resolve().parents[1]

# ---------- variantes do PyTorch ----------


def _lock():
    return tomllib.loads((RAIZ / "uv.lock").read_text())


def test_lock_tem_as_duas_variantes_para_windows_com_hash():
    rodas = {}
    for p in _lock()["package"]:
        if p["name"] == "torch":
            for w in p.get("wheels", []):
                if "cp312-cp312-win_amd64" in w["url"]:
                    rodas[p["version"]] = w
    assert "2.8.0+cu126" in rodas and "2.8.0+cpu" in rodas
    for w in rodas.values():
        assert w["hash"].startswith("sha256:") and len(w["hash"]) == 71


def test_variantes_sao_mutuamente_exclusivas():
    py = tomllib.loads((RAIZ / "pyproject.toml").read_text())
    assert [{"extra": "cpu"}, {"extra": "cu126"}] in py["tool"]["uv"]["conflicts"]
    assert not any("torch" in d for d in py["project"]["optional-dependencies"]["whisperx"])


def test_comando_sempre_indica_uma_variante(tmp_path):
    for v in ("cu126", "cpu"):
        cmd = ambiente.comando_sync(Path("uv.exe"), tmp_path, v)
        assert cmd[cmd.index("--extra", cmd.index("whisperx")) + 1] == v
        assert "--locked" in cmd
    with pytest.raises(ValueError):
        ambiente.comando_sync(Path("uv.exe"), tmp_path, "")


def test_caches_ficam_na_pasta_escolhida():
    base = Path("D:/ClaudeEdita")
    for chave, valor in ambiente.variaveis(base).items():
        if chave.endswith(("_DIR", "HOME", "DADOS")):
            assert Path(valor).is_relative_to(base), chave


# ---------- configuração: sem instalação, nada muda ----------


def test_sem_instalacao_comportamento_da_etapa_1a(monkeypatch):
    monkeypatch.delenv(config.VARIAVEL, raising=False)
    assert config.carregar() == {}
    assert config.modelo_local("large-v3") is None
    from claudeedita.transcricao.alinhamento import pasta_dados

    assert "ClaudeEdita" in str(pasta_dados())


def test_com_instalacao_usa_pasta_modelos_e_config(tmp_path, monkeypatch):
    monkeypatch.setenv(config.VARIAVEL, str(tmp_path))
    config.salvar({"dispositivo": "cpu", "ordem_auto": ["local-large"]}, tmp_path)
    m = tmp_path / "modelos" / "faster-whisper-large-v3"
    m.mkdir(parents=True)
    assert config.modelo_local("large-v3") is None  # incompleto
    (m / "config.json").write_text("{}")
    assert config.modelo_local("large-v3") == m
    (m / "model.bin.parcial").write_text("")
    assert config.modelo_local("large-v3") is None  # download pela metade
    from claudeedita.transcricao.alinhamento import _device, pasta_dados
    from claudeedita.transcricao.faster_whisper_motor import dispositivo

    assert pasta_dados() == tmp_path / "dados"
    assert dispositivo() == ("cpu", "int8")
    assert _device() == "cpu"


def test_ordem_automatica_da_configuracao(tmp_path, monkeypatch):
    import claudeedita.transcricao as tr

    monkeypatch.setenv(config.VARIAVEL, str(tmp_path))
    config.salvar({"ordem_auto": ["motor-x"]}, tmp_path)
    usados = []

    class Falso:
        def disponivel(self):
            return False, "teste"

    monkeypatch.setattr(tr, "criar", lambda nome, **kw: usados.append(nome) or Falso())
    with pytest.raises(tr.MotorIndisponivel):
        tr.transcrever(Path("x.wav"))
    assert usados == ["motor-x"]


def test_config_gravado_de_forma_atomica(tmp_path):
    config.salvar({"a": 1}, tmp_path)
    assert not list(tmp_path.glob("*.tmp"))
    assert (tmp_path / "config.json").read_text().strip().startswith("{")


# ---------- CUDA no Windows ----------


def test_cuda_windows_so_age_no_windows(monkeypatch):
    monkeypatch.setattr(cuda_windows, "_feito", False)
    monkeypatch.setattr(cuda_windows.sys, "platform", "linux")
    assert cuda_windows.preparar() is False


def test_cuda_windows_registra_pasta_do_torch(tmp_path, monkeypatch):
    lib = tmp_path / "torch" / "lib"
    lib.mkdir(parents=True)
    (lib / "cublas64_12.dll").write_bytes(b"")
    registradas = []
    monkeypatch.setattr(cuda_windows, "_feito", False)
    monkeypatch.setattr(cuda_windows.sys, "platform", "win32")
    monkeypatch.setattr(cuda_windows, "pasta_libs_torch", lambda: lib)
    monkeypatch.setattr(cuda_windows.os, "add_dll_directory", registradas.append, raising=False)
    monkeypatch.setenv("PATH", "")
    assert cuda_windows.preparar() is True
    assert registradas == [str(lib)]


# ---------- teste real da GPU: medição e critérios ----------


def test_leitura_do_nvidia_smi():
    assert teste_gpu.interpretar_amostra("37, 2150") == (37, 2150)
    assert teste_gpu.interpretar_amostra("[N/A], 10") is None
    assert teste_gpu.pids_na_gpu("1234, 3100\n999, 20\n") == {1234, 999}


def test_taxa_de_acerto():
    t = "a gente tava conversando né"
    assert teste_gpu.taxa_acerto(t, "A gente tava conversando, né?") == 1.0
    assert teste_gpu.taxa_acerto(t, "a gente estava conversando né") == pytest.approx(0.8)


def _gpu_boa(**kw) -> Medicao:
    base = dict(precisao="float16", uso_pico_pct=85, memoria_antes_mb=400,
                memoria_pico_mb=3900, processo_na_gpu=True, acerto=0.97, tempo_s=2,
                duracao_audio_s=12)
    return Medicao(**(base | kw))


def test_gpu_aprovada_quando_tudo_confere():
    m = teste_gpu.avaliar(_gpu_boa())
    assert m.aprovado and m.motivos == [] and m.fator_tempo_real == 6


@pytest.mark.parametrize("campo,valor,trecho", [
    ("processo_na_gpu", False, "não apareceu"),
    ("memoria_pico_mb", 900, "memória"),
    ("uso_pico_pct", 5, "uso da placa"),
    ("acerto", 0.5, "acerto"),
    ("erro", "CUDA out of memory", "erro"),
])
def test_gpu_reprovada_explica_o_motivo(campo, valor, trecho):
    m = teste_gpu.avaliar(_gpu_boa(**{campo: valor}))
    assert not m.aprovado and any(trecho in x for x in m.motivos)


def test_sequencia_float16_int8_cpu(tmp_path, monkeypatch):
    """float16 falha por memória -> int8_float16 aprovado -> config.json."""
    chamadas = []

    def medir_falso(audio, texto, modelo, precisao, **kw):
        chamadas.append(precisao)
        return teste_gpu.avaliar(_gpu_boa(precisao=precisao,
                                          erro="CUDA out of memory" if precisao == "float16" else ""))

    monkeypatch.setattr(teste_gpu, "medir", medir_falso)
    rel = teste_gpu.testar(tmp_path, audio=tmp_path / "a.wav", texto="x")
    assert chamadas == ["float16", "int8_float16"]
    assert rel["escolha"] == {"dispositivo": "cuda", "precisao": "int8_float16"}
    cfg = config_lido = __import__("json").loads((tmp_path / "config.json").read_text())
    assert cfg["ordem_auto"] == ["groq", "local-large"] and config_lido["lote_whisperx"] == 4
    assert list((tmp_path / "registros").glob("teste-gpu-*.json"))


def test_gpu_reprovada_vai_para_processador(tmp_path, monkeypatch):
    monkeypatch.setattr(teste_gpu, "medir", lambda *a, **k: teste_gpu.avaliar(
        _gpu_boa(processo_na_gpu=False)))
    rel = teste_gpu.testar(tmp_path, audio=tmp_path / "a.wav", texto="x")
    assert rel["escolha"] == {"dispositivo": "cpu", "precisao": "int8"}
    assert len(rel["tentativas"]) == 2 and all(t["motivos"] for t in rel["tentativas"])
