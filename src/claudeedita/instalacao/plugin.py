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
   montar o vídeo vertical, o usuário usa /claudeedita:editar.
   Nunca mova, renomeie ou altere o vídeo original.
6. Se falhar, mostre a mensagem e sugira rodar /claudeedita:diagnostico.

{privacidade}"""

EDITAR = """\
---
description: Edita um vídeo horizontal em UM vídeo vertical 9:16 (30–90 s) com começo, meio e fim; o Claude escolhe os trechos, o usuário aprova a prévia antes do final
argument-hint: "<caminho do vídeo ou pasta do projeto> [o que o usuário quer destacar]"
---
Pedido: $ARGUMENTS

ClaudeEdita instalado em `{pasta}`. Os projetos ficam em `{pasta_projetos}`.
Você é o EDITOR: escolhe os trechos e explica as escolhas; o programa executa e confere.
Comando do editor (use a forma do seu terminal; caminhos sempre entre aspas):
- Git Bash: `"{lancador_posix}" <comando> ...`
- PowerShell: `& "{lancador}" <comando> ...`
- Prompt de Comando: `"{lancador}" <comando> ...`

## Passo a passo
1. Se não houver vídeo nem projeto no pedido, pergunte qual é. Para continuar um
   projeto existente, rode `projetos` e use a pasta dele (pule o passo 2).
2. Rode `preparar "<vídeo>"` (transcreve; leva alguns minutos, não interrompa). A saída
   mostra "Projeto: <pasta>". Guarde essa pasta: todos os comandos seguintes recebem ela.
3. Leia INTEIRO o arquivo `<projeto>/trabalho/roteiro.txt`: cada palavra tem um número
   (`120:tava`), com pausas (⏸), sons sem palavra (♪) e as marcações da fala no fim.
   Se o roteiro começar com ALERTA de fala não transcrita, conte ao usuário antes de
   seguir: essa parte não aparece no roteiro. Ele pode querer transcrever de novo com
   `preparar "<vídeo>" --motor groq` (se tiver chave) ou seguir sem ela.
4. Escolha os trechos e grave `<projeto>/trabalho/edicao.json` (UTF-8), assim:
   ```json
   {{"titulo": "frase curta sobre o tema",
     "encurtar_pausas": true,
     "trechos": [
       {{"de": 16, "ate": 42, "papel": "gancho", "motivo": "por que este trecho abre"}},
       {{"de": 52, "ate": 98, "papel": "desenvolvimento", "motivo": "..."}},
       {{"de": 195, "ate": 218, "papel": "fecho", "motivo": "..."}}
     ]}}
   ```
   - "de" e "ate" são números de palavra do roteiro (inclusive). A ordem da lista é a
     ordem do vídeo.
   - Duração total de 30 a 90 s: a que a história pedir, sem encher.
   - Começo, meio e fim: abra com uma frase que prenda a atenção e feche com uma
     frase que conclua. Mantenha a mensagem original: nunca junte pedaços que mudem
     o sentido do que a pessoa disse.
   - Prefira frases inteiras: comece numa palavra com maiúscula e termine em . ? ou !
   - Fala espontânea fica: "tava", "pra", "né", "tipo" e repetições de ênfase continuam.
     Só deixe de fora um tropeço marcado como "candidato a corte" se ajudar a fluência;
     ele aparecerá na lista do que sai, para o usuário decidir.
5. Rode `plano "<projeto>"`. Corrija toda FALHA (ajuste os trechos e rode de novo).
   Leia os AVISOS e resolva os que puder (por exemplo, frase que termina pela metade).
6. Rode `previa "<projeto>"` (alguns minutos). Depois abra a imagem
   `<projeto>/saida/previa_quadros.jpg` para conferir o enquadramento (rosto no quadro).
7. Apresente ao usuário, em português:
   - a duração e cada trecho com o papel e o motivo;
   - o TEXTO FALADO NO VÍDEO exatamente como o `plano` mostrou (sem corrigir nada);
   - "O QUE SAI DO ORIGINAL" e os avisos que restarem;
   - o caminho de `saida/previa_9x16.mp4` para ele assistir.
   Pergunte se aprova ou o que quer mudar.
8. Ajustes: edite o edicao.json, rode `plano` e `previa` de novo (o rosto já analisado
   não é refeito) e mostre de novo.
9. SÓ depois de o usuário aprovar a prévia de forma explícita, rode `exportar "<projeto>"`
   e informe o caminho do vídeo final (1080x1920). Se o editor disser que o plano mudou
   depois da prévia, gere a prévia de novo e peça aprovação outra vez.

## Regras
- Nunca mova, renomeie ou altere o vídeo original (o editor só o lê).
- Não gere o vídeo final sem a aprovação explícita da prévia.
- Não invente falas, legendas ou textos que a pessoa não disse.
- Se um comando falhar, mostre a mensagem; se parecer problema de instalação, sugira
  /claudeedita:diagnostico.

{privacidade}"""

EXPORTAR = """\
---
description: Gera o vídeo vertical final (1080x1920) de um projeto cuja prévia o usuário já aprovou
argument-hint: "[pasta do projeto]"
---
Pedido: $ARGUMENTS

ClaudeEdita instalado em `{pasta}`. Os projetos ficam em `{pasta_projetos}`.

1. Confirme que o usuário aprovou a prévia deste projeto NESTA conversa. Se não
   aprovou (ou você não sabe qual prévia ele viu), mostre o caminho da prévia
   (`saida/previa_9x16.mp4`) e pergunte antes de continuar.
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
