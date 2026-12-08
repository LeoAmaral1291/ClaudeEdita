"""Gera o pacote de uma versão: dist/claudeedita-<versão>.zip + dist/SHA256SUMS.

O pacote tem só o necessário para o `uv sync --locked`: pyproject.toml, uv.lock,
README.md e src/. É reprodutível (datas fixas, ordem fixa): o mesmo código gera
sempre o mesmo SHA-256.

    python ferramentas/empacotar.py                  # versão do pyproject.toml
    python ferramentas/empacotar.py --versao 0.1.1   # só para testes de atualização
    python ferramentas/empacotar.py --pasta construcao/pacote   # também extraído
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import tomllib
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
ARQUIVOS = ("pyproject.toml", "uv.lock", "README.md")
DATA_FIXA = (2020, 1, 1, 0, 0, 0)


def conteudo(versao: str | None) -> dict[str, bytes]:
    arquivos = {n: (RAIZ / n).read_bytes() for n in ARQUIVOS}
    for p in sorted((RAIZ / "src").rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"):
            arquivos[p.relative_to(RAIZ).as_posix()] = p.read_bytes()
    if versao:  # muda a versão no pyproject E no uv.lock (o --locked confere as duas)
        atual = tomllib.loads(arquivos["pyproject.toml"].decode())["project"]["version"]
        py = arquivos["pyproject.toml"].decode()
        py, n1 = re.subn(rf'(?m)^version = "{re.escape(atual)}"(?=\r?$)', f'version = "{versao}"', py,
                         count=1)
        lock = arquivos["uv.lock"].decode()
        lock, n2 = re.subn(rf'(\[\[package\]\]\r?\nname = "claudeedita"\r?\nversion = )"{re.escape(atual)}"',
                           rf'\g<1>"{versao}"', lock, count=1)
        if n1 != 1 or n2 != 1:
            raise SystemExit("não consegui trocar a versão no pyproject.toml/uv.lock")
        arquivos["pyproject.toml"], arquivos["uv.lock"] = py.encode(), lock.encode()
    return arquivos


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--versao")
    ap.add_argument("--saida", default=str(RAIZ / "dist"))
    ap.add_argument("--pasta", help="também extrai o pacote nesta pasta (para o NSIS)")
    args = ap.parse_args()
    arquivos = conteudo(args.versao)
    versao = tomllib.loads(arquivos["pyproject.toml"].decode())["project"]["version"]
    saida = Path(args.saida)
    saida.mkdir(parents=True, exist_ok=True)
    zip_path = saida / f"claudeedita-{versao}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for nome in sorted(arquivos):
            info = zipfile.ZipInfo(nome, DATA_FIXA)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, arquivos[nome])
    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    somas = saida / "SHA256SUMS"
    linhas = [l for l in (somas.read_text().splitlines() if somas.exists() else [])
              if not l.endswith(" " + zip_path.name)]
    somas.write_text("\n".join(linhas + [f"{sha}  {zip_path.name}"]) + "\n")
    if args.pasta:
        destino = Path(args.pasta)
        shutil.rmtree(destino, ignore_errors=True)
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(destino)
    print(f"{zip_path.name} {sha}")
    print(f"versao={versao}")


if __name__ == "__main__":
    main()
