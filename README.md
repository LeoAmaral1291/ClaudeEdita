# ClaudeEdita
Plugin de edição de vídeos para o Claude: transforma gravações horizontais em um
único vídeo vertical (9:16, 30–90 s) com narrativa completa, usando o Claude como
editor e ferramentas gratuitas e open-source.

## Estado atual

| Etapa | O que faz | Situação |
|---|---|---|
| 1A | Transcrição fiel à fala espontânea (Groq ou local) + marcações da fala | pronta |
| 1B | Instalador do Windows, atualização, voltar versão, desinstalação, plugin do Claude Code | pronta (M1–M5) |
| 2 | Roteiro numerado; o Claude escolhe os trechos; o programa confere o plano | pronta |
| 3 | Vídeo 9:16 com o quadro seguindo o rosto (YuNet) e saltando nos cortes de câmera | pronta |
| 4 | Prévia 540x960 → aprovação do usuário → vídeo final 1080x1920 | pronta |
| B6 | Pergunta central, estilo enxuto (padrão), palavras duvidosas + `corrigir`, escuta da prévia | pronta (validada com vídeo real) |
| Formato | Vertical 9:16 com rastreio (padrão) ou horizontal 16:9 sem rastreio, com a mesma edição | pronto (validado com vídeo real) |
| M6 | Teste no computador do usuário (RTX 2060, Claude Code de verdade) | pendente — ver `docs/TESTE_M6.md` |

### Como se usa (no Claude Code, depois de instalar)
- `/claudeedita:editar "<vídeo>"`: transcreve; o Claude diz qual é a pergunta central do
  vídeo e pergunta o que foi dito nas palavras duvidosas importantes ANTES de escolher os
  trechos; monta a história (30–90 s: gancho, pergunta, desenvolvimento, resposta,
  conclusão) no estilo enxuto (padrão: tira gaguejos, repetições, reação do
  entrevistador e o que vem depois da conclusão, com cortes dentro da frase, sem mudar o
  sentido; as muletas ficam para você decidir) ou natural; no formato vertical 9:16 com o
  quadro seguindo o rosto (padrão) ou horizontal 16:9 (a mesma edição, quadro inteiro,
  sem rastreio: diga "horizontal" no pedido); gera a prévia, "ouve" a prévia para
  conferir os cortes e mostra o que entra, o que sai e o texto falado. O vídeo final só
  é gerado depois que você aprovar a prévia.
- `/claudeedita:exportar`: gera o final de uma prévia já aprovada.
- `/claudeedita:transcrever "<vídeo>"` e `/claudeedita:diagnostico`.

Regras que o programa garante (não dependem do Claude): o original nunca é alterado;
cortes caem no silêncio perto da palavra; pausas ficam em ~0,2 s entre palavras e
~0,3 s entre frases no enxuto (no natural, só as de 1 s ou mais viram 0,5 s), nunca
zero e nunca por cima de voz; tirar um "não" que não se repete é recusado; palavra
duvidosa importante só entra depois de confirmada (`corrigir`); a correção muda só o
texto de referência, nunca o áudio; tudo o que sai aparece na lista do que sai; o
final é recusado sem prévia ou se o plano mudou depois dela.

### Motores de transcrição

| Motor | Onde roda | Observação |
|---|---|---|
| `groq` / `groq-turbo` | Nuvem (plano gratuito da Groq) | Rápido; só o áudio sai do PC; cota controlada localmente |
| `local-turbo` / `local-large` | Local (faster-whisper) | Funciona offline |
| `whisperx-turbo` / `whisperx-large` | Local (WhisperX) | Transcrição em lotes + alinhamento |

Todos devolvem o mesmo formato (`transcricao/modelo.py`). Depois de qualquer motor,
os tempos de cada palavra são refeitos **localmente** com wav2vec2, o que garante
cortes precisos mesmo quando a transcrição veio da nuvem. No modo `auto`, o editor
tenta a Groq e, se faltar chave, cota ou internet, usa o motor local.

### Uso (desenvolvimento)
```bash
uv sync --extra whisperx --extra cpu   # ou --extra cu126 com GPU NVIDIA
uv run claudeedita motores
uv run claudeedita comparar VIDEO.mp4 --motores groq,local-turbo,whisperx-turbo
uv run claudeedita transcrever VIDEO.mp4 --motor auto
uv run claudeedita preparar VIDEO.mp4        # transcrição + trabalho/roteiro.txt
uv run claudeedita corrigir --de 409 --ate 414 --texto "produto manufaturado,"
uv run claudeedita corrigir --de 104 --ate 104 --confirmar   # palavra duvidosa conferida
# escreva trabalho/edicao.json (o /claudeedita:editar explica o formato)
uv run claudeedita plano                     # confere o plano (projeto mais recente)
uv run claudeedita previa                    # saida/previa_9x16.mp4 + previa_quadros.jpg
                                             # (e a escuta: transcreve a prévia e acerta
                                             #  bordas de corte com som a mais)
uv run claudeedita exportar                  # saida/<título>_9x16.mp4 (1080x1920)
# com "formato": "horizontal" no edicao.json: previa_16x9.mp4 e <título>_16x9.mp4 (1920x1080)
```
Para o enquadramento fora do instalador, aponte `CLAUDEEDITA_MODELO_ROSTO` para o
arquivo `face_detection_yunet_2023mar.onnx` (sem ele, o quadro fica no centro, com aviso).
Os resultados ficam em `Documentos/ClaudeEdita/projetos/<video>_<data>/`
(`trabalho/` e `saida/`). O vídeo original nunca é alterado: sua impressão
digital (SHA-256) é conferida ao fim de cada comando.

### Chave da Groq (opcional)
Lida da variável `GROQ_API_KEY` ou do Gerenciador de Credenciais do Windows
(serviço `ClaudeEdita`). Nunca é gravada em arquivo. Não cadastre cartão na Groq:
sem cartão, o plano gratuito não gera cobrança.
