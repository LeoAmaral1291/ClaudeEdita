"""Classificação de disfluências: nada é removido, só marcado e classificado."""

from claudeedita.analise.disfluencias import detectar
from claudeedita.transcricao import Palavra, Segmento, Transcricao


def _t(frase: str, pausas: dict[int, float] | None = None) -> Transcricao:
    """Palavras de 0,3 s; `pausas` = {índice: pausa antes da palavra}."""
    ps, t = [], 0.0
    for i, w in enumerate(frase.split()):
        t += (pausas or {}).get(i, 0.05)
        ps.append(Palavra(w, t, t + 0.3))
        t += 0.3
    return Transcricao("x", "pt", t, 0, [Segmento(frase, 0, t, ps)])


def _classes(frase, pausas=None, tipo=None):
    return [(o.tipo, o.classe, o.sugestao) for o in detectar(_t(frase, pausas))
            if tipo is None or o.tipo == tipo]


def test_exemplos_do_usuario():
    # "Eu, eu acho" -> involuntária, candidata a corte
    assert _classes("Eu, eu acho que isso funciona.", tipo="repeticao") == [
        ("repeticao", "involuntaria_provavel", "candidato_a_corte")]
    # "muito, muito importante" -> ênfase, manter
    assert _classes("É muito, muito importante.", tipo="repeticao") == [
        ("repeticao", "enfase_provavel", "manter")]
    # "Não, não é isso" -> sentido, manter
    assert _classes("Não, não é isso.", tipo="repeticao") == [("repeticao", "sentido", "manter")]


def test_que_que_gramatical():
    assert _classes("por que que eles tinham", tipo="repeticao") == [
        ("repeticao", "gramatical", "manter")]


def test_intensificador_com_pausa_e_ambiguo():
    assert _classes("uma opinião tão, tão diversa", {3: 0.5}, tipo="repeticao") == [
        ("repeticao", "ambigua", "avaliar")]


def test_reinicio_de_trecho():
    oc = _classes("eles não, eles não queriam continuar", tipo="reinicio")
    assert oc == [("reinicio", "involuntaria_provavel", "candidato_a_corte")]


def test_falso_comeco():
    assert ("falso_comeco", "reinicio_ou_reformulacao", "avaliar") in _classes(
        "Quem que, quem foram os caras")


def test_marcadores_nunca_sao_erro():
    oc = detectar(_t("Era uma classe, né? Tipo, pequenos comerciantes, tá?"))
    marc = [o for o in oc if o.tipo == "marcador"]
    assert {o.texto.lower().strip(",?") for o in marc} == {"né", "tipo", "tá"}
    assert all(o.sugestao == "manter" for o in marc)


def test_ta_verbo_nao_e_marcador():
    assert not _classes("a gente tá exportando algodão", tipo="marcador")


def test_hesitacoes():
    oc = _classes("Ãh, então, hum, a gente vai")
    assert oc.count(("hesitacao", "vocalizada", "candidato_a_corte")) == 2


def test_frase_abandonada():
    oc = _classes("dá até pra gente trocar essa Como essa elite", {6: 0.7})
    assert ("frase_abandonada", "provavel", "avaliar") in oc


def test_gaguejo():
    assert ("gaguejo", "palavra_interrompida", "candidato_a_corte") in _classes(
        "exportando alg- algodão pra Inglaterra")


def test_pausa_no_meio_nao_e_frase_abandonada():
    oc = _classes("a partir de os Estados Unidos", {3: 0.8})
    assert ("pausa_hesitante", "frase_continua", "avaliar") in oc
    assert not [o for o in oc if o[0] == "frase_abandonada"]


def test_quebra_no_meio_da_frase():
    assert ("frase_abandonada", "quebra_no_meio", "avaliar") in _classes(
        "é a mesma questão que eu Eles, o cara")


def test_concordancia_curta_nao_e_tropeco():
    assert _classes("É. É. Era o pessoal", tipo="repeticao") == [("repeticao", "ambigua", "avaliar")]


def test_sabe_e_olha_como_verbo_nao_sao_muleta():
    # "não sabe se valorizar" / "olha o mapa": verbo, não marcador
    assert _classes("A menina não sabe se valorizar.", tipo="marcador") == []
    assert _classes("Ele olha o mapa.", tipo="marcador") == []
    # com pontuação continuam muleta
    assert _classes("Foi assim, sabe? Difícil.", tipo="marcador") == [
        ("marcador", "assim", "manter"), ("marcador", "sabe", "manter")]
    assert _classes("Olha, eu acho.", tipo="marcador") == [("marcador", "olha", "manter")]
