"""Linha de comando do editor (usada pelo plugin do Claude Code).

    claudeedita motores                       # lista motores e disponibilidade
    claudeedita transcrever VIDEO [--motor auto|groq|local-turbo|...]
    claudeedita comparar VIDEO --motores groq,local-turbo,whisperx-turbo
    claudeedita diagnostico [--rapido] [--testar-gpu]   # confere a instalação
    claudeedita atualizar [--arquivo PACOTE.zip]         # atualização segura
    claudeedita voltar-versao                            # volta para a versão anterior
    claudeedita versoes                                  # versões instaladas
    claudeedita desinstalar [--modelos] [--chave-groq]   # usado pelo desinstalador
    claudeedita registrar-plugin                         # liga ao Claude Code

Edição (Etapas 2–4; o Claude escolhe os trechos, o programa executa):
    claudeedita preparar VIDEO        # projeto + transcrição + roteiro numerado
    claudeedita plano [PROJETO]       # confere trabalho/edicao.json
    claudeedita previa [PROJETO]      # prévia 540x960 para o usuário aprovar
    claudeedita exportar [PROJETO]    # final 1080x1920 (só depois da prévia)
    claudeedita corrigir [PROJETO] --de N --ate M (--texto "..." | --confirmar)
    claudeedita roteiro [PROJETO] | projetos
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


def texto_com_tempos(t) -> str:
    """Uma linha por segmento, '[mm:ss] texto', com o texto exatamente como transcrito."""
    linhas = [f"Motor: {t.motor} | duração: {t.duracao_audio:.0f} s | idioma: {t.idioma}", ""]
    for s in t.segmentos:
        m, seg = divmod(int(s.inicio), 60)
        linhas.append(f"[{m:02d}:{seg:02d}] {s.texto.strip()}")
    return "\n".join(linhas) + "\n"


def cmd_transcrever(args) -> int:
    _transcrever_projeto(args)
    return 0


def _transcrever_projeto(args) -> Projeto:
    p = _projeto(args)
    motores = "auto" if args.motor == "auto" else args.motor.split(",")
    t = transcricao.transcrever(p.audio, motores, alinhar=not args.sem_alinhar)
    destino = p.caminho_seguro("trabalho/transcricao.json")
    t.salvar(destino)
    p.caminho_seguro("trabalho/transcricao.txt").write_text(texto_com_tempos(t),
                                                           encoding="utf-8")
    p.conferir_original()
    print(f"Motor usado: {t.motor} ({t.tempo_processamento:.0f} s)\nSalvo em: {destino}")
    return p


def cmd_preparar(args) -> int:
    from .edicao import fluxo

    p = _transcrever_projeto(args)
    r = fluxo.gerar_roteiro(p)
    print(f"Roteiro numerado: {r}\nEscreva o plano em: {p.trabalho / 'edicao.json'}")
    _alerta_roteiro(r)
    return 0


def _alerta_roteiro(r: Path) -> None:
    """Repete na tela o ALERTA de fala não transcrita, se o roteiro tiver."""
    linhas = r.read_text(encoding="utf-8").splitlines()
    for k, linha in enumerate(linhas):
        if linha.startswith("ALERTA"):
            print("AVISO " + linha[len("ALERTA: "):])
            for extra in linhas[k + 1:]:
                if not extra.strip():
                    break
                print("  " + extra)
            return


def _fluxo(args):
    from .edicao import fluxo

    base = Path(args.pasta_projetos) if args.pasta_projetos else None
    return fluxo, fluxo.resolver_projeto(getattr(args, "projeto", None), base)


def cmd_roteiro(args) -> int:
    fluxo, p = _fluxo(args)
    r = fluxo.gerar_roteiro(p)
    print(f"Roteiro numerado: {r}")
    _alerta_roteiro(r)
    return 0


def cmd_corrigir(args) -> int:
    fluxo, p = _fluxo(args)
    if (args.texto is None) == (not args.confirmar):
        print('FALHA use --texto "o que foi dito" OU --confirmar (o texto já está certo)')
        return 1
    c, fora = fluxo.corrigir(p, args.de, args.ate, None if args.confirmar else args.texto)
    for x in fora:
        print(f"Substituída: #{x.de}–#{x.ate} \"{x.texto}\"")
    if c.tipo == "confirmação":
        print(f"OK confirmado pelo usuário: #{c.de}–#{c.ate} \"{c.texto}\"")
    else:
        print(f"OK texto corrigido: #{c.de}–#{c.ate} \"{c.original}\" → \"{c.texto}\" "
              "(só o texto; o áudio continua o original)")
    print(f"Roteiro atualizado: {p.trabalho / 'roteiro.txt'}")
    return 0


def cmd_plano(args) -> int:
    from .edicao import plano

    fluxo, p = _fluxo(args)
    print(f"Projeto: {p.pasta}")
    try:
        pl = fluxo.conferir_plano(p)
    except plano.PlanoInvalido as e:
        print(f"FALHA {e}")
        return 1
    print(plano.resumo(pl), end="")
    return 0 if pl.ok else 1


def _renderizar(args, qual: str) -> int:
    from .edicao import plano, render

    fluxo, p = _fluxo(args)
    print(f"Projeto: {p.pasta}")
    try:
        res = (fluxo.previa if qual == "previa" else fluxo.exportar)(p)
    except (fluxo.ErroFluxo, plano.PlanoInvalido, render.ErroRender) as e:
        print(f"FALHA {e}")
        return 1
    print(f"OK {'Prévia' if qual == 'previa' else 'Vídeo final'}: {res.arquivo}")
    print(f"   {res.duracao:.1f} s | enquadramento: {res.rosto} | feito em {res.segundos:.0f} s")
    if qual == "previa":
        esc = getattr(res, "escuta", None)
        if esc is not None and esc.ouviu:
            print(f"   Escuta da prévia ({esc.motor}): "
                  + (f"{len(esc.novos)} corte(s) acertado(s); " if esc.novos else "")
                  + ("nada fora do plano" if not esc.avisos else f"{len(esc.avisos)} aviso(s)"))
        for i in (esc.infos if esc is not None else []):
            print(f"   ouvido: {i}")
        for a in (esc.avisos if esc is not None else []):
            print(f"AVISO {a}")
        if (p.saida / "previa_quadros.jpg").is_file():
            print(f"   Quadros para conferir o enquadramento: {p.saida / 'previa_quadros.jpg'}")
        print("   Mostre a prévia ao usuário; exporte só depois que ele aprovar.")
    return 0


def cmd_previa(args) -> int:
    return _renderizar(args, "previa")


def cmd_exportar(args) -> int:
    return _renderizar(args, "exportar")


def cmd_projetos(args) -> int:
    from .edicao import fluxo

    itens = fluxo.listar(Path(args.pasta_projetos) if args.pasta_projetos else None)
    for pasta, dados in itens[:20]:
        final = sorted(pasta.glob("saida/*_9x16.mp4")) + sorted(pasta.glob("saida/*_16x9.mp4"))
        estado = ("final pronto" if any("previa" not in f.name for f in final)
                  else "prévia feita" if (pasta / "saida" / "previa.json").is_file()
                  else "plano escrito" if (pasta / "trabalho" / "edicao.json").is_file()
                  else "transcrito" if (pasta / "trabalho" / "transcricao.json").is_file()
                  else "criado")
        print(f"{pasta.name}  [{estado}]  {Path(dados.get('original', '')).name}")
    if not itens:
        print("nenhum projeto ainda")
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


def _pasta_inst() -> Path:
    from . import config

    inst = config.pasta_instalacao()
    if not inst:
        raise SystemExit("Este comando só funciona no editor instalado (use o atalho do menu "
                         "Iniciar ou o claudeedita.cmd da pasta de instalação).")
    return inst


def cmd_atualizar(args) -> int:
    from .instalacao import atualizacao, registro

    inst = _pasta_inst()
    registro.iniciar(inst)
    logging.getLogger("claudeedita").propagate = False  # detalhes só no arquivo de registro
    try:
        atualizacao.atualizar(inst, Path(args.arquivo) if args.arquivo else None, args.sha256)
    except atualizacao.ErroAtualizacao as e:
        print(f"FALHA {e}")
        return 1
    return 0


def cmd_voltar_versao(_args) -> int:
    from .instalacao import versoes

    inst = _pasta_inst()
    try:
        v = versoes.reverter(inst)
    except versoes.ErroVersao as e:
        print(f"FALHA {e}")
        return 1
    print(f"OK Agora o editor usa a versão {v}. Para desfazer, rode 'Voltar versão' de novo.")
    return 0


def cmd_versoes(_args) -> int:
    from .instalacao import versoes

    inst = _pasta_inst()
    uso, ant = versoes.em_uso(inst), versoes.anterior(inst)
    for nome, ok in versoes.listar(inst):
        marca = " (em uso)" if nome == uso else " (anterior)" if nome == ant else ""
        print(f"{nome}{marca}{'' if ok else ' [incompleta]'}")
    return 0


def cmd_desinstalar(args) -> int:
    from .instalacao import desinstalacao

    inst = _pasta_inst()
    try:
        res = desinstalacao.executar(inst, remover_modelos=args.modelos,
                                     remover_chave=args.chave_groq)
    except desinstalacao.ErroDesinstalacao as e:
        print(f"FALHA {e}")
        return 1
    if res.plugin:
        print(res.plugin)
    print("Apagados: " + (", ".join(res.apagados) or "nada"))
    for m in res.mantidos:
        print(f"Mantido: {m}")
    if args.chave_groq:
        print("Chave da Groq " + ("apagada" if res.chave_apagada else "não encontrada"))
    return 0


def cmd_registrar_plugin(_args) -> int:
    from .instalacao import plugin, versoes

    inst = _pasta_inst()
    v = versoes.em_uso(inst)
    if not v:
        print("FALHA nenhuma versão completa instalada")
        return 1
    res = plugin.registrar(inst, v)
    print(("OK " if res.ok else "FALHA ") + res.mensagem)
    return 0 if res.ok else 1


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="claudeedita")
    ap.add_argument("--pasta-projetos", help="onde criar os projetos (padrão: pasta Projetos da instalação)")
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
    a = sub.add_parser("atualizar")
    a.add_argument("--arquivo", help="pacote .zip local (exige o SHA256SUMS ao lado)")
    a.add_argument("--sha256", help="impressão digital esperada do pacote local")
    a.set_defaults(f=cmd_atualizar)
    sub.add_parser("voltar-versao").set_defaults(f=cmd_voltar_versao)
    sub.add_parser("versoes").set_defaults(f=cmd_versoes)
    u = sub.add_parser("desinstalar")
    u.add_argument("--modelos", action="store_true", help="apaga também os modelos")
    u.add_argument("--chave-groq", action="store_true", help="apaga também a chave da Groq")
    u.set_defaults(f=cmd_desinstalar)
    sub.add_parser("registrar-plugin").set_defaults(f=cmd_registrar_plugin)
    pr = sub.add_parser("preparar", help="projeto + transcrição + roteiro numerado")
    pr.add_argument("video")
    pr.add_argument("--motor", default="auto")
    pr.add_argument("--sem-alinhar", action="store_true")
    pr.set_defaults(f=cmd_preparar)
    for nome, func in (("roteiro", cmd_roteiro), ("plano", cmd_plano), ("previa", cmd_previa),
                       ("exportar", cmd_exportar)):
        x = sub.add_parser(nome)
        x.add_argument("projeto", nargs="?", help="pasta do projeto (padrão: o mais recente)")
        x.set_defaults(f=func)
    co = sub.add_parser("corrigir", help="corrige (ou confirma) o TEXTO de palavras duvidosas")
    co.add_argument("projeto", nargs="?", help="pasta do projeto (padrão: o mais recente)")
    co.add_argument("--de", type=int, required=True, help="primeira palavra (número do roteiro)")
    co.add_argument("--ate", type=int, required=True, help="última palavra")
    co.add_argument("--texto", help="o que foi dito de verdade (confirmado pelo usuário)")
    co.add_argument("--confirmar", action="store_true", help="o texto transcrito está certo")
    co.set_defaults(f=cmd_corrigir)
    sub.add_parser("projetos").set_defaults(f=cmd_projetos)
    args = ap.parse_args(argv)
    from .edicao.fluxo import ErroFluxo
    from .projeto import OriginalAlterado

    try:
        return args.f(args)
    except (ErroFluxo, OriginalAlterado) as e:
        print(f"FALHA {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
