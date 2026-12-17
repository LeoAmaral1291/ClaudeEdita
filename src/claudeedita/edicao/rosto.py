"""Etapa 3a: onde está o rosto em cada instante e para onde o quadro 9:16 vai.

- Detecção: YuNet (OpenCV, licença MIT), modelo de 230 KB instalado na pasta
  do editor. Sem o modelo, o quadro fica no centro (com aviso).
- Só os trechos usados no vídeo são analisados, e o resultado fica guardado
  em `trabalho/rostos.json`: mudar o plano não refaz a análise (ajustes
  rápidos, Etapa 4).
- Cortes de câmera (troca de plano) são detectados: o quadro salta junto com
  o corte, em vez de "deslizar" de um plano para o outro.
- Dentro de cada plano, a posição é suavizada (sem tremer, sem atraso).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

FPS_ANALISE_MAX = 30.0
LARGURA_ANALISE = 640
CONFIANCA_MIN = 0.7
ROSTO_MIN = 0.03  # largura mínima do rosto (fração da imagem) para contar
LIMIAR_CENA = 0.55  # correlação de histograma abaixo disso = troca de plano
MEDIANA_S = 0.7
SIGMA_S = 0.5
ARQUIVO_MODELO = "face_detection_yunet_2023mar.onnx"
PASTA_MODELO = "yunet-rosto"
VERSAO_CACHE = 1
JUNTAR_S = 1.5  # pedaços a até 1,5 s no original, no mesmo plano, seguem como um só


def modelo_rosto() -> Path | None:
    """Arquivo do modelo YuNet: o da instalação (ou CLAUDEEDITA_MODELO_ROSTO)."""
    from .. import config

    if os.environ.get("CLAUDEEDITA_MODELO_ROSTO"):
        p = Path(os.environ["CLAUDEEDITA_MODELO_ROSTO"])
        return p if p.is_file() else None
    inst = config.pasta_instalacao()
    if inst:
        p = inst / "modelos" / PASTA_MODELO / ARQUIVO_MODELO
        if p.is_file() and not any(p.parent.glob("*.parcial")):
            return p
    return None


@dataclass
class Fonte:
    largura: int
    altura: int
    fps: float
    duracao: float
    tem_audio: bool


def sondar(video: Path) -> Fonte:
    """Dimensões já com a rotação do celular aplicada, fps e se há áudio."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
    d = json.loads(r.stdout)
    vs = [s for s in d["streams"] if s.get("codec_type") == "video"
          and not s.get("disposition", {}).get("attached_pic")]
    if not vs:
        raise ValueError("o arquivo não tem vídeo")
    v = vs[0]
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    rot = int(v.get("tags", {}).get("rotate", rot) or rot)
    if abs(rot) % 180 == 90:
        w, h = h, w
    num, _, den = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    if not 1 <= fps <= 240:
        num, _, den = v.get("r_frame_rate", "30/1").partition("/")
        fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    dur = float(d.get("format", {}).get("duration") or v.get("duration") or 0)
    audio = any(s.get("codec_type") == "audio" for s in d["streams"])
    return Fonte(w, h, round(fps, 3), dur, audio)


def recorte_9x16(fonte: Fonte) -> tuple[int, int]:
    """Tamanho (largura, altura) do quadro 9:16 dentro do original, em pixels pares."""
    if fonte.largura * 16 > fonte.altura * 9:  # mais largo que 9:16: corta as laterais
        cw = int(round(fonte.altura * 9 / 16 / 2)) * 2
        return min(cw, fonte.largura), fonte.altura
    ch = int(round(fonte.largura * 16 / 9 / 2)) * 2
    return fonte.largura, min(ch, fonte.altura)


@dataclass
class Cache:
    """Rostos por amostra (índice no relógio de análise) e trocas de plano."""

    fps: float
    largura: int
    altura: int
    intervalos: list[list[int]] = field(default_factory=list)
    rostos: dict[int, list[list[float]]] = field(default_factory=dict)
    cenas: set[int] = field(default_factory=set)
    modelo: str = ""

    @classmethod
    def abrir(cls, arq: Path, fps: float, largura: int, altura: int, modelo: str) -> "Cache":
        try:
            d = json.loads(arq.read_text(encoding="utf-8"))
            if (d.get("versao") == VERSAO_CACHE and d["fps"] == fps and d["largura"] == largura
                    and d.get("modelo") == modelo):
                return cls(fps, largura, altura, d["intervalos"],
                           {int(k): v for k, v in d["rostos"].items()}, set(d["cenas"]), modelo)
        except (OSError, ValueError, KeyError):
            pass
        return cls(fps, largura, altura, modelo=modelo)

    def salvar(self, arq: Path) -> None:
        tmp = arq.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "versao": VERSAO_CACHE, "fps": self.fps, "largura": self.largura,
            "modelo": self.modelo, "intervalos": self.intervalos,
            "rostos": {str(k): v for k, v in sorted(self.rostos.items())},
            "cenas": sorted(self.cenas)}), encoding="utf-8")
        os.replace(tmp, arq)

    def faltando(self, a: int, b: int) -> list[tuple[int, int]]:
        """Partes de [a, b] (amostras) ainda não analisadas."""
        partes, k = [], a
        for x, y in sorted(self.intervalos):
            if y < k or x > b:
                continue
            if x > k:
                partes.append((k, x - 1))
            k = max(k, y + 1)
        if k <= b:
            partes.append((k, b))
        return partes

    def marcar(self, a: int, b: int) -> None:
        todos = sorted(self.intervalos + [[a, b]])
        juntos: list[list[int]] = []
        for x, y in todos:
            if juntos and x <= juntos[-1][1] + 1:
                juntos[-1][1] = max(juntos[-1][1], y)
            else:
                juntos.append([x, y])
        self.intervalos = juntos


def _histograma(img: np.ndarray) -> np.ndarray:
    import cv2

    hsv = cv2.cvtColor(cv2.resize(img, (160, 90)), cv2.COLOR_BGR2HSV)
    h = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
    return cv2.normalize(h, h).flatten()


class Analisador:
    def __init__(self, video: Path, fonte: Fonte, cache_arq: Path):
        self.video, self.fonte, self.cache_arq = video, fonte, cache_arq
        self.fps = min(fonte.fps, FPS_ANALISE_MAX)
        self.w = LARGURA_ANALISE
        self.h = int(round(fonte.altura * self.w / fonte.largura / 2)) * 2
        self.modelo = modelo_rosto()
        self.aviso = ""
        try:
            import cv2  # noqa: F401
        except ImportError:
            self.modelo, self.aviso = None, "OpenCV ausente"
        if self.modelo is None and not self.aviso:
            self.aviso = "modelo de rosto (YuNet) não encontrado"
        nome = self.modelo.name if self.modelo else ""
        self.cache = Cache.abrir(cache_arq, self.fps, self.w, self.h, nome)

    def amostra(self, t: float) -> int:
        return int(round(t * self.fps))

    def analisar(self, intervalos: list[tuple[float, float]], progresso=None) -> None:
        """Garante a análise dos intervalos (s no original); só o que falta."""
        if self.modelo is None:
            return
        import cv2

        # o modelo vai pela memória: a OpenCV no Windows não abre caminhos com acento
        modelo = np.frombuffer(self.modelo.read_bytes(), np.uint8)
        det = cv2.FaceDetectorYN.create("onnx", modelo, np.array([], np.uint8),
                                        (self.w, self.h), CONFIANCA_MIN, 0.3, 20)
        pendentes = []
        for t0, t1 in intervalos:
            pendentes += self.cache.faltando(self.amostra(t0), self.amostra(t1))
        total = sum(b - a + 1 for a, b in pendentes) or 1
        feito, proximo = 0, 0.25
        for a, b in pendentes:
            ini = max(a - 1, 0)  # uma amostra antes: para ver troca de plano na borda
            t_ini = ini / self.fps
            n = b - ini + 1
            cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t_ini:.4f}", "-i", str(self.video),
                   "-frames:v", str(n), "-vf", f"fps={self.fps},scale={self.w}:{self.h}",
                   "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    **_sem_janela())
            tam = self.w * self.h * 3
            anterior = None
            k = ini
            try:
                while k <= b:
                    buf = proc.stdout.read(tam)
                    if len(buf) < tam:
                        break
                    img = np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 3)
                    hist = _histograma(img)
                    if anterior is not None and k >= a:
                        if cv2.compareHist(anterior, hist, cv2.HISTCMP_CORREL) < LIMIAR_CENA:
                            self.cache.cenas.add(k)
                    anterior = hist
                    if k >= a:
                        _, faces = det.detect(img)
                        self.cache.rostos[k] = [
                            [round(float(f[0] + f[2] / 2) / self.w, 4),
                             round(float(f[1] + f[3] / 2) / self.h, 4),
                             round(float(f[2]) / self.w, 4), round(float(f[14]), 3)]
                            for f in (faces if faces is not None else [])
                            if f[2] / self.w >= ROSTO_MIN]
                        feito += 1
                        if progresso and feito / total >= proximo:
                            progresso(feito / total)
                            proximo += 0.25
                    k += 1
            finally:
                proc.stdout.close()
                proc.wait()
            # o fim do vídeo pode vir antes de b: marca só o que foi lido
            if k - 1 >= a:
                self.cache.marcar(a, k - 1)
        self.cache.salvar(self.cache_arq)

    # ---------- trajetória do quadro ----------

    def _alvos(self, ks: list[int]) -> np.ndarray:
        """Centro horizontal (0..1) do rosto escolhido em cada amostra de UM plano."""
        dets = [self.cache.rostos.get(k, []) for k in ks]
        todos = [f for fs in dets for f in fs]
        if not todos:
            return np.full(len(ks), np.nan)
        # pessoa dominante do plano: faixa horizontal com mais "peso" (área x confiança)
        faixas: dict[int, float] = {}
        for cx, _cy, lw, sc in todos:
            faixas[int(cx * 10)] = faixas.get(int(cx * 10), 0) + lw * lw * sc
        melhor = max(faixas, key=faixas.get)
        ref = np.mean([cx for cx, _cy, _w, _s in todos if int(cx * 10) == melhor])
        alvos = np.full(len(ks), np.nan)
        for n, fs in enumerate(dets):
            if not fs:
                continue
            f = min(fs, key=lambda f: abs(f[0] - ref))
            if abs(f[0] - ref) < 0.15:
                alvos[n] = f[0]
                ref = 0.8 * ref + 0.2 * f[0]  # acompanha a pessoa que se move
        return alvos

    def _suavizar(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        if n == 0:
            return x
        ok = ~np.isnan(x)
        if not ok.any():
            return np.full(n, 0.5)
        idx = np.arange(n)
        x = np.interp(idx, idx[ok], x[ok])  # buracos: liga os pontos (pontas: mantém)
        r = max(int(MEDIANA_S * self.fps / 2), 0)
        if r:
            pad = np.pad(x, r, mode="edge")
            x = np.array([np.median(pad[i:i + 2 * r + 1]) for i in range(n)])
        s = SIGMA_S * self.fps
        r = int(3 * s)
        if r:
            g = np.exp(-0.5 * (np.arange(-r, r + 1) / s) ** 2)
            g /= g.sum()
            x = np.convolve(np.pad(x, r, mode="edge"), g, mode="valid")
        return x

    def trajetoria(self, pedacos: list[tuple[float, float]], fps_saida: float,
                   largura_recorte: int) -> list[int]:
        """Posição x (pixels do original) do quadro em cada quadro do vídeo final.

        Pedaços vizinhos no original (separados só por uma pausa encurtada ou uma
        palavra tirada, sem troca de plano entre eles) usam UMA trajetória contínua:
        o quadro não dá pulinhos a cada corte do estilo enxuto.
        """
        W = self.fonte.largura
        maximo = W - largura_recorte
        xs: list[int] = []
        for grupo in self._grupos(pedacos):
            a = self.amostra(grupo[0][0])
            b = max(self.amostra(grupo[-1][1]), a)
            ks = list(range(a, b + 1))
            # planos dentro do trecho (o começo do grupo é sempre um plano novo)
            inicios = [0] + [i for i, k in enumerate(ks) if k in self.cache.cenas and i > 0]
            cx = np.empty(len(ks))
            for p, q in zip(inicios, inicios[1:] + [len(ks)]):
                cx[p:q] = self._suavizar(self._alvos(ks[p:q]))
            for t0, t1 in grupo:
                for m in range(max(int(round((t1 - t0) * fps_saida)), 1)):  # = render.quadros
                    i = min(max(int(round((t0 + m / fps_saida) * self.fps)) - a, 0), len(ks) - 1)
                    x = cx[i] * W - largura_recorte / 2
                    xs.append(int(min(max(round(x / 2) * 2, 0), maximo)))
        return xs

    def _grupos(self, pedacos: list[tuple[float, float]]) -> list[list[tuple[float, float]]]:
        grupos: list[list[tuple[float, float]]] = []
        for t0, t1 in pedacos:
            if grupos:
                u0, u1 = grupos[-1][-1]
                vao = range(self.amostra(u1), self.amostra(t0) + 1)
                if 0 <= t0 - u1 <= JUNTAR_S and not any(k in self.cache.cenas for k in vao):
                    grupos[-1].append((t0, t1))
                    continue
            grupos.append([(t0, t1)])
        return grupos

    def resumo_rostos(self, pedacos: list[tuple[float, float]]) -> tuple[float, int]:
        """(fração de amostras com rosto, trocas de plano) nos pedaços."""
        com = tot = 0
        cenas = 0
        for t0, t1 in pedacos:
            for k in range(self.amostra(t0), self.amostra(t1) + 1):
                tot += 1
                com += bool(self.cache.rostos.get(k))
                cenas += k in self.cache.cenas
        return (com / tot if tot else 0.0), cenas


def _sem_janela() -> dict:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def comandos_recorte(xs: list[int], fps: float, nome: str = "crop@quadro") -> str:
    """Arquivo do filtro sendcmd: muda o x do recorte só quando ele muda."""
    linhas, ultimo = [], None
    for m, x in enumerate(xs):
        if x != ultimo:
            linhas.append(f"{m / fps:.4f} {nome} x {x};")
            ultimo = x
    return "\n".join(linhas) + "\n"


__all__ = ["Analisador", "Fonte", "comandos_recorte", "modelo_rosto", "recorte_9x16", "sondar"]
