"""Motor local com faster-whisper (CTranslate2). Funciona sem internet."""

from __future__ import annotations

import time
from pathlib import Path

from .base import PROMPT_HESITACOES, Motor, MotorIndisponivel
from .modelo import Palavra, Segmento, Transcricao


def dispositivo() -> tuple[str, str]:
    """Escolhe GPU NVIDIA quando existe; senão CPU com int8 (mais leve)."""
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"
    except Exception:
        pass
    return "cpu", "int8"


class FasterWhisperMotor(Motor):
    nuvem = False

    def __init__(self, modelo: str = "large-v3-turbo", pasta_modelos: Path | None = None):
        self.modelo = modelo
        self.nome = f"local:{modelo}"
        self.pasta_modelos = pasta_modelos

    def disponivel(self) -> tuple[bool, str]:
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False, "faster-whisper não está instalado"
        return True, "ok"

    def transcrever(self, audio: Path, idioma: str = "pt") -> Transcricao:
        ok, motivo = self.disponivel()
        if not ok:
            raise MotorIndisponivel(motivo)
        from faster_whisper import WhisperModel

        device, compute = dispositivo()
        t0 = time.perf_counter()
        modelo = WhisperModel(
            self.modelo,
            device=device,
            compute_type=compute,
            download_root=str(self.pasta_modelos) if self.pasta_modelos else None,
        )
        segs, info = modelo.transcribe(
            str(audio),
            language=idioma,
            word_timestamps=True,
            initial_prompt=PROMPT_HESITACOES,
            vad_filter=True,  # Silero VAD embutido: ignora silêncios longos
            vad_parameters={"min_silence_duration_ms": 500},
            condition_on_previous_text=False,  # evita repetições "alucinadas"
            beam_size=5,
        )
        segmentos = [
            Segmento(
                texto=s.text.strip(),
                inicio=s.start,
                fim=s.end,
                palavras=[
                    Palavra(w.word.strip(), w.start, w.end, round(w.probability, 3))
                    for w in (s.words or [])
                ],
            )
            for s in segs  # gerador: a transcrição acontece aqui
        ]
        return Transcricao(
            motor=self.nome,
            idioma=info.language,
            duracao_audio=info.duration,
            tempo_processamento=time.perf_counter() - t0,
            segmentos=segmentos,
            observacoes=[f"dispositivo={device}/{compute}"],
        )
