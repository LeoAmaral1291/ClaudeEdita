"""Proteções para todos os testes: nunca mexer no Claude Code de quem roda os testes."""

import pytest


@pytest.fixture(autouse=True)
def claude_code_isolado(tmp_path_factory, monkeypatch, request):
    """Por padrão, os testes enxergam "Claude Code ausente" e uma configuração
    descartável. O teste de integração (marca `claude_real`) usa o Claude Code
    de verdade, mas também numa configuração isolada."""
    config = tmp_path_factory.mktemp("claude-config")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    # a escuta da prévia transcreve com o motor local: os testes que a usam a simulam
    monkeypatch.setenv("CLAUDEEDITA_ESCUTA", "0")
    if request.node.get_closest_marker("claude_real") is None:
        from claudeedita.instalacao import plugin

        monkeypatch.setattr(plugin, "localizar_claude", lambda: None)
    yield config


def pytest_configure(config):
    config.addinivalue_line("markers", "claude_real: usa o Claude Code instalado (isolado)")
