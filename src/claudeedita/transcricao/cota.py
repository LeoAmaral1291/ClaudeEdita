"""Controle local de cota das APIs gratuitas.

Registra quantos segundos de áudio foram enviados por hora e por dia e
recusa um envio que ultrapassaria o limite configurado. Assim o editor volta
para o processamento local ANTES de bater no teto do plano gratuito.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Limites:
    segundos_por_hora: float
    segundos_por_dia: float
    minimo_por_pedido: float = 10.0  # a Groq conta no mínimo 10 s por pedido
    margem: float = 0.9  # usa só 90% do limite, por segurança


class Cota:
    def __init__(self, arquivo: Path, limites: Limites):
        self.arquivo = arquivo
        self.limites = limites

    def _registros(self) -> list[tuple[float, float]]:
        if not self.arquivo.exists():
            return []
        try:
            dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
        agora = time.time()
        return [(t, s) for t, s in dados if agora - t < 86400]  # só as últimas 24 h

    def usado(self) -> tuple[float, float]:
        """(segundos na última hora, segundos nas últimas 24 h)."""
        agora = time.time()
        regs = self._registros()
        return (
            sum(s for t, s in regs if agora - t < 3600),
            sum(s for _, s in regs),
        )

    def cabe(self, segundos: float) -> tuple[bool, str]:
        custo = max(segundos, self.limites.minimo_por_pedido)
        hora, dia = self.usado()
        lim = self.limites
        if hora + custo > lim.segundos_por_hora * lim.margem:
            return False, f"cota por hora quase esgotada ({hora:.0f}/{lim.segundos_por_hora:.0f} s)"
        if dia + custo > lim.segundos_por_dia * lim.margem:
            return False, f"cota diária quase esgotada ({dia:.0f}/{lim.segundos_por_dia:.0f} s)"
        return True, "ok"

    def registrar(self, segundos: float) -> None:
        regs = self._registros()
        regs.append((time.time(), max(segundos, self.limites.minimo_por_pedido)))
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        self.arquivo.write_text(json.dumps(regs), encoding="utf-8")
