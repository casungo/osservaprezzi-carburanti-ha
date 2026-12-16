# Acquisire le schermate del README

[English](#capture-the-readme-screenshots)

Servono Docker, Python 3.14 e [uv](https://docs.astral.sh/uv/). La mappa richiede accesso a Internet per scaricare le tessere cartografiche. Esegui i comandi dalla radice del repository.

```sh
docker pull ghcr.io/home-assistant/home-assistant:2026.12.2
uv run --isolated --with playwright==1.66.0 -m playwright install chromium
uv run --isolated --with playwright==1.66.0 -m scripts.capture_readme_screenshots
uv run --isolated --with playwright==1.66.0 -m scripts.capture_readme_screenshots --theme light
```

Usa `--language en` per acquisire le varianti inglesi e `--output` per cambiare directory di destinazione. Usa `--chromium` con il percorso di un browser Chromium già installato.

Lo script avvia un container Home Assistant temporaneo disponibile solo su localhost. Usa stazioni immaginarie a Roma, prezzi e orari di esempio e 30 giorni di storico dimostrativo. L’istanza carica l’integrazione dal checkout corrente. Lo script rimuove il container e la configurazione temporanea alla fine.

## Capture the README screenshots

Requirements are Docker, Python 3.14, and [uv](https://docs.astral.sh/uv/). The map requires Internet access for its tiles. Run the commands above from the repository root.

Use `--language en` for English captures, `--output` to change the destination, or `--chromium` to select an installed Chromium browser.

The script starts a disposable Home Assistant container on localhost. It loads the integration from the current checkout and uses three fictional stations in Rome, sample prices and opening hours, and 30 days of demo history. It removes the container and temporary configuration on exit.
