"""Teste REAL da placa de vídeo (passo 6 do instalador e "Diagnóstico").

Não basta detectar a placa: transcrevemos um áudio de texto conhecido na GPU
e medimos, ao mesmo tempo, pelo nvidia-smi:
- o uso da GPU (%) a cada 200 ms (média e pico);
- a memória da GPU (antes, pico, depois);
- se o PROCESSO do editor aparece usando a placa (prova de que não caiu
  para o processador em silêncio);
- o tempo e o acerto do texto.
Se reprovar, tenta int8_float16 e depois o processador. O resultado vai para
config.json e para registros/teste-gpu-AAAA-MM-DD.json.
"""

from __future__ import annotations

import difflib
import gc
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

TEXTO_TESTE_EN = ("The video editor is testing the graphics card. We were talking about "
                  "the history of Brazil and the United States. Now let us check the transcription.")
TEXTO_TESTE = ("O editor de vídeos está testando a placa de vídeo. A gente tava conversando "
               "sobre a história do Brasil e dos Estados Unidos, né? Agora vamos ver se a "
               "transcrição ficou correta.")

# Critérios de aprovação (plano da Etapa 1B, item 5)
MEMORIA_MINIMA_MB = 1000
USO_MINIMO_PCT = 30
ACERTO_MINIMO = 0.85


@dataclass
class Medicao:
    precisao: str
    dispositivo: str = "cuda"
    tempo_s: float = 0.0
    duracao_audio_s: float = 0.0
    uso_medio_pct: float = 0.0
    uso_pico_pct: float = 0.0
    memoria_antes_mb: int = 0
    memoria_pico_mb: int = 0
    memoria_depois_mb: int = 0
    processo_na_gpu: bool = False
    memoria_pico_alinhamento_mb: int = 0
    texto: str = ""
    acerto: float | None = None
    erro: str = ""
    aprovado: bool = False
    motivos: list[str] = field(default_factory=list)

    @property
    def fator_tempo_real(self) -> float:
        return self.duracao_audio_s / self.tempo_s if self.tempo_s else 0.0


# ---------- medição pelo nvidia-smi ----------


def interpretar_amostra(linha: str) -> tuple[int, int] | None:
    """'37, 2150' -> (uso %, memória MB)."""
    m = re.match(r"^\s*(\d+)\s*,\s*(\d+)\s*$", linha)
    return (int(m.group(1)), int(m.group(2))) if m else None


def pids_na_gpu(saida: str) -> set[int]:
    """Saída de --query-compute-apps=pid,used_memory -> PIDs."""
    return {int(m.group(1)) for m in re.finditer(r"^\s*(\d+)\s*,", saida, re.M)}


class Monitor:
    """Amostra o nvidia-smi a cada 200 ms numa thread, enquanto o teste roda."""

    def __init__(self, pid: int | None = None, intervalo: float = 0.2):
        self.pid = pid or os.getpid()
        self.intervalo = intervalo
        self.amostras: list[tuple[int, int]] = []
        self.processo_visto = False
        self._parar = threading.Event()
        self._exe = shutil.which("nvidia-smi")
        self._t = threading.Thread(target=self._rodar, daemon=True)

    def _consultar(self, *args: str) -> str:
        try:
            return subprocess.run([self._exe, *args], capture_output=True, text=True,
                                  timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return ""

    def _rodar(self) -> None:
        n = 0
        while not self._parar.is_set():
            linhas = self._consultar("--query-gpu=utilization.gpu,memory.used",
                                     "--format=csv,noheader,nounits").splitlines() \
                if self._exe else []
            a = interpretar_amostra(linhas[0]) if linhas else None
            if a:
                self.amostras.append(a)
            if n % 5 == 0 and self._exe and not self.processo_visto:  # ~1 vez por segundo
                saida = self._consultar("--query-compute-apps=pid,used_memory",
                                        "--format=csv,noheader,nounits")
                self.processo_visto = self.pid in pids_na_gpu(saida)
            n += 1
            self._parar.wait(self.intervalo)

    def __enter__(self) -> Monitor:
        self._t.start()
        return self

    def __exit__(self, *_) -> None:
        self._parar.set()
        self._t.join(timeout=10)

    def resumo(self) -> dict:
        if not self.amostras:
            return {}
        usos = [u for u, _ in self.amostras]
        mems = [m for _, m in self.amostras]
        return {"uso_medio_pct": round(sum(usos) / len(usos), 1), "uso_pico_pct": max(usos),
                "memoria_antes_mb": mems[0], "memoria_pico_mb": max(mems),
                "memoria_depois_mb": mems[-1]}


# ---------- acerto e critérios ----------


def _palavras(t: str) -> list[str]:
    return re.findall(r"\w+", t.lower())


def taxa_acerto(esperado: str, obtido: str) -> float:
    """1 - (erros / palavras esperadas), por alinhamento de palavras."""
    a, b = _palavras(esperado), _palavras(obtido)
    if not a:
        return 0.0
    erros = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op != "equal":
            erros += max(i2 - i1, j2 - j1)
    return max(0.0, 1 - erros / len(a))


def avaliar(m: Medicao) -> Medicao:
    """Aplica os critérios de aprovação e explica cada reprovação."""
    motivos = []
    if m.erro:
        motivos.append(f"erro: {m.erro}")
    if m.dispositivo == "cuda":
        if not m.processo_na_gpu:
            motivos.append("o processo do editor não apareceu usando a placa")
        if m.memoria_pico_mb - m.memoria_antes_mb < MEMORIA_MINIMA_MB:
            motivos.append(f"memória da placa subiu só {m.memoria_pico_mb - m.memoria_antes_mb} MB "
                           f"(esperado > {MEMORIA_MINIMA_MB} MB)")
        if m.uso_pico_pct < USO_MINIMO_PCT:
            motivos.append(f"uso da placa chegou só a {m.uso_pico_pct}% "
                           f"(esperado ≥ {USO_MINIMO_PCT}%)")
    if m.acerto is not None and m.acerto < ACERTO_MINIMO:
        motivos.append(f"acerto do texto {m.acerto:.0%} (mínimo {ACERTO_MINIMO:.0%})")
    m.motivos, m.aprovado = motivos, not motivos
    return m


# ---------- áudio de teste ----------


def gerar_audio_teste(destino: Path) -> tuple[Path, str, str] | None:
    """Gera o áudio com a voz do próprio Windows (sem download).

    Usa a voz pt-BR; sem ela, a voz em inglês. Devolve (arquivo, texto, idioma).
    """
    if sys.platform != "win32":
        return None
    for idioma, cultura, texto in (("pt", "pt-BR", TEXTO_TESTE), ("en", "en-US", TEXTO_TESTE_EN)):
        if _sintetizar(destino, cultura, texto):
            return destino, texto, idioma
    return None


def _sintetizar(destino: Path, cultura: str, texto: str) -> bool:
    destino.parent.mkdir(parents=True, exist_ok=True)
    texto = texto.replace("'", "''")
    ps = f"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $s.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Culture.Name -eq '{cultura}' }} | Select-Object -First 1
if (-not $v) {{ exit 3 }}
$s.SelectVoice($v.VoiceInfo.Name)
$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile('{destino}', $f)
$s.Speak('{texto}')
$s.Dispose()
"""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and destino.exists()


# ---------- execução ----------


def _liberar_gpu() -> None:
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


def medir(audio: Path, texto_esperado: str | None, pasta_modelo: Path, precisao: str,
          dispositivo: str = "cuda", alinhar_com: Path | None = None,
          idioma: str = "pt") -> Medicao:
    """Transcreve (e opcionalmente alinha) medindo a placa. Um modelo por vez."""
    from faster_whisper import WhisperModel

    from ..transcricao import cuda_windows
    from ..transcricao.base import PROMPT_HESITACOES
    from ..transcricao.faster_whisper_motor import carregar_wav

    cuda_windows.preparar()
    m = Medicao(precisao=precisao, dispositivo=dispositivo)
    onda = carregar_wav(audio)
    m.duracao_audio_s = round(len(onda) / 16000, 2)
    try:
        with Monitor() as mon:
            t0 = time.perf_counter()
            modelo = WhisperModel(str(pasta_modelo), device=dispositivo, compute_type=precisao)
            # Mesma configuração do motor de produção (Etapa 1A): prompt coloquial.
            prompt = PROMPT_HESITACOES if idioma == "pt" else None
            segs, _ = modelo.transcribe(onda, language=idioma, beam_size=5,
                                        initial_prompt=prompt, hotwords=prompt,
                                        vad_filter=True,
                                        vad_parameters={"min_silence_duration_ms": 500},
                                        condition_on_previous_text=False)
            m.texto = " ".join(s.text.strip() for s in segs)
            m.tempo_s = round(time.perf_counter() - t0, 2)
            del modelo
            _liberar_gpu()
        for k, v in mon.resumo().items():
            setattr(m, k, v)
        m.processo_na_gpu = mon.processo_visto
        if alinhar_com is not None and dispositivo == "cuda":  # wav2vec2 na GPU
            import torch
            from transformers import Wav2Vec2ForCTC

            torch.cuda.reset_peak_memory_stats()
            mod = Wav2Vec2ForCTC.from_pretrained(str(alinhar_com)).to("cuda").eval()
            with torch.inference_mode():
                mod(torch.from_numpy(onda[None]).to("cuda"))
            m.memoria_pico_alinhamento_mb = int(torch.cuda.max_memory_allocated() / 2**20)
            del mod
            _liberar_gpu()
    except Exception as e:  # qualquer falha reprova, com o motivo
        m.erro = f"{type(e).__name__}: {e}"
        _liberar_gpu()
    if texto_esperado and m.texto:
        m.acerto = round(taxa_acerto(texto_esperado, m.texto), 3)
    return avaliar(m)


def testar(pasta_inst: Path, audio: Path | None = None, texto: str | None = None,
           idioma: str = "pt") -> dict:
    """Roda a sequência float16 -> int8_float16 -> processador e grava o resultado."""
    from .. import config

    modelo = pasta_inst / "modelos" / "faster-whisper-large-v3"
    w2v = pasta_inst / "modelos" / "wav2vec2-portugues"
    if audio is None:
        gerado = gerar_audio_teste(pasta_inst / "registros" / "audio-teste.wav")
        audio, texto, idioma = gerado if gerado else (None, None, "pt")
    tentativas = []
    escolha = {"dispositivo": "cpu", "precisao": "int8"}
    if audio is not None:
        for precisao in ("float16", "int8_float16"):
            med = medir(audio, texto, modelo, precisao, alinhar_com=w2v, idioma=idioma)
            tentativas.append(med)
            if med.aprovado:
                escolha = {"dispositivo": "cuda", "precisao": precisao}
                break
    cfg = {**config_atual(pasta_inst), **escolha, "lote_whisperx": 4,
           "carregar_um_modelo_por_vez": True, "ordem_auto": ["groq", "local-large"],
           "teste_gpu": time.strftime("%Y-%m-%d %H:%M")}
    config.salvar(cfg, pasta_inst)
    relatorio = {"escolha": escolha, "audio": str(audio) if audio else None,
                 "tentativas": [asdict(t) | {"fator_tempo_real": round(t.fator_tempo_real, 1)}
                                for t in tentativas]}
    reg = pasta_inst / "registros"
    reg.mkdir(parents=True, exist_ok=True)
    (reg / f"teste-gpu-{time.strftime('%Y-%m-%d')}.json").write_text(
        json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
    return relatorio


def config_atual(pasta_inst: Path) -> dict:
    try:
        return json.loads((pasta_inst / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
