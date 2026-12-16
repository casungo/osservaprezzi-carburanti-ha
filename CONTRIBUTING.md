# Contribuire

Per un problema di funzionamento, usa il [modulo per i bug](https://github.com/casungo/osservaprezzi-carburanti-ha/issues/new/choose). Indica le versioni di Home Assistant e dell’integrazione, i passaggi per riprodurlo e il risultato atteso. Se alleghi la diagnostica, controlla prima che il file non contenga informazioni personali. Per una vulnerabilità, segui la [procedura di segnalazione privata](./SECURITY.md).

## Preparare una pull request

1. Crea un branch da `master` e limita le modifiche a un solo problema.
2. Usa Python 3.14 ed esegui `make setup` per preparare gli ambienti di test, poi `make check`.
3. Per una modifica ai testi, aggiorna `strings.json` in inglese, mantieni `translations/en.json` identico e aggiorna le altre lingue in `translations/`. Conserva le chiavi e i segnaposto esistenti. Aggiorna entrambe le versioni delle guide interessate.
4. Apri la pull request indicando cosa cambia e quali verifiche hai eseguito. Se cambiano le entità o le azioni, descrivi l’effetto sulle configurazioni esistenti.
