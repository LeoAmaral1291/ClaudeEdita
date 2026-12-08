"""Motor local WhisperX: transcrição em lotes + VAD + alinhamento wav2vec2."""

from __future__ import annotations

import time
from pathlib import Path

from .alinhamento import _device, alinhar
from .base import PROMPT_HESITACOES, Motor, MotorIndisponivel
from .modelo import Segmento, Transcricao


class WhisperXMotor(Motor):
    nuvem = False

    def __init__(self, modelo: str = "large-v3-turbo", pasta_modelos: Path | None = None):
        self.modelo = modelo
        self.nome = f"whisperx:{modelo}"
        self.pasta_modelos = pasta_modelos

    def disponivel(self) -> tuple[bool, str]:
        try:
            import whisperx  # noqa: F401
        except ImportError:
            return False, "whisperx não está instalado"
        return True, "ok"

    def transcrever(self, audio: Path, idioma: str = "pt") -> Transcricao:
        ok, motivo = self.disponivel()
        if not ok:
            raise MotorIndisponivel(motivo)
        import whisperx

        from .. import config

        cfg = config.carregar()
        device = _device()
        compute = cfg.get("precisao", "float16") if device == "cuda" else "int8"
        local = config.modelo_local(self.modelo)
        t0 = time.perf_counter()
        modelo = whisperx.load_model(
            str(local) if local else self.modelo,
            device,
            compute_type=compute,
            language=idioma,
            asr_options={"initial_prompt": PROMPT_HESITACOES},
            download_root=str(self.pasta_modelos) if self.pasta_modelos else None,
        )
        onda = whisperx.load_audio(str(audio))
        bruto = modelo.transcribe(onda, batch_size=cfg.get("lote_whisperx", 8) if device == "cuda" else 4, language=idioma)
        base = Transcricao(
            motor=self.nome,
            idioma=idioma,
            duracao_audio=len(onda) / 16000,
            tempo_processamento=time.perf_counter() - t0,
            segmentos=[
                Segmento(texto=s["text"].strip(), inicio=s["start"], fim=s["end"])
                for s in bruto["segments"]
            ],
            observacoes=[f"dispositivo={device}/{compute}"],
        )
        # O WhisperX só tem tempos de palavra depois do alinhamento.
        return alinhar(base, audio)
