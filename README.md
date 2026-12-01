# CosmoLLM Check

Scopri **quali modelli AI aperti puoi far girare sul tuo computer**. Il programma legge RAM, scheda video e memoria unificata, scarica ogni volta l'elenco aggiornato dei modelli e ti dice cosa entra davvero, con il comando pronto da copiare.

Niente elenco da aggiornare a mano: i dati arrivano online a ogni avvio (con cache locale).

## Come si usa

Serve solo Python 3.9 o successivo. Nessuna libreria da installare.

```
git clone https://github.com/CosmoNetinfo/cosmollm-check.git
cd cosmollm-check
python cosmollm_check.py
```

Su Linux e macOS usa `python3` al posto di `python`.

## Opzioni utili

| Opzione | Cosa fa |
|---|---|
| `--ram 32 --vram 12` | indica tu RAM e VRAM (in GB), utile se il rilevamento non basta |
| `--unified` | Mac Apple Silicon e altre memorie unificate |
| `--cpu-only` | ignora la scheda video |
| `--ctx 16384` | contesto in token (piu' contesto = piu' memoria) |
| `--top 15` | quanti modelli mostrare |
| `--bandwidth 300` | banda di memoria in GB/s per stimare i token al secondo |
| `--include-finetunes` | includi versioni modificate dalla community |
| `--json` | risultato in JSON |
| `--refresh` / `--offline` | riscarica i dati / usa solo la cache |

## Da dove arrivano i dati

- **Classifica Arena** (dataset pubblico `lmarena-ai/leaderboard-dataset` su Hugging Face): qualita' dei modelli con licenza aperta.
- **Hugging Face Hub**: repository GGUF, parametri, download, tendenze e **dimensione reale dei file** di ogni quantizzazione.

Nessuna chiave API. Il programma non invia dati del tuo PC: scarica soltanto elenchi di modelli.

## Come stima la memoria

Memoria necessaria = file del modello + cache del contesto + margine del runtime. E' una stima prudente: la velocita' reale dipende da driver, runtime (Ollama, LM Studio, llama.cpp) e banda di memoria. Sui Mac si considera utilizzabile circa il 70% della memoria unificata. Sui modelli MoE conta la memoria totale, ma la velocita' dipende dai soli parametri attivi.

## Test

```
python -m unittest discover -s tests
```

## Licenza

MIT. Progetto di [Cosmonet.info](https://www.cosmonet.info/).
