"""Etapas 3b e 4: monta o vídeo (prévia leve ou final) com o FFmpeg.

Formato vertical (padrão): 9:16 com o quadro seguindo o rosto. Formato horizontal:
a mesma edição em 16:9, com o quadro inteiro, sem recorte nem rastreio.

Uma única passada do FFmpeg:
- cada pedaço do plano é lido direto do original (que só é LIDO, nunca escrito),
  com os cortes alinhados aos quadros do vídeo, para o som não "escorregar";
- 12 ms de fade no som em cada corte (sem estalo);
- os pedaços são emendados e o quadro 9:16 segue o rosto (filtro crop
  comandado por um arquivo de posições);
- volume padronizado para redes sociais (-14 LUFS);
- H.264 + AAC em MP4, com o índice no começo (abre rápido no celular).

O arquivo é gravado com outro nome e só renomeado no fim: um vídeo pela
metade nunca fica com cara de pronto.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import rosto
from .plano import Plano

log = logging.getLogger(__name__)

FADE = 0.012


@dataclass(frozen=True)
class Perfil:
    nome: str
    largura: int
    altura: int
    fps_max: float
    preset: str
    crf: int
    audio_kbps: int
    vertical: bool = True  # False: o plano inteiro (16:9), sem recorte nem rastreio do rosto

    @property
    def sufixo(self) -> str:
        return "9x16" if self.vertical else "16x9"


PREVIA = Perfil("previa", 540, 960, 30, "veryfast", 28, 96)
FINAL = Perfil("final", 1080, 1920, 60, "medium", 18, 192)
PREVIA_H = Perfil("previa", 960, 540, 30, "veryfast", 28, 96, vertical=False)
FINAL_H = Perfil("final", 1920, 1080, 60, "medium", 18, 192, vertical=False)


def perfis(formato: str) -> tuple[Perfil, Perfil]:
    """(prévia, final) do formato escolhido no plano."""
    return (PREVIA_H, FINAL_H) if formato == "horizontal" else (PREVIA, FINAL)


class ErroRender(RuntimeError):
    pass


def assinatura(plano: Plano) -> str:
    """Identifica os cortes do plano (o texto do motivo não conta)."""
    cortes = [[p.de, p.ate, p.inicio, p.fim] for p in plano.pedacos]
    if getattr(plano, "formato", "vertical") != "vertical":  # trocar o formato pede prévia nova
        cortes.append(plano.formato)
    return hashlib.sha256(json.dumps(cortes).encode()).hexdigest()


def _grade(t: float, fps: float, para_fora: int, limite: float | None = None) -> float:
    """Alinha o corte a um quadro, para o lado do silêncio, sem passar do `limite`.

    para_fora = -1 no começo de um pedaço (arredonda para trás), +1 no fim (para frente).
    `limite` = fim da palavra anterior (começo) ou começo da seguinte (fim): arredondar
    para fora não pode invadir uma palavra que ficou de fora; aí arredonda para dentro.
    """
    import math

    x = t * fps
    fora = math.floor(x + 1e-6) if para_fora < 0 else math.ceil(x - 1e-6)
    dentro = math.ceil(x - 1e-6) if para_fora < 0 else math.floor(x + 1e-6)
    q = fora
    if limite is not None and (fora / fps < limite - 1e-6 if para_fora < 0
                               else fora / fps > limite + 1e-6):
        q = dentro
    return max(q, 0) / fps


def _limites(plano: Plano, palavras) -> list[tuple[float | None, float | None]]:
    """Para cada pedaço: fim da palavra anterior e começo da seguinte no original."""
    saida = []
    for p in plano.pedacos:
        antes = palavras[p.de - 1].fim if palavras and 0 < p.de <= len(palavras) else None
        depois = palavras[p.ate + 1].inicio if palavras and p.ate + 1 < len(palavras) else None
        saida.append((antes, depois))
    return saida


def quadros(dur: float, fps: float) -> int:
    """Quadros de saída de um pedaço (a mesma conta na trajetória do rosto e no FFmpeg)."""
    return max(int(round(dur * fps)), 1)


def montar_comando(original: Path, fonte: rosto.Fonte, pedacos: list[tuple[float, float]],
                   perfil: Perfil, x0: int, saida: Path, arquivo_cmd: str) -> list[str]:
    fps = min(fonte.fps, perfil.fps_max)
    cw, ch = rosto.recorte_9x16(fonte)
    y0 = (fonte.altura - ch) // 2
    cmd = ["ffmpeg", "-y", "-v", "error", "-nostdin", "-progress", "pipe:1", "-nostats"]
    for t0, t1 in pedacos:
        cmd += ["-ss", f"{t0:.4f}", "-t", f"{t1 - t0:.4f}", "-i", str(original)]
    partes = []
    pares = ""
    for i, (t0, t1) in enumerate(pedacos):
        # cada pedaço com um número EXATO de quadros e o som com a mesma duração: sem isso,
        # o FFmpeg pode dar um quadro a mais ou a menos por pedaço e, com dezenas de cortes
        # (estilo enxuto), o vídeo cresce e o quadro do rosto escorrega no tempo
        n = quadros(t1 - t0, fps)
        dur = n / fps
        partes.append(f"[{i}:v:0]fps={fps},setpts=PTS-STARTPTS,"
                      f"tpad=stop_mode=clone:stop_duration=0.5,trim=end_frame={n},"
                      f"setpts=PTS-STARTPTS[v{i}]")
        partes.append(f"[{i}:a:0]aresample=48000,asetpts=PTS-STARTPTS,apad=pad_dur=0.5,"
                      f"atrim=end_sample={round(dur * 48000)},asetpts=PTS-STARTPTS,"
                      f"afade=t=in:d={FADE},afade=t=out:st={max(dur - FADE, 0):.4f}:d={FADE}[a{i}]")
        pares += f"[v{i}][a{i}]"
    partes.append(f"{pares}concat=n={len(pedacos)}:v=1:a=1[vc][ac]")
    if perfil.vertical:
        partes.append(f"[vc]sendcmd=f={arquivo_cmd},crop@quadro=w={cw}:h={ch}:x={x0}:y={y0},"
                      f"scale={perfil.largura}:{perfil.altura}:flags=lanczos,setsar=1,"
                      f"format=yuv420p[vo]")
    else:  # horizontal: o quadro inteiro, com faixas se o original não for 16:9
        w, h = perfil.largura, perfil.altura
        partes.append(f"[vc]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,"
                      f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[vo]")
    partes.append("[ac]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[ao]")
    cmd += ["-filter_complex", ";".join(partes), "-map", "[vo]", "-map", "[ao]",
            "-c:v", "libx264", "-preset", perfil.preset, "-crf", str(perfil.crf),
            "-profile:v", "high", "-c:a", "aac", "-b:a", f"{perfil.audio_kbps}k", "-ac", "2",
            "-movflags", "+faststart", "-f", "mp4", str(saida)]
    return cmd


def _rodar(cmd: list[str], cwd: Path, duracao: float, log_arq: Path, avisar) -> None:
    with log_arq.open("w", encoding="utf-8", errors="replace") as err:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=err, text=True,
                                encoding="utf-8", errors="replace", **rosto._sem_janela())
        proximo = 0.1
        for linha in proc.stdout:
            if linha.startswith("out_time_us=") and duracao > 0:
                try:
                    feito = int(linha.split("=", 1)[1]) / 1e6 / duracao
                except ValueError:
                    continue
                if feito >= proximo:
                    avisar(f"  montando: {min(feito, 1):.0%}")
                    proximo += 0.1
        codigo = proc.wait()
    if codigo != 0:
        fim = log_arq.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-5:]
        raise ErroRender("o FFmpeg falhou: " + " | ".join(fim))


def conferir_saida(arq: Path, perfil: Perfil, duracao: float) -> list[str]:
    """Problemas no arquivo gerado (vazio = tudo certo)."""
    f = rosto.sondar(arq)
    erros = []
    if (f.largura, f.altura) != (perfil.largura, perfil.altura):
        erros.append(f"tamanho {f.largura}x{f.altura}, esperado {perfil.largura}x{perfil.altura}")
    if not f.tem_audio:
        erros.append("o vídeo saiu sem som")
    if abs(f.duracao - duracao) > 0.3:
        erros.append(f"duração {f.duracao:.2f}s, esperado {duracao:.2f}s")
    return erros


def folha_de_quadros(video: Path, destino: Path, duracao: float, n: int = 12,
                     vertical: bool = True) -> None:
    """12 quadros do vídeo numa imagem (o Claude olha o enquadramento por ela)."""
    cols = 6 if vertical else 4
    tam = "180:320" if vertical else "320:180"
    linhas = (n + cols - 1) // cols
    passo = max(duracao / n, 0.1)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", str(video), "-vf",
         f"fps=1/{passo:.3f},scale={tam},tile={cols}x{linhas}:padding=4:color=white",
         "-frames:v", "1", "-q:v", "4", str(destino)],
        check=True, capture_output=True, **rosto._sem_janela())


def _com_vaos(pedacos: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Intervalos a analisar: pedaços próximos viram um só (os vãos curtos entram)."""
    saida: list[list[float]] = []
    for t0, t1 in sorted(pedacos):
        if saida and t0 - saida[-1][1] <= rosto.JUNTAR_S:
            saida[-1][1] = max(saida[-1][1], t1)
        else:
            saida.append([t0, t1])
    return [(a, b) for a, b in saida]


@dataclass
class Resultado:
    arquivo: Path
    duracao: float
    rosto: str  # resumo do enquadramento
    segundos: float
    # (pedaço do plano, início, fim) no original, na ordem do vídeo, e o fps da saída:
    # é o mapa entre o tempo do vídeo gerado e o do original (usado pela escuta)
    mapa: list = field(default_factory=list)
    fps: float = 30.0
    escuta: object = None  # resultado da escuta da prévia (edicao.escuta.Escuta)


def renderizar(original: Path, plano: Plano, perfil: Perfil, trabalho: Path, destino: Path,
               avisar=print, palavras=None) -> Resultado:
    if not plano.ok:
        raise ErroRender("o plano tem falhas; corrija o edicao.json e rode 'plano' de novo")
    inicio = time.perf_counter()
    fonte = rosto.sondar(original)
    if not fonte.tem_audio:
        raise ErroRender("o vídeo original não tem som")
    # cortes alinhados aos quadros do original: som e imagem com a mesma duração
    mapa = [(k, _grade(p.inicio, fonte.fps, -1, la), _grade(p.fim, fonte.fps, +1, ld))
            for k, (p, (la, ld)) in enumerate(zip(plano.pedacos, _limites(plano, palavras)))]
    mapa = [(k, a, b) for k, a, b in mapa if b - a >= 1 / fonte.fps]
    pedacos = [(a, b) for _k, a, b in mapa]
    fps = min(fonte.fps, perfil.fps_max)
    duracao = sum(quadros(b - a, fps) for a, b in pedacos) / fps
    cw, _ch = rosto.recorte_9x16(fonte)

    an = None
    xs = [0]
    arquivo_cmd = f"recorte_{perfil.nome}.cmd"
    if perfil.vertical:
        an = rosto.Analisador(original, fonte, trabalho / "rostos.json")
        if an.aviso:
            avisar(f"AVISO {an.aviso}: o quadro 9:16 fica no centro do vídeo")
        elif cw < fonte.largura:
            avisar("  procurando o rosto nos trechos usados…")
            an.analisar(_com_vaos(pedacos), lambda f: avisar(f"  rosto: {f:.0%}"))
        xs = an.trajetoria(pedacos, fps, cw) if cw < fonte.largura else []
        if not xs:
            xs = [(fonte.largura - cw) // 2]
        (trabalho / arquivo_cmd).write_text(rosto.comandos_recorte(xs, fps), encoding="utf-8")

    temp = destino.with_name(destino.stem + ".parcial.mp4")
    cmd = montar_comando(original, fonte, pedacos, perfil, xs[0], temp, arquivo_cmd)
    avisar(f"  montando {perfil.largura}x{perfil.altura}, {duracao:.1f}s…")
    try:
        _rodar(cmd, trabalho, duracao, trabalho / f"ffmpeg_{perfil.nome}.log", avisar)
        erros = conferir_saida(temp, perfil, duracao)
        if erros:
            raise ErroRender("o vídeo gerado não confere: " + "; ".join(erros))
        os.replace(temp, destino)
    finally:
        if temp.exists():
            temp.unlink()
    if not perfil.vertical:
        resumo = "horizontal: o quadro inteiro, sem recorte nem rastreio do rosto"
        return Resultado(destino, duracao, resumo, time.perf_counter() - inicio, mapa, fps)
    frac, cenas = an.resumo_rostos(pedacos)
    if an.aviso:
        resumo = f"sem rastreio ({an.aviso}): quadro central"
    elif cw >= fonte.largura:
        resumo = "o original já é vertical: sem recorte lateral"
    else:
        resumo = f"rosto encontrado em {frac:.0%} do tempo; {cenas} troca(s) de plano"
        if frac < 0.5:
            resumo += (" — AVISO: pouco rosto; onde não há rosto o quadro fica no centro "
                       "(confira a folha de quadros)")
    return Resultado(destino, duracao, resumo, time.perf_counter() - inicio, mapa, fps)
