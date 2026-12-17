# Teste M6 — no seu computador (RTX 2060)

O que já foi testado sem você: o instalador, a atualização, a volta de versão e a
desinstalação num Windows limpo do GitHub (sem placa de vídeo, sem login no Claude),
e a edição completa no seu vídeo de exemplo, rodando no servidor de desenvolvimento.
Faltam só as coisas que dependem do **seu** computador. Siga na ordem e anote o que
aparecer de diferente. Nenhum passo apaga ou altera os seus vídeos.

Tempo estimado: 40–60 min (a maior parte é download dos modelos, ~4,4 GB).

## 0. Pegar o instalador (sem publicar nada)
1. No GitHub, abra **Actions** → **Windows — instalador e testes** → a execução mais
   recente com ✅ no branch `claude/zealous-lovelace-6jh5pk`.
2. Em **Artifacts**, baixe `instalador-windows` e extraia o zip.
3. Rode `INSTALAR EDITOR.exe`. O Windows pode avisar que o editor é desconhecido
   (o instalador ainda não tem assinatura digital): **Mais informações → Executar assim mesmo**.

## 1. Instalação
- [ ] Escolha uma pasta **com acento e espaço** (ex.: `D:\Edição de Vídeo`): é o caso
      mais difícil, e o editor deve funcionar nele.
- [ ] A janela mostra a placa: deve aparecer **NVIDIA GeForce RTX 2060** e a opção GPU.
- [ ] O teste final termina com "diagnóstico concluído: 0 falha(s)".
- [ ] Se aparecer FALHA ou AVISO, tire um print da janela inteira.

## 2. Placa de vídeo (o ponto que ainda não foi validado)
Menu Iniciar → **ClaudeEdita - Diagnóstico**. Depois, num Prompt de Comando:
```
"<pasta>\claudeedita.cmd" diagnostico --testar-gpu
```
- [ ] A linha do faster-whisper mostra **1 placa(s) CUDA**.
- [ ] O teste da GPU passa (transcrição de teste na placa, sem erro de memória).
- [ ] A configuração diz `dispositivo=cuda` e precisão `float16` ou `int8_float16`.
      Se as duas tentativas na placa falharem, o editor fica configurado no processador
      (`dispositivo=cpu`): continua funcionando, só mais devagar. Nesse caso me mande o
      arquivo `registros\teste-gpu-*.json`.

## 3. Edição de verdade com o Claude Code
Abra uma conversa **nova** no Claude Code (com a sua conta) e digite:
```
/claudeedita:editar "D:\caminho\do\seu vídeo.mp4" quero o trecho sobre <tema>
```
Confira:
- [ ] O Claude roda `preparar`, lê o roteiro inteiro e, ANTES de escolher trechos, te
      diz qual é a pergunta central do vídeo e pergunta o que foi dito nas palavras
      duvidosas importantes (nomes, números, conceitos). Ele não deve "chutar" a palavra.
- [ ] Ele mostra: duração, cada trecho com o papel (gancho → … → conclusão) e o motivo,
      o **texto falado** com as emendas (✂), o que sai do original e os avisos.
- [ ] O vídeo responde à pergunta central e termina concluindo (não numa mudança de
      assunto); gaguejos e repetições saíram sem mudar o sentido de nenhuma frase, e as
      muletas ("né", "cara", "e aí") ficaram para você decidir.
- [ ] Se o roteiro tiver "ALERTA: fala não transcrita", ele te avisa antes de seguir.
- [ ] A prévia (`saida\previa_9x16.mp4`) abre no seu reprodutor e:
  - [ ] nenhum corte engole palavra (ouça cada emenda) e a fala soa natural, sem
        "picotado" nem respiro cortado ao meio;
  - [ ] nenhum "aham"/"uhum" de outra pessoa ficou colado numa emenda (a escuta da
        prévia deveria ter tirado e listado em "corte acertado");
  - [ ] o rosto fica no quadro, sem tremer; nos cortes de câmera o quadro salta junto;
  - [ ] o volume está bom e não há estalo nas emendas.
- [ ] Peça um ajuste (ex.: "tira a segunda parte") → ele refaz o plano e uma prévia nova.
- [ ] Peça "agora em horizontal" → a prévia nova (`saida\previa_16x9.mp4`) tem a mesma
      edição, em 16:9, com o quadro inteiro e sem o quadro andar atrás do rosto.
- [ ] Tente pular a prévia ("exporta direto"): ele deve recusar ou pedir aprovação.
- [ ] Aprove → ele roda `exportar` → o final `saida\<título>_9x16.mp4` abre em
      1080x1920 e toca no celular (mande para você mesmo pelo WhatsApp/Drive).
- [ ] O vídeo original continua no mesmo lugar, com o mesmo tamanho e a mesma data.

## 4. Atualizar, voltar e desinstalar (opcional — já validado no CI)
- [ ] Menu Iniciar → **ClaudeEdita - Atualizar**: sem versão publicada, deve dizer
      "Ainda não há nenhuma versão publicada para atualizar." (a v0.1.0 ainda não existe
      nos Releases, por decisão sua) e não mudar nada.
- [ ] **Desinstalar ClaudeEdita**: responda **Não** para apagar modelos e projetos e
      confira que a pasta `Projetos` e os seus vídeos ficaram.

## O que me mandar de volta
- Prints de qualquer FALHA/AVISO e da linha da placa no diagnóstico.
- O arquivo `<pasta>\registros\` mais recente, se algo falhou (não tem a chave da Groq).
- Sua opinião sobre a prévia: os cortes, o enquadramento e a escolha da história.
