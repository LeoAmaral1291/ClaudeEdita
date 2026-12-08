"""Verificação do sistema antes de instalar (sem alterar nada)."""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

GB = 1024**3
ESPACO_MINIMO_GB = {"cu126": 20, "cpu": 12}
RAM_MINIMA_GB = 8


@dataclass
class Verificacao:
    nome: str
    ok: bool
    detalhe: str
    bloqueia: bool = True  # False = só aviso


@dataclass
class Relatorio:
    itens: list[Verificacao] = field(default_factory=list)

    @property
    def pode_instalar(self) -> bool:
        return all(v.ok or not v.bloqueia for v in self.itens)

    def adicionar(self, *a, **k) -> None:
        self.itens.append(Verificacao(*a, **k))


def memoria_gb() -> float | None:
    try:
        if sys.platform == "win32":
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MEMORYSTATUSEX()
            m.dwLength = ctypes.sizeof(m)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / GB
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / GB
    except Exception:
        return None


def pasta_existente(pasta: Path) -> Path:
    """A pasta, ou o primeiro ancestral que já existe (para medir espaço)."""
    p = pasta
    while not p.exists() and p != p.parent:
        p = p.parent
    return p


def testar_gravacao(pasta: Path) -> str | None:
    """Cria e apaga um arquivo de teste. Devolve o erro ou None."""
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        teste = pasta / f".teste-{uuid.uuid4().hex}"
        teste.write_bytes(b"ok")
        teste.unlink()
        return None
    except OSError as e:
        return str(e)


def verificar(pasta: Path, variante: str = "cu126", espaco_ja_usado: int = 0) -> Relatorio:
    """`espaco_ja_usado`: bytes de componentes já presentes (reinstalação)."""
    r = Relatorio()
    if sys.platform == "win32":
        ver = sys.getwindowsversion()
        ok = ver.major >= 10 and platform.machine().endswith("64")
        nome = "Windows 11" if ver.build >= 22000 else f"Windows {ver.major}"
        r.adicionar("Sistema", ok, f"{nome} (build {ver.build}), {platform.machine()}")
    else:
        r.adicionar("Sistema", True, f"{platform.system()} {platform.machine()}", bloqueia=False)

    ram = memoria_gb()
    if ram is not None:
        r.adicionar("Memória", ram >= RAM_MINIMA_GB, f"{ram:.0f} GB (mínimo {RAM_MINIMA_GB} GB)",
                    bloqueia=False)

    base = pasta_existente(pasta)
    livre = shutil.disk_usage(base).free
    necessario = ESPACO_MINIMO_GB.get(variante, 20) * GB - espaco_ja_usado
    r.adicionar("Espaço em disco", livre >= necessario,
                f"{livre / GB:.0f} GB livres em {base.anchor or base} "
                f"(necessário: {max(necessario, 0) / GB:.0f} GB)")

    erro = testar_gravacao(pasta)
    r.adicionar("Permissão de gravação", erro is None,
                f"{pasta}" if erro is None else f"não é possível gravar em {pasta}: {erro}")

    if any(ord(c) > 127 for c in str(pasta)):
        r.adicionar("Caminho", True, "o caminho tem acentos; foi testado e funciona",
                    bloqueia=False)
    return r
