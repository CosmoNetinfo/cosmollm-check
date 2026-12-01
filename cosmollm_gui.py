#!/usr/bin/env python3
"""
CosmoLLM Check - versione con finestra grafica.

Si apre, legge da sola RAM e scheda video e ti mostra quali modelli AI aperti
girano sul tuo computer, con il comando pronto da copiare.
Non invia dati del tuo PC: scarica soltanto gli elenchi pubblici dei modelli.

Progetto di Cosmonet.info - licenza MIT.
"""
from __future__ import annotations

import argparse
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import ttk

import cosmollm_check as core

BG, CARD, TEXT, MUTED = "#0f172a", "#1e293b", "#e2e8f0", "#94a3b8"
ACCENT, GREEN, YELLOW, RED, VIOLET = "#3b82f6", "#22c55e", "#f59e0b", "#ef4444", "#c084fc"
SITE = "https://www.cosmonet.info/"
REPO = "https://github.com/CosmoNetinfo/cosmollm-check"


def fmt(x, nd=1):
    return core.fmt(x, nd)


class App(tk.Tk):
    def __init__(self, preset):
        super().__init__()
        self.title("CosmoLLM Check - Cosmonet.info")
        self.configure(bg=BG)
        self.geometry("1000x860")
        self.minsize(820, 560)
        self.q: "queue.Queue" = queue.Queue()
        self.hw = core.Hardware()
        self.preset = preset
        self.busy = False
        self._style()
        self._build()
        self.after(150, self._poll)
        self.after(300, self.start)  # al primo avvio: legge l'hardware e analizza da solo

    # ------------------------------------------------------------------ stile
    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("TProgressbar", troughcolor=CARD, background=ACCENT, bordercolor=CARD, lightcolor=ACCENT, darkcolor=ACCENT)
        st.configure("TCombobox", fieldbackground=BG, background=CARD, foreground=TEXT, arrowcolor=TEXT, bordercolor=BG)
        st.map("TCombobox", fieldbackground=[("readonly", BG)], foreground=[("readonly", TEXT)],
               selectbackground=[("readonly", BG)], selectforeground=[("readonly", TEXT)])
        self.option_add("*TCombobox*Listbox.background", CARD)
        self.option_add("*TCombobox*Listbox.foreground", TEXT)
        st.configure("Vertical.TScrollbar", background=CARD, troughcolor=BG, bordercolor=BG, arrowcolor=MUTED)

    def font(self, size=11, bold=False):
        return ("Segoe UI" if sys.platform == "win32" else "Helvetica", size, "bold" if bold else "normal")

    # ------------------------------------------------------------- interfaccia
    def _build(self):
        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=22, pady=(18, 6))
        tk.Label(head, text="CosmoLLM Check", bg=BG, fg=TEXT, font=self.font(22, True)).pack(side="left")
        tk.Label(head, text="  quali modelli AI girano sul tuo PC", bg=BG, fg=MUTED, font=self.font(12)).pack(side="left", pady=(8, 0))

        # pannello hardware
        panel = tk.Frame(self, bg=CARD)
        panel.pack(fill="x", padx=22, pady=8)
        self.hw_label = tk.Label(panel, text="Leggo il tuo computer...", bg=CARD, fg=TEXT, font=self.font(12, True),
                                 anchor="w", justify="left", wraplength=900)
        self.hw_label.pack(fill="x", padx=16, pady=(12, 4))
        self.hw_note = tk.Label(panel, text="", bg=CARD, fg=YELLOW, font=self.font(10), anchor="w", justify="left", wraplength=900)
        self.hw_note.pack(fill="x", padx=16)

        row = tk.Frame(panel, bg=CARD)
        row.pack(fill="x", padx=16, pady=(8, 12))
        self.ram_var, self.vram_var = tk.StringVar(), tk.StringVar()
        self.uni_var, self.ft_var = tk.BooleanVar(value=False), tk.BooleanVar(value=False)
        self.ctx_var = tk.StringVar(value="8192")
        self._field(row, "RAM (GB)", self.ram_var, 7)
        self._field(row, "VRAM scheda video (GB)", self.vram_var, 7)
        tk.Checkbutton(row, text="Memoria unificata (Mac)", variable=self.uni_var, bg=CARD, fg=TEXT, selectcolor=BG,
                       activebackground=CARD, activeforeground=TEXT, font=self.font(10)).pack(side="left", padx=(8, 12))
        tk.Label(row, text="Contesto", bg=CARD, fg=MUTED, font=self.font(10)).pack(side="left")
        ttk.Combobox(row, textvariable=self.ctx_var, values=["4096", "8192", "16384", "32768"], width=6,
                     state="readonly").pack(side="left", padx=(4, 12))
        tk.Checkbutton(row, text="Includi versioni modificate", variable=self.ft_var, bg=CARD, fg=TEXT, selectcolor=BG,
                       activebackground=CARD, activeforeground=TEXT, font=self.font(10)).pack(side="left")

        btns = tk.Frame(panel, bg=CARD)
        btns.pack(fill="x", padx=16, pady=(0, 14))
        self.go = tk.Button(btns, text="Analizza", command=self.analyze_clicked, bg=ACCENT, fg="white", bd=0,
                            padx=22, pady=7, font=self.font(11, True), activebackground="#2563eb", activeforeground="white",
                            cursor="hand2")
        self.go.pack(side="left")
        tk.Button(btns, text="Rileggi il PC", command=self.start, bg=BG, fg=TEXT, bd=0, padx=14, pady=7,
                  font=self.font(10), activebackground=CARD, activeforeground=TEXT, cursor="hand2").pack(side="left", padx=8)

        self.bar = ttk.Progressbar(self, mode="indeterminate")
        self.bar.pack(fill="x", padx=22, pady=(4, 0))
        self.status = tk.Label(self, text="", bg=BG, fg=MUTED, font=self.font(10), anchor="w")
        self.status.pack(fill="x", padx=22, pady=(2, 4))

        # risultati scorrevoli
        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=22, pady=(0, 6))
        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=BG)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(ev, self._wheel)

        foot = tk.Frame(self, bg=BG)
        foot.pack(fill="x", padx=22, pady=(0, 12))
        tk.Label(foot, text="Stime indicative. Il programma non invia dati del tuo PC.", bg=BG, fg=MUTED,
                 font=self.font(9)).pack(side="left")
        for txt, url in (("Codice su GitHub", REPO), ("Cosmonet.info", SITE)):
            l = tk.Label(foot, text=txt, bg=BG, fg=ACCENT, font=self.font(9), cursor="hand2")
            l.pack(side="right", padx=(12, 0))
            l.bind("<Button-1>", lambda e, u=url: webbrowser.open(u))

    def _field(self, parent, label, var, width):
        tk.Label(parent, text=label, bg=CARD, fg=MUTED, font=self.font(10)).pack(side="left")
        tk.Entry(parent, textvariable=var, width=width, bg=BG, fg=TEXT, insertbackground=TEXT, bd=0,
                 font=self.font(11), justify="center").pack(side="left", padx=(5, 14), ipady=4)

    def _wheel(self, e):
        if e.num == 4:
            self.canvas.yview_scroll(-3, "units")
        elif e.num == 5:
            self.canvas.yview_scroll(3, "units")
        else:
            self.canvas.yview_scroll(int(-e.delta / 40) or (-1 if e.delta > 0 else 1), "units")

    # ------------------------------------------------------------ hardware
    def start(self):
        """Rileva l'hardware in un thread e poi lancia l'analisi."""
        if self.busy:
            return
        self._set_busy(True, "Leggo RAM e scheda video...")
        threading.Thread(target=self._detect_worker, daemon=True).start()

    def _detect_worker(self):
        try:
            hw = core.detect_hardware()
        except Exception as e:  # il rilevamento non deve mai bloccare il programma
            hw = core.Hardware()
            hw.notes.append(f"Rilevamento non riuscito ({e}): inserisci i valori a mano.")
        self.q.put(("hw", hw))

    def _apply_hw(self, hw):
        p = self.preset
        if p.get("ram") is not None:
            hw.ram_gb, hw.manual = p["ram"], True
        if p.get("vram") is not None:
            hw.gpus = [core.Gpu("GPU indicata a mano", p["vram"])] if p["vram"] > 0 else []
            hw.unified, hw.manual = False, True
        if p.get("unified"):
            hw.unified, hw.gpus, hw.manual = True, [], True
        self.preset = {}  # i valori passati da riga di comando valgono solo la prima volta
        self.hw = hw
        self.ram_var.set(fmt(hw.ram_gb).replace(",", "."))
        self.vram_var.set(fmt(hw.vram_gb).replace(",", ".") if hw.gpus else "0")
        self.uni_var.set(hw.unified)
        parts = []
        if not hw.manual:
            parts.append(f"{hw.cpu} ({hw.threads} thread)" if hw.threads else hw.cpu)
        parts.append(f"RAM {fmt(hw.ram_gb)} GB" + (" (memoria unificata)" if hw.unified else ""))
        if hw.gpus:
            parts.append("; ".join(f"{g.name} {fmt(g.vram_gb)} GB" for g in hw.gpus))
        elif not hw.unified:
            parts.append("nessuna scheda video con VRAM rilevata")
        self.hw_label.config(text="   |   ".join(parts))
        self.hw_note.config(text="  ".join(hw.notes))

    def _hw_from_fields(self):
        """Prende i valori dai campi (che l'utente puo' correggere a mano)."""
        def num(v, default=0.0):
            try:
                return max(0.0, float(v.get().replace(",", ".")))
            except ValueError:
                return default
        hw = core.Hardware(cpu=self.hw.cpu, threads=self.hw.threads, ram_gb=num(self.ram_var),
                           unified=self.uni_var.get(), disk_free_gb=self.hw.disk_free_gb, manual=True)
        vram = num(self.vram_var)
        if hw.unified:
            hw.gpus = []
        elif vram > 0:
            hw.gpus = [core.Gpu("GPU", vram)]
        return hw

    # ------------------------------------------------------------- analisi
    def analyze_clicked(self):
        if self.busy:
            return
        hw = self._hw_from_fields()
        if hw.ram_gb <= 0:
            self.status.config(text="Inserisci la RAM del tuo computer (in GB) e riprova.", fg=RED)
            return
        self.run_analysis(hw)

    def run_analysis(self, hw):
        self._set_busy(True, "Avvio l'analisi...")
        ctx = int(self.ctx_var.get())
        ft = self.ft_var.get()

        def work():
            try:
                res = core.analyze(hw, ctx, 8, ft, progress=lambda m: self.q.put(("status", m)))
                self.q.put(("done", (hw, ctx, res)))
            except Exception as e:  # rete assente, servizi non raggiungibili...
                self.q.put(("error", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _set_busy(self, on, msg=""):
        self.busy = on
        self.go.config(state="disabled" if on else "normal")
        self.status.config(text=msg, fg=MUTED)
        if on:
            self.bar.start(12)
        else:
            self.bar.stop()

    def _poll(self):
        try:
            while True:
                kind, data = self.q.get_nowait()
                if kind == "hw":
                    self._apply_hw(data)
                    if data.ram_gb > 0:
                        self.busy = False
                        self.run_analysis(self._hw_from_fields())
                    else:
                        self._set_busy(False, "Non riesco a leggere la RAM: inseriscila a mano e premi Analizza.")
                        self.status.config(fg=YELLOW)
                elif kind == "status":
                    self.status.config(text=data, fg=MUTED)
                elif kind == "done":
                    hw, ctx, res = data
                    self._set_busy(False, f"Fatto. Classifica Arena aggiornata al {res.date or 'ultima disponibile'}.")
                    self._show(hw, ctx, res)
                elif kind == "error":
                    self._set_busy(False)
                    self.status.config(text=f"Non riesco a scaricare i dati ({data}). Controlla la connessione e riprova.", fg=RED)
        except queue.Empty:
            pass
        self.after(150, self._poll)

    # ------------------------------------------------------------ risultati
    def _clear(self):
        for w in self.inner.winfo_children():
            w.destroy()
        self.canvas.yview_moveto(0)

    def _title(self, text, sub=""):
        f = tk.Frame(self.inner, bg=BG)
        f.pack(fill="x", pady=(14, 4))
        tk.Label(f, text=text, bg=BG, fg=GREEN, font=self.font(13, True)).pack(side="left")
        if sub:
            tk.Label(f, text="  " + sub, bg=BG, fg=MUTED, font=self.font(9)).pack(side="left")

    def _show(self, hw, ctx, res):
        self._clear()
        pool = hw.usable_ram_gb if hw.unified else hw.usable_vram_gb
        tk.Label(self.inner, text=("Memoria utilizzabile: " + fmt(pool) + " GB (memoria unificata)" if hw.unified else
                 f"Memoria utilizzabile: {fmt(pool)} GB di VRAM + {fmt(hw.usable_ram_gb)} GB di RAM") +
                 f"  -  contesto {ctx} token", bg=BG, fg=MUTED, font=self.font(10), anchor="w").pack(fill="x")
        self._title("I migliori che girano sul tuo PC", "classifica Arena, solo licenze aperte")
        if res.arena:
            for i, f in enumerate(res.arena[:8], 1):
                self._card(i, f)
        else:
            tk.Label(self.inner, text="Nessun modello dell'Arena entra nella memoria disponibile.", bg=BG, fg=MUTED,
                     font=self.font(11)).pack(anchor="w")
        shown = {a.model.repo for a in res.arena[:8]}
        trend = [f for f in res.trending if f.model.repo not in shown][:4]
        if trend:
            self._title("In tendenza su Hugging Face", "adatti al tuo PC")
            for i, f in enumerate(trend, 1):
                self._card(i, f)
        if res.miss:
            self._title("Appena fuori portata")
            for m, need, lack in res.miss:
                tk.Label(self.inner, text=f"{m.name} (Arena {int(m.arena_rating or 0)}): servono circa {fmt(need)} GB, "
                         f"te ne mancano {fmt(lack)} GB", bg=BG, fg=YELLOW, font=self.font(10), anchor="w").pack(fill="x", pady=1)

    def _card(self, i, f):
        m = f.model
        card = tk.Frame(self.inner, bg=CARD)
        card.pack(fill="x", pady=5)
        top = tk.Frame(card, bg=CARD)
        top.pack(fill="x", padx=14, pady=(10, 2))
        tk.Label(top, text=f"{i}.", bg=CARD, fg=MUTED, font=self.font(12, True)).pack(side="left")
        tk.Label(top, text=" " + m.name, bg=CARD, fg=TEXT, font=self.font(13, True)).pack(side="left")
        if m.arena_rating:
            tk.Label(top, text=f"   Arena {int(m.arena_rating)} (#{m.arena_rank})", bg=CARD, fg=VIOLET,
                     font=self.font(10, True)).pack(side="left")
        moe = f", {fmt(m.active_b, 0 if m.active_b == int(m.active_b) else 1)}B attivi (MoE)" if m.active_b else ""
        tk.Label(top, text=f"   {fmt(m.params_b, 0 if m.params_b >= 10 else 1)}B parametri{moe}", bg=CARD, fg=MUTED,
                 font=self.font(10)).pack(side="left")

        bpw = f.size_gb * 8 / m.params_b if m.params_b else 0
        est = "" if m.exact else " (stima)"
        line = (f"Quantizzazione {f.quant} - {core.quality_text(bpw)}   |   file {fmt(f.size_gb)} GB{est}   |   "
                f"memoria necessaria circa {fmt(f.need_gb)} GB")
        tk.Label(card, text=line, bg=CARD, fg=TEXT, font=self.font(10), anchor="w").pack(fill="x", padx=14)

        where = {"GPU": ("tutto in GPU", GREEN), "MISTO": ("GPU + RAM", YELLOW), "CPU": ("solo CPU/RAM", YELLOW)}[f.tier]
        sp = {"veloce": GREEN, "media": YELLOW, "lenta": RED}[f.speed]
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", padx=14, pady=(2, 4))
        tk.Label(row, text=where[0], bg=CARD, fg=where[1], font=self.font(10, True)).pack(side="left")
        tk.Label(row, text="   velocita' ", bg=CARD, fg=MUTED, font=self.font(10)).pack(side="left")
        tk.Label(row, text=f.speed, bg=CARD, fg=sp, font=self.font(10, True)).pack(side="left")
        if f.note:
            tk.Label(row, text="   " + f.note, bg=CARD, fg=MUTED, font=self.font(10)).pack(side="left")

        cmd = f"ollama run hf.co/{m.repo}:{f.quant}"
        crow = tk.Frame(card, bg=CARD)
        crow.pack(fill="x", padx=14, pady=(0, 12))
        e = tk.Entry(crow, bg=BG, fg="#93c5fd", bd=0, font=("Courier New" if sys.platform == "win32" else "Courier", 10),
                     readonlybackground=BG, relief="flat")
        e.insert(0, cmd)
        e.config(state="readonly")
        e.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        b = tk.Button(crow, text="Copia comando", bg=ACCENT, fg="white", bd=0, padx=12, pady=3, font=self.font(9, True),
                      activebackground="#2563eb", activeforeground="white", cursor="hand2")
        b.config(command=lambda c=cmd, btn=b: self._copy(c, btn))
        b.pack(side="right")

    def _copy(self, text, btn):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        btn.config(text="Copiato!")
        self.after(1500, lambda: btn.config(text="Copia comando"))


def main(argv=None):
    p = argparse.ArgumentParser(description="CosmoLLM Check - versione grafica")
    p.add_argument("--ram", type=float, help="RAM in GB (sostituisce il valore rilevato)")
    p.add_argument("--vram", type=float, help="VRAM in GB (sostituisce il valore rilevato)")
    p.add_argument("--unified", action="store_true", help="memoria unificata (Mac Apple Silicon)")
    a = p.parse_args(argv)
    if sys.platform == "win32":
        try:  # testo nitido sugli schermi ad alta risoluzione
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    App({"ram": a.ram, "vram": a.vram, "unified": a.unified}).mainloop()


if __name__ == "__main__":
    main()
