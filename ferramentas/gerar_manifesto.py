"""Gera src/claudeedita/instalacao/componentes.toml (ferramenta do desenvolvedor).

As impressões digitais SHA-256 vêm de uma REVISÃO FIXA de cada fonte:
- Modelos do Hugging Face: revisão = commit imutável; o SHA-256 dos arquivos
  grandes é o publicado pelo próprio Hugging Face (metadado LFS). Arquivos
  pequenos de texto (config.json etc.) são baixados dessa revisão e medidos.
  (O YuNet, detector de rosto da OpenCV, vem do repositório oficial da OpenCV
  no Hugging Face, também numa revisão fixa.)
- Tokenizador NLTK: arquivo de um commit fixo do repositório oficial.
- FFmpeg (só Windows): compilação "essentials" da gyan.dev, a fonte para Windows
  indicada em ffmpeg.org/download.html, numa versão fixa. O SHA-256 é o
  PUBLICADO pela gyan.dev (arquivo .sha256 da versão) e confere com o que o
  GitHub mostra do mesmo arquivo no espelho oficial dela (GyanD/codexffmpeg).
  Duas fontes independentes; o CI do Windows (.github/workflows/windows.yml)
  baixa o arquivo e confere as duas de novo a cada execução.

O arquivo gerado é revisado e versionado no Git; o instalador só confia nele.
Uso: python ferramentas/gerar_manifesto.py
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parents[1]
SAIDA = RAIZ / "src" / "claudeedita" / "instalacao" / "componentes.toml"

MODELOS = [
    # nome, repositório, revisão (commit), arquivos necessários, descrição
    ("faster-whisper-large-v3", "Systran/faster-whisper-large-v3",
     "edaa852ec7e145841d8ffdb056a99866b5f0a478",
     ["config.json", "model.bin", "preprocessor_config.json", "tokenizer.json",
      "vocabulary.json"],
     "Motor local principal (faster-whisper large-v3)"),
    ("wav2vec2-portugues", "jonatasgrosman/wav2vec2-large-xlsr-53-portuguese",
     "634ac655299bcdc46c83bc01da9bab52d2987e4f",
     ["config.json", "preprocessor_config.json", "pytorch_model.bin",
      "special_tokens_map.json", "vocab.json"],
     "Alinhador de palavras em português (wav2vec2)"),
    ("yunet-rosto", "opencv/face_detection_yunet",
     "3cc26e7f1014a5ee5d74a42acee58bafc9d0a310",
     ["face_detection_yunet_2023mar.onnx"],
     "Detector de rosto para o enquadramento 9:16 (YuNet, OpenCV, licença MIT)"),
]

NLTK_COMMIT = "550b6625bcef1f2abff2ff770a5a0d272c9c6b2a"
NLTK_URL = (f"https://raw.githubusercontent.com/nltk/nltk_data/{NLTK_COMMIT}"
            "/packages/tokenizers/punkt_tab.zip")


def sha256_url(c: httpx.Client, url: str) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with c.stream("GET", url) as r:
        r.raise_for_status()
        for bloco in r.iter_bytes(1 << 20):
            h.update(bloco)
            n += len(bloco)
    return h.hexdigest(), n


FFMPEG = {
    "versao": "9.1",
    "url": "https://github.com/GyanD/codexffmpeg/releases/download/9.1/"
           "ffmpeg-9.1-essentials_build.zip",
    "sha256": "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd",
    "tamanho": 119467219,
    "origem_hash": "publicado: gyan.dev/ffmpeg/builds/packages/"
                   "ffmpeg-9.1-essentials_build.zip.sha256 = digest do GitHub",
}


def linhas_ffmpeg() -> list[str]:
    f = FFMPEG
    return ["[[arquivo]]", 'nome = "ffmpeg"', 'plataforma = "win32"',
            f'descricao = "FFmpeg {f["versao"]} essentials (gyan.dev, link oficial do ffmpeg.org)"',
            f'url = "{f["url"]}"', f'sha256 = "{f["sha256"]}"', f'tamanho = {f["tamanho"]}',
            f'origem_hash = "{f["origem_hash"]}"',
            f'destino = "programa/downloads/ffmpeg-{f["versao"]}-essentials_build.zip"',
            'extrair = ["bin/ffmpeg.exe", "bin/ffprobe.exe"]',
            'pasta_extracao = "programa/ffmpeg"', ""]


def main() -> None:
    c = httpx.Client(timeout=120, follow_redirects=True)
    linhas = [
        "# GERADO por ferramentas/gerar_manifesto.py — não edite à mão.",
        "# Impressões digitais SHA-256 de revisões FIXAS das fontes oficiais.",
        "versao_manifesto = 1", "",
    ]
    for nome, repo, rev, arquivos, desc in MODELOS:
        info = c.get(f"https://huggingface.co/api/models/{repo}/revision/{rev}",
                     params={"blobs": "true"}).json()
        assert info["sha"] == rev, f"revisão inesperada em {repo}"
        meta = {s["rfilename"]: s for s in info["siblings"]}
        linhas += ["[[modelo]]", f'nome = "{nome}"', f'descricao = "{desc}"',
                   f'repositorio = "{repo}"', f'revisao = "{rev}"', ""]
        for arq in arquivos:
            s = meta[arq]
            url = f"https://huggingface.co/{repo}/resolve/{rev}/{arq}"
            if s.get("lfs"):  # SHA-256 publicado pelo Hugging Face
                sha, tam, origem = s["lfs"]["sha256"], s["lfs"]["size"], "lfs"
            else:  # arquivo pequeno: medido nesta revisão fixa
                sha, tam = sha256_url(c, url)
                origem = "medido"
            linhas += ["[[modelo.arquivo]]", f'caminho = "{arq}"', f'sha256 = "{sha}"',
                       f"tamanho = {tam}", f'origem_hash = "{origem}"', ""]
        print(f"ok {nome}")
    sha, tam = sha256_url(c, NLTK_URL)
    linhas += ["[[arquivo]]", 'nome = "nltk-punkt-tab"',
               'descricao = "Tokenizador de frases (NLTK punkt_tab)"',
               f'url = "{NLTK_URL}"', f'sha256 = "{sha}"', f"tamanho = {tam}",
               'destino = "dados/nltk/tokenizers/punkt_tab.zip"', ""]
    linhas += linhas_ffmpeg()
    SAIDA.write_text("\n".join(linhas), encoding="utf-8")
    print(f"gravado {SAIDA}")


if __name__ == "__main__":
    main()
