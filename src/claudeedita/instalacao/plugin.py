"""Plugin do ClaudeEdita para o Claude Code (Etapa 1B / M5; edição nas Etapas 2–4).

Comandos:  /claudeedita:diagnostico, /claudeedita:transcrever <vídeo>,
           /claudeedita:editar <vídeo> e /claudeedita:exportar [projeto]

O plugin é gerado DENTRO da pasta escolhida (<pasta>/programa/plugin) e só
contém texto: comandos (/claudeedita:...) que mandam o Claude rodar o lançador da
instalação (<pasta>/claudeedita.cmd). É o lançador que acha a versão em uso,
os modelos e a configuração e mantém caches e temporários dentro da pasta.

Registro: `claude plugin marketplace add <pasta>/programa/plugin` + `claude
plugin install claudeedita@claudeedita-local`. O próprio Claude Code guarda
uma cópia desses arquivos de texto (poucos KB) na configuração dele
(~/.claude/plugins), como faz com qualquer plugin. Nada de modelos, caches
ou chaves vai para lá.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("claudeedita.plugin")

NOME = "claudeedita"
MARKETPLACE = "claudeedita-local"
ID = f"{NOME}@{MARKETPLACE}"
COMANDOS = ("diagnostico", "transcrever", "editar", "exportar")

PRIVACIDADE = """\
## Privacidade (obrigatório)
- Nunca peça, mostre, copie ou procure a chave da Groq. Ela fica no Gerenciador de
  Credenciais do Windows e o editor a lê sozinho. Se o usuário quiser configurá-la,
  oriente: menu Iniciar → "ClaudeEdita – Instalador" → campo da Groq.
- Não abra nem mostre os arquivos de registro inteiros, o config.json ou pastas
  pessoais além do necessário para este comando.
- Não instale pacotes, não baixe modelos e não altere arquivos da pasta do editor por
  conta própria; se algo estiver quebrado, oriente o atalho "ClaudeEdita – Instalador".
"""

DIAGNOSTICO = """\
---
description: Confere a instalação do ClaudeEdita (versão em uso, FFmpeg, modelos, placa de vídeo) e faz uma transcrição de teste
argument-hint: "[--rapido]"
---
Rode o diagnóstico do ClaudeEdita instalado em `{pasta}`.

Execute UM comando no terminal (sem --rapido leva de 1 a 2 minutos):
- Git Bash: `"{lancador_posix}" diagnostico $ARGUMENTS`
- PowerShell: `& "{lancador}" diagnostico $ARGUMENTS`
- Prompt de Comando: `"{lancador}" diagnostico $ARGUMENTS`

Cada linha da saída começa com OK, AVISO ou FALHA. Depois de rodar:
1. Responda em português, curto: primeiro as FALHAS (com o que fazer), depois os
   AVISOS, depois um resumo do que está OK (versão em uso, placa/processador,
   modelos, FFmpeg, resultado da transcrição de teste).
2. Se o lançador disser que não há versão completa, ou o arquivo não existir, oriente
   abrir o atalho "ClaudeEdita – Instalador" no menu Iniciar.

{privacidade}"""

TRANSCREVER = """\
---
description: Transcreve um vídeo com o ClaudeEdita, fiel à fala espontânea; o vídeo original nunca é alterado
argument-hint: "<caminho do vídeo> [--motor auto|groq|local-large] [--sem-alinhar]"
---
Pedido: $ARGUMENTS

ClaudeEdita instalado em `{pasta}`. Os projetos ficam em `{pasta_projetos}`.

1. Se nenhum vídeo foi informado, pergunte qual é (caminho completo). Confira que o
   arquivo existe, sem abri-lo nem alterá-lo.
2. Execute UM comando no terminal, com o caminho do vídeo entre aspas (pode levar
   alguns minutos; não interrompa):
   - Git Bash: `"{lancador_posix}" transcrever "<vídeo>" [opções]`
   - PowerShell: `& "{lancador}" transcrever "<vídeo>" [opções]`
   - Prompt de Comando: `"{lancador}" transcrever "<vídeo>" [opções]`
   Sem opções, o editor escolhe o motor sozinho (Groq se houver chave; senão o local).
3. A saída mostra "Projeto: <pasta>", "Motor usado: ..." e "Salvo em: .../transcricao.json".
   Leia o arquivo `trabalho/transcricao.txt` desse projeto (texto com tempos) e mostre:
   o motor usado, a duração e o texto.
4. Mostre o texto EXATAMENTE como foi transcrito. A fala espontânea é preservada de
   propósito: não corrija gramática, não troque "tava", "pra", "né", não remova
   repetições, gaguejos, hesitações ou falsos começos, não resuma no lugar do texto.
   Se notar repetições ou hesitações, apenas aponte onde estão; nada é removido sem a
   decisão do usuário.
5. Este comando só transcreve: não corte, não edite e não gere vídeo aqui. Para
   montar o vídeo editado, o usuário usa /claudeedita:editar.
   Nunca mova, renomeie ou altere o vídeo original.
6. Se falhar, mostre a mensagem e sugira rodar /claudeedita:diagnostico.

{privacidade}"""

EDITAR = """\
---
description: Edita um vídeo em UM vídeo curto (30–90 s), vertical 9:16 seguindo o rosto ou horizontal 16:9 sem rastreio, que responde à pergunta central do vídeo; o Claude edita como um bom editor humano e o usuário aprova a prévia antes do final
argument-hint: "<caminho do vídeo ou pasta do projeto> [o que o usuário quer destacar] [horizontal] [natural]"
---
Pedido: $ARGUMENTS

ClaudeEdita instalado em `{pasta}`. Os projetos ficam em `{pasta_projetos}`.
Você é o EDITOR: um bom editor humano, não um algoritmo que só tira silêncio e encurta
frases. O programa executa e confere o que você decidir.
Comando do editor (use a forma do seu terminal; caminhos sempre entre aspas):
- Git Bash: `"{lancador_posix}" <comando> ...`
- PowerShell: `& "{lancador}" <comando> ...`
- Prompt de Comando: `"{lancador}" <comando> ...`

## Regra inegociável
Cortar palavras NUNCA pode mudar o sentido do que a pessoa disse. Na dúvida, mantenha.
Nunca junte pedaços que façam a pessoa dizer algo que ela não disse. Não invente nem
presuma palavras: o que estiver duvidoso, pergunte.

## Passo a passo
1. Se não houver vídeo nem projeto no pedido, pergunte qual é. Para continuar um
   projeto existente, rode `projetos` e use a pasta dele (pule o passo 2).
2. Rode `preparar "<vídeo>"` (transcreve; leva alguns minutos, não interrompa). A saída
   mostra "Projeto: <pasta>". Guarde essa pasta: todos os comandos seguintes recebem ela.
3. Leia o arquivo `<projeto>/trabalho/roteiro.txt` INTEIRO, até a última linha, inclusive
   o que vem depois de um ALERTA de fala não transcrita (a conversa continua depois do
   buraco). Cada palavra tem um número (`120:tava`), com pausas (⏸), sons sem palavra (♪),
   palavras duvidosas `(?)`, textos corrigidos `«…»` e, no fim, os TRECHOS DUVIDOSOS e as
   marcações da fala (muletas, repetições, gaguejos, falsos começos).
4. ANTES de escolher qualquer trecho, mande ao usuário UMA mensagem com:
   - a PERGUNTA CENTRAL (ou ideia principal) do vídeo, em uma frase, e a resposta que o
     vídeo dá, em uma ou duas frases, como você entendeu;
   - os TRECHOS DUVIDOSOS marcados IMPORTANTE que você pretende usar, e qualquer frase
     que não faça sentido no contexto (nome, conceito, número): mostre o texto do motor e
     pergunte o que foi dito de verdade. Não sugira a resposta como se fosse certa;
   - se houver ALERTA de fala não transcrita, diga onde fica e que essa parte não aparece
     no roteiro (ele pode querer `preparar "<vídeo>" --motor groq`, se tiver chave);
   - o FORMATO, se o pedido não disse: vertical 9:16 com o quadro seguindo o rosto
     (padrão) ou horizontal 16:9 com o quadro inteiro, sem rastreio. A edição é a mesma
     nos dois; muda só o quadro.
   Espere a resposta. Para cada palavra que ele esclarecer, rode
   `corrigir "<projeto>" --de N --ate M --texto "o que foi dito"` (ou `--confirmar`, se o
   texto já estava certo). Isso muda só o texto de referência, nunca o áudio, e fica
   registrado com o original em `trabalho/correcoes.json`.
5. Monte a história em torno da pergunta central:
   - estrutura: gancho → pergunta ou contexto → desenvolvimento → resposta → conclusão;
   - TODO trecho precisa ajudar a responder à pergunta ou a desenvolver a ideia central.
     Trecho interessante que não serve à resposta fica de fora;
   - a conclusão fecha o raciocínio e, sempre que possível, retoma a pergunta (no nosso
     exemplo: "e a gente exportando algodão pra eles" volta ao Brasil). Mudança de
     assunto NÃO é conclusão: se a fala muda de tema, pare antes;
   - procure a resposta no roteiro inteiro: muitas vezes a melhor parte vem depois;
   - mantenha a ordem lógica das ideias; mude a ordem original só se a pessoa não
     perder o sentido;
   - ARGUMENTO ANTES DE ILUSTRAÇÃO: comparações, exemplos e histórias (a festa, o amigo
     "fim de night") só entram se o argumento não ficar claro sem eles. Se o raciocínio
     se sustenta sozinho, corte a ilustração, por mais divertida que seja. Vídeo curto e
     denso é melhor que vídeo longo e completo;
   - não tire a frase que liga uma ideia à outra (o "porquê", ex.: "quanto mais o Brasil
     se ferrar, melhor pra eles"): sem ela o vídeo pula. Se ela estiver duvidosa,
     pergunte; não a troque por um atalho;
   - ENTRE DIRETO NO ASSUNTO: o contexto antes do tema começar ("É sempre o extremo… Só
     que,") fica de fora;
   - REAÇÃO DO ENTREVISTADOR ("Interessante.", "Nossa…", "Aham") sai, a não ser que
     confirme a ideia (ex.: "Pô, muito");
   - NÚMEROS E LISTAS DE DETALHE ("1,0 vez o peso, 1,2 vez…", "financeiramente, de
     carreira…") saem se o argumento se sustenta sem eles. Número que É o argumento
     ("deve 1 trilhão e fatura 12 bi") fica;
   - QUANDO A CONCLUSÃO FECHA, O VÍDEO ACABA: o que vem depois (outro tema, um
     complemento) fica de fora;
   - IDEIA REPETIDA: fique só com a melhor versão;
   - quando a fala é uma HISTÓRIA, mantenha o arco inteiro: começo, virada e desfecho.
6. Estilo ENXUTO (padrão; o usuário pode pedir "natural"):
   - tire gaguejos ("eles não, eles não queriam" → "eles não queriam"), repetições,
     reformulações ("burgueses, né? pequenos comerciantes" → "pequenos comerciantes") e
     frases abandonadas;
   - MULETAS FICAM ("né", "tipo", "tá", "assim", "cara", "e aí", "então", "mas"): às
     vezes elas fazem parte do ritmo da fala, e o usuário decide quais tirar na edição
     dele. Não as corte por conta própria; elas já aparecem marcadas no plano. Só tire
     uma muleta se ela estiver colada num gaguejo ou numa reformulação que sai;
   - pode cortar DENTRO da frase, desde que a frase que sobra seja natural e
     gramaticalmente compreensível e preserve a intenção e o jeito de falar da pessoa
     ("tava", "pra" e o vocabulário dela continuam). Não deixe a fala robótica;
   - nunca tire negação ("não", "nunca", "nem", "sem"), número, nome ou palavra que
     mude o sentido (o programa recusa tirar um "não" que não se repete);
   - as pausas o programa ajusta sozinho (~0,2 s entre palavras, ~0,3 s entre frases,
     sem cortar respiração).
   No estilo NATURAL (só se o usuário pedir): a fala espontânea fica inteira; só sai o
   que estiver marcado como "candidato a corte", e só pausas de 1 s ou mais encurtam.
7. Grave `<projeto>/trabalho/edicao.json` (UTF-8). Para cortar dentro da frase, use
   trechos menores (por exemplo, de 155 a 160 e de 164 a 168 tira 161–163):
   ```json
   {{"titulo": "frase curta sobre o tema",
     "pergunta": "a pergunta central em uma frase",
     "estilo": "enxuto",
     "formato": "vertical",
     "trechos": [
       {{"de": 6, "ate": 43, "papel": "gancho", "motivo": "por que este trecho abre"}},
       {{"de": 100, "ate": 131, "papel": "pergunta", "motivo": "..."}},
       {{"de": 155, "ate": 160, "papel": "desenvolvimento", "motivo": "..."}},
       {{"de": 164, "ate": 168, "papel": "desenvolvimento", "motivo": "tira 'burgueses, né?'"}},
       {{"de": 285, "ate": 302, "papel": "resposta", "motivo": "..."}},
       {{"de": 311, "ate": 328, "papel": "conclusão", "motivo": "retoma a pergunta"}}
     ]}}
   ```
   - "formato": "vertical" (padrão, 9:16 seguindo o rosto) ou "horizontal" (16:9, o
     quadro inteiro, sem recorte nem rastreio).
   - "de" e "ate" são números de palavra do roteiro (inclusive). A ordem da lista é a
     ordem do vídeo. Um texto corrigido `«…»` entra inteiro ou fica inteiro de fora.
   - Duração total de 30 a 90 s: a que a história pedir, sem encher. Qualidade vale
     mais que duração.
8. Rode `plano "<projeto>"`. Corrija toda FALHA (ajuste os trechos e rode de novo).
   Leia os AVISOS e resolva os que puder. Depois leia em voz alta, de cabeça, o
   TEXTO FALADO NO VÍDEO: cada emenda (✂) precisa soar natural e manter o sentido. Se
   alguma soar truncada ou mudar o sentido, ajuste.
   Se o plano avisar "som sem palavra" numa borda, é provavelmente uma palavra que o
   motor não escreveu: ela entra no corte, e a escuta da prévia diz qual era.
9. Rode `previa "<projeto>"` (alguns minutos) e abra a imagem
   `<projeto>/saida/previa_quadros.jpg` para conferir o enquadramento (no vertical, o
   rosto no quadro; no horizontal, o quadro é o original inteiro).
   O editor "ouve" a prévia (transcreve de novo, no computador) e compara com o plano:
   - "corte acertado": havia som a mais na borda de um corte (ex.: um "aham" de outra
     pessoa) e o corte foi para o silêncio antes dele; conte isso ao usuário;
   - "ouvido: o som sem palavra … é X": confira se X fecha a frase como você pensou;
   - AVISO de som no meio de um pedaço ou de palavra que não se ouve na borda: ajuste
     os trechos (termine em outra palavra) ou conte ao usuário para ele ouvir ali.
10. Apresente ao usuário, em português:
    - a pergunta central e como o vídeo a responde (gancho → … → conclusão);
    - a duração e cada trecho com o papel e o motivo;
    - o TEXTO FALADO NO VÍDEO exatamente como o `plano` mostrou (sem corrigir nada);
    - as correções de transcrição usadas, "O QUE SAI DO ORIGINAL", os cortes acertados
      pela escuta e os avisos que restarem;
    - o caminho da prévia para ele assistir (`saida/previa_9x16.mp4` no vertical,
      `saida/previa_16x9.mp4` no horizontal; a saída do `previa` mostra qual).
    Pergunte se aprova ou o que quer mudar.
11. Ajustes: edite o edicao.json, rode `plano` e `previa` de novo (o rosto já analisado
    não é refeito) e mostre de novo.
12. SÓ depois de o usuário aprovar a prévia de forma explícita, rode `exportar "<projeto>"`
    e informe o caminho do vídeo final (1080x1920 no vertical, 1920x1080 no horizontal).
    Se o editor disser que o plano mudou depois da prévia, gere a prévia de novo e peça
    aprovação outra vez.

## Regras
- Nunca mova, renomeie ou altere o vídeo original (o editor só o lê).
- Não gere o vídeo final sem a aprovação explícita da prévia.
- Não invente falas, legendas ou textos que a pessoa não disse; não presuma palavras duvidosas.
- Se um comando falhar, mostre a mensagem; se parecer problema de instalação, sugira
  /claudeedita:diagnostico.

{privacidade}"""

EXPORTAR = """\
---
description: Gera o vídeo final (1080x1920 vertical ou 1920x1080 horizontal) de um projeto cuja prévia o usuário já aprovou
argument-hint: "[pasta do projeto]"
---
Pedido: $ARGUMENTS

ClaudeEdita instalado em `{pasta}`. Os projetos ficam em `{pasta_projetos}`.

1. Confirme que o usuário aprovou a prévia deste projeto NESTA conversa. Se não
   aprovou (ou você não sabe qual prévia ele viu), mostre o caminho da prévia
   (`saida/previa_9x16.mp4` ou `saida/previa_16x9.mp4`) e pergunte antes de continuar.
2. Execute UM comando (sem pasta, o editor usa o projeto mais recente):
   - Git Bash: `"{lancador_posix}" exportar "<projeto>"`
   - PowerShell: `& "{lancador}" exportar "<projeto>"`
   - Prompt de Comando: `"{lancador}" exportar "<projeto>"`
3. Informe o caminho do vídeo final, a duração e o resumo do enquadramento.
4. Se o editor recusar porque o plano mudou depois da prévia, use /claudeedita:editar
   para gerar a prévia nova e pedir a aprovação.
5. Nunca mova, renomeie ou altere o vídeo original.

{privacidade}"""


def pasta_plugin(inst: Path) -> Path:
    return inst / "programa" / "plugin"


def lancador(inst: Path) -> Path:
    return inst / "claudeedita.cmd"


def gerar(inst: Path, versao: str) -> Path:
    """Escreve o plugin (troca atômica da pasta). Devolve a pasta do plugin."""
    inst = Path(inst)
    destino = pasta_plugin(inst)
    tmp = destino.with_name(destino.name + ".novo")
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / ".claude-plugin").mkdir(parents=True)
    (tmp / "commands").mkdir()
    lanc = lancador(inst)
    campos = {"pasta": str(inst), "pasta_projetos": str(inst / "Projetos"),
              "lancador": str(lanc), "lancador_posix": lanc.as_posix(),
              "privacidade": PRIVACIDADE}
    manifesto = {"name": NOME, "version": versao,
                 "description": "Editor de vídeos verticais: transcrição fiel à fala "
                                "espontânea e edição em vídeo 9:16 com o Claude como editor.",
                 "author": {"name": "ClaudeEdita"},
                 "repository": "https://github.com/LeoAmaral1291/ClaudeEdita",
                 "keywords": ["video", "transcricao", "edicao", "vertical", "portugues"]}
    mercado = {"name": MARKETPLACE, "owner": {"name": "ClaudeEdita"},
               "description": "Plugin do ClaudeEdita instalado neste computador",
               "plugins": [{"name": NOME, "source": "./", "version": versao,
                            "description": manifesto["description"]}]}
    escrever = {
        ".claude-plugin/plugin.json": json.dumps(manifesto, ensure_ascii=False, indent=2),
        ".claude-plugin/marketplace.json": json.dumps(mercado, ensure_ascii=False, indent=2),
        "commands/diagnostico.md": DIAGNOSTICO.format(**campos),
        "commands/transcrever.md": TRANSCREVER.format(**campos),
        "commands/editar.md": EDITAR.format(**campos),
        "commands/exportar.md": EXPORTAR.format(**campos),
        "README.md": "# Plugin do ClaudeEdita\n\nGerado pelo instalador em "
                     f"`{inst}`. Comandos: `/claudeedita:diagnostico`, "
                     "`/claudeedita:transcrever <vídeo>`, `/claudeedita:editar <vídeo>` e "
                     "`/claudeedita:exportar`.\n",
    }
    for nome, texto in escrever.items():
        (tmp / nome).write_text(texto + ("" if texto.endswith("\n") else "\n"),
                                encoding="utf-8", newline="\n")
    if destino.exists():
        shutil.rmtree(destino)
    os.replace(tmp, destino)
    return destino


# ---------- registro no Claude Code ----------


@dataclass
class Resultado:
    ok: bool
    mensagem: str


Rodar = Callable[[list[str]], tuple[int, str]]


def _rodar(cmd: list[str], temp: Path | None = None) -> tuple[int, str]:
    opcoes = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    if temp is not None:  # temporários do Claude Code também dentro da pasta do editor
        temp.mkdir(parents=True, exist_ok=True)
        opcoes["env"] = {**os.environ, "TEMP": str(temp), "TMP": str(temp), "TMPDIR": str(temp)}
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=180, stdin=subprocess.DEVNULL, **opcoes)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    saida = (r.stdout + r.stderr).strip()
    log.info("%s -> %s: %s", " ".join(cmd[1:4]), r.returncode, saida[-300:])
    return r.returncode, saida


def localizar_claude() -> str | None:
    return shutil.which("claude")


def registrar(inst: Path, versao: str, claude: str | None = None,
              rodar: Rodar = _rodar) -> Resultado:
    """Gera o plugin e o registra (ou atualiza) no Claude Code. Pode repetir à vontade."""
    claude = claude or localizar_claude()
    if not claude:
        return Resultado(False, "Claude Code não encontrado neste computador.")
    pasta = gerar(inst, versao)
    if rodar is _rodar:
        rodar = functools.partial(_rodar, temp=Path(inst) / "dados" / "temp")
    codigo, saida = rodar([claude, "plugin", "marketplace", "add", str(pasta)])
    if codigo != 0:  # já existia: atualiza a partir da pasta
        codigo, saida = rodar([claude, "plugin", "marketplace", "update", MARKETPLACE])
        if codigo != 0:
            return Resultado(False, f"O Claude Code não aceitou o plugin: {saida[-200:]}")
    codigo, saida = rodar([claude, "plugin", "install", ID, "--scope", "user"])
    if codigo != 0 or "already" in saida.lower():
        codigo, saida = rodar([claude, "plugin", "update", ID, "--scope", "user"])
    if codigo != 0:
        return Resultado(False, f"O Claude Code não instalou o plugin: {saida[-200:]}")
    return Resultado(True, "Plugin registrado: no Claude Code, use /claudeedita:editar, "
                           "/claudeedita:transcrever e /claudeedita:diagnostico "
                           "(abra uma conversa nova).")


def remover(claude: str | None = None, rodar: Rodar = _rodar) -> Resultado:
    """Tira o plugin do Claude Code (usado na desinstalação). Nunca falha a desinstalação."""
    claude = claude or localizar_claude()
    if not claude:
        return Resultado(True, "Claude Code não encontrado; nada a remover.")
    c1, s1 = rodar([claude, "plugin", "uninstall", ID, "--scope", "user"])
    c2, s2 = rodar([claude, "plugin", "marketplace", "remove", MARKETPLACE])
    ausente = all(c == 0 or "not found" in t.lower() for c, t in ((c1, s1), (c2, s2)))
    if not ausente:
        return Resultado(False, f"Plugin não removido do Claude Code: {(s1 or s2)[-200:]}")
    # a cópia que o Claude Code guardou do NOSSO plugin (só essa pasta)
    copia = pasta_config_claude() / "plugins" / "cache" / MARKETPLACE
    if copia.is_dir() and not copia.is_symlink():
        shutil.rmtree(copia, ignore_errors=True)
    return Resultado(True, "Plugin removido do Claude Code.")


def pasta_config_claude() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
