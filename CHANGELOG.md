# Changelog

Tutte le modifiche rilevanti a questo progetto sono documentate in questo file.

Il formato segue [Keep a Changelog](https://keepachangelog.com/it-IT/1.1.0/) e il progetto adotta il [Semantic Versioning](https://semver.org/lang/it/spec/v2.0.0.html).

<!--
Linee guida per chi aggiorna questo file e le release notes su GitHub:
- Scrivi sempre in italiano semplice e chiaro: il testo viene mostrato agli utenti non tecnici di Home Assistant (HACS / Marketplace).
- Descrivi solo novità, miglioramenti visibili, correzioni e modifiche che impattano automazioni o template.
- Non includere nomi interni di codice (classi, funzioni, moduli, percorsi), numeri di test/coverage, lint/CI o benchmark.
- Ometti le modifiche puramente tecniche senza effetto per l'utente finale.
- Mantieni le intestazioni nel formato `## [<versione>] - YYYY-MM-DD`.
- Nel titolo della release su GitHub non ripetere il numero di versione o il tag (sono già mostrati da GitHub e Home Assistant).
-->

## [Unreleased]

- Gli orari festivi delle stazioni si applicano anche al 4 ottobre a partire dal 2026, per la festa nazionale di San Francesco d’Assisi.

## [3.1.1] - 2026-12-26

Aggiornamento di manutenzione dedicato ad accuratezza dei dati, pulizia delle informazioni delle stazioni e rapidità di ricerca.

### Miglioramenti e correzioni

- **Registro MIMIT più completo e dati più puliti:** recuperati i distributori che venivano saltati a causa di caratteri irregolari nel file ministeriale, corretti i testi con codifica o spaziature sporche, uniformato il nome "Pompe Bianche" e scartate le stazioni con coordinate palesemente errate o fuori dall'Italia.
- **Prezzi, anomalie e storico più affidabili:** i controlli sui prezzi anomali tengono conto dell'unità di misura (benzina/gasolio/GPL in `€/L`, metano/GNL/GNC in `€/kg` e idrogeno), i prezzi nulli o a zero non sovrascrivono più il prezzo precedente né sporcano lo storico, i massimi e minimi giornalieri restano coerenti con l'andamento del giorno e i carburanti duplicati usano sempre il listino più recente.
- **Nuova opzione nel Riepilogo di mercato:** aggiunta l'opzione per escludere automaticamente i prezzi anomali dal Riepilogo di mercato (attiva di default) e applicate anche le festività personalizzate nel calcolo delle stazioni aperte.
- **Orari di apertura, festivi e self-service H24 più precisi:** corretta la gestione di orari segnaposto, giorni festivi con fallback alla domenica, self-service attivo 24 ore nei filtri di apertura, passaggio alla mezzanotte e cambi d'ora legale autunnali.
- **Ricerche, confronti e avvio più rapidi:** velocizzate sensibilmente la ricerca di stazioni vicine, la ricerca lungo un percorso (con calcolo più preciso della distanza dal tragitto) e la validazione degli orari personalizzati; avvio più fluido con più stazioni e confronti prezzi più coerenti tra carburanti con unità diverse.
- **Condizioni di dispositivo più coerenti:** il controllo sulla freschezza dei prezzi considera ora solo i carburanti e le modalità di servizio effettivamente monitorati dalla stazione.

## [3.1.0] - 2026-12-21

Versione stabile che consolida tutte le novità e i miglioramenti validati nelle beta della serie 3.1.0 rispetto alla 3.0.0. L'aggiornamento mantiene intatti dispositivi, entità e storico esistenti.

### Novità principali

- **Confronto prezzi più intelligente e ricerca lungo percorso:** il confronto tra stazioni calcola costo effettivo della deviazione, totale netto e risparmio reale in base al consumo del veicolo (anche andata e ritorno), con filtri per marchio, famiglia di carburante, tipo di impianto, servizi, prezzi anomali e orario di apertura. La ricerca nel registro supporta anche la ricerca lungo un percorso da partenza a destinazione e i link diretti a Google Maps e Osservaprezzi.
- **Nuove azioni:** anteprima dei prezzi di una stazione prima di aggiungerla, consultazione dello storico prezzi salvato, pulizia cache di una singola stazione e opzione per continuare l'aggiornamento prezzi anche se un impianto non risponde.
- **Nuovi sensori diagnostici e statistiche più ricche:** nuovi sensori sull'Hub (stazioni nel registro, prezzi obsoleti, ultimo aggiornamento live, stato del registro) e su ogni stazione (prossimo aggiornamento programmato, uso dati in cache). I sensori prezzo aggiungono media a 7 giorni, variazione percentuale, giorno della settimana più conveniente degli ultimi 30 giorni, segnalazione prezzi anomali e storico estendibile a 60 o 90 giorni.
- **Riepilogo di mercato potenziato:** filtri per stazioni aperte, tipo di impianto, aree ed etichette di Home Assistant, mediana, differenza tra minimo e massimo, risparmio rispetto alla media e nuovo evento quando cambia la stazione più economica.
- **Automazioni di dispositivo e guida Assist:** nuovi trigger (apertura/chiusura stazione, nuovo minimo a 30 giorni), condizioni (prezzi aggiornati/obsoleti, servizio disponibile), azione rapida di aggiornamento prezzi e [guida Assist e annunci vocali](./docs/assist.md) in italiano.
- **Configurazione e opzioni più comode:** aggiunta multipla di stazioni anche dopo il primo avvio, incolla di più ID o link diretti di Osservaprezzi, nome personalizzato per stazione, menu a tendina per la provincia, sezioni richiudibili nelle opzioni, anteprima delle prossime 3 esecuzioni per gli orari personalizzati, preset smart (08:45, 13:45, 19:45), profilo veicolo predefinito, festività personalizzate e ricerca stazioni vicine quando un impianto non è più attivo.
- **9 blueprint, dashboard moderne e nuove lingue:** 9 blueprint pronti all'uso in italiano (con equivalenti in inglese) importabili con un clic tramite My Home Assistant, nuova [guida alle dashboard](./docs/dashboards.md), documentazione e schermate dark/light aggiornate e traduzioni complete dell'interfaccia in tedesco e francese.

### Miglioramenti e modifiche da conoscere

- **Ricerca più veloce e meno memoria:** la ricerca di stazioni vicine e nel registro è sensibilmente più rapida e i ricaricamenti dell'integrazione liberano subito la memoria precedente.
- **Prezzi al kg per altri carburanti gassosi:** anche GNC e idrogeno usano ora `€/kg` come Metano, Biometano, GNL e CNG.
- **Minimo e massimo a 30 giorni più affidabili:** vengono mostrati solo dopo almeno 2 giorni distinti di prezzi raccolti.
- **Protezione sugli orari personalizzati:** non sono ammesse pianificazioni con aggiornamenti più frequenti di ogni 15 minuti.
- **Maggiore stabilità:** download del registro MIMIT più resistente a connessioni lente e righe irregolari, e gestione più precisa dei cambi d'ora legale e dei giorni festivi.

## [3.1.0-beta.2] - 2026-12-18

Seconda beta della serie 3.1.0, dedicata a velocità di ricerca, uso della memoria e documentazione aggiornata in vista della versione stabile.

### Miglioramenti

- **Ricerca stazioni molto più rapida:** la ricerca dei distributori vicini e nel registro è ora sensibilmente più veloce.
- **Meno memoria occupata ai ricaricamenti:** quando l'integrazione viene ricaricata o riavviata, la memoria precedente viene liberata subito.
- **Documentazione aggiornata:** tutte le schermate del README sono state aggiornate alla nuova interfaccia 3.1.0 (tema scuro e chiaro).

## [3.1.0-beta.1] - 2026-12-16

Prima beta della serie 3.1.0: esperienza in italiano di default, nuovi calcoli sul costo di deviazione, nuovi sensori diagnostici, 9 blueprint pronti all'uso e configurazione più semplice.

### Novità

- **Confronto prezzi più intelligente e nuove azioni:**
  - Il confronto tra stazioni calcola ora il costo effettivo della deviazione, il totale netto e il risparmio reale usando il consumo del tuo veicolo (anche andata e ritorno), con filtri per marchio, famiglia di carburante, tipo di impianto, servizi disponibili, prezzi anomali e orario di apertura, più un riepilogo completo.
  - La ricerca nel registro supporta la ricerca lungo un percorso (da un punto di partenza a una destinazione), i filtri per marchio, l'esclusione delle stazioni già aggiunte e i link diretti a Google Maps e Osservaprezzi.
  - Nuove azioni per visualizzare in anteprima i prezzi di una stazione prima di aggiungerla, consultare lo storico prezzi salvato e ripulire la cache di una stazione; l'aggiornamento prezzi può continuare anche se una singola stazione non risponde.
- **Nuovi sensori e informazioni più ricche:**
  - Nuovi sensori diagnostici sull'Hub (stazioni nel registro, prezzi obsoleti, ultimo aggiornamento live, stato del registro) e su ogni stazione (prossimo aggiornamento programmato, uso di dati in cache).
  - I sensori prezzo mostrano ora la media a 7 giorni, la variazione percentuale, il giorno della settimana più conveniente degli ultimi 30 giorni, la segnalazione di prezzi anomali e statistiche opzionali a 60 o 90 giorni.
  - Il Riepilogo di mercato può filtrare per stazioni aperte, tipo di impianto, aree ed etichette di Home Assistant, mostra mediana, differenza tra minimo e massimo e risparmio rispetto alla media, e genera un evento quando cambia la stazione più economica.
  - Posizione e orari includono distanza da casa, servizi disponibili, link diretto al portale MIMIT, indicazione dei festivi e orario settimanale completo.
- **Automazioni di dispositivo e guida Assist:**
  - Nuovi trigger di dispositivo (apertura/chiusura stazione, nuovo minimo degli ultimi 30 giorni), condizioni (prezzi aggiornati o obsoleti, servizio disponibile) e azione rapida di aggiornamento prezzi.
  - Nuova [guida Assist e annunci vocali](./docs/assist.md) in italiano.
- **Configurazione e opzioni più comode:**
  - Aggiunta multipla di stazioni anche dopo la configurazione iniziale, possibilità di incollare più ID o link diretti di Osservaprezzi, nome personalizzato per stazione, ripristino rapido ai valori dell'Hub, menu a tendina per la provincia, sezioni richiudibili nelle opzioni, anteprima delle prossime 3 esecuzioni per gli orari personalizzati, nuovo preset di aggiornamento smart (08:45, 13:45, 19:45), profilo veicolo predefinito, festività personalizzate e ricerca di stazioni vicine quando un distributore non è più attivo.
- **9 blueprint, dashboard moderne e nuove lingue:**
  - 9 blueprint in italiano (con equivalenti in inglese), importazione con un clic tramite My Home Assistant, fasce silenziose, pausa tra notifiche e link alla mappa.
  - Nuova [guida alle dashboard](./docs/dashboards.md), documentazione principale in italiano, nuove schermate dark/light e traduzioni complete dell'interfaccia in tedesco e francese.

### Modifiche

- **Italiano come lingua principale della documentazione:** README, guide e blueprint principali sono ora in italiano di default, con le versioni in inglese affiancate.
- **Prezzi al kg per altri carburanti gassosi:** anche GNC e idrogeno usano ora `€/kg` come Metano, Biometano, GNL e CNG.
- **Minimo e massimo a 30 giorni più affidabili:** vengono mostrati solo dopo almeno 2 giorni distinti di prezzi raccolti.
- **Protezione sugli orari personalizzati:** non sono più ammesse pianificazioni con aggiornamenti più frequenti di ogni 15 minuti.
- **Maggiore stabilità:** download del registro MIMIT più resistente a connessioni lente e righe irregolari, gestione più precisa dei cambi d'ora legale e dei giorni festivi.

## [3.0.0] - 2026-12-06

Versione stabile che introduce la nuova architettura ad Hub unico con tutte le novità validate nelle beta della serie 3.0.0.

### Cose da sapere se aggiorni dalla 2.8.0

- **Un unico Hub per tutte le stazioni:** le stazioni già configurate vengono raggruppate automaticamente sotto un solo Hub **Osservaprezzi Carburanti**, mantenendo entità, dispositivi e storico dei prezzi.
- **Carburanti gassosi in `€/kg`:** Metano, GNL, CNG e LNG usano ora `€/kg` invece di `€/L`; aggiorna eventuali automazioni o soglie basate su `€/L`.
- **Sensore prossimo cambio orario:** ora è un vero sensore di data/ora invece di un testo.
- **Pulizia di sensori e attributi duplicati:** rimossi i vecchi sensori statici ridondanti (nome, ID, marchio) e alcuni attributi duplicati; usa modalità di servizio (`self`/`served`), ultimo aggiornamento e lo stato del sensore orari.
- **Aggiornamenti ad azioni e blueprint:** nelle azioni di confronto e ricerca si usano posizione su mappa o zona al posto di latitudine/longitudine separate; la quantità sostituisce i litri e la modalità servito usa `served`. Le azioni di reset cache e aggiornamento forzato del registro sono riservate agli amministratori.

### Novità principali

- **Dispositivo Hub e Riepilogo di mercato:** un dispositivo centrale con pulsanti per aggiornare tutte le stazioni o il registro, impostazioni condivise di default e sensori del Riepilogo di mercato (prezzo più basso e medio) configurabili anche per carburanti speciali come HVO e GNL.
- **Automazioni native e blueprint:** nuova entità evento **Variazione del prezzo** per ogni stazione, trigger e condizioni di dispositivo nativi (variazione prezzo, aperto/chiuso) e blueprint aggiornati.
- **Impostazioni predefinite più pratiche:** soglia di obsolescenza prezzi impostata a 7 giorni (168 ore) e opzione di esclusione prezzi obsoleti nel Riepilogo di mercato disattivata di default.
- **Compatibilità Home Assistant 2026.12+:** piena compatibilità con le versioni più recenti di Home Assistant senza avvisi nei log.

## [3.0.0-beta.2] - 2026-12-01

### Modifiche importanti per automazioni esistenti

- Metano, GNL, CNG e LNG usano `€/kg` su sensori, azioni ed eventi.
- Rimossi i vecchi sensori e attributi duplicati (nome legacy, `is_self_service`, `price_age_minutes`, ecc.).
- Nelle azioni di confronto e ricerca si usano posizione su mappa o zona; la quantità sostituisce `liters` e `served` sostituisce `servito`.
- Le azioni di pulizia cache e aggiornamento forzato del registro sono riservate agli amministratori (le automazioni continuano a funzionare).

### Novità

- Dispositivo Hub nativo con diagnostica del registro, contatore stazioni monitorate e pulsanti **Aggiorna tutti i prezzi** e **Aggiorna registro stazioni**.
- Impostazioni condivise sull'Hub per pianificazioni, obsolescenza e filtri carburante, e Riepilogo di mercato completamente configurabile (anche per carburanti speciali come HVO e GNL).
- Selezione della posizione e del raggio fino a 200 km direttamente sulla mappa interattiva, anche nelle azioni e nella riparazione di una stazione non trovata.
- Entità evento **Variazione del prezzo** per ogni stazione, trigger e condizioni di dispositivo nativi, e nuovi blueprint per gli avvisi di variazione prezzo e Riepilogo di mercato.
- Download della diagnostica separato per Hub e singola stazione, e loghi dell'integrazione inclusi direttamente per Home Assistant 2026.3+.

### Miglioramenti e correzioni

- Aggiornamenti degli orari di apertura allineati alla mezzanotte locale, anche nei cambi d'ora legale.
- Minore uso di memoria e meno scritture superflue nello storico di Home Assistant.
- Gestione più affidabile dei limiti di richiesta del portale MIMIT, dei prezzi non validi e della riconfigurazione delle stazioni.
- Pulizia automatica di cache, sensori esclusi e avvisi obsoleti quando una stazione viene rimossa o sostituita.
- Migrazione fluida anche da installazioni molto vecchie mantenendo prezzi in cache e storico.

## [3.0.0-beta.1] - 2026-11-28

### Modifiche importanti

- Tutte le stazioni sono ora raggruppate in un unico Hub **Osservaprezzi Carburanti** con migrazione automatica che preserva dispositivi, entità e storico.
- Il sensore del prossimo cambio orario restituisce ora una data/ora standard di Home Assistant invece di un testo.
- Rimossi i sensori diagnostici duplicati di nome, ID e marchio della stazione.

### Novità

- Riepilogo di mercato con sensori del prezzo più basso e del prezzo medio per Benzina, Gasolio, GPL e Metano.
- Flusso dedicato per aggiungere e riconfigurare le stazioni direttamente dall'Hub.
- Nuove icone personalizzate per entità e azioni.

## [2.8.0] - 2026-11-28

Release stabile che promuove tutte le modifiche validate da `v2.8.0-beta.1` a `v2.8.0-beta.4` dopo un periodo di osservazione di 7 giorni a zero errori.

### Punti salienti rispetto a `v2.7.0`

- **Versione minima di Home Assistant:** richiede Home Assistant `2026.3.0` o successivo (Python 3.14).
- **Selettore mappa interattivo, ricerca per zona e riconfigurazione:** ricerca stazioni tramite il selettore mappa `LocationSelector` di Home Assistant o nei pressi di qualsiasi Zona configurata, anche durante la riconfigurazione.
- **Storico prezzi mobile a 30 giorni e trend:** salvataggio fino a 30 giorni di calendario per carburante con attributi `min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct` e `is_30d_low`.
- **Filtro per carburante e modalità di servizio:** limitazione dei sensori carburante creati per stazione tramite le opzioni `tracked_fuels` e `tracked_service_modes`.
- **Eventi di variazione prezzo e blueprint:** emissione degli eventi `osservaprezzi_carburanti_price_changed` e inclusione di due blueprint pronti all'uso (`fuel_price_drop_alert.yaml` e `cheapest_station_digest.yaml`).
- **Servizi potenziati:** `compare_stations` con classifica, filtri, ordinamento per distanza e calcolo del costo di rifornimento; `search_registry` per vicinanza; selettori `device_id`/`entity_id` su `refresh_prices`; servizi cache indipendenti dalle config entry attive.
- **Riparazioni guidate e obsolescenza in tempo reale:** flusso di riparazione risolvibile per stazioni `404`, avviso di riparazione per CSV obsoleto, flag `self_service_available`/`servito_available` sugli orari e timer in tempo reale per `price_is_stale`.
- **`entry.runtime_data` tipizzato e ottimizzazioni memoria:** migrazione dello stato runtime su `entry.runtime_data`, rimozione inattiva del registro completo dalla RAM e parsing diretto in `StationRecord`.

## [2.8.0-beta.4] - 2026-11-22

### Modificato

- **Versione minima di Home Assistant (`2026.3.0+` / Python 3.14):** dichiarato `"homeassistant": "2026.3.0"` in `hacs.json` e standardizzati integrazione, test e workflow CI su Python 3.14.
- **`entry.runtime_data` tipizzato:** migrato lo stato runtime per entry da `hass.data[DOMAIN][entry_id]` a `entry.runtime_data` tipizzato (`OsservaprezziRuntimeData` / `OsservaprezziConfigEntry`) preservando il comportamento di setup, rollback, reload, servizi e unload.
- **Traduzioni e blueprint:** aggiunte 15 traduzioni mancanti dei campi servizio in `strings.json`, `translations/en.json` e `translations/it.json`, rimossi testi obsoleti da `fuel_price_drop_alert.yaml` e riscritti `README.md` / `README.it.md` in parità 1:1.
- **Strumenti e CI:** rafforzato mypy strict sui tipi reali di Home Assistant, ampliati i controlli Ruff, unificati i test in `tests/unit/` e `tests/ha/` con test di architettura, parità traduzioni e contratto blueprint, aggiunti i workflow automatici `release.yml` e `security.yml` e velocizzata la CI (~5x sulle PR).

### Test e validazione

- 594 test unitari passati (7 skip di ambienti opzionali), 100% di statement e branch coverage, 21 test reali Home Assistant passati, Ruff, mypy, codespell, actionlint, Hassfest e validazione HACS passati.
- Regressione Docker completa su Home Assistant (`upgrade`, `fresh`, `lived`, `outage`, `recovery`) e guardrail KPI di release superati con 0 errori di correttezza.

## [2.8.0-beta.3] - 2026-11-21

### Corretto

- Eliminate da `price_history` le voci più vecchie di 30 giorni di calendario rispetto alla data corrente (invece di mantenere fino a 30 voci storiche arbitrarie in caso di aggiornamenti sporadici) e ignorate in sicurezza le date malformate.

### Test e validazione

- 587 test unitari passati (7 skip di ambienti opzionali), 100% di statement e branch coverage, 18 test reali Home Assistant passati, Ruff, mypy e Hassfest passati (`Invalid integrations: 0`).

## [2.8.0-beta.2] - 2026-11-21

Consolida in `v2.8.0-beta.2` tutte le funzionalità pianificate per `v2.9` in vista della release GA `v2.8.0`.

### Aggiunto

- **Storico prezzi mobile a 30 giorni e indicatori di trend:** salvataggio fino a 30 prezzi giornalieri per carburante nello `Store` di ogni stazione ed esposizione degli attributi derivati (`min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct`, `is_30d_low`, esclusi dal Recorder) sui sensori prezzo.
- **`RepairsFlow` risolvibile e avviso CSV obsoleto:** le segnalazioni di stazione non trovata (`404`) sono ora risolvibili direttamente dalla scheda Riparazioni di Home Assistant (sostituzione dell'ID stazione con validazione o rimozione della voce). Aggiunta una segnalazione `WARNING` (`csv_registry_stale`) quando gli aggiornamenti periodici CSV falliscono e il registro in cache supera i 7 giorni, rimossa automaticamente al ripristino.
- **Flusso di riconfigurazione con menu di ricerca:** la riconfigurazione di una stazione esistente offre ora l'intero menu di ricerca (Casa, Coordinate su mappa, Zona, Area o ID stazione) in modalità selezione singola.
- **Filtri per tipo di carburante e modalità di servizio nelle opzioni:** aggiunte le opzioni tradotte `tracked_fuels` e `tracked_service_modes` per limitare i sensori carburante creati per stazione (vuoto = tutti i carburanti monitorati).
- **Rimozione inattiva del registro completo dalla RAM:** aggiunto `CSVStationManager.async_evict_full_registry()` con cache delle stazioni fissate, metadati dei tipi di stazione in cache e ricaricamento trasparente da disco in `async_ensure_registry()`.

### Modificato

- Costruite direttamente istanze `StationRecord` in `_parse_csv_content_to_cache` senza creare dizionari intermedi per riga (riducendo il tempo di parsing CSV da 281,6 ms a 223,7 ms).

### Test e validazione

- 586 test unitari passati (7 skip di ambienti opzionali), 100% di statement e branch coverage (2.591 statement, 766 branch su 18 moduli), 18 test reali Home Assistant passati, Ruff, mypy e Hassfest passati (`Invalid integrations: 0`).
- Regressione Docker completa su Home Assistant (`upgrade`, `fresh`, `lived`, `outage`, `recovery`) superata con exit code 0.
- Replay KPI locale rispetto a `v2.7.0` superato con 0 errori di correttezza, 22/23 metriche nei guardrail (`process_lifetime_peak_mib` -12,5%, `rss_steady_mib` -11,1%, `rss_reload_growth_mib` -50,4%, `recorder_rows_total` -57,5%, `database_bytes` -13,3%, `refresh_cpu_ms` -8,3%) e 1 flag provvisorio `investigate` sul parsing CSV ogni 24 h (`registry_parse_ms` 176,7 ms → 223,7 ms).

## [2.8.0-beta.1] - 2026-11-21

### Aggiunto

- **Selettore mappa interattivo e ricerca per Zona:** la ricerca per coordinate usa ora il selettore mappa `LocationSelector` di Home Assistant (le coordinate restano strettamente locali e non vengono salvate), e una nuova opzione *Zona* permette di cercare nei pressi di qualsiasi Zona configurata.
- **Event bus variazione prezzi e blueprint:** emissione di eventi `osservaprezzi_carburanti_price_changed` a ogni aumento o calo di prezzo, inclusione di due blueprint di automazione pronti all'uso (`fuel_price_drop_alert.yaml` e `cheapest_station_digest.yaml`) ed esempi di card Lovelace native nei README.
- **Classifica intelligente e calcolatore costi in `compare_stations`:** aggiunti filtri opzionali (`fuel_type`, `service_mode`, `exclude_stale`, `only_open`), ordinamento per distanza dall'origine (`sort_by`, `zone`, `latitude`/`longitude`), calcolo del costo e risparmio di rifornimento (`liters`) e lista ordinata `ranking` accanto alla risposta `stations`.
- **`search_registry` per vicinanza e selettori target su `refresh_prices`:** supporto a ricerche per raggio (`latitude`, `longitude`, `radius_km`, `zone`) in `search_registry`, selettori `device_id`/`entity_id` in `refresh_prices` e supporto a `force_csv_update`/`clear_cache` anche senza voci attive.
- **Flag di servizio negli orari e timer di obsolescenza in tempo reale:** esposti `self_service_available` (`flagSelf`), `served_available` (`flagServito`) e `today_schedule` sul sensore binario aperto/chiuso, e timer one-shot sui sensori prezzo per aggiornare `price_is_stale` in tempo reale.
- **`strings.json` canonico e selettore `price_stale_hours` tradotto:** aggiunto `strings.json` e sostituita la lista numerica grezza con un selettore a tendina tradotto.

### Modificato

- **Minore consumo RAM e nuove installazioni più pulite:** memorizzazione del registro (~23,8k stazioni) come dataclass immutabili con slot `StationRecord` (eliminando copie di dizionari snapshot; -6,6% RSS a regime, -5,1% picco RSS), disabilitazione di default dei sensori diagnostici statici ridondanti e dei sensori binari di servizio sulle nuove installazioni (-57,4% righe Recorder, -14,5% dimensione database; le installazioni esistenti mantengono le entità abilitate), rimozione dei candidati con 404 confermato durante la selezione multipla e adozione di `SensorEntityDescription` e tipizzazione generica di coordinator/entità.

### Test e validazione

- 574 test unitari passati (7 skip di ambienti opzionali), 100% di statement e branch coverage (2.469 statement, 728 branch), 18 test reali Home Assistant passati, Ruff, mypy e Hassfest passati.
- Regressione Docker completa su Home Assistant (`upgrade`, `fresh`, `lived`, `outage`, `recovery`) superata con exit code 0.
- Replay KPI locale rispetto a `v2.7.0` superato con 0 errori di correttezza, 22/23 metriche nei guardrail (`rss_steady_mib` -6,6%, `recorder_rows_total` -57,4%, `database_bytes` -14,5%, `registry_conditional_update_ms` 0,844 ms, `nearby_search_ms` 25,302 ms) e 1 flag provvisorio `investigate` sul parsing CSV ogni 24 h (`registry_parse_ms` 183,5 ms → 281,6 ms in executor thread).

## [2.7.0] - 2026-11-21

Release stabile che consolida tutti i miglioramenti di qualità, prestazioni, resilienza e conformità Home Assistant validati da `v2.7.0-beta.1` a `v2.7.0-beta.4`. Entity ID e dati delle config entry esistenti restano compatibili senza modifiche incompatibili.

### Punti salienti

- **Aggiornamento per singola stazione e fast-fail manuale:** pulsante dedicato *Aggiorna prezzi* per ogni stazione, preset di pianificazione e fast-fail a singolo tentativo per gli aggiornamenti manuali interattivi, mantenendo il retry con backoff per gli aggiornamenti pianificati.
- **Carico su disco e Recorder drasticamente ridotto:** pianificazione one-shot esatta `async_track_point_in_utc_time` per gli orari di apertura (al posto del polling ogni minuto), `_unrecorded_attributes` per metadati volatili e statici, file JSON sidecar dei metadati CSV per HTTP `304 Not Modified` (-99,8% tempo di aggiornamento condizionale) e salto delle scritture `Store` per stazione quando il payload non cambia (-100% scritture sui refresh invariati).
- **Ricerca più rapida e migliore concorrenza:** pre-filtro bounding box latitudine/longitudine in `find_nearby_stations` (-48,7% tempo mediano di ricerca), rate-limiter API per istanza Home Assistant che rilascia il lock prima dell'I/O HTTP ed eliminazione delle ricerche CSV duplicate.
- **Validazione e affidabilità rafforzate:** segnalazione esplicita del fallback su cache, validazione rigorosa di payload/prezzi/date, tetto massimo a `Retry-After`, rollback sicuro in caso di cancellazione del setup, controlli coerenti su `super().available` e carburanti dismessi, `OptionsFlow` modernizzato e diagnostica arricchita rispettosa della privacy.

## [2.7.0-beta.4] - 2026-11-21

### Modificato

- Sostituito il timer di polling al minuto di `ScheduleAwareEntity` con una pianificazione one-shot esatta `async_track_point_in_utc_time` alla prossima transizione d'orario, ed esclusi gli attributi volatili/statici (`minutes_until_change`, `price_age_minutes`, metadati statici della stazione) dalle scritture sul Recorder di Home Assistant.
- Separati i metadati della cache del registro CSV in un piccolo file JSON sidecar così che gli aggiornamenti HTTP `304 Not Modified` evitino di riscrivere il JSON stazioni da ~6,6 MB (-99,8% tempo di aggiornamento condizionale), mantenendo attivi gli header condizionali anche all'inizializzazione da cache scaduta.
- Saltate le scritture ridondanti sullo `Store` per stazione quando il payload significativo (escluso `last_update`) non è cambiato (-100% scritture cache sui refresh invariati).
- Aggiunto un pre-filtro bounding box latitudine/longitudine a `find_nearby_stations` (-48,7% tempo mediano di ricerca nelle vicinanze).
- Aggiunto un percorso fast-fail a singolo tentativo per gli aggiornamenti manuali interattivi (pulsante di aggiornamento e servizio `refresh_prices`) mantenendo il retry con backoff completo per gli aggiornamenti pianificati.
- Circoscritto il rate-limiter delle richieste API a ciascuna istanza di Home Assistant (`hass.data`) rilasciando il lock prima dell'attesa sull'I/O HTTP.
- Migrato `OptionsFlowHandler` dal deprecato `OptionsFlowWithConfigEntry` a `OptionsFlow`.
- Arricchita la diagnostica rispettosa della privacy con `last_refresh_from_cache`, `station_not_found`, `data_last_update`, `stale_fuel_count` e `next_scheduled_refresh`.

### Corretto

- Verificato `super().available` sulle entità posizione, orari di apertura e prossimo cambio, marcando non disponibili i sensori carburante se un carburante dismesso scompare dai dati del coordinator.
- Memorizzato in cache `StationOpenClosedBinarySensor.is_on` sugli aggiornamenti del coordinator e sulle transizioni programmate invece di ricalcolarlo a ogni lettura della proprietà.
- Rimossa la doppia chiamata consecutiva `csv_manager.get_station_by_id()` durante l'elaborazione del payload stazione, spostate le festività italiane fisse in un `frozenset` a livello di modulo e rimosse la chiave di traduzione obsoleta `station_address` e la relativa voce nel README.

### Test e validazione

- 566 test unitari passati (7 skip di ambienti opzionali), 100% di statement e branch coverage (2.239 statement, 624 branch), 18 test reali Home Assistant passati, Ruff, mypy e Hassfest passati.
- Regressione Docker completa su Home Assistant (`upgrade`, `fresh`, `lived`, `outage`, `recovery`) superata con exit code 0.
- Replay KPI locale rispetto a `v2.6.0` superato con 0 errori di correttezza, 23/23 metriche prestazionali nei guardrail e 49/49 entity ID condivisi preservati (`registry_conditional_update_ms` 515,505 ms → 0,864 ms, `station_cache_writes` 40 → 0, `nearby_search_ms` 46,151 ms → 23,660 ms).

## [2.7.0-beta.3] - 2026-11-21

### Corretto

- Evitato di trattare i refresh di fallback da cache come refresh live nei controlli di avvio iniziale e pulizia delle issue, ripuliti i dispositivi orfani alla riconfigurazione della stazione e rimosso lo storage persistente alla cancellazione di una config entry.
- Applicato URL-encoding agli ID stazione nelle richieste API e convertite le risposte JSON malformate in `InvalidStationPayloadError`.
- Marcato come inizializzato il gestore CSV dopo un aggiornamento riuscito e gestito `UnicodeDecodeError` nella decodifica dei dati CSV scaricati.
- Limitati i ritardi `Retry-After` nel coordinator a un massimo di 300 secondi.
- Accettati ID stazione interi nelle chiamate al servizio `refresh_prices`, distinguendo `station_ids` omesso da liste esplicitamente vuote o in bianco.
- Supportati `"24:00"` e ore a cifra singola nel parsing degli orari di apertura, pianificando gli aggiornamenti di `ScheduleAwareEntity` con `@callback` e `async_write_ha_state()`.
- Calcolato l'orizzonte a 7 giorni del prossimo cambio fino alla fine del giorno +7 così che le chiusure al giorno +7 non risultino come sempre aperto.
- Gestiti filtri di ricerca opzionali `None` nel config flow, protetto `OptionsFlowHandler._save_schedule()` quando `_stale_hours` non è impostato, gestiti nomi falsy non-stringa nella discovery e aggiunte le traduzioni mancanti di abort `invalid_station`.

## [2.7.0-beta.2] - 2026-10-18

### Corretto

- Completato il rollback del setup di una config entry anche in caso di cancellazioni ripetute, scaricando solo le piattaforme appena create per la voce interessata e rilasciando listener e timer prima del nuovo tentativo.
- Preservati il gestore CSV condiviso e il relativo timer di aggiornamento mentre un'altra stazione sta ancora ripristinando lo storage; le voci in sospeso restano non disponibili ai servizi fino al termine del ripristino.
- Rifiutati nomi di carburante non-stringa e raggi di ricerca non finiti.
- Mantenuti finiti e rappresentabili i metadati derivati del prezzo preservando la direzione del delta arrotondato.
- Ridotti i warning duplicati su retry ed errori terminali API mantenendo il contesto utile alla diagnosi.

### Test e validazione

- Imposta 100% di statement e branch coverage in locale e in CI preservando tutte le funzioni di test esistenti.
- Aggiunti test reali Home Assistant per cancellazione parziale del setup piattaforme, cancellazioni ripetute, ripristino concorrente della cache e chiamate ai servizi durante il ripristino.
- Richiesto il campionamento iniziale di listener/timer e un campione dopo ogni reload configurato nei controlli KPI.
- Mantenute le migrazioni live di cache/entità rimuovendo solo gli stub di test obsoleti di `geo_location`.
- Il checkout di audit isolato supera 544 test unitari (7 skip di ambienti opzionali), 18 test reali Home Assistant, Ruff e mypy; tutti i 2.101 statement e 592 branch sono coperti. I controlli cron/config-flow passano anche con il pacchetto `cronsim` reale gestito dal Core.
- I profili Docker `upgrade`, `fresh`, `lived`, `outage` e `recovery` passano in locale con uscita pulita del runner.
- Il replay locale finale rispetto a `v2.6.0` non presenta errori di correttezza, ha tutte le 23 metriche nei guardrail e nessuna variazione di identità sulle 49 entità comuni. La mediana delle ricerche vicine è 38,824 ms baseline contro 38,573 ms candidate (-0,65%). Misura il comportamento su replay brevi, non memoria di lungo periodo o latenza live upstream.
- I controlli remoti unit, HA contract, statici, Hassfest e HACS passano. I controlli remoti Docker/KPI risultano bloccati da timeout TCP verso MIMIT prima di TLS/HTTP, confermati con curl dai runner remoti; il merge dell'audit è stato approvato esplicitamente registrando tali limiti.

## [2.7.0-beta.1] - 2026-10-07

Questa pre-release include tutte le 50 modifiche dell'audit di qualità: aggiunge aggiornamento per stazione, preset di pianificazione, stato di freschezza dei prezzi più chiaro, validazione rafforzata e minor lavoro ripetuto nelle letture delle entità. Entity ID e dati delle config entry esistenti restano compatibili senza migrazioni.

### Elenco completo delle modifiche

1. I servizi verificano l'esito del coordinator dopo ogni refresh, propagando gli errori al chiamante.
2. Il fallback su cache è esplicito e il refresh manuale segnala quando non sono stati recuperati dati freschi.
3. Il ripristino da cache valida struttura del payload e ID stazione, prevenendo dati corrotti o di altre stazioni.
4. `allow_stale=False` rifiuta una cache registro inizializzata ma scaduta.
5. I prezzi API devono essere numerici, finiti e non negativi.
6. I valori API `isSelf` devono essere booleani.
7. Date non valide restituiscono `None` invece di interrompere il coordinator.
8. Le date naive usano il fuso orario di Home Assistant.
9. `Retry-After` accetta sia ritardi in secondi sia date HTTP.
10. Gli ID stazione selezionati vengono deduplicati preservando l'ordine di scelta.
11. Freschezza del registro e orari del prossimo aggiornamento usano date locali leggibili.
12. I campi coordinate usano selettori numerici con limiti geografici.
13. Le coordinate configurate in Home Assistant ricevono la stessa validazione dei limiti.
14. Gli errori sull'ID stazione sono collegati al relativo campo del modulo.
15. La selezione multipla identifica quale stazione non è stato possibile verificare.
16. Le risposte di rate-limit mostrano un messaggio dedicato nel config flow.
17. Gli errori dei servizi dispongono di messaggi traducibili.
18. Nomi e descrizioni dei campi dei servizi sono tradotti.
19. I nomi statici delle entità usano chiavi di traduzione.
20. Le sigle dei carburanti preservano le maiuscole attese.
21. I prezzi carburante suggeriscono tre cifre decimali in Home Assistant.
22. La ricerca nel registro segnala quando il limite risultati tronca l'elenco.
23. I tipi di stazione del registro vengono suggeriti consentendo comunque testo libero.
24. I dispositivi stazione includono il link alla pagina pubblica MIMIT dell'impianto.
25. I confronti tra stazioni includono delta prezzo, direzione, età e stato obsoleto.
26. Rimossi i gestori di eccezione API ridondanti che si limitavano a rilanciare l'eccezione.
27. I campi carburante obbligatori sono definiti una sola volta per validazione coerente.
28. La validazione delle coordinate è condivisa tra tutti i percorsi di setup.
29. La selezione del nome stazione è condivisa tra entità e flussi di configurazione.
30. Etichette carburante e modalità di servizio sono preparate nei costruttori delle entità.
31. I contratti payload usano modelli `TypedDict` espliciti.
32. I gestori dei servizi sono separati dal codice di ciclo di vita dell'integrazione.
33. Registrazione e rimozione dei servizi usano lo stesso elenco di servizi.
34. Il setup dell'integrazione usa la factory condivisa del registro.
35. Rimossa una funzione helper inutilizzata sugli orari di apertura.
36. Corretta l'indentazione nel caricamento della cache del registro.
37. Il refresh periodico del registro restituisce il proprio esito effettivo ai chiamanti.
38. I ritardi di retry del coordinator sono definiti in un'unica tupla.
39. Lo stato del config flow viene inizializzato esplicitamente.
40. La riconfigurazione rifiuta ID stazione duplicati prima di effettuare richieste API.
41. Gli ID stazione disponibili vengono raccolti una sola volta per validazione.
42. I filtri di discovery vengono normalizzati una sola volta per ricerca.
43. Le entità già registrate non vengono ricostruite durante la discovery.
44. Gli snapshot immutabili del registro vengono riutilizzati finché i dati non cambiano.
45. I prossimi cambi di orario sono calcolati su refresh e tick del timer, non a ogni lettura della proprietà.
46. Il fallback su cache evita di riscrivere lo stesso payload stazione.
47. Il JSON della cache registro è compatto mantenendo scritture atomiche.
48. La CI esegue la suite unitaria una sola volta sotto coverage invece di eseguirla due volte.
49. I job CI Python mettono in cache i download pip.
50. `make` fornisce comandi locali per test e controlli di sviluppo.

### Risultati di benchmark e validazione

- Rispetto al parent `96dbdd7`, i test unitari sono saliti da 389 a 481 passati (7 skip in entrambi i run). La statement coverage dell'integrazione è rimasta al 100%, da 1.759 a 2.051 statement.
- I test reali di contratto Home Assistant sono saliti da 6 a 15 passati.
- Su 20.000 record sintetici di stazioni e 30 campioni alternati, il JSON compatto della cache ha usato 4.155.632 byte contro 5.975.648 (-30,5%). La serializzazione mediana è stata 38,435 ms contro 40,779 ms, con decodifica identica.
- Su 1.000 coppie sintetiche di letture della proprietà next-change e 30 campioni alternati, le letture in cache hanno impiegato una mediana di 3,823 ms contro 103,258 ms ricalcolando entrambe le proprietà (27,0x più veloce).
- Il confronto ripetibile su Home Assistant reale rispetto a `v2.6.0` ha usato due run alternati per versione, la stessa immagine HA, quattro stazioni e le stesse risposte MIMIT catturate. Tutti i guardrail di prezzi, registro, conteggio richieste, listener, timer, task, reload e upgrade sono passati preservando tutti gli entity ID esistenti (53 entità candidate contro 49 per le nuove entità introdotte).
- In quel replay breve, la cache registro su disco è scesa da 8.821.562 a 6.658.828 byte (-24,5%), la mediana del servizio di ricerca da 78,207 a 56,285 ms (-28,0%) e 1.000 letture next-change in cache da 149,966 a 6,362 ms (-95,8%). Refresh completo e reload sono rimasti sostanzialmente invariati (8.002,313 vs 8.002,665 ms; 2.001,832 vs 2.002,058 ms). Nessuna metrica ha superato i guardrail provvisori; la mediana del parsing registro è salita del 10,4%, restando nei limiti.
- Contratto live MIMIT passato. Regressione Docker Home Assistant passata su `fresh`, `lived`, `upgrade`, `outage` e `recovery`, incluso l'upgrade da `v2.6.0-beta.1`.
- Ruff, mypy e hassfest passati in locale. La procedura di confronto release è documentata in [docs/release-validation.md](https://github.com/casungo/osservaprezzi-carburanti-ha/blob/v2.7.0-beta.1/docs/release-validation.md); i campioni grezzi accompagnavano la release `v2.7.0-beta.1`.
- Aggiunto `make soak` per un confronto supervisionato di durata tra due versioni (cron, reload, outage e recovery controllati, RSS e crescita Recorder). Un replay di otto minuti con due outage HTTP 503 pianificati è passato per entrambe le versioni, mantenendo validi i prezzi sulle quattro stazioni durante l'outage e ripristinandoli in circa otto secondi al ritorno del servizio, con zero timer, listener o task residui. La durata è troppo breve per stimare pendenze di memoria a 24 ore. Vedere [docs/release-validation.md](https://github.com/casungo/osservaprezzi-carburanti-ha/blob/v2.7.0-beta.1/docs/release-validation.md).

I valori prestazionali sono microbenchmark sintetici e non misure end-to-end di avvio o latenza MIMIT.

## [2.6.0] - 2026-10-03

### Aggiunto

- Configurazione multi-stazione da posizione Casa, coordinate e ricerca per comune/provincia.
- Controlli configurabili per raggio di ricerca e limite risultati.
- Segnalazione delle stazioni mancanti tramite Home Assistant Repairs.
- Ripristino dei dati stazione in cache dopo i riavvii e durante interruzioni temporanee del servizio upstream.
- Controlli di regressione su Home Assistant reale per profili nuovi, storico persistito, upgrade, outage e ripristino.

### Modificato

- Aggiornamenti iniziali delle stazioni eseguiti in background senza bloccare l'avvio di Home Assistant.
- Salto automatico delle stazioni già configurate nell'aggiunta multipla.
- Retry sugli errori transitori dell'aggiornamento iniziale e pulizia dei task in background su unload e reload.
- Controlli di release su coerenza di versione, branch, commit target e tag.
- Aggiornata l'action di validazione hassfest.

## [2.6.0-beta.3] - 2026-09-08

### Aggiunto

- Ripristino dell'ultimo payload stazione valido prima del setup delle entità così che i dati in cache sopravvivano ai riavvii e agli outage temporanei upstream.
- Regressione Docker su Home Assistant reale per profili vissuti, upgrade, outage e ripristino.

### Modificato

- La regressione Docker di upgrade recupera ora i tag di release in CI.

## [2.6.0-beta.2] - 2026-09-07

### Aggiunto

- Configurazione multi-stazione da posizione Casa, coordinate e ricerca per comune/provincia, mantenendo disponibile l'inserimento diretto per ID stazione.
- Controlli configurabili di raggio di ricerca e limite risultati.
- Segnalazione delle stazioni 404 tramite issue Home Assistant Repairs tradotta.
- Guida ai test per sviluppatori su entrambe le lane di test, validatori e regressione smoke Docker.

### Modificato

- Aggiornamento iniziale della stazione eseguito in background per non bloccare l'avvio di Home Assistant.
- Salto automatico delle stazioni già configurate nell'aggiunta in blocco.
- Retry ogni 30 minuti per gli errori transitori dell'aggiornamento iniziale.
- Pulizia e riavvio sicuro dei task di aggiornamento iniziale durante unload e reload.
- Controlli di release su versione, branch, commit target e tag.
- Riscritti i README inglese e italiano con istruzioni di test pre-release HACS, sezione risoluzione problemi e riferimenti di sviluppo snelliti.

## [2.5.1] - 2026-09-01

### Modificato

- Consentiti raggi di ricerca e limiti risultati personalizzati invece dei soli preset fissi.

## [2.5.0] - 2026-08-29

### Aggiunto

- Configurazione a selezione multipla da posizione Casa, coordinate e ricerca per area.

### Modificato

- Salto automatico delle stazioni già configurate nell'aggiunta multipla creando comunque le rimanenti selezioni.

### Corretto

- Mantenute all'interno della vista a selezione multipla le etichette lunghe delle stazioni.

## [2.4.0] - 2026-07-31

### Aggiunto

- Quattro metodi di configurazione: posizione Casa, coordinate manuali, ricerca nel registro per comune/provincia e ID stazione diretto.
- Filtri locali su testo e tipo di stazione, limite risultati configurabile e corrispondenza insensibile agli accenti nella discovery.
- Riconfigurazione in-place della stazione dalle impostazioni dell'integrazione.
- Anteprima della prossima esecuzione cron e soglia configurabile di prezzo obsoleto.
- Servizio `refresh_prices` con selezione opzionale delle stazioni e servizio `search_registry` con sola risposta.
- Diagnostica della config entry rispettosa della privacy con stato del coordinator e del registro condiviso.
- Attributi di variazione prezzo, direzione, età e stato obsoleto sui sensori carburante.
- Comune, provincia, tipo di stazione, gestore e sorgente coordinate sul sensore di posizione.

### Modificato

- Mantenuta disponibile la configurazione manuale per ID stazione accanto alla ricerca locale nel registro.

### Corretto

- Rifiutate coordinate non finite o fuori intervallo dal registro stazioni prima che raggiungano Home Assistant.

## [2.3.0] - 2026-07-19

### Aggiunto

- Scoperta dinamica di nuove entità stazione, orari di apertura e servizi dopo gli aggiornamenti del coordinator senza richiedere il reload dell'integrazione.
- Test di contratto sul ciclo di vita su Home Assistant e copertura di regressione per reload, discovery dinamica, cache condivisa e risposte dei servizi.
- Documenti di design per la ricerca di stazioni vicine e il confronto con classifica.

### Modificato

- Condivisi un unico registro stazioni e stato di cache tra tutte le voci configurate invece di mantenere una copia separata per ogni stazione.
- Validati i payload API della stazione prima di pubblicare i dati del coordinator e ridotti i log verbosi delle risposte grezze upstream.
- Scrittura atomica dei metadati di cache e rimozione del record stazione grezzo ridondante dai dati del coordinator.
- Dipendenze GitHub Actions fissate, aggiornamenti Dependabot, controllo giornaliero del contratto live upstream e regressione Docker Home Assistant bimensile.
- Ampliata la documentazione inglese e italiana per servizi globali, validazione locale e controlli di release.

### Corretto

- Impedito a una config entry scaricata di riarmare l'aggiornamento programmato mentre un update è ancora in corso.
- Preservati i prezzi precedenti e i timestamp di variazione tra un refresh e l'altro quando i prezzi non cambiano.
- Rifiutati download CSV malformati o troncati senza sovrascrivere l'ultimo registro stazioni valido.
- Segnalati gli errori di aggiornamento e pulizia cache come errori di servizio Home Assistant invece di restituire campi di errore.
- Gestite correttamente le fasce orarie che attraversano la mezzanotte e il calcolo del relativo cambio di stato.
- Allineato il controllo import della regressione Docker al modulo helper entità corrente.

### Rimosso

- Rimossi gli helper di pianificazione superati e la cache grezza ridondante delle stazioni.

## [2.2.0] - 2026-06-08

### Aggiunto

- Esempi di dashboard con Battery State Card per visualizzare e raggruppare i prezzi carburante.
- Regressione smoke basata su Docker su un runtime Home Assistant reale e checklist documentata di validazione release.
- Copertura di regressione ampliata per API, config flow, coordinator, cache CSV, entità e comportamento live upstream.

### Modificato

- Spostate le entità di orari di apertura e servizi stazione su implementazioni condivise dedicate di entità e sensori binari con nomi diagnostici tradotti.
- Rafforzate le operazioni di aggiornamento e pulizia della cache CSV condivisa su tutte le voci stazione configurate.
- Aggiornato lo stato delle entità orari in modo indipendente dal polling dei prezzi.

### Rimosso

- Rimosse le voci legacy nell'entity registry dei vecchi sensori servizi sostituiti dai sensori binari di servizio.

## [2.1.6] - 2026-04-30

### Corretto

- Mantenute aggiornate le entità degli orari di apertura durante la giornata invece di aggiornarle solo al refresh dei prezzi.
- Normalizzata la gestione del payload servizi per creare i sensori binari di servizio anche con formati API misti.
- Calcolato il prossimo cambio per orari H24 a partire dalla pianificazione corrente invece che da un qualsiasi giorno H24 del payload.
- Gestito correttamente il parsing di campi CSV tra virgolette contenenti il separatore rilevato.

### Modificato

- Refactoring dei sensori attorno ad helper condivisi e nomi diagnostici tradotti.
- Resa più rigorosa la gestione delle eccezioni in config flow, helper cron, pianificazione setup e gestione cache CSV.
- Rimossi il codice inutilizzato della piattaforma geolocation, le chiavi di traduzione inutilizzate e i metodi helper CSV di solo debug.
- Deduplicata l'iterazione dei coordinator durante l'esecuzione dei servizi.

## [2.1.5] - 2026-03-22

### Aggiunto

- Servizi HA: `force_csv_update` e `clear_cache` per la gestione manuale dei dati CSV.
- Piattaforma `geo_location`: le stazioni compaiono nel pannello mappa di Home Assistant.
- Rilevamento variazioni di prezzo: attributi `previous_price` e `price_changed_at` sui sensori carburante.
- Servizio di confronto multi-stazione: `compare_stations` restituisce i dati prezzo di tutte le stazioni configurate.
- Retry con backoff esponenziale (3 tentativi: 30 s, 60 s, 120 s) per errori API transitori.

### Modificato

- Migliorata la resilienza agli errori in API e coordinator.

## [2.1.4] - 2025-01-18

### Corretto

- Corretta l'indentazione nel caricatore della cache CSV.
- Migliorata la resilienza del parsing dizionari evitando `KeyError` nei sensori servizi.
- Corretto `TypeError` nella sottrazione di datetime naive caricati dallo storage.

### Modificato

- Sostituito `aiofiles` con I/O su file via `asyncio.to_thread` (rimossa dipendenza esterna).
- Rimossa la dipendenza `cronsim` dal manifest (dipendenza soft).
- Richiesto `cronsim` e adottato `dt_util` di Home Assistant per la gestione dei fusi orari.
- Normalizzati i fine riga Git per le mappe di traduzione.
- Estratte comunicazione HTTP e gestione errori in `api.py`.

## [2.1.3] - 2025-01-12

### Aggiunto

- Migrati i file CSV e di cache nella directory `.storage` di Home Assistant con supporto alla migrazione dei file legacy.

### Modificato

- Rilevamento automatico del separatore CSV (pipe `|` o punto e virgola `;`) e aggiornamento versione cache a 2.0.

## [2.1.0] - 2024-12-XX

### Aggiunto

- Integrazione mappa con sensore di posizione della stazione e coordinate GPS.
- Pianificazione flessibile degli aggiornamenti basata su cron tramite options flow.

### Modificato

- Rimosse la ricerca per zona e la mappatura fissa dei tipi di carburante.
- Rimossa la mappatura `FUEL_TYPES`, utilizzando i nomi dinamici dei carburanti forniti dall'API.

## [2.0.0] - 2024-11-XX

### Aggiunto

- Sensori sugli orari di apertura della stazione (stato aperto/chiuso, prossimo cambio di orario).
- Sensori binari per i servizi aggiuntivi della stazione (ristoro, officina, Wi-Fi, ricarica EV, ecc.).
- Rilevamento delle festività italiane per gli orari di apertura.

### Modificato

- Refactoring dell'integrazione sul dominio `osservaprezzi_carburanti`.
- Refactoring della pianificazione aggiornamenti e dell'options flow.

## [1.0.0] - 2024-10-XX

### Aggiunto

- Prima release.
- Sensori prezzo carburante per i distributori italiani tramite API MISE Osservaprezzi.
- Sensori informativi della stazione (nome, indirizzo, marchio, contatti).
- Config flow con inserimento ID stazione.
- Supporto integrazione HACS.
- Traduzioni in italiano e inglese.
