"""`claudeedita diagnostico`: confere a instalação e faz uma transcrição curta.

Cada linha começa com OK, AVISO ou FALHA (o instalador lê isso). Código de
saída 1 se houver alguma FALHA.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

from .. import config


def _linha(estado: str, texto: str) -> None:
    print(f"{estado} {texto}", flush=True)


def executar(rapido: bool = False, testar_gpu: bool = False) -> int:
    falhas = 0

    def falha(t: str) -> None:
        nonlocal falhas
        falhas += 1
        _linha("FALHA", t)

    pasta = config.pasta_instalacao()
    if pasta is None:
        _linha("AVISO", "editor não instalado por instalador (modo desenvolvimento)")
    else:
        _linha("OK", f"pasta de instalação: {pasta}")
        from . import plugin, versoes

        uso, ant = versoes.em_uso(pasta), versoes.anterior(pasta)
        rodando = _versao_rodando(pasta)
        if uso:
            _linha("OK", f"versão em uso: {uso}" + (f" (anterior: {ant})" if ant else ""))
        elif rodando:
            # o teste final da instalação roda ANTES de a versão ganhar a marca
            _linha("OK", f"versão {rodando} em teste (ainda sem a marca de completa)")
        elif versoes.listar(pasta):
            falha("nenhuma versão completa (abra o atalho 'ClaudeEdita – Instalador')")
        pl = plugin.pasta_plugin(pasta) / ".claude-plugin" / "plugin.json"
        _linha("OK" if pl.is_file() else "AVISO",
               "plugin do Claude Code gerado" if pl.is_file()
               else "plugin do Claude Code ainda não registrado (rode registrar-plugin)")
    cfg = config.carregar()
    _linha("OK" if cfg else "AVISO",
           f"configuração: dispositivo={cfg.get('dispositivo', 'automático')}, "
           f"precisão={cfg.get('precisao', 'automática')}, "
           f"ordem automática={cfg.get('ordem_auto', 'padrão')}")

    for prog in ("ffmpeg", "ffprobe"):
        exe = shutil.which(prog)
        if not exe:
            falha(f"{prog} não encontrado")
            continue
        try:
            v = subprocess.run([exe, "-version"], capture_output=True, text=True,
                               timeout=30).stdout.splitlines()[0]
            _linha("OK", f"{prog}: {v[:60]}")
        except (OSError, subprocess.TimeoutExpired, IndexError) as e:
            falha(f"{prog} não executa: {e}")

    if pasta is not None:
        from . import manifesto, modelos

        faltam = modelos.faltando(manifesto.carregar(), pasta)
        if faltam:
            falha("modelos incompletos ou que não conferem: "
                  + ", ".join(sorted({i.grupo for i in faltam})))
        else:
            _linha("OK", "modelos presentes e conferidos")

    try:
        import torch

        if torch.cuda.is_available():
            arcs = torch.cuda.get_arch_list()
            cap = torch.cuda.get_device_capability(0)
            sm = f"sm_{cap[0]}{cap[1]}"
            _linha("OK" if sm in arcs else "AVISO",
                   f"PyTorch {torch.__version__}: {torch.cuda.get_device_name(0)} ({sm}; "
                   f"{'suportada' if sm in arcs else 'NÃO listada em ' + ','.join(arcs)})")
        else:
            _linha("OK", f"PyTorch {torch.__version__} (processador)")
    except Exception as e:
        falha(f"PyTorch não carrega: {type(e).__name__}: {e}")

    try:
        from ..transcricao import cuda_windows

        registrou = cuda_windows.preparar()
        import ctranslate2

        n = ctranslate2.get_cuda_device_count()
        if cfg.get("dispositivo") == "cuda" and n == 0:
            falha("configurado para a placa de vídeo, mas o faster-whisper não a enxerga")
        else:
            _linha("OK", f"faster-whisper (CTranslate2 {ctranslate2.__version__}): {n} placa(s) "
                         f"CUDA{' — bibliotecas do PyTorch registradas' if registrou else ''}")
    except Exception as e:
        falha(f"faster-whisper não carrega: {type(e).__name__}: {e}")

    try:  # enquadramento 9:16 (Etapa 3): OpenCV + detector de rosto
        import cv2
        import numpy as np

        from ..edicao import rosto

        modelo = rosto.modelo_rosto()
        if modelo is None:
            (falha if pasta is not None else lambda t: _linha("AVISO", t))(
                f"OpenCV {cv2.__version__}: modelo de rosto (YuNet) não encontrado; "
                "o vídeo 9:16 ficaria no centro do quadro")
        else:
            cv2.FaceDetectorYN.create("onnx", np.frombuffer(modelo.read_bytes(), np.uint8),
                                      np.array([], np.uint8), (320, 180))
            _linha("OK", f"OpenCV {cv2.__version__}: detector de rosto carregado")
    except Exception as e:
        falha(f"enquadramento (OpenCV) não carrega: {type(e).__name__}: {e}")

    if testar_gpu and pasta is not None:
        from . import teste_gpu

        rel = teste_gpu.testar(pasta)
        _linha("OK" if rel["escolha"]["dispositivo"] == "cuda" else "AVISO",
               f"teste da placa: {rel['escolha']}")

    if not rapido:
        falhas += _transcricao_curta(pasta)
    _linha("FALHA" if falhas else "OK", f"diagnóstico concluído: {falhas} falha(s)")
    return 1 if falhas else 0


def _versao_rodando(pasta: Path) -> str | None:
    """Nome da versão de onde este código roda, se for uma versão desta instalação."""
    from . import versoes

    aqui = Path(__file__).resolve()
    base = versoes.pasta_versoes(pasta).resolve()
    return aqui.relative_to(base).parts[0] if aqui.is_relative_to(base) else None


def _transcricao_curta(pasta: Path | None) -> int:
    from . import teste_gpu

    audio, texto, idioma = None, None, "pt"
    if pasta is not None:
        alvo = pasta / "registros" / "audio-teste.wav"
        if alvo.exists():
            audio, texto = alvo, teste_gpu.TEXTO_TESTE
        elif (g := teste_gpu.gerar_audio_teste(alvo)):
            audio, texto, idioma = g
    if audio is None:
        _linha("AVISO", "sem áudio de teste (voz do Windows indisponível); transcrição pulada")
        return 0
    from ..transcricao import transcrever

    t0 = time.perf_counter()
    try:
        # alinhamento só em português (o modelo instalado); evita baixar outro modelo
        t = transcrever(audio, ["local-large"], idioma=idioma, alinhar=idioma == "pt")
    except Exception as e:
        _linha("FALHA", f"transcrição de teste: {type(e).__name__}: {e}")
        return 1
    acerto = teste_gpu.taxa_acerto(texto, t.texto) if texto else None
    estado = "OK" if acerto is None or acerto >= teste_gpu.ACERTO_MINIMO else "FALHA"
    print(f"{estado} Transcrição ({time.perf_counter() - t0:.0f} s, {t.observacoes[0]}"
          f"{f', acerto {acerto:.0%}' if acerto is not None else ''}): {t.texto[:90]}",
          flush=True)
    return int(estado == "FALHA")
