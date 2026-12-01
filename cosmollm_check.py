#!/usr/bin/env python3
"""
CosmoLLM Check - quali modelli AI puoi far girare sul TUO computer.

Legge l'hardware del PC (RAM, scheda video, memoria unificata), scarica ogni volta
l'elenco aggiornato dei modelli aperti e li confronta con la memoria disponibile.

Fonti dei dati (tutte pubbliche, nessuna chiave API):
  - Classifica Arena (lmarena-ai/leaderboard-dataset su Hugging Face): qualita' dei modelli
    a licenza aperta, categoria "overall".
  - Hugging Face Hub: repository GGUF, parametri, download, tendenze e dimensione reale dei file.

Solo libreria standard di Python (3.9+). Nessun dato del tuo PC viene inviato in rete:
il programma si limita a scaricare gli elenchi dei modelli.

Progetto di Cosmonet.info - licenza MIT.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import ctypes
import glob
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

VERSION = "1.0.0"
UA = f"CosmoLLM-Check/{VERSION} (+https://www.cosmonet.info/)"
HF = "https://huggingface.co"
ARENA_FILTER = "https://datasets-server.huggingface.co/filter"
ARENA_DATASET = "lmarena-ai/leaderboard-dataset"

# Bit per peso approssimativi delle quantizzazioni piu' comuni di llama.cpp.
# Servono solo per la stima iniziale: per i modelli finalisti il programma
# legge poi la dimensione REALE dei file dal repository.
QUANT_BPW: Dict[str, float] = {
    "Q2_K": 2.96,
    "Q3_K_M": 3.91,
    "Q4_K_M": 4.89,
    "Q5_K_M": 5.69,
    "Q6_K": 6.56,
    "Q8_0": 8.50,
}
QUANT_LABEL = {
    2: "qualita' ridotta",
    3: "discreta",
    4: "buona (consigliata)",
    5: "molto buona",
    6: "ottima",
    8: "quasi originale",
}
FINETUNE_WORDS = (
    "uncensored", "abliterated", "heretic", "obliterated", "lora", "merge", "dpo",
    "roleplay", "erp", "nsfw", "jailbreak", "coder", "distill",
)
QUANT_RE = re.compile(
    r"(?<![A-Za-z0-9])((?:UD-)?(?:IQ\d_[A-Z0-9]+|Q\d_K_[SML]|Q\d_K(?:_XL)?|Q\d_\d|BF16|F16|F32|MXFP4))(?![A-Za-z0-9])",
    re.IGNORECASE,
)

# ----------------------------------------------------------------------------
# Utilita'
# ----------------------------------------------------------------------------


def fmt(x: float, nd: int = 1) -> str:
    return f"{x:.{nd}f}".replace(".", ",")


def cache_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    d = base / "cosmollm-check"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_get(key: str, ttl: float, allow_stale: bool = False):
    p = cache_dir() / (re.sub(r"[^A-Za-z0-9_.-]", "_", key) + ".json")
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if allow_stale or time.time() - data.get("t", 0) < ttl:
        return data.get("v")
    return None


def cache_put(key: str, value) -> None:
    p = cache_dir() / (re.sub(r"[^A-Za-z0-9_.-]", "_", key) + ".json")
    try:
        p.write_text(json.dumps({"t": time.time(), "v": value}), encoding="utf-8")
    except OSError:
        pass


def http_json(url: str, params: Optional[dict] = None, timeout: int = 30, retries: int = 2):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as e:  # noqa: PERF203
            last = e
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Richiesta fallita: {url[:90]}... ({last})")


# ----------------------------------------------------------------------------
# Hardware
# ----------------------------------------------------------------------------


@dataclass
class Gpu:
    name: str
    vram_gb: float


@dataclass
class Hardware:
    cpu: str = "CPU sconosciuta"
    threads: int = 0
    ram_gb: float = 0.0
    gpus: List[Gpu] = field(default_factory=list)
    unified: bool = False  # memoria unificata (Apple Silicon)
    disk_free_gb: float = 0.0
    notes: List[str] = field(default_factory=list)
    manual: bool = False

    @property
    def vram_gb(self) -> float:
        return sum(g.vram_gb for g in self.gpus)

    @property
    def usable_ram_gb(self) -> float:
        """RAM che si puo' dedicare ai modelli lasciando respiro al sistema."""
        if self.unified:
            return self.ram_gb * 0.70
        return max(0.0, self.ram_gb - max(3.0, self.ram_gb * 0.15))

    @property
    def usable_vram_gb(self) -> float:
        if self.unified:
            return self.usable_ram_gb
        if self.vram_gb <= 0:
            return 0.0
        return max(0.0, self.vram_gb * 0.94 - 0.5)


def _run(cmd: List[str], timeout: int = 8) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def detect_ram_gb() -> float:
    system = platform.system()
    try:
        if system == "Linux":
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024 / 1024**3
        elif system == "Darwin":
            return int(_run(["sysctl", "-n", "hw.memsize"])) / 1024**3
        elif system == "Windows":
            class MEMSTAT(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            st = MEMSTAT()
            st.dwLength = ctypes.sizeof(MEMSTAT)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))  # type: ignore[attr-defined]
            return st.ullTotalPhys / 1024**3
    except (OSError, ValueError, AttributeError):
        pass
    return 0.0


def detect_cpu() -> Tuple[str, int]:
    name = platform.processor() or "CPU sconosciuta"
    system = platform.system()
    try:
        if system == "Linux":
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.lower().startswith("model name"):
                    name = line.split(":", 1)[1].strip()
                    break
        elif system == "Darwin":
            name = _run(["sysctl", "-n", "machdep.cpu.brand_string"]) or name
    except OSError:
        pass
    return name, os.cpu_count() or 0


def detect_gpus(hw: Hardware) -> None:
    # NVIDIA
    if shutil.which("nvidia-smi"):
        out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
        for line in out.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2 and parts[-1].isdigit():
                hw.gpus.append(Gpu(", ".join(parts[:-1]), int(parts[-1]) / 1024))
    # AMD su Linux (driver amdgpu): la memoria video e' esposta da sysfs
    if platform.system() == "Linux":
        for path in glob.glob("/sys/class/drm/card[0-9]*/device/mem_info_vram_total"):
            try:
                vendor = Path(path).with_name("vendor").read_text().strip()
                vram = int(Path(path).read_text().strip()) / 1024**3
            except (OSError, ValueError):
                continue
            if vendor == "0x1002" and vram >= 2:
                hw.gpus.append(Gpu("GPU AMD (amdgpu)", vram))
    # Apple Silicon: memoria condivisa fra CPU e GPU
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        hw.unified = True
        hw.notes.append("Apple Silicon: CPU e GPU usano la stessa memoria (stima: 70% utilizzabile).")
    # Windows: la VRAM delle schede non NVIDIA si legge dal registro (il valore di WMI si ferma a 4 GB)
    if platform.system() == "Windows":
        ps = ("Get-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Class\\"
              "{4d36e968-e325-11ce-bfc1-08002be10318}\\0*' -ErrorAction SilentlyContinue | ForEach-Object { "
              "$m = $_.'HardwareInformation.qwMemorySize'; if ($m -is [array]) { $m = [BitConverter]::ToInt64($m,0) }; "
              "\"$($_.DriverDesc)|$m\" }")
        out = _run(["powershell", "-NoProfile", "-Command", ps], timeout=20)
        names = []
        for line in out.splitlines():
            if "|" not in line:
                continue
            name, _, mem = line.partition("|")
            names.append(name.strip())
            if not mem.strip().isdigit():
                continue
            vram = int(mem) / 1024**3
            low = name.lower()
            if vram < 1.5 or "nvidia" in low and hw.gpus or "microsoft" in low:
                continue
            if not any(g.name == name.strip() for g in hw.gpus):
                hw.gpus.append(Gpu(name.strip(), vram))
        if not hw.gpus and names:
            hw.notes.append("Scheda video rilevata (" + "; ".join(names) + ") ma la VRAM non e' leggibile: "
                            "indicala tu a mano (le schede integrate usano la RAM di sistema).")


def detect_hardware() -> Hardware:
    hw = Hardware()
    hw.ram_gb = detect_ram_gb()
    hw.cpu, hw.threads = detect_cpu()
    detect_gpus(hw)
    try:
        hw.disk_free_gb = shutil.disk_usage(Path.home()).free / 1024**3
    except OSError:
        pass
    if hw.ram_gb <= 0:
        hw.notes.append("RAM non rilevata: usa --ram per indicarla.")
    return hw


# ----------------------------------------------------------------------------
# Modelli e calcolo della memoria
# ----------------------------------------------------------------------------


@dataclass
class Model:
    name: str
    repo: str
    params_b: float
    active_b: Optional[float] = None
    source: str = "arena"  # arena | trending
    arena_rating: Optional[float] = None
    arena_rank: Optional[int] = None
    arena_votes: Optional[int] = None
    license: str = ""
    downloads: int = 0
    trending: float = 0.0
    updated: str = ""
    sizes: Dict[str, float] = field(default_factory=dict)  # quantizzazione -> GB reali
    exact: bool = False

    def quants(self) -> List[Tuple[str, float, float]]:
        """Elenco (nome, GB, bit per peso) ordinato dal piu' leggero al piu' pesante."""
        if self.sizes:
            items = [(q, gb) for q, gb in self.sizes.items()]
        else:
            items = [(q, self.params_b * bpw / 8) for q, bpw in QUANT_BPW.items()]
        out = [(q, gb, gb * 8 / self.params_b if self.params_b else 0) for q, gb in items]
        return sorted(out, key=lambda x: x[1])


@dataclass
class Fit:
    model: Model
    quant: str
    size_gb: float
    need_gb: float
    tier: str  # GPU | MISTO | CPU
    speed: str
    gpu_fraction: float
    note: str = ""
    score: float = 0.0


def need_gb(weights_gb: float, ctx: int) -> float:
    """Memoria totale stimata: pesi + cache del contesto + margine del runtime."""
    return weights_gb * (1 + 0.08 * ctx / 8192) + 1.0


def tier_for(need: float, hw: Hardware) -> Optional[str]:
    if hw.unified:
        return "GPU" if need <= hw.usable_ram_gb else None
    vram = hw.usable_vram_gb
    if vram >= 1.5:
        if need <= vram:
            return "GPU"
        if need <= vram + hw.usable_ram_gb:
            return "MISTO"
        return None
    return "CPU" if need <= hw.usable_ram_gb else None


def speed_label(tier: str, frac: float, model: Model) -> str:
    level = {"GPU": 3, "MISTO": 2 if frac >= 0.4 else 1, "CPU": 1}[tier]
    if tier == "MISTO" and frac >= 0.75:
        level = 3
    # MoE: a ogni parola si leggono solo gli esperti attivi, quindi si va piu' veloci
    if model.active_b and model.params_b and model.active_b / model.params_b < 0.25 and level < 3:
        level += 1
    return {1: "lenta", 2: "media", 3: "veloce"}[level]


def best_fit(model: Model, hw: Hardware, ctx: int) -> Optional[Fit]:
    legacy = ("Q4_0", "Q4_1", "Q5_0", "Q5_1", "Q4_K_S", "Q5_K_S", "IQ4_NL", "UD-IQ4_NL", "Q3_K_S", "Q3_K_L", "Q2_K_L")
    quants = [q for q in model.quants() if q[2] <= 9.0 and not q[0].upper().startswith(("F16", "BF16", "F32", "MXFP4"))
              and q[0].upper() not in legacy]
    if not quants:
        return None

    def t(q):
        return tier_for(need_gb(q[1], ctx), hw)

    good = [q for q in quants if q[2] >= 3.9]  # da circa Q3_K_M/Q4 in su: qualita' accettabile
    chosen = None
    # 1) la migliore quantizzazione "buona" che sta tutta in GPU (o in memoria unificata)
    gpu_ok = [q for q in good if t(q) == "GPU"]
    if gpu_ok:
        chosen = gpu_ok[-1]
    else:
        # 2) la piu' fedele (fino a circa 5 bit) che entra in GPU+RAM o solo RAM
        other = [q for q in good if t(q) in ("MISTO", "CPU") and q[2] <= 5.2]
        if other:
            chosen = other[-1]
        else:
            # 3) ultima spiaggia: qualsiasi quantizzazione che entri, la piu' fedele
            anyfit = [q for q in quants if t(q)]
            if anyfit:
                chosen = anyfit[-1]
    if not chosen:
        return None
    tier = t(chosen)
    name, gb, bpw = chosen
    need = need_gb(gb, ctx)
    frac = 1.0 if tier == "GPU" else (min(1.0, hw.usable_vram_gb / need) if tier == "MISTO" else 0.0)
    note = ""
    if bpw < 3.4:
        note = "quantizzazione molto spinta: qualita' ridotta"
    elif tier == "MISTO":
        note = f"circa {int(frac * 100)}% in GPU, il resto in RAM"
    return Fit(model, name, gb, need, tier, speed_label(tier, frac, model), frac, note)


def quality_text(bpw: float) -> str:
    for lim in (3.4, 4.2, 5.2, 6.1):
        if bpw < lim:
            return {3.4: QUANT_LABEL[2], 4.2: QUANT_LABEL[4], 5.2: QUANT_LABEL[5], 6.1: QUANT_LABEL[6]}[lim]
    return QUANT_LABEL[8]


# ----------------------------------------------------------------------------
# Fonti online
# ----------------------------------------------------------------------------


def parse_active(text: str) -> Optional[float]:
    m = re.search(r"[-_ .]A(\d+(?:\.\d+)?)B(?![A-Za-z])", text, re.IGNORECASE)
    return float(m.group(1)) if m else None


def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9.]", "", s.lower())


def is_finetune(repo: str, tags: List[str]) -> bool:
    low = repo.lower()
    if any(w in low for w in FINETUNE_WORDS):
        return True
    return any(t.startswith(("base_model:finetune:", "base_model:adapter:", "base_model:merge:")) for t in tags)


def hf_models(extra: dict, limit: int) -> list:
    params = {
        "filter": "gguf", "limit": limit,
        "expand[]": ["gguf", "downloads", "tags", "lastModified", "trendingScore"],
    }
    params.update(extra)
    return http_json(f"{HF}/api/models", params, timeout=40)


def model_from_hf(item: dict, name: str, source: str, params_hint: Optional[float] = None) -> Optional[Model]:
    g = item.get("gguf") or {}
    total = g.get("total") or 0
    if total < 3e8:
        return None
    return Model(
        name=name, repo=item["id"], params_b=total / 1e9, active_b=parse_active(name + " " + item["id"]),
        source=source, downloads=item.get("downloads", 0) or 0,
        trending=item.get("trendingScore", 0) or 0, updated=(item.get("lastModified") or "")[:10],
    )


def load_trending(include_finetunes: bool, refresh: bool, offline: bool) -> List[Model]:
    key = f"trending-{int(include_finetunes)}"
    cached = cache_get(key, 6 * 3600, allow_stale=offline) if not refresh or offline else None
    if cached is not None:
        return [Model(**m) for m in cached]
    if offline:
        return []
    items = hf_models({"pipeline_tag": "text-generation", "sort": "trendingScore"}, 80)
    best: Dict[str, Model] = {}
    for it in items:
        tags = it.get("tags") or []
        if not include_finetunes and is_finetune(it["id"], tags):
            continue
        base = next((t.split(":", 2)[2] for t in tags if t.startswith("base_model:quantized:")), it["id"])
        m = model_from_hf(it, it["id"].split("/")[-1].replace("-GGUF", "").replace("-gguf", ""), "trending")
        if not m or m.downloads < 2000:
            continue
        if base not in best or m.downloads > best[base].downloads:
            best[base] = m
    out = list(best.values())
    cache_put(key, [asdict(m) for m in out])
    return out


def arena_rows(limit: int) -> List[dict]:
    rows: List[dict] = []
    offset = 0
    while len(rows) < limit:
        data = http_json(ARENA_FILTER, {
            "dataset": ARENA_DATASET, "config": "text_style_control", "split": "latest",
            "where": "\"category\"='overall' AND \"license\"!='Proprietary'",
            "offset": offset, "length": 100,
        }, timeout=40)
        batch = [r["row"] for r in data.get("rows", [])]
        if not batch:
            break
        rows.extend(batch)
        offset += 100
        if offset >= data.get("num_rows_total", 0):
            break
    return rows[:limit]


def arena_base_name(name: str) -> str:
    n = re.sub(r"\(.*?\)", "", name)
    n = re.sub(r"\b(preview|thinking|non-thinking|instant|turbo|exp|max|high|beta)\b", "", n, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", n).strip(" -")


TRUSTED_ORGS = ("unsloth", "bartowski", "lmstudio-community", "ggml-org", "mradermacher", "QuantFactory")
NOISE = ("gguf", "instruct", "it", "chat", "official", "fp8", "bf16", "a3b", "a22b")


def stem(s: str) -> str:
    """Nome ridotto al nucleo: minuscolo, senza separatori ne' suffissi generici."""
    s = s.lower()
    for w in NOISE:
        s = re.sub(rf"(?<![a-z0-9]){w}(?![a-z0-9])", "", s)
    return re.sub(r"[^a-z0-9.]", "", s)


def resolve_arena_row(row: dict, include_finetunes: bool) -> Optional[Model]:
    """Cerca il repository GGUF del modello Arena. Il nome deve coincidere (non basta contenerlo)."""
    base = arena_base_name(row["model_name"])
    slug = re.sub(r"[^a-z0-9.]+", "-", base.lower()).strip("-")
    if len(slug) < 4:
        return None
    try:
        items = hf_models({"search": slug, "sort": "downloads"}, 20)
    except RuntimeError:
        return None
    target = stem(base)
    best = None
    for it in items:
        tags = it.get("tags") or []
        name = it["id"].split("/")[-1]
        if stem(name) != target:
            continue
        if not include_finetunes and is_finetune(it["id"], tags):
            continue
        m = model_from_hf(it, base, "arena")
        if not m:
            continue
        # i repository dei quantizzatori noti vengono prima, poi i piu' scaricati
        trusted = it["id"].split("/")[0].lower() in [o.lower() for o in TRUSTED_ORGS]
        key = (trusted, m.downloads)
        if best is None or key > best[0]:
            best = (key, m)
    if not best:
        return None
    m = best[1]
    m.arena_rating = float(row.get("rating") or 0)
    m.arena_rank = row.get("rank")
    m.arena_votes = int(row.get("vote_count") or 0)
    m.license = row.get("license") or ""
    return m


def load_arena(top: int, include_finetunes: bool, refresh: bool, offline: bool) -> Tuple[List[Model], str]:
    key = f"arena-{top}-{int(include_finetunes)}"
    cached = cache_get(key, 24 * 3600, allow_stale=offline) if not refresh or offline else None
    if cached is not None:
        return [Model(**m) for m in cached["models"]], cached.get("date", "")
    if offline:
        return [], ""
    rows = arena_rows(top)
    date = rows[0].get("leaderboard_publish_date", "") if rows else ""
    # una sola riga per modello (le varianti "Max", "High", "Thinking"... tengono il voto migliore)
    uniq: Dict[str, dict] = {}
    for r in rows:
        k = squash(arena_base_name(r["model_name"]))
        if k not in uniq or (r.get("rating") or 0) > (uniq[k].get("rating") or 0):
            uniq[k] = r
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        resolved = list(ex.map(lambda r: resolve_arena_row(r, include_finetunes), uniq.values()))
    models = [m for m in resolved if m]
    cache_put(key, {"date": date, "models": [asdict(m) for m in models]})
    return models, date


def exact_sizes(repo: str) -> Dict[str, float]:
    """Dimensione reale (GB) di ogni quantizzazione disponibile nel repository."""
    try:
        files = http_json(f"{HF}/api/models/{repo}/tree/main", {"recursive": "true"}, timeout=40)
    except RuntimeError:
        return {}
    sizes: Dict[str, int] = {}
    for f in files:
        path = f.get("path", "")
        base = path.split("/")[-1]
        low = base.lower()
        if f.get("type") != "file" or not low.endswith(".gguf"):
            continue
        if low.startswith(("mmproj", "mtp", "imatrix")) or "mtp-" in low:
            continue
        m = QUANT_RE.findall(path)
        if not m:
            continue
        q = m[-1].upper()
        size = (f.get("lfs") or {}).get("size") or f.get("size") or 0
        sizes[q] = sizes.get(q, 0) + size
    return {q: s / 1e9 for q, s in sizes.items() if s > 1e8}


def refine(fits: List[Fit], hw: Hardware, ctx: int, workers: int = 6) -> List[Fit]:
    def work(f: Fit) -> Optional[Fit]:
        sizes = exact_sizes(f.model.repo)
        if not sizes:
            return f
        f.model.sizes, f.model.exact = sizes, True
        new = best_fit(f.model, hw, ctx)
        return new
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        out = list(ex.map(work, fits))
    return [f for f in out if f]


# ----------------------------------------------------------------------------
# Classifiche
# ----------------------------------------------------------------------------


def rank_fits(models: List[Model], hw: Hardware, ctx: int) -> List[Fit]:
    fits = [f for f in (best_fit(m, hw, ctx) for m in models) if f]
    for f in fits:
        m = f.model
        if m.source == "arena":
            f.score = (m.arena_rating or 0) + {"veloce": 30, "media": 0, "lenta": -45}[f.speed]
        else:
            f.score = m.trending
    return sorted(fits, key=lambda f: f.score, reverse=True)


def near_miss(models: List[Model], hw: Hardware, ctx: int, n: int = 3) -> List[Tuple[Model, float, float]]:
    out = []
    pool = hw.usable_vram_gb + hw.usable_ram_gb if not hw.unified else hw.usable_ram_gb
    for m in models:
        if m.source != "arena":
            continue
        q = [x for x in m.quants() if x[0] in ("Q4_K_M", "Q4_K_XL", "UD-Q4_K_XL")] or [x for x in m.quants() if 4.0 <= x[2] <= 5.2]
        if not q:
            continue
        need = need_gb(q[0][1], ctx)
        if pool < need <= pool * 1.6:
            out.append((m, need, need - pool))
    out.sort(key=lambda x: -(x[0].arena_rating or 0))
    return out[:n]


@dataclass
class Analysis:
    arena: List[Fit]
    trending: List[Fit]
    miss: list
    date: str


def analyze(hw: Hardware, ctx: int = 8192, top: int = 10, include_finetunes: bool = False,
            refresh: bool = False, offline: bool = False, progress=None) -> Analysis:
    """Scarica il catalogo, lo confronta con l'hardware e restituisce i risultati.
    progress(msg) e' una funzione opzionale che riceve i messaggi di avanzamento."""
    say = progress or (lambda m: None)
    say("Scarico la classifica Arena e cerco i modelli su Hugging Face...")
    arena_models, arena_date = load_arena(120, include_finetunes, refresh, offline)
    say("Leggo i modelli in tendenza...")
    trending_models = load_trending(include_finetunes, refresh, offline)
    if not arena_models and not trending_models:
        raise RuntimeError("nessun dato disponibile: collegati a internet e riprova")
    arena_fits = rank_fits(arena_models, hw, ctx)
    trend_fits = rank_fits(trending_models, hw, ctx)
    if not offline:
        say("Leggo le dimensioni reali dei file di ogni modello...")
        arena_fits = rank_fits_refined(refine(arena_fits[:top + 6], hw, ctx), hw)
        trend_fits = rank_fits_refined(refine(trend_fits[:max(3, top // 2) + 4], hw, ctx), hw)
    fitted = {f.model.repo for f in arena_fits}
    miss = [x for x in near_miss(arena_models, hw, ctx, 8) if x[0].repo not in fitted][:3]
    return Analysis(arena_fits, trend_fits, miss, arena_date)


# ----------------------------------------------------------------------------
# Output
# ----------------------------------------------------------------------------


class C:
    on = True
    RESET, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"
    GREEN, YELLOW, RED, CYAN, BLUE, MAG = "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[34m", "\033[35m"

    @classmethod
    def c(cls, text: str, *codes: str) -> str:
        return ("".join(codes) + text + cls.RESET) if cls.on else text


def tier_text(fit: Fit) -> str:
    return {
        "GPU": C.c("tutto in GPU", C.GREEN),
        "MISTO": C.c("GPU + RAM", C.YELLOW),
        "CPU": C.c("solo CPU/RAM", C.YELLOW),
    }[fit.tier]


def speed_text(s: str) -> str:
    return C.c(s, {"veloce": C.GREEN, "media": C.YELLOW, "lenta": C.RED}[s])


def print_hw(hw: Hardware, ctx: int) -> None:
    print(C.c("  IL TUO COMPUTER", C.BOLD, C.CYAN) + (C.c("  (valori indicati a mano)", C.DIM) if hw.manual else ""))
    if not hw.manual:
        print(f"  CPU        {hw.cpu} ({hw.threads} thread)" if hw.threads else f"  CPU        {hw.cpu}")
    print(f"  RAM        {fmt(hw.ram_gb)} GB" + (C.c(" (memoria unificata)", C.DIM) if hw.unified else ""))
    if hw.gpus:
        for g in hw.gpus:
            print(f"  GPU        {g.name} - {fmt(g.vram_gb)} GB di VRAM")
    elif not hw.unified:
        print("  GPU        nessuna scheda con VRAM rilevata (si usa la CPU)")
    if hw.disk_free_gb and not hw.manual:
        print(f"  Disco      {fmt(hw.disk_free_gb, 0)} GB liberi")
    pool = hw.usable_ram_gb if hw.unified else hw.usable_vram_gb
    print(C.c(f"  Utilizzabile per i modelli: {fmt(pool)} GB " + ("(memoria unificata)" if hw.unified else
          f"di VRAM + {fmt(hw.usable_ram_gb)} GB di RAM") + f" - contesto di {ctx} token", C.DIM))
    for n in hw.notes:
        print(C.c("  ! " + n, C.YELLOW))
    print()


def print_fit(i: int, f: Fit, bandwidth: Optional[float]) -> None:
    m = f.model
    star = ""
    if m.arena_rating:
        star = C.c(f"Arena {int(m.arena_rating)}", C.MAG) + C.c(f" (#{m.arena_rank})", C.DIM) + "  "
    moe = f", {fmt(m.active_b, 0 if m.active_b == int(m.active_b) else 1)}B attivi (MoE)" if m.active_b else ""
    print(f"  {C.c(str(i).rjust(2) + '.', C.BOLD)} {C.c(m.name, C.BOLD)}  {star}{fmt(m.params_b, 0 if m.params_b >= 10 else 1)}B parametri{moe}")
    bpw = f.size_gb * 8 / m.params_b if m.params_b else 0
    real = "" if m.exact else C.c(" (stima)", C.DIM)
    line = (f"      {f.quant} - {quality_text(bpw)} - file {fmt(f.size_gb)} GB{real}, "
            f"memoria necessaria circa {fmt(f.need_gb)} GB")
    print(line)
    extra = f"      {tier_text(f)} - velocita' {speed_text(f.speed)}"
    if bandwidth and f.model.params_b:
        active_gb = f.size_gb * ((m.active_b / m.params_b) if m.active_b else 1.0)
        tps = 0.6 * bandwidth / max(active_gb, 0.1)
        extra += C.c(f" - circa {fmt(tps, 0)} token/s con {fmt(bandwidth, 0)} GB/s di banda (stima)", C.DIM)
    if f.note:
        extra += C.c(f" - {f.note}", C.DIM)
    print(extra)
    quant_tag = f.quant if f.quant.upper() in (q.upper() for q in m.sizes) or not m.sizes else f.quant
    print(C.c(f"      ollama run hf.co/{m.repo}:{quant_tag}", C.BLUE))
    print()


def report(hw: Hardware, arena: List[Fit], trending: List[Fit], miss, arena_date: str, ctx: int,
           top: int, bandwidth: Optional[float]) -> None:
    print()
    print(C.c("  CosmoLLM Check", C.BOLD, C.CYAN) + C.c(f"  v{VERSION} - Cosmonet.info", C.DIM))
    print(C.c("  Quali modelli AI aperti girano sul tuo computer, dati aggiornati online", C.DIM))
    print()
    print_hw(hw, ctx)
    print(C.c("  I MIGLIORI CHE GIRANO SUL TUO PC", C.BOLD, C.GREEN) +
          C.c(f"  (classifica Arena{', aggiornata al ' + arena_date if arena_date else ''}, solo licenze aperte)", C.DIM))
    print()
    if arena:
        for i, f in enumerate(arena[:top], 1):
            print_fit(i, f, bandwidth)
    else:
        print("  Nessun modello dell'Arena entra nella memoria disponibile.\n")
    if trending:
        print(C.c("  IN TENDENZA SU HUGGING FACE (adatti al tuo PC)", C.BOLD, C.GREEN))
        print()
        shown = [f for f in trending if f.model.repo not in {a.model.repo for a in arena[:top]}]
        for i, f in enumerate(shown[:max(3, top // 2)], 1):
            print_fit(i, f, bandwidth)
    if miss:
        print(C.c("  APPENA FUORI PORTATA", C.BOLD, C.YELLOW))
        for m, need, lack in miss:
            print(f"   - {m.name} (Arena {int(m.arena_rating or 0)}): servono circa {fmt(need)} GB, te ne mancano {fmt(lack)} GB")
        print()
    print(C.c("  Le dimensioni con \"(stima)\" sono calcolate; le altre sono lette dai file reali del repository.\n"
              "  Le velocita' sono indicative: dipendono da driver, runtime e banda di memoria.\n"
              "  Il programma non invia dati del tuo PC: scarica soltanto gli elenchi dei modelli.", C.DIM))
    print()


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cosmollm_check",
        description="Scopri quali modelli AI aperti puoi far girare sul tuo computer.",
    )
    p.add_argument("--ram", type=float, help="RAM in GB (sostituisce il valore rilevato)")
    p.add_argument("--vram", type=float, help="VRAM totale in GB (sostituisce il valore rilevato)")
    p.add_argument("--unified", action="store_true", help="memoria unificata (Mac Apple Silicon e simili)")
    p.add_argument("--cpu-only", action="store_true", help="ignora la scheda video")
    p.add_argument("--ctx", type=int, default=8192, help="contesto in token (default 8192)")
    p.add_argument("--top", type=int, default=10, help="quanti modelli mostrare (default 10)")
    p.add_argument("--bandwidth", type=float, help="banda di memoria in GB/s per stimare i token al secondo")
    p.add_argument("--include-finetunes", action="store_true",
                   help="includi anche versioni modificate dalla community (uncensored, abliterated...)")
    p.add_argument("--refresh", action="store_true", help="ignora la cache e riscarica i dati")
    p.add_argument("--offline", action="store_true", help="usa solo i dati gia' salvati")
    p.add_argument("--json", action="store_true", help="stampa il risultato in JSON")
    p.add_argument("--no-color", action="store_true", help="niente colori")
    p.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    return p


def apply_overrides(hw: Hardware, a: argparse.Namespace) -> Hardware:
    if a.ram is not None:
        hw.ram_gb, hw.manual = a.ram, True
    if a.cpu_only:
        hw.gpus, hw.unified, hw.manual = [], False, True
    if a.vram is not None:
        hw.gpus, hw.unified, hw.manual = ([Gpu("GPU indicata a mano", a.vram)] if a.vram > 0 else []), False, True
    if a.unified:
        hw.unified, hw.gpus, hw.manual = True, [], True
    return hw


def main(argv: Optional[List[str]] = None) -> int:
    a = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    C.on = (sys.stdout.isatty() or bool(os.environ.get("FORCE_COLOR"))) and not a.no_color and os.environ.get("NO_COLOR") is None
    if C.on and os.name == "nt":
        os.system("")  # abilita i colori ANSI nel terminale di Windows

    hw = apply_overrides(detect_hardware(), a)
    if hw.ram_gb <= 0:
        print("Non riesco a leggere la RAM: indicala con --ram (ad esempio --ram 16).", file=sys.stderr)
        return 2

    try:
        res = analyze(hw, a.ctx, a.top, a.include_finetunes, a.refresh, a.offline)
    except RuntimeError as e:
        print(f"Impossibile scaricare i dati ({e}). Riprova piu' tardi o usa --offline.", file=sys.stderr)
        return 3
    arena_fits, trend_fits, miss, arena_date = res.arena, res.trending, res.miss, res.date

    if a.json:
        def enc(f: Fit) -> dict:
            return {"modello": f.model.name, "repository": f.model.repo, "quantizzazione": f.quant,
                    "file_gb": round(f.size_gb, 2), "memoria_necessaria_gb": round(f.need_gb, 2),
                    "dove_gira": f.tier, "velocita": f.speed, "arena": f.model.arena_rating,
                    "parametri_miliardi": round(f.model.params_b, 1), "dimensione_reale": f.model.exact}
        print(json.dumps({
            "hardware": {"cpu": hw.cpu, "ram_gb": round(hw.ram_gb, 1), "vram_gb": round(hw.vram_gb, 1),
                         "memoria_unificata": hw.unified},
            "arena": [enc(f) for f in arena_fits[:a.top]],
            "tendenza": [enc(f) for f in trend_fits[:max(3, a.top // 2)]],
            "data_classifica": arena_date,
        }, ensure_ascii=False, indent=2))
        return 0

    report(hw, arena_fits, trend_fits, miss, arena_date, a.ctx, a.top, a.bandwidth)
    return 0


def rank_fits_refined(fits: List[Fit], hw: Hardware) -> List[Fit]:
    """Riordina dopo l'aggiornamento con le dimensioni reali."""
    for f in fits:
        m = f.model
        f.score = ((m.arena_rating or 0) + {"veloce": 30, "media": 0, "lenta": -45}[f.speed]) if m.source == "arena" else m.trending
    return sorted(fits, key=lambda f: f.score, reverse=True)


if __name__ == "__main__":
    sys.exit(main())
