"""Confere, no CI, as impressões digitais fixadas contra as fontes OFICIAIS.

FFmpeg (componentes.toml): baixa o arquivo fixado e exige que o SHA-256 medido
seja igual a (1) o do manifesto, (2) o publicado pela gyan.dev para essa versão e
(3) o que o GitHub mostra do mesmo arquivo no espelho oficial (GyanD/codexffmpeg).
uv (variáveis UV_VERSAO/UV_SHA256 do workflow): igual ao .sha256 oficial da Astral
e ao digest do GitHub.

Uso: GH_TOKEN=... python ferramentas/conferir_fontes.py
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def baixar(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ci"}),
                                timeout=600) as r:
        return r.read()


def digest_github(repo: str, tag: str, nome: str) -> str:
    rel = json.loads(subprocess.run(["gh", "api", f"repos/{repo}/releases/tags/{tag}"],
                                    capture_output=True, text=True, check=True).stdout)
    ativo = next(a for a in rel["assets"] if a["name"] == nome)
    return (ativo.get("digest") or "").removeprefix("sha256:")


def conferir(nome: str, valores: dict[str, str]) -> bool:
    ok = len(set(valores.values())) == 1 and all(valores.values())
    print(f"{'OK' if ok else 'FALHA'} {nome}")
    for fonte, v in valores.items():
        print(f"   {v or '(vazio)'}  <- {fonte}")
    return ok


def main() -> int:
    d = tomllib.loads((RAIZ / "src/claudeedita/instalacao/componentes.toml").read_text("utf-8"))
    f = next(a for a in d["arquivo"] if a["nome"] == "ffmpeg")
    m = re.search(r"/releases/download/([^/]+)/(ffmpeg-[^/]+\.zip)$", f["url"])
    tag, arquivo = m.group(1), m.group(2)
    dados = baixar(f["url"])
    tudo_ok = conferir(f"FFmpeg {tag} ({len(dados)} bytes; manifesto: {f['tamanho']})", {
        "manifesto (componentes.toml)": f["sha256"],
        "medido no arquivo baixado": hashlib.sha256(dados).hexdigest(),
        "publicado pela gyan.dev": baixar(f"https://www.gyan.dev/ffmpeg/builds/packages/"
                                          f"{arquivo}.sha256").decode().split()[0].lower(),
        "digest do GitHub (GyanD/codexffmpeg)": digest_github("GyanD/codexffmpeg", tag, arquivo),
    }) and len(dados) == f["tamanho"]

    v, esperado = os.environ["UV_VERSAO"], os.environ["UV_SHA256"]
    nome = "uv-x86_64-pc-windows-msvc.zip"
    base = f"https://github.com/astral-sh/uv/releases/download/{v}/{nome}"
    tudo_ok &= conferir(f"uv {v}", {
        "fixado no workflow": esperado,
        "medido no arquivo baixado": hashlib.sha256(baixar(base)).hexdigest(),
        "publicado pela Astral (.sha256)": baixar(base + ".sha256").decode().split()[0].lower(),
        "digest do GitHub (astral-sh/uv)": digest_github("astral-sh/uv", v, nome),
    })
    return 0 if tudo_ok else 1


if __name__ == "__main__":
    sys.exit(main())
