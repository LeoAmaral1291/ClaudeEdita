"""Linha de comando do editor (usada pelo plugin do Claude Code).

    claudeedita motores                       # lista motores e disponibilidade
    claudeedita transcrever VIDEO [--motor auto|groq|local-turbo|...]
    claudeedita comparar VIDEO --motores groq,local-turbo,whisperx-turbo
    claudeedita diagnostico [--rapido] [--testar-gpu]   # confere a instalação
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import comparar, transcricao
from .projeto import Projeto


def _projeto(args) -> Projeto:
    base = Path(args.pasta_projetos) if args.pasta_projetos else None
    p = Projeto.criar(Path(args.video), base)
    print(f"Projeto: {p.pasta}")
    p.extrair_audio()
    return p


def cmd_motores(_args) -> int:
    for nome in transcricao.MOTORES:
        m = transcricao.criar(nome)
        ok, motivo = m.disponivel()
        print(f"{'✅' if ok else '❌'} {nome:16} {'nuvem' if m.nuvem else 'local'}  {motivo}")
    return 0


def cmd_transcrever(args) -> int:
    p = _projeto(args)
    motores = "auto" if args.motor == "auto" else args.motor.split(",")
    t = transcricao.transcrever(p.audio, motores, alinhar=not args.sem_alinhar)
    destino = p.caminho_seguro("trabalho/transcricao.json")
    t.salvar(destino)
    p.conferir_original()
    print(f"Motor usado: {t.motor} ({t.tempo_processamento:.0f} s)\nSalvo em: {destino}")
    return 0


def cmd_comparar(args) -> int:
    p = _projeto(args)
    resultados = []
    for nome in args.motores.split(","):
        print(f"→ {nome}...", flush=True)
        try:
            t = transcricao.transcrever(p.audio, [nome], alinhar=not args.sem_alinhar)
        except transcricao.MotorIndisponivel as e:
            print(f"  pulado: {e}")
            continue
        t.salvar(p.caminho_seguro(f"trabalho/transcricao_{nome}.json"))
        print(f"  {t.tempo_processamento:.0f} s")
        resultados.append(t)
    rel = p.caminho_seguro("saida/comparacao_motores.md")
    rel.write_text(comparar.relatorio(resultados), encoding="utf-8")
    p.conferir_original()
    print(f"Relatório: {rel}")
    return 0 if resultados else 1


def cmd_diagnostico(args) -> int:
    from .instalacao import diagnostico

    return diagnostico.executar(rapido=args.rapido, testar_gpu=args.testar_gpu)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="claudeedita")
    ap.add_argument("--pasta-projetos", help="onde criar os projetos (padrão: Documentos)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("motores").set_defaults(f=cmd_motores)
    t = sub.add_parser("transcrever")
    t.add_argument("video")
    t.add_argument("--motor", default="auto")
    t.add_argument("--sem-alinhar", action="store_true")
    t.set_defaults(f=cmd_transcrever)
    c = sub.add_parser("comparar")
    c.add_argument("video")
    c.add_argument("--motores", default="groq,local-turbo,whisperx-turbo")
    c.add_argument("--sem-alinhar", action="store_true")
    c.set_defaults(f=cmd_comparar)
    d = sub.add_parser("diagnostico")
    d.add_argument("--rapido", action="store_true", help="sem a transcrição de teste")
    d.add_argument("--testar-gpu", action="store_true", help="refaz o teste real da placa")
    d.set_defaults(f=cmd_diagnostico)
    args = ap.parse_args(argv)
    return args.f(args)


if __name__ == "__main__":
    sys.exit(main())
