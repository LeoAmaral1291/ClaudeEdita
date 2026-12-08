"""Etapa 1B / M1: manifesto, downloads conferidos, modelos, GPU e sistema."""

import hashlib
from pathlib import Path

import httpx
import pytest

from claudeedita.instalacao import downloads, manifesto, modelos, placa_video, sistema
from claudeedita.instalacao.manifesto import Item, Manifesto, ManifestoInvalido, Modelo

# ---------- servidor simulado ----------


class Servidor:
    """Serve arquivos com suporte a Range; pode cair no meio ou adulterar."""

    def __init__(self, arquivos: dict[str, bytes]):
        self.arquivos = arquivos
        self.cair_depois: dict[str, int] = {}  # url -> nº de bytes antes de cair (uma vez)
        self.adulterar: dict[str, int] = {}  # url -> quantas vezes servir adulterado
        self.ignorar_range = False
        self.pedidos: list[tuple[str, str | None]] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        rng = req.headers.get("Range")
        self.pedidos.append((url, rng))
        dados = self.arquivos.get(url)
        if dados is None:
            return httpx.Response(404)
        if self.adulterar.get(url, 0) > 0:
            self.adulterar[url] -= 1
            dados = b"X" + dados[1:]
        status, ini = 200, 0
        if rng and not self.ignorar_range:
            ini = int(rng.split("=")[1].split("-")[0])
            if ini >= len(dados):
                return httpx.Response(416)
            status = 206
        corpo = dados[ini:]
        if url in self.cair_depois:
            n = self.cair_depois.pop(url)

            def gerador():
                yield corpo[:n]
                raise httpx.ReadError("conexão caiu")

            return httpx.Response(status, content=gerador())
        return httpx.Response(status, content=corpo)


def item(nome: str, dados: bytes, sha: str | None = None) -> Item:
    return Item(url=f"https://exemplo.test/{nome}", destino=f"modelos/m/{nome}",
                sha256=sha or hashlib.sha256(dados).hexdigest(), tamanho=len(dados), grupo="m")


def cliente(srv: Servidor) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(srv))


DADOS = bytes(range(256)) * 5000  # 1,28 MB (mais de um bloco)
sem_espera = {"esperar": lambda s: None}

# ---------- downloads ----------


def test_baixa_e_confere(tmp_path):
    it = item("a.bin", DADOS)
    srv = Servidor({it.url: DADOS})
    assert downloads.baixar(it, tmp_path, cliente(srv), **sem_espera) == "baixado"
    assert (tmp_path / it.destino).read_bytes() == DADOS
    assert not (tmp_path / (it.destino + ".parcial")).exists()


def test_nao_baixa_de_novo(tmp_path):
    it = item("a.bin", DADOS)
    srv = Servidor({it.url: DADOS})
    downloads.baixar(it, tmp_path, cliente(srv), **sem_espera)
    srv.pedidos.clear()
    assert downloads.baixar(it, tmp_path, cliente(srv), **sem_espera) == "ja_instalado"
    assert srv.pedidos == []


def test_retoma_apos_queda(tmp_path):
    it = item("a.bin", DADOS)
    srv = Servidor({it.url: DADOS})
    srv.cair_depois[it.url] = 300_000
    assert downloads.baixar(it, tmp_path, cliente(srv), **sem_espera) == "baixado"
    assert (tmp_path / it.destino).read_bytes() == DADOS
    # a 2ª requisição pediu só o resto
    assert srv.pedidos[-1][1] is not None and srv.pedidos[-1][1].startswith("bytes=")


def test_servidor_que_ignora_range_recomeca_do_zero(tmp_path):
    it = item("a.bin", DADOS)
    srv = Servidor({it.url: DADOS})
    srv.cair_depois[it.url] = 300_000
    srv.ignorar_range = True
    assert downloads.baixar(it, tmp_path, cliente(srv), **sem_espera) == "baixado"
    assert (tmp_path / it.destino).read_bytes() == DADOS


def test_adulterado_uma_vez_e_baixado_de_novo(tmp_path):
    it = item("a.bin", DADOS)
    srv = Servidor({it.url: DADOS})
    srv.adulterar[it.url] = 1
    assert downloads.baixar(it, tmp_path, cliente(srv), **sem_espera) == "baixado"
    assert (tmp_path / it.destino).read_bytes() == DADOS


def test_adulterado_sempre_e_rejeitado_e_nunca_usado(tmp_path):
    it = item("a.bin", DADOS)
    srv = Servidor({it.url: DADOS})
    srv.adulterar[it.url] = 99
    with pytest.raises(downloads.ArquivoNaoConfere):
        downloads.baixar(it, tmp_path, cliente(srv), **sem_espera)
    assert not (tmp_path / it.destino).exists()
    assert not (tmp_path / (it.destino + ".parcial")).exists()


def test_hash_errado_no_manifesto_nunca_e_aceito(tmp_path):
    """O hash vem do manifesto: um arquivo que não bate com ele é recusado."""
    it = item("a.bin", DADOS, sha="0" * 64)
    srv = Servidor({it.url: DADOS})
    with pytest.raises(downloads.ArquivoNaoConfere):
        downloads.baixar(it, tmp_path, cliente(srv), **sem_espera)
    assert not (tmp_path / it.destino).exists()


def test_arquivo_instalado_corrompido_e_detectado(tmp_path):
    it = item("a.bin", DADOS)
    srv = Servidor({it.url: DADOS})
    downloads.baixar(it, tmp_path, cliente(srv), **sem_espera)
    destino = tmp_path / it.destino
    destino.write_bytes(b"Y" + DADOS[1:])  # mudou: o marcador .ok não vale mais
    assert not downloads.ja_instalado(destino, it.sha256)
    assert downloads.baixar(it, tmp_path, cliente(srv), **sem_espera) == "baixado"
    assert destino.read_bytes() == DADOS


def test_sem_rede_falha_com_mensagem(tmp_path):
    it = item("a.bin", DADOS)

    def sem_rede(req):
        raise httpx.ConnectError("sem internet")

    c = httpx.Client(transport=httpx.MockTransport(sem_rede))
    with pytest.raises(downloads.FalhaDownload, match="sem conexão"):
        downloads.baixar(it, tmp_path, c, tentativas=3, **sem_espera)


# ---------- manifesto ----------


def test_manifesto_real_e_valido():
    m = manifesto.carregar()
    nomes = {x.nome for x in m.modelos}
    assert {"faster-whisper-large-v3", "wav2vec2-portugues"} <= nomes
    assert "large-v3-turbo" not in str(m)  # só o large-v3 por padrão (decisão do usuário)
    for it in m.itens():
        assert len(it.sha256) == 64 and it.url.startswith("https://")
    for mod in m.modelos:
        assert len(mod.revisao) == 40 and f"/resolve/{mod.revisao}/" in mod.arquivos[0].url
    assert 4.3e9 < m.tamanho_total < 4.5e9


def test_manifesto_sem_hash_e_rejeitado(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[[arquivo]]\nnome="x"\nurl="https://a/b"\ndestino="d/x"\ntamanho=1\n')
    with pytest.raises(ManifestoInvalido, match="SHA-256"):
        manifesto.carregar(p)


def test_manifesto_sem_revisao_fixa_e_rejeitado(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[[modelo]]\nnome="m"\nrepositorio="a/b"\nrevisao="main"\n'
                 '[[modelo.arquivo]]\ncaminho="x"\nsha256="' + "a" * 64 + '"\ntamanho=1\n')
    with pytest.raises(ManifestoInvalido, match="revisão"):
        manifesto.carregar(p)


def test_manifesto_nao_grava_fora_da_pasta(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[[arquivo]]\nnome="x"\nurl="https://a/b"\ndestino="../../Windows/x"\n'
                 'tamanho=1\nsha256="' + "a" * 64 + '"\n')
    with pytest.raises(ManifestoInvalido, match="fora"):
        manifesto.carregar(p)


# ---------- modelos ----------


def test_instalar_modelos_com_progresso_e_sem_repetir(tmp_path):
    a, b = item("a.bin", DADOS), item("b.json", b'{"x": 1}')
    man = Manifesto(1, (Modelo("m", "", "r/r", "f" * 40, (a, b)),), ())
    srv = Servidor({a.url: DADOS, b.url: b'{"x": 1}'})
    vistos = []
    res = modelos.instalar(man, tmp_path, cliente(srv), progresso=lambda *x: vistos.append(x),
                           **sem_espera)
    assert [r.estado for r in res] == ["baixado", "baixado"]
    assert vistos[-1][3] == vistos[-1][4] == man.tamanho_total
    assert modelos.faltando(man, tmp_path) == []
    assert modelos.bytes_presentes(man, tmp_path) == man.tamanho_total
    res = modelos.instalar(man, tmp_path, cliente(srv), **sem_espera)
    assert {r.estado for r in res} == {"ja_instalado"}


# ---------- placa de vídeo ----------

RTX2060 = "NVIDIA GeForce RTX 2060, 566.36, 6144, 7.5\n"


def test_rtx2060_compativel():
    placas = placa_video.interpretar(RTX2060)
    assert placas[0].capacidade == (7, 5) and placas[0].vram_mb == 6144
    d = placa_video.decidir(placas, "win32")
    assert (d.variante, d.dispositivo, d.precisao) == ("cu126", "cuda", "float16")


def test_sem_nvidia_usa_cpu():
    d = placa_video.decidir([], "win32")
    assert d.variante == "cpu" and d.precisao == "int8"


def test_driver_antigo_usa_cpu_e_avisa():
    d = placa_video.decidir(placa_video.interpretar("NVIDIA GeForce RTX 2060, 472.12, 6144, 7.5"),
                            "win32")
    assert d.variante == "cpu" and "nvidia.com" in d.aviso


def test_driver_sem_compute_cap_usa_tabela_de_nomes():
    placas = placa_video.interpretar("NVIDIA GeForce RTX 2060, 531.18, 6144")
    assert placas[0].capacidade == (7, 5)
    assert placa_video.decidir(placas, "win32").variante == "cu126"


def test_placa_antiga_ou_pouca_memoria_usa_cpu():
    assert placa_video.decidir(placa_video.interpretar("GeForce GTX 1060, 560.1, 6144, 6.1"),
                               "win32").variante == "cpu"
    assert placa_video.decidir(placa_video.interpretar("GeForce GTX 1650, 560.1, 4096, 7.5"),
                               "win32").variante == "cpu"


def test_sem_nvidia_smi_nao_quebra(monkeypatch):
    monkeypatch.setattr(placa_video.shutil, "which", lambda _: None)
    assert placa_video.detectar() == []


# ---------- sistema ----------


def test_verificacao_do_sistema(tmp_path):
    destino = tmp_path / "Instalação Teste" / "ClaudeEdita"  # acentos e espaço
    r = sistema.verificar(destino, "cpu")
    nomes = {v.nome: v for v in r.itens}
    assert nomes["Permissão de gravação"].ok
    assert "Espaço em disco" in nomes
    assert "acentos" in nomes["Caminho"].detalhe


def test_sem_espaco_bloqueia(tmp_path, monkeypatch):
    from collections import namedtuple

    U = namedtuple("U", "total used free")
    monkeypatch.setattr(sistema.shutil, "disk_usage", lambda p: U(100, 99, 1024**3))
    r = sistema.verificar(tmp_path, "cu126")
    assert not r.pode_instalar


def test_reinstalacao_desconta_o_que_ja_existe(tmp_path, monkeypatch):
    from collections import namedtuple

    U = namedtuple("U", "total used free")
    monkeypatch.setattr(sistema.shutil, "disk_usage", lambda p: U(100, 99, 10 * 1024**3))
    assert not sistema.verificar(tmp_path, "cu126").pode_instalar
    assert sistema.verificar(tmp_path, "cu126", espaco_ja_usado=12 * 1024**3).pode_instalar
