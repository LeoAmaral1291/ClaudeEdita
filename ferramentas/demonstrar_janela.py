"""Demonstração da janela do instalador com passos SIMULADOS (desenvolvimento).

Uso (Linux, tela virtual):  xvfb-run -s "-screen 0 1280x900x24" \
    python ferramentas/demonstrar_janela.py PASTA_DAS_CAPTURAS
Uso (Windows, ex.: no CI):  uv run --with pillow python ferramentas/demonstrar_janela.py PASTA
Tira capturas da tela inicial, do progresso, de um erro e do fim.
"""

from __future__ import annotations

import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path

from claudeedita.instalacao import janela, passos
from claudeedita.instalacao.erros import ErroInstalacao

SAIDA = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
estado = {"falhar_modelos": True}


def lento(detalhe_final, n=10, atraso=0.12, texto="baixando"):
    def f(ctx, prog):
        for k in range(n):
            prog((k + 1) / n, f"{texto}… {(k + 1) * 10}%")
            time.sleep(atraso)
        return detalhe_final
    return f


def modelos(ctx, prog):
    for k in range(6):
        prog((k + 1) / 10, f"faster-whisper-large-v3: {0.31 * (k + 1):.2f} de 3,09 GB")
        time.sleep(0.15)
    if estado["falhar_modelos"]:
        estado["falhar_modelos"] = False
        from claudeedita.instalacao.downloads import FalhaDownload

        raise FalhaDownload("huggingface.co: sem conexão depois de 5 tentativas")
    for k in range(6, 10):
        prog((k + 1) / 10, f"wav2vec2-portugues: {0.3 * (k - 5):.1f} de 1,26 GB")
        time.sleep(0.15)
    return "11 arquivos conferidos (4.4 GB), 11 baixados"


def gpu_teste(ctx, prog):
    prog(None, "transcrevendo o áudio de teste na placa de vídeo…")
    time.sleep(1.2)
    return ("Placa aprovada (float16): uso de pico 87%, memória 3912 MB, 9.4x o tempo real, "
            "acerto 100%")


def claude(ctx, prog):
    raise passos.Aviso("Claude Code não encontrado neste computador. O editor funciona; para "
                       "usá-lo pelo Claude, instale o Claude Code e rode o instalador de novo.")


def groq(ctx, prog):
    raise passos.PularPasso("Não configurada (opcional; pode ser feita depois)")


LISTA = [
    ("Verificando o sistema", lento("Windows 11 (build 26100), AMD64 · 412 GB livres em D:\\ "
                                    "(necessário: 20 GB)", 3, 0.1, "verificando")),
    ("Detectando a placa de vídeo", lento("NVIDIA GeForce RTX 2060: usar a placa de vídeo", 2,
                                          0.1, "consultando")),
    ("Instalando o Python e as bibliotecas", lento("Python 3.12 e bibliotecas (GPU)", 10, 0.15,
                                                   "Downloading torch (2.7GiB)")),
    ("Instalando o FFmpeg", lento("FFmpeg conferido e instalado", 4, 0.1)),
    ("Baixando os modelos de transcrição", modelos),
    ("Testando a placa de vídeo", gpu_teste),
    ("Chave da Groq (opcional)", groq),
    ("Ligando ao Claude Code", claude),
    ("Teste final", lento("Transcrição (6 s, dispositivo=cuda/float16, acerto 100%): O editor de "
                          "vídeos está testando a placa de vídeo…", 3, 0.2, "diagnóstico")),
]


RAIZ_TK: list = []


def capturar(nome: str) -> None:
    if sys.platform == "win32":  # captura a janela de verdade (barra de título inclusive)
        from PIL import ImageGrab

        r = RAIZ_TK[0]
        r.update_idletasks()  # só redesenha; não roda os próximos passos do roteiro
        x, y, w, h = r.winfo_rootx(), r.winfo_rooty(), r.winfo_width(), r.winfo_height()
        ImageGrab.grab(bbox=(max(x - 10, 0), max(y - 40, 0), x + w + 10, y + h + 10),
                       all_screens=True).save(SAIDA / nome)
        return
    subprocess.run(["import", "-window", "root", "-crop", "760x740+0+0", str(SAIDA / nome)],
                   check=False)


def main() -> None:
    SAIDA.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":  # coordenadas em pixels reais, mesmo com escala de tela
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    raiz = tk.Tk()
    RAIZ_TK.append(raiz)
    tmp = SAIDA / "pasta_demo"
    j = janela.Janela(raiz, lambda pasta, chave: passos.Contexto(
        pasta=tmp, pasta_versao=tmp, uv=Path("uv"), chave_groq=chave), LISTA)
    if sys.platform != "win32":  # no Windows vale o tamanho que a janela escolhe pela tela
        raiz.geometry("740x700+0+0")
    j.var_pasta.set(str(Path("D:/ClaudeEdita")) if sys.platform == "win32" else str(tmp))
    roteiro = [
        (2500, lambda: capturar("1_inicio.png")),
        (3600, j._iniciar),
        (6200, lambda: capturar("2_progresso.png")),
        (8500, lambda: capturar("3_erro.png")),
        (8700, j._repetir),
        (15500, lambda: capturar("4_concluido.png")),
        (16000, raiz.destroy),
    ]
    for ms, acao in roteiro:
        raiz.after(ms, acao)
    raiz.mainloop()


if __name__ == "__main__":
    main()
