"""Janela do instalador: botão INSTALAR EDITOR, progresso de cada passo, erros.

Só Tkinter (já vem no Python). A instalação roda numa thread separada e
manda eventos por uma fila; a janela os lê a cada 100 ms. Assim a janela
nunca "congela", mesmo durante downloads de gigabytes.
"""

from __future__ import annotations

import os
import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from . import passos, placa_video, sistema
from .passos import AVISO, ERRO, EXECUTANDO, OK, PENDENTE, PULADO, Contexto, Instalacao

ICONES = {PENDENTE: "○", EXECUTANDO: "⟳", OK: "✔", AVISO: "⚠", ERRO: "✖", PULADO: "–"}
CORES = {PENDENTE: "#888888", EXECUTANDO: "#1a5fb4", OK: "#26a269", AVISO: "#c88800",
         ERRO: "#c01c28", PULADO: "#888888"}
ESPACO_NECESSARIO_GB = 20


def pasta_padrao() -> Path:
    if sys.platform == "win32" and Path("D:/").exists():
        return Path("D:/ClaudeEdita")
    return Path.home() / "ClaudeEdita"


class Janela:
    def __init__(self, raiz: tk.Tk, criar_contexto, lista_passos=None,
                 pasta_fixa: Path | None = None):
        """`criar_contexto(pasta, chave_groq) -> Contexto` (injeção para testes/demonstração).
        `pasta_fixa`: pasta já escolhida no instalador do Windows (não pode mudar aqui)."""
        self.raiz = raiz
        self.pasta_fixa = pasta_fixa
        self.criar_contexto = criar_contexto
        self.lista_passos = lista_passos or passos.PASSOS
        self.fila: queue.Queue = queue.Queue()
        self.instalacao: Instalacao | None = None
        raiz.title("ClaudeEdita — Instalador")
        # cabe em telas baixas (ex.: notebook 1366x768): desconta a barra de tarefas
        altura = max(560, min(700, raiz.winfo_screenheight() - 110))
        raiz.geometry(f"740x{altura}+{max(0, (raiz.winfo_screenwidth() - 740) // 2)}+10")
        raiz.minsize(660, 560)
        estilo = ttk.Style(raiz)
        estilo.configure("Grande.TButton", font=("Segoe UI", 13, "bold"), padding=10)
        self.quadro = ttk.Frame(raiz, padding=18)
        self.quadro.pack(fill="both", expand=True)
        self._tela_inicial()
        raiz.after(100, self._ler_fila)

    # ---------- tela 1: escolhas ----------

    def _tela_inicial(self) -> None:
        q = self.quadro
        ttk.Label(q, text="ClaudeEdita", font=("Segoe UI", 20, "bold")).pack(anchor="w")
        ttk.Label(q, text="Editor de vídeos verticais com IA para o Claude Code",
                  foreground="#555").pack(anchor="w", pady=(0, 14))

        f = ttk.LabelFrame(q, text="Instalar em", padding=10)
        f.pack(fill="x")
        self.var_pasta = tk.StringVar(value=str(self.pasta_fixa or pasta_padrao()))
        linha = ttk.Frame(f)
        linha.pack(fill="x")
        ttk.Entry(linha, textvariable=self.var_pasta,
                  state="readonly" if self.pasta_fixa else "normal").pack(
            side="left", fill="x", expand=True)
        if not self.pasta_fixa:
            ttk.Button(linha, text="Procurar…", command=self._procurar).pack(
                side="left", padx=(6, 0))
        self.lbl_espaco = ttk.Label(f, text="")
        self.lbl_espaco.pack(anchor="w", pady=(6, 0))
        ttk.Label(f, text="Tudo fica nesta pasta: programa, modelos, projetos e registros. "
                          "Seus vídeos originais nunca são alterados.",
                  foreground="#555", wraplength=640).pack(anchor="w", pady=(4, 0))
        self.var_pasta.trace_add("write", lambda *_: self._atualizar_espaco())

        g = ttk.LabelFrame(q, text="Placa de vídeo", padding=10)
        g.pack(fill="x", pady=(10, 0))
        self.lbl_gpu = ttk.Label(g, text="detectando…", wraplength=640)
        self.lbl_gpu.pack(anchor="w")

        k = ttk.LabelFrame(q, text="Groq (opcional, gratuita — não cadastre cartão)", padding=10)
        k.pack(fill="x", pady=(10, 0))
        self.var_groq = tk.BooleanVar(value=False)
        ttk.Checkbutton(k, text="Configurar a chave da Groq agora", variable=self.var_groq,
                        command=self._alternar_groq).pack(anchor="w")
        self.ent_groq = ttk.Entry(k, show="•", state="disabled")
        self.ent_groq.pack(fill="x", pady=(6, 0))
        ttk.Label(k, text="A chave vai para o Gerenciador de Credenciais do Windows e nunca "
                          "aparece em registros.", foreground="#555").pack(anchor="w")

        self.btn = ttk.Button(q, text="INSTALAR EDITOR", style="Grande.TButton",
                              command=self._iniciar)
        self.btn.pack(pady=18, ipadx=30)
        self._atualizar_espaco()
        threading.Thread(target=self._detectar_gpu, daemon=True).start()

    def _procurar(self) -> None:
        escolhida = filedialog.askdirectory(title="Escolha onde instalar o ClaudeEdita")
        if escolhida:
            p = Path(escolhida)
            self.var_pasta.set(str(p if p.name.lower() == "claudeedita" else p / "ClaudeEdita"))

    def _alternar_groq(self) -> None:
        self.ent_groq.configure(state="normal" if self.var_groq.get() else "disabled")

    def _atualizar_espaco(self) -> None:
        try:
            base = sistema.pasta_existente(Path(self.var_pasta.get()))
            livre = shutil.disk_usage(base).free / 1024**3
        except OSError:
            self.lbl_espaco.configure(text="✖ pasta inválida", foreground=CORES[ERRO])
            self.btn.configure(state="disabled")
            return
        ok = livre >= ESPACO_NECESSARIO_GB
        self.lbl_espaco.configure(
            text=f"{'✔' if ok else '✖'} Espaço livre: {livre:.0f} GB "
                 f"(necessário: {ESPACO_NECESSARIO_GB} GB)",
            foreground=CORES[OK] if ok else CORES[ERRO])
        self.btn.configure(state="normal" if ok else "disabled")

    def _detectar_gpu(self) -> None:
        try:
            d = placa_video.decidir(placa_video.detectar())
            texto = (f"✔ {d.placa.nome} ({d.placa.vram_mb // 1024} GB, driver {d.placa.driver}): "
                     "será testada de verdade durante a instalação"
                     if d.variante == "cu126" else f"Processador: {d.motivo}. {d.aviso}")
        except Exception as e:  # nunca impede a instalação
            texto = f"Não foi possível consultar a placa ({e}); será usado o processador."
        self.fila.put(("gpu", texto))

    # ---------- tela 2: progresso ----------

    def _iniciar(self) -> None:
        pasta = Path(self.var_pasta.get().strip())
        chave = self.ent_groq.get().strip() if self.var_groq.get() else None
        ctx = self.criar_contexto(pasta, chave)
        self.ent_groq.delete(0, "end")  # não fica guardada na janela
        self.instalacao = Instalacao(ctx, self.fila.put, self.lista_passos)
        self._tela_progresso(pasta)
        self._rodar(0)

    def _tela_progresso(self, pasta: Path) -> None:
        for w in self.quadro.winfo_children():
            w.destroy()
        q = self.quadro
        ttk.Label(q, text="Instalando o ClaudeEdita", font=("Segoe UI", 16, "bold")).pack(
            anchor="w")
        ttk.Label(q, text=str(pasta), foreground="#555").pack(anchor="w", pady=(0, 10))
        # botões e mensagem de erro presos EMBAIXO (empacotados antes dos passos):
        # ficam sempre visíveis, mesmo com mensagem longa ou tela pequena
        botoes = ttk.Frame(q)
        botoes.pack(side="bottom", fill="x", pady=(10, 0))
        self.erro = tk.Label(q, text="", fg=CORES[ERRO], wraplength=660, justify="left")
        self.erro.pack(side="bottom", anchor="w", pady=(10, 0))
        self.linhas = []
        for i, (titulo, _) in enumerate(self.lista_passos):
            f = ttk.Frame(q)
            f.pack(fill="x", pady=2)
            icone = tk.Label(f, text=ICONES[PENDENTE], fg=CORES[PENDENTE], width=2,
                             font=("Segoe UI", 13))
            icone.grid(row=0, column=0, rowspan=2, sticky="n")
            ttk.Label(f, text=f"{i + 1}. {titulo}", font=("Segoe UI", 10, "bold")).grid(
                row=0, column=1, sticky="w")
            barra = ttk.Progressbar(f, length=220, mode="determinate", maximum=1.0)
            barra.grid(row=0, column=2, sticky="e", padx=(8, 0))
            detalhe = ttk.Label(f, text="", foreground="#555", wraplength=560)
            detalhe.grid(row=1, column=1, columnspan=2, sticky="w")
            f.columnconfigure(1, weight=1)
            self.linhas.append((icone, barra, detalhe))
        self.btn_repetir = ttk.Button(botoes, text="Tentar de novo", command=self._repetir)
        self.btn_copiar = ttk.Button(botoes, text="Copiar relatório de erro",
                                     command=self._copiar_relatorio)
        self.btn_registro = ttk.Button(botoes, text="Abrir registro", command=self._abrir_registro)
        self.btn_fechar = ttk.Button(botoes, text="Fechar", command=self.raiz.destroy)
        self.btn_registro.pack(side="left")
        self.btn_fechar.pack(side="right")

    def _rodar(self, desde: int) -> None:
        self.erro.configure(text="")
        self.btn_repetir.pack_forget()
        self.btn_copiar.pack_forget()
        self.btn_fechar.configure(state="disabled")

        def trabalho():
            ok = self.instalacao.executar(desde)
            self.fila.put(("fim", ok))

        threading.Thread(target=trabalho, daemon=True).start()

    def _repetir(self) -> None:
        self._rodar(self.instalacao.falhou_em or 0)

    def _copiar_relatorio(self) -> None:
        from . import registro

        log = self.instalacao.ctx.arquivo_log
        texto = registro.relatorio_erro(log) if log else "(sem registro)"
        self.raiz.clipboard_clear()
        self.raiz.clipboard_append(texto)
        self.erro.configure(text=self.erro.cget("text") + "\n\n(Relatório copiado — sem chaves "
                                                          "nem dados pessoais.)")

    def _abrir_registro(self) -> None:
        log = self.instalacao.ctx.arquivo_log if self.instalacao else None
        if not log:
            return
        if sys.platform == "win32":
            os.startfile(log)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(log)])

    # ---------- eventos ----------

    def _ler_fila(self) -> None:
        try:
            while True:
                ev = self.fila.get_nowait()
                if isinstance(ev, tuple):
                    self._evento_janela(*ev)
                else:
                    self._evento_passo(ev)
        except queue.Empty:
            pass
        self.raiz.after(100, self._ler_fila)

    def _evento_janela(self, tipo, valor) -> None:
        if tipo == "gpu" and hasattr(self, "lbl_gpu") and self.lbl_gpu.winfo_exists():
            self.lbl_gpu.configure(text=valor)
        elif tipo == "fim":
            self.btn_fechar.configure(state="normal")
            if valor:
                self.erro.configure(text="✔ Instalação concluída. Use o atalho 'ClaudeEdita – "
                                         "Diagnóstico' quando quiser conferir tudo de novo.",
                                    fg=CORES[OK])
                self.btn_fechar.configure(text="Concluir")
            else:
                self.btn_repetir.pack(side="left", padx=(6, 0))
                self.btn_copiar.pack(side="left", padx=(6, 0))

    def _evento_passo(self, ev: passos.Evento) -> None:
        icone, barra, detalhe = self.linhas[ev.passo]
        icone.configure(text=ICONES[ev.estado], fg=CORES[ev.estado])
        if ev.fracao is None:
            if str(barra.cget("mode")) != "indeterminate":
                barra.configure(mode="indeterminate")
                barra.start(15)
        else:
            if str(barra.cget("mode")) != "determinate":
                barra.stop()
                barra.configure(mode="determinate")
            barra["value"] = ev.fracao
        if ev.estado == ERRO:
            barra.stop()
            barra.configure(mode="determinate")
            barra["value"] = 0
            self.erro.configure(text=f"✖ {ev.detalhe}\n\nO que fazer: {ev.acao}",
                                fg=CORES[ERRO])
        if ev.estado == ERRO:
            detalhe.configure(text="Falhou — veja abaixo o que fazer.", foreground=CORES[ERRO])
        elif ev.detalhe:
            detalhe.configure(text=ev.detalhe,
                              foreground=CORES[AVISO] if ev.estado == AVISO else "#555")


def contexto_real(pasta: Path, chave: str | None) -> Contexto:
    """Contexto da instalação de verdade: a versão em uso é a do próprio código."""
    versao = Path(__file__).resolve().parents[3]  # .../versoes/X/src/claudeedita/instalacao
    uv_local = pasta / "programa" / ("uv.exe" if sys.platform == "win32" else "uv")
    uv = Path(os.environ.get("CLAUDEEDITA_UV") or (uv_local if uv_local.is_file() else None)
              or shutil.which("uv") or "uv")
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":  # a janela roda sem console; o teste, com
        python = python.with_name("python.exe")
    return Contexto(pasta=pasta, pasta_versao=versao, uv=uv, python=str(python),
                    chave_groq=chave)


def sem_janela(pasta: Path, variante: str | None = None) -> int:
    """Instalação sem interface (instalação silenciosa /S e testes no Windows)."""
    ctx = contexto_real(pasta, None)
    nomes = [t for t, _ in passos.PASSOS]

    def emitir(ev: passos.Evento) -> None:
        if ev.estado in (OK, AVISO, ERRO, PULADO):
            print(f"[{ev.estado.upper()}] {ev.passo + 1}. {nomes[ev.passo]}: {ev.detalhe}"
                  + (f" | O que fazer: {ev.acao}" if ev.acao else ""), flush=True)

    lista = list(passos.PASSOS)
    if variante:  # força CPU/GPU (ex.: computador de teste sem placa NVIDIA)
        def forcar(c: Contexto, prog) -> str:
            try:
                return f"{passos.p_gpu(c, prog)} (variante forçada: {variante})"
            finally:
                c.variante = variante
        lista[1] = (lista[1][0], forcar)
    inst = Instalacao(ctx, emitir, lista)
    ok = inst.executar()
    print(f"Registro: {ctx.arquivo_log}", flush=True)
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="claudeedita-instalador")
    ap.add_argument("--pasta", help="pasta de instalação já escolhida")
    ap.add_argument("--sem-janela", action="store_true")
    ap.add_argument("--variante", choices=("cpu", "cu126"))
    args = ap.parse_args(argv)
    pasta = Path(args.pasta).resolve() if args.pasta else None
    if args.sem_janela:
        return sem_janela(pasta or pasta_padrao(), args.variante)
    raiz = tk.Tk()
    Janela(raiz, contexto_real, pasta_fixa=pasta)
    raiz.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
