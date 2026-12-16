"""Motores de transcrição intercambiáveis + seleção automática com reserva local.

Para acrescentar um motor novo: crie uma subclasse de `Motor` e registre-a em
`MOTORES`. Nenhuma outra parte do editor precisa mudar.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .base import Motor, MotorIndisponivel, vazamentos_do_prompt
from .faster_whisper_motor import FasterWhisperMotor
from .groq_motor import GroqMotor
from .modelo import Palavra, Segmento, Transcricao
from .whisperx_motor import WhisperXMotor

log = logging.getLogger(__name__)

# nome na configuração -> fábrica
MOTORES = {
    "groq": lambda **kw: GroqMotor("whisper-large-v3", kw.get("arquivo_cota")),
    "groq-turbo": lambda **kw: GroqMotor("whisper-large-v3-turbo", kw.get("arquivo_cota")),
    "local-turbo": lambda **kw: FasterWhisperMotor("large-v3-turbo", kw.get("pasta_modelos")),
    "local-large": lambda **kw: FasterWhisperMotor("large-v3", kw.get("pasta_modelos")),
    "whisperx-turbo": lambda **kw: WhisperXMotor("large-v3-turbo", kw.get("pasta_modelos")),
    "whisperx-large": lambda **kw: WhisperXMotor("large-v3", kw.get("pasta_modelos")),
}

# Modo "auto": nuvem rápida primeiro, depois locais (sempre funcionam offline).
# Ordem definida pelo teste com vídeo real (Etapa 1A): o WhisperX turbo foi o
# local mais próximo da Groq (90% de concordância) na mesma velocidade do turbo.
ORDEM_AUTO = ["groq", "whisperx-turbo", "local-turbo"]


def criar(nome: str, **kw) -> Motor:
    if nome not in MOTORES:
        raise ValueError(f"motor desconhecido: {nome}. Opções: {', '.join(MOTORES)}")
    return MOTORES[nome](**kw)


def transcrever(audio: Path, motores: list[str] | str = "auto", alinhar: bool = True,
                refinar_bordas: bool = True, idioma: str = "pt", **kw) -> Transcricao:
    """Tenta cada motor em ordem; se um estiver indisponível, passa ao próximo.

    Com `alinhar=True`, os tempos de palavra são refeitos localmente com
    wav2vec2 (o WhisperX já faz isso por conta própria).
    """
    if motores == "auto":
        # Instalação (Etapa 1B) grava a ordem aprovada; sem ela, a padrão.
        from .. import config

        ordem = config.carregar().get("ordem_auto", ORDEM_AUTO)
    else:
        ordem = [motores] if isinstance(motores, str) else motores
    falhas = []
    for nome in ordem:
        motor = criar(nome, **kw)
        ok, motivo = motor.disponivel()
        if not ok:
            falhas.append(f"{nome}: {motivo}")
            continue
        try:
            t = motor.transcrever(audio, idioma)
        except MotorIndisponivel as e:
            falhas.append(f"{nome}: {e}")
            log.warning("motor %s indisponível (%s); tentando o próximo", nome, e)
            continue
        except Exception as e:  # erro inesperado: não derruba o editor, usa o próximo
            falhas.append(f"{nome}: erro inesperado {type(e).__name__}: {e}")
            log.exception("motor %s falhou; tentando o próximo", nome)
            continue
        t.observacoes += [f"pulado {f}" for f in falhas]
        for seg in t.segmentos:  # proteção contra alucinação induzida pelo prompt
            if vaz := vazamentos_do_prompt(seg.texto):
                t.observacoes.append(
                    f"ALERTA: possível texto inventado em {seg.inicio:.1f}s (copiado do prompt): {vaz[0]}")
        if alinhar and not t.alinhada:
            from .alinhamento import alinhar as _alinhar

            try:
                t = _alinhar(t, audio)
            except Exception as e:  # não joga fora a transcrição (minutos de trabalho)
                log.exception("alinhamento wav2vec2 falhou; mantendo os tempos do motor")
                t.observacoes.append(
                    f"ALERTA: alinhamento fino falhou ({type(e).__name__}); tempos de palavra "
                    "do próprio motor, menos precisos para cortar")
        if refinar_bordas:
            from .bordas import refinar

            t = refinar(t, audio)
        return t
    raise MotorIndisponivel("nenhum motor disponível: " + "; ".join(falhas))


__all__ = ["Motor", "MotorIndisponivel", "MOTORES", "Palavra", "Segmento", "Transcricao",
           "criar", "transcrever"]
