# ClaudeEdita
Plugin de edição de vídeos para o Claude: transforma gravações horizontais em um
único vídeo vertical (9:16, 30–90 s) com narrativa completa, usando o Claude como
editor e ferramentas gratuitas e open-source.

## Estado atual: Etapa 1A — motores de transcrição e comparador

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
```
Os resultados ficam em `Documentos/ClaudeEdita/projetos/<video>_<data>/`
(`trabalho/` e `saida/`). O vídeo original nunca é alterado: sua impressão
digital (SHA-256) é conferida ao fim de cada comando.

### Chave da Groq (opcional)
Lida da variável `GROQ_API_KEY` ou do Gerenciador de Credenciais do Windows
(serviço `ClaudeEdita`). Nunca é gravada em arquivo. Não cadastre cartão na Groq:
sem cartão, o plano gratuito não gera cobrança.
