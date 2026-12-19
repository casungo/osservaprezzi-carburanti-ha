# Changelog

Tutte le modifiche rilevanti a questo progetto sono documentate in questo file.

Il formato segue [Keep a Changelog](https://keepachangelog.com/it-IT/1.1.0/) e il progetto adotta il [Semantic Versioning](https://semver.org/lang/it/spec/v2.0.0.html).

## [3.1.0-beta.2] - 2026-12-18

Seconda pre-release beta della serie `3.1.0`, dedicata alle prestazioni di ricerca, al rilascio della memoria durante i reload, alla copertura dei test e agli screenshot aggiornati del README in vista della release stabile `3.1.0`.

### Modificato

- **Ricerca stazioni vicine e registro più veloci:** `find_nearby_stations` valida ora le coordinate e applica il bounding box latitudine/longitudine (e i limiti di latitudine per la ricerca lungo corridoio) prima di eseguire i filtri su testo, marchio e tipo di impianto, con fast-path ASCII in `normalize_search_text` e accesso diretto agli slot di `StationRecord`. La mediana di `nearby_search_ms` scende da `37,6 ms` (`v3.0.0`) a `9,7 ms` (`-74,3%`), e `search_service_ms` scende da `54,8 ms` a `10,4 ms` (`-81,0%`).
- **Screenshot del README aggiornati:** rigenerati tutti i 14 screenshot italiani in tema scuro e chiaro in `docs/images/` sull'interfaccia `3.1.0` (sezioni richiudibili nelle opzioni, entità evento e nuovi sensori diagnostici) con compressione lossless `oxipng` (`-25,1%`), e aggiornato `scripts/capture_readme_screenshots.py` per gestire lo step `confirm_stations` e i suffissi `-light.png` con `--theme light`.
- **Copertura dei test ampliata:** tutti i moduli dell'integrazione superano ora il 92% di branch coverage combinata (97% complessivo), con nuovi test mirati per `cron_helper`, `runtime`, `csv_cache`, `repairs`, `device_condition`, `device_action`, `config_flow`, `discovery` e pulizia ai reload.

### Corretto

- **Rilascio immediato della memoria al reload/unload dell'Hub:** `CSVStationManager.async_close()` svuota subito tutte le cache in memoria, gli snapshot, gli indici e i listener; `MarketSummaryState.async_stop()` spezza il ciclo di riferimenti tra entità e coordinator; `_async_release_stations()` azzera i riferimenti a listener e task. La crescita RSS durante la sequenza di reload scende del `60,3%` rispetto a `v3.0.0` (`105,0 MiB` → `41,7 MiB`), con un picco di processo inferiore del `22,4%`.

## [3.1.0-beta.1] - 2026-12-16

Prima pre-release beta della serie `3.1.0`, che integra miglioramenti su funzionalità di prodotto, entità diagnostiche, UX di configurazione, azioni/eventi/Assist, blueprint e dashboard, affidabilità, architettura interna, documentazione e traduzioni in italiano di default, asset visivi e CI.

### Aggiunto

- **Confronti con costo di deviazione, filtri e nuove azioni:**
  - `compare_stations` supporta `brands`/`exclude_brands`, `fuel_family`, `station_type`, `required_services`, `exclude_suspect`, `open_for_minutes`, `station_ids`, `limit` (1–100), `origin_entity` (zona, persona o device tracker), `consumption_per_100km`, `round_trip`, `use_vehicle_profile`, `detour_cost_eur`, `net_total_eur`, `net_savings_eur`, `sort_by` (`price`, `distance`, `net_cost`, `vs_avg_30d`, `freshness`), metadati arricchiti per riga (coordinate, URL di navigazione, `is_open`, `price_delta`, `price_direction`, `is_30d_low`, `vs_avg_30d_pct`, `self_served_spread_eur`) e un blocco riepilogativo `summary`.
  - `search_registry` aggiunge `brands`/`exclude_brands`, `origin_entity`, ricerca lungo corridoio (`origin`, `destination`, `corridor_width_km`), `exclude_configured`, coordinate, `google_maps_url`, `osservaprezzi_url`, `total_matches` e `truncated`.
  - `refresh_prices` aggiunge `continue_on_error` con restituzione di `failed_station_ids` e `failed_count`.
  - Nuove azioni: `preview_station`, `get_price_history` e `clear_station_cache` (riservata agli amministratori).
- **Nuove entità diagnostiche e attributi arricchiti:**
  - Sensori diagnostici sull'Hub (`registry_station_count`, `stale_prices_count`, `last_refresh`) e sensore binario (`csv_registry_stale`); sensore `next_refresh` e sensore binario `using_cached_data` per ciascuna stazione.
  - I sensori prezzo espongono `history_days`, `is_30d_high`, `price_delta_pct`, `avg_7d`, `vs_avg_7d_pct`, `delta_7d`, `best_weekday_30d`, `price_is_suspect` e statistiche opzionali a 60/90 giorni (`min_60d`/`max_60d`/`avg_60d`, `min_90d`/`max_90d`/`avg_90d`).
  - Il Riepilogo di mercato supporta i filtri `only_open`, `station_type`, `areas` e `labels`, tie-breaker deterministico (aggiornamento più recente, poi ID stazione), `median_price`, `price_spread`, `stale_excluded_count`, `second_cheapest_price`, `savings_vs_average` e l'evento `osservaprezzi_carburanti_cheapest_changed`.
  - Le entità di posizione e orari di apertura aggiungono `distance_from_home_km`, `available_services`, `osservaprezzi_url`, `is_holiday_today` e `weekly_schedule`.
- **Automazioni di dispositivo e guida Assist:**
  - Nuovi trigger di dispositivo (`station_opened`, `station_closed`, `reached_30d_low`), condizioni di dispositivo (`is_price_stale`, `has_fresh_prices`, `has_service`) e azione di dispositivo (`refresh_prices`).
  - `osservaprezzi_carburanti_price_changed` aggiunge `is_30d_low` e `vs_avg_30d_pct`.
  - Aggiunta la [guida Assist e annunci vocali](./docs/assist.md) in italiano.
- **UX di configurazione, subentry e opzioni:**
  - Selezione multipla in `StationSubentryFlow`, inserimento multi-ID e incolla di URL Osservaprezzi nello step ID stazione, riuso del payload validato al setup iniziale, `custom_name` opzionale, `reset_to_hub_defaults`, step di rifinitura ricerca e conferma, `municipality` opzionale, menu a tendina per la provincia, supporto `person`/`device_tracker` nella ricerca per zona, sezioni richiudibili `advanced_filters` e `market_summary`, anteprima delle prossime 3 esecuzioni cron, preset di obsolescenza da 120 h / 336 h, preset di aggiornamento `mimit_smart` (08:45, 13:45, 19:45), finestra storico configurabile a 30/60/90 giorni, profilo veicolo predefinito, festività personalizzate `MM-DD` e ricerca stazioni vicine nel flusso di riparazione 404.
- **9 blueprint in italiano di default, dashboard, traduzioni e asset visivi:**
  - Ampliati a 9 blueprint in italiano in `blueprints/automation/osservaprezzi_carburanti/` con 9 equivalenti in inglese in `en/`, `source_url`, badge di importazione My HA, fasce silenziose, cooldown, `title` personalizzato e supporto `maps_url`.
  - [Guida dashboard](./docs/dashboards.md) moderna in italiano (`docs/dashboards.en.md` in inglese), `README.md` in italiano (`README.en.md`), `docs/migration-v3.md` (`docs/migration-v3.en.md`), `CONTRIBUTING.md`, `SECURITY.md`, template delle issue GitHub in italiano e traduzioni UI in tedesco (`de.json`) e francese (`fr.json`).
  - 14 screenshot italiani dark/light di Home Assistant (`docs/images/`), script riproducibile di acquisizione (`scripts/capture_readme_screenshots.py`), ottimizzazione PNG lossless e loghi brand `@2x` `1600x512`.

### Modificato

- **Documentazione e blueprint in italiano di default:** `README.md`, `docs/dashboards.md`, `docs/migration-v3.md`, i blueprint principali e i template delle issue GitHub sono ora in italiano di default, con controparti in inglese in `README.en.md`, `docs/dashboards.en.md`, `docs/migration-v3.en.md` e `blueprints/automation/osservaprezzi_carburanti/en/`. `README.it.md` è stato sostituito da `README.md`.
- **Unità dei carburanti gassosi (`€/kg`):** `GNC` e idrogeno (`H2`, `idrogeno`, `hydrogen`) usano ora `€/kg` insieme a `Metano`, `Biometano`, `L-GNC`, `GNL`, `LNG` e `CNG`.
- **Soglia minimo/massimo 30 giorni:** `is_30d_low` e `is_30d_high` restituiscono ora `None` finché non sono registrati almeno 2 giorni distinti di storico prezzi.
- **Guardrail cron personalizzato:** l'interfaccia rifiuta espressioni cron personalizzate con esecuzioni consecutive distanti meno di 15 minuti.
- **Affidabilità, prestazioni e architettura interna:**
  - Stagger cron deterministico e jitter sui retry, limite dimensione download CSV (50 MiB) e timeout a 120 s, decodifica UTF-8-SIG / CP1252 con rilevamento dinamico dell'intestazione e salto tollerante delle righe malformate, gestione `410 Gone`, indice per provincia nella ricerca del registro, aggiornamenti coalescenti di `MarketSummaryState`, scadenze di obsolescenza UTC sicure rispetto all'ora legale e fix del fallback `flagNonComunicato` nei festivi.
  - Struttura interna modularizzata (`migrations.py`, `csv_cache.py`, `market_summary.py`, `options_helpers.py`, `schema.py`), sigle carburanti ampliate, metadati di versione nella diagnostica (`integration_version`, `ha_version`, `python_version`), regole Ruff più stringenti (`C90`, `DTZ`, `PIE`, `RET`, `TC`) e CI con doppio upgrade Docker `v2.8.0`/`v3.0.0` + bozza automatica delle release.

## [3.0.0] - 2026-12-06

Release stabile principale che consolida tutte le modifiche validate tra `v3.0.0-beta.1`, `v3.0.0-beta.2` e le rifiniture finali pre-GA rispetto a `v2.8.0`.

### Modifiche incompatibili rispetto a `v2.8.0`

- **Architettura Hub + `ConfigSubentry` (`VERSION = 3`):** le voci delle singole stazioni vengono consolidate automaticamente in un unico Hub **Osservaprezzi Carburanti** con un subentry `station` per stazione, preservando ID dispositivo, entity ID, payload in cache e storico Recorder.
- **Unità (`€/kg` per i carburanti gassosi):** Metano, GNL, CNG e LNG usano `€/kg` su sensori, azioni ed eventi di variazione prezzo.
- **Sensore orari con timestamp:** il sensore del prossimo cambio di apertura/chiusura usa `SensorDeviceClass.TIMESTAMP` e restituisce un `datetime` UTC (o `None`) invece di una stringa formattata.
- **Rimozione di sensori e attributi legacy:** rimossi i sensori statici duplicati della stazione (nome visualizzato, ID, marchio, nome legacy) e gli attributi ridondanti (`is_self_service`, `price_age_minutes`, `next_change_time`, `minutes_until_change`, `service_id`, `service_name`, `service_icon`).
- **Modifiche incompatibili ad azioni, eventi e blueprint:** `compare_stations` e `search_registry` sostituiscono `latitude`/`longitude` di primo livello con `location`/`zone`; `compare_stations` sostituisce `liters` con `quantity` e `servito` con `served`, usa `subentry_id` nelle classifiche e richiede un'origine per `sort_by: distance`; `osservaprezzi_carburanti_price_changed` usa `service_mode` (`self`/`served`) al posto di `is_self`; `station_id` è sempre `str`; `clear_cache` e `force_csv_update` richiedono privilegi di amministratore; gli errori di validazione dei servizi sollevano `ServiceValidationError` tradotti.

### Punti salienti e rifiniture finali

- **Dispositivo Hub nativo e Riepilogo di mercato:** dispositivo Hub nativo con diagnostica sullo stato del registro e sul conteggio stazioni, impostazioni predefinite a livello di Hub (preset pianificazione, cron, obsolescenza, carburanti/modalità monitorati), sensori configurabili di minimo/media del Riepilogo di mercato (inclusi carburanti speciali come HVO/GNL) e pulsanti **Aggiorna tutti i prezzi** / **Aggiorna registro stazioni**.
- **Automazioni native e blueprint:** entità evento **Variazione del prezzo** per stazione, trigger di dispositivo nativi (`price_changed`, `price_decreased`, `price_increased`) e condizioni di dispositivo (`is_open`, `is_closed`), più blueprint aggiornati (**Avviso Riepilogo di mercato**, **Avviso variazione prezzo stazione**, **Avviso calo prezzo carburante**, **Riepilogo stazione più economica**).
- **Obsolescenza predefinita e formattazione:** soglia predefinita di obsolescenza impostata a 168 ore (7 giorni), opzione **Escludi prezzi obsoleti** del Riepilogo di mercato disattivata di default e maiuscole di `HVOlution` preservate.
- **Compatibilità Home Assistant 2026.12+:** evitato l'unpacking delle dataclass `DeviceInfo` alla registrazione del dispositivo Hub (`hub_device_kwargs()`) e passato `via_device_id` direttamente a `DeviceInfo(...)`, eliminando i warning di deprecazione di HA 2026.12.

## [3.0.0-beta.2] - 2026-12-01

### Modifiche incompatibili

- I prezzi di Metano, GNL, CNG e LNG usano `€/kg` su sensori, risposte delle azioni ed eventi di variazione prezzo. Aggiornare template e soglie che assumono `€/L`.
- Rimossi il sensore legacy rimanente del nome stazione e gli attributi `is_self_service`, `price_age_minutes`, `next_change_time`, `minutes_until_change`, `service_id`, `service_name` e `service_icon`. Usare `service_mode` (`self` o `served`), i metadati della stazione, `last_update` o `price_is_stale`, e lo stato timestamp del sensore orari.
- Le classifiche di confronto usano `subentry_id` al posto di `entry_id`.
- `station_id` è sempre una stringa (`str`), anche in azioni, eventi e attributi del Riepilogo di mercato.
- L'evento `osservaprezzi_carburanti_price_changed` e i risultati di `compare_stations` non includono più `is_self`. Usare `service_mode` (`self` o `served`).
- In `compare_stations`, sostituito `liters` con `quantity` (litri o chilogrammi a seconda del carburante) e `servito` con `served` per `service_mode`. Il risparmio totale `savings_eur` usa ora come riferimento il prezzo più alto in classifica con la stessa unità di prezzo (`€/L` o `€/kg`).
- In `compare_stations` e `search_registry`, sostituiti i campi di primo livello `latitude` e `longitude` con `location` o `zone`.
- In `compare_stations`, `sort_by: distance` richiede `location` o `zone`. Ometterli entrambi solleva `distance_sort_requires_origin`.
- Limitati `clear_cache` e `force_csv_update` agli amministratori di Home Assistant (le automazioni eseguite nel contesto di sistema continuano a funzionare senza modifiche).
- Aggiornare le automazioni basate su `cheapest_station_digest.yaml` per usare l'input `quantity` al posto di `liters`.

### Aggiunto

- Registrato un dispositivo Hub nativo con diagnostica di freschezza del registro e stazioni monitorate, più i pulsanti **Aggiorna tutti i prezzi** e **Aggiorna registro stazioni**.
- Aggiunte impostazioni predefinite sull'Hub per pianificazioni, obsolescenza, carburanti e modalità di servizio monitorati. Reso il Riepilogo di mercato configurabile per carburante, modalità di servizio e obsolescenza, con opzione di attivazione/disattivazione.
- Offerti gli stessi preset di pianificazione, cron personalizzato a cinque campi e anteprima della prossima esecuzione (`next_run`) sia nelle opzioni dell'Hub sia in **Configura stazione**. I selettori carburante dell'Hub includono i carburanti comunicati dalle stazioni configurate.
- Supportati carburanti speciali e personalizzati come HVO e GNL nel Riepilogo di mercato, con placeholder di traduzione nei nomi dei sensori e preservazione degli unique ID dei quattro carburanti standard.
- Aggiunto il download della diagnostica per singolo dispositivo, sia per l'Hub sia per ciascuna stazione.
- Accettata la selezione su mappa `location` nelle azioni di confronto e ricerca nel registro. Aggiunta la ricerca di stazioni sostitutive direttamente dal flusso di riparazione per stazione non trovata.
- Selezione di posizione e raggio fino a 200 km direttamente sulla mappa interattiva durante la ricerca per coordinate.
- Aggiunti l'entità evento **Variazione del prezzo** per stazione (incluso `fuel_key`), i trigger di dispositivo nativi (`price_changed`, `price_decreased`, `price_increased`), le condizioni di dispositivo (`is_open`, `is_closed`) e i blueprint **Avviso Riepilogo di mercato** e **Avviso variazione prezzo stazione**.
- Aggiunto `service_mode` ai sensori prezzo carburante. Tradotti gli attributi di stato `price_direction` e `service_mode` sui sensori prezzo, e `service_mode` sul sensore più economico del Riepilogo di mercato e sull'entità evento **Variazione del prezzo**.
- Impostato `DeviceInfo.serial_number` di ogni dispositivo stazione al relativo ID stazione Osservaprezzi.
- Incluse le immagini brand locali dell'integrazione (`brand/`) per Home Assistant 2026.3+ e il Marketplace.

### Modificato

- Utilizzati subentry tipizzati per le stazioni in setup, piattaforme e azioni. Condivisa la ricerca locale tra setup, riconfigurazione e Riparazioni, e riutilizzata la logica degli orari di apertura tra entità e azioni.
- Utilizzati i target nativi di Home Assistant (inclusi `exclude`, `all` e `none` su HA 2026.11+) nelle azioni di confronto e aggiornamento, includendo il `service_mode` canonico nei risultati del confronto.
- Inclusi `subentry_id`, `service_mode` e `fuel_name` negli eventi bus di variazione prezzo rispettando i filtri effettivi di carburante e modalità di servizio della stazione. L'entità evento **Variazione del prezzo** espone un sottoinsieme pubblico di attributi di stazione, carburante (`fuel_key`), modalità di servizio e prezzo, con icone per `price_up` e `price_down`.
- Localizzati i nomi delle entità prezzo carburante e lo stato dell'orario odierno. Adottate le entity description per i metadati delle piattaforme e rimosse le chiavi di traduzione obsolete.
- Salvata la cache CSV delle stazioni come righe compatte in formato `3.0`, con migrazione in-place delle cache `2.0` al caricamento (supportando upgrade offline), memorizzazione dei miss per stazioni assenti dal CSV e persistenza dei metadati `station_types`.
- Aggiornati `today_schedule` e `today_schedule_status` alla mezzanotte locale, anche nei cambi d'ora legale.
- Quando `radius_km` è omesso, `search_registry` usa un `location.radius` valido se fornito, con fallback a 5 km.
- Utilizzate chiavi `HassKey` tipizzate per lo storage di dominio ed `EntityDescription` per i metadati di `StationInfoSensor`. Mantenute le descrizioni delle azioni in `strings.json` rimuovendo i duplicati da `services.yaml`.
- Filtrati i cali di prezzo per stazione e nome carburante. In `cheapest_station_digest.yaml`, usati `target_stations` per limitare la classifica, `quantity` per stimare costo rifornimento e risparmio, e `zone` o `location` per distanza e ordinamento. Le notifiche dei blueprint mostrano il nome del carburante o del sensore e formattano i prezzi a tre decimali.
- Ridotte le scritture sul Recorder da attributi volatili (inclusi i sensori del Riepilogo di mercato), disabilitato il polling superfluo su `MarketSummarySensor` e omesso `state_class` sul sensore diagnostico `Stazioni monitorate`. Rilasciato il registro condiviso dalla RAM dopo cinque minuti di inattività e saltato il fetch iniziale se la cache ripristinata ha al massimo 15 minuti.
- Risvegliato subito un backoff di retry programmato in corso quando viene richiesto un aggiornamento manuale o allo spegnimento del coordinator.
- Spostati i sensori del Riepilogo di mercato dal dispositivo virtuale al dispositivo Hub preservando gli entity ID registrati.
- Adottati `via_device_id`, `new_config_entry_id`/`new_config_subentry_id`, `async_remove_device` e `DeviceEntry.config_entry_id` su Home Assistant 2026.8–2026.11+, mantenendo la compatibilità con Home Assistant 2026.3+.
- Completati i requisiti della Home Assistant Quality Scale fino a Platinum: log su indisponibilità e ripristino degli aggiornamenti stazione, traduzioni icone per cinque categorie di carburante, supporto alla rimozione dispositivo tramite `async_remove_config_entry_device` e controlli mypy in modalità strict.

### Corretto

- Corretta la riconfigurazione dei subentry stazione su Hub già caricati (`async_update_and_abort` invece di `async_update_reload_and_abort`) e rimossi gli avvisi `station_not_found` obsoleti alla sostituzione di una stazione.
- Ripristinata la riconfigurazione dei subentry stazione e applicata in modo coerente l'ereditarietà delle opzioni Hub su entità, azioni e diagnostica.
- Ripulite le cache persistenti delle stazioni e le relative issue di riparazione alla rimozione dei subentry o dell'Hub.
- Rimossi dall'entity registry al reload i sensori prezzo e del Riepilogo di mercato esclusi, evitando di creare automaticamente sensori del Riepilogo di mercato permanentemente non disponibili per modalità non corrispondenti o prezzi non positivi.
- Rafforzata la gestione di `CronSimError` e `StopIteration` nella diagnostica e nella pianificazione delle stazioni Hub, riportando `station_count` in modo coerente anche con Hub scaricato.
- Applicati i filtri `municipality` e `province` nelle ricerche di prossimità di `search_registry` con `location` o `zone`.
- Condiviso il backoff HTTP 429 tra tutti i coordinator stazione e rispettato l'header `Retry-After` del server quando presente.
- Limitata l'attesa massima delle richieste interattive a 10 secondi (`max_wait`) durante il backoff HTTP 429.
- Mantenuti disponibili all'avvio i carburanti personalizzati selezionati per il Riepilogo di mercato e sanitizzati gli input personalizzati.
- Ignorati i prezzi non positivi in `compare_stations`, `price_history` e negli eventi bus di variazione prezzo (`EVENT_PRICE_CHANGED`).
- Impostati il selettore `quantity` con `step: any` e `radius_km` tra 0,1 e 200 km in `services.yaml`. Segnalato `invalid_radius` per raggi non validi dal selettore mappa.
- Mantenuta una riga per stazione nelle notifiche del riepilogo mostrando `distance_km` quando disponibile, prezzi a tre decimali e `service_mode` formattato in entrambi i blueprint. Un `minimum_drop` pari a 0 consente qualsiasi calo di prezzo.
- Restituita la diagnostica anche per Hub non caricati, azzerato `_in_outage_fallback` su HTTP 404 e rimosse le opzioni stazione identiche ai default durante la migrazione da v2 a v3.
- Preservati i carburanti e le modalità selezionati nelle opzioni Hub, confrontando gli override delle stazioni con i default Hub tramite valori normalizzati.
- Risolti i target di dispositivo ed entità dell'Hub su tutte le stazioni dell'Hub. Rimosse le issue di registro obsoleto dopo un aggiornamento manuale o un reset della cache riusciti.
- Ripristinati i metadati di freschezza del registro all'avvio dell'Hub e scartate le stazioni fissate che scompaiono dal registro.
- Aggiornata l'obsolescenza del prezzo alla scadenza configurata. Mostrati nome e ID stazione nel menu di riparazione per stazione non trovata e nella conferma di rimozione.
- Preservati i prezzi in cache durante l'aggiornamento ai subentry e normalizzate le opzioni legacy di modalità di servizio.
- Preservata la migrazione automatica delle voci v1 valide verso v3, convertiti gli orari legacy in pianificazioni giornaliere e rimosse le entità ritirate durante la migrazione. Mantenuto lo spostamento della cache legacy dalla root nello storage di Home Assistant quando necessario.

## [3.0.0-beta.1] - 2026-11-28

### Modifiche incompatibili

- Consolidate le voci stazione in un Hub versione 3 con un `ConfigSubentry` `station` per stazione. La migrazione automatica da v2 preserva ID dispositivo, entity ID e storico Recorder.
- Il sensore del prossimo cambio di orario usa ora la device class `timestamp` e restituisce un `datetime` UTC o `None` al posto di una stringa formattata.
- Rimossi i sensori diagnostici duplicati di nome visualizzato, ID e marchio della stazione, con pulizia automatica delle voci legacy nell'entity registry.
- Gli errori di validazione degli input dei servizi sollevano ora eccezioni `ServiceValidationError` tradotte invece di `HomeAssistantError` generici.
- Ripuliti i metadati dei servizi aggiuntivi rimuovendo URL GIF esterni e descrizioni miste.

### Aggiunto

- Dispositivo virtuale Riepilogo di mercato ospitato sull'Hub, con sensori `OsservaprezziCheapestFuelSensor` e `OsservaprezziAverageFuelSensor` per Benzina, Gasolio, GPL e Metano.
- `StationSubentryFlow` per aggiungere e riconfigurare le stazioni.
- Icone di entità e servizi in `icons.json`.

### Modificato

- Esteso `entry.runtime_data` tipizzato (`OsservaprezziRuntimeData` / `StationRuntimeData`) per gestire tutti i subentry stazione dell'Hub.
- Impostato `PARALLEL_UPDATES = 0` sulle piattaforme sensor, binary_sensor e button.
- Unificati i quattro step di selezione stazione in `select_station` usando placeholder di descrizione.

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
