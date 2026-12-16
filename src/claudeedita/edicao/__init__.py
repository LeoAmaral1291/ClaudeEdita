"""Etapas 2–4: seleção editorial, montagem 9:16 com rosto, prévia e exportação.

Fluxo (o Claude é o editor; o programa só executa e confere):

1. `roteiro`  – transcrição numerada palavra a palavra + marcações da fala.
2. o Claude escreve `trabalho/edicao.json` escolhendo os trechos (por número).
3. `plano`    – confere o plano: duração 30–90 s, cortes no silêncio, nada
                engolido; lista tudo o que sai, para o usuário decidir.
4. `render`   – prévia leve (540x960) e, depois da aprovação, o final 1080x1920.
"""
