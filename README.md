# CosmoLLM Check

Scopri **quali modelli AI aperti puoi far girare sul tuo computer**. Il programma si apre, **legge da solo RAM e scheda video**, scarica l'elenco aggiornato dei modelli e ti mostra cosa entra davvero, con il comando pronto da copiare.

Niente elenco da aggiornare a mano: i dati arrivano online a ogni avvio (con cache locale).

![CosmoLLM Check su un PC con 32 GB di RAM e 12 GB di VRAM](docs/pc-gaming-32gb-12gb-vram.png)

## Come si usa (programma portable, senza installare nulla)

1. Vai nella pagina [Releases](https://github.com/CosmoNetinfo/cosmollm-check/releases) e scarica il file per il tuo sistema:
   - **Windows**: `CosmoLLM-Check-Windows.exe`
   - **macOS**: `CosmoLLM-Check-macOS.zip` (decomprimi e apri l'app)
   - **Linux**: `CosmoLLM-Check-Linux` (rendilo eseguibile e avvialo)
2. Fai doppio clic. Il programma legge il tuo hardware e parte l'analisi da solo.
3. Copia il comando con il pulsante **Copia comando** e incollalo nel terminale di [Ollama](https://www.cosmonet.info/ollama/). In LM Studio cerchi lo stesso repository nella ricerca dei modelli.

Nota: i programmi non sono firmati digitalmente. Windows SmartScreen o macOS Gatekeeper possono mostrare un avviso al primo avvio: e' normale per programmi indipendenti. Se preferisci, puoi leggere il codice e avviarlo da Python (vedi sotto).

Se la scheda video non viene letta (ad esempio alcune schede AMD o integrate), scrivi la VRAM a mano nel campo apposito e premi **Analizza**.

## Da Python (per chi preferisce il codice)

Serve Python 3.9 o successivo, nessuna libreria da installare.

```
git clone https://github.com/CosmoNetinfo/cosmollm-check.git
cd cosmollm-check
python cosmollm_gui.py        # finestra grafica
python cosmollm_check.py      # versione da terminale
```

Su Linux e macOS usa `python3`. Su alcune distribuzioni Linux la finestra grafica richiede il pacchetto `python3-tk`.

### Opzioni della versione da terminale

| Opzione | Cosa fa |
|---|---|
| `--ram 32 --vram 12` | indica tu RAM e VRAM (in GB) |
| `--unified` | Mac Apple Silicon e altre memorie unificate |
| `--cpu-only` | ignora la scheda video |
| `--ctx 16384` | contesto in token (piu' contesto = piu' memoria) |
| `--top 15` | quanti modelli mostrare |
| `--bandwidth 300` | banda di memoria in GB/s per stimare i token al secondo |
| `--include-finetunes` | includi versioni modificate dalla community |
| `--json` | risultato in JSON |
| `--refresh` / `--offline` | riscarica i dati / usa solo la cache |

`--ram`, `--vram` e `--unified` funzionano anche con `cosmollm_gui.py`.

## Da dove arrivano i dati

- **Classifica Arena** (dataset pubblico `lmarena-ai/leaderboard-dataset` su Hugging Face): qualita' dei modelli con licenza aperta.
- **Hugging Face Hub**: repository GGUF, parametri, download, tendenze e **dimensione reale dei file** di ogni quantizzazione.

Nessuna chiave API. Il programma non invia dati del tuo PC: scarica soltanto elenchi di modelli.

## Come stima la memoria

Memoria necessaria = file del modello + cache del contesto + margine del runtime. E' una stima prudente: la velocita' reale dipende da driver, runtime (Ollama, LM Studio, llama.cpp) e banda di memoria. Sui Mac si considera utilizzabile circa il 70% della memoria unificata. Sui modelli MoE conta la memoria totale, ma la velocita' dipende dai soli parametri attivi.

## Limiti noti

- Le velocita' sono indicative, non benchmark.
- La VRAM delle schede non NVIDIA si legge in automatico solo su Linux (AMD) e, con un metodo ancora poco testato, su Windows: in caso di dubbio usa il campo manuale.
- Gli screenshot sono stati fatti con valori hardware simulati.

## Costruire i programmi portable

Il file `.github/workflows/build.yml` costruisce con PyInstaller i programmi per Windows, macOS e Linux e li allega alla release quando pubblichi un tag `v*`. In locale: `pip install pyinstaller` e poi `pyinstaller --onefile --windowed --name CosmoLLM-Check cosmollm_gui.py`.

## Test

```
python -m unittest discover -s tests
```

## Licenza

MIT. Progetto di [Cosmonet.info](https://www.cosmonet.info/).
