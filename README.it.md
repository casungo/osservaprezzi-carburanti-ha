# Osservaprezzi Carburanti per Home Assistant

[🇬🇧 Read in English](./README.md)

Integrazione custom per Home Assistant che monitora prezzi, orari e servizi dei distributori italiani dalle fonti ufficiali [Osservaprezzi del MIMIT](https://carburanti.mise.gov.it/).

Questa guida descrive la v3.0. L’integrazione richiede Home Assistant 2026.3 o successivo.

## Anteprima

Prezzi di due stazioni pubbliche mostrati con le schede integrate di Home Assistant:

![Dashboard Home Assistant con i prezzi di benzina e gasolio di due stazioni](docs/images/fuel-dashboard.png)

<details>
<summary>Ricerca e configurazione di più stazioni</summary>

Scegli tra posizione di Casa, un punto sulla mappa, una zona Home Assistant, ricerca nel registro per comune/area oppure ID della stazione:

![Dialogo di configurazione con i metodi di ricerca delle stazioni](docs/images/setup-methods.png)

Seleziona una o più stazioni dai risultati in un unico flusso di configurazione:

![Risultati della ricerca di stazioni vicine con due stazioni selezionate](docs/images/station-selection.png)

</details>

<sub>Immagini acquisite il 3 ottobre 2026 in un profilo demo isolato usando il centro di Roma per la ricerca. Metadati e prezzi provengono dal MIMIT e sono esempi illustrativi, non quotazioni attuali.</sub>

---

## Funzionalità principali

- **Sensori dei prezzi carburante** — sensori automatici dei prezzi (3 decimali) per ogni carburante e modalità (Self / Servito), con variazione, direzione (`up`/`down`/`unchanged`/`new`), rilevamento prezzi obsoleti, segnalazione dei prezzi anomali e statistiche mobili su una finestra configurabile a 30, 60 o 90 giorni (`min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct`, `is_30d_low`, media e variazione a 7 giorni, giorno più conveniente).
- **Market Summary** — prezzo più economico e prezzo medio tra le stazioni configurate nell’Hub.
- **5 metodi di ricerca e configurazione** — ricerca locale sull'anagrafica ufficiale MIMIT in cache vicino a Casa, a un punto sulla mappa, a una zona Home Assistant o per comune/provincia, oltre all'inserimento diretto dell'ID stazione. Puoi selezionare più stazioni e modificare le impostazioni tramite **Configura stazione**.
- **Privacy locale** — coordinate e zone vengono usate solo in memoria in Home Assistant per calcolare le distanze; non vengono mai salvate dall'integrazione né inviate al MIMIT.
- **Aggiornamento e filtri flessibili** — frequenze basate su espressioni cron a 5 campi (nel fuso di Home Assistant), soglia di obsolescenza configurabile (6–168 ore), filtri opzionali su carburanti e modalità Self/Servito, più pulsante **Aggiorna prezzi** per ogni stazione.
- **Orari, servizi e metadati** — sensore binario aperto/chiuso, sensore prossimo cambio orario (con festività nazionali italiane), sensori informativi e posizione GPS, e sensori binari diagnostici per 11 servizi di stazione.
- **Azioni, eventi e blueprint** — confronto con classifica ordinata (incluso costo/risparmio per una quantità di rifornimento in litri o chilogrammi (`quantity`) e ordinamento per distanza), aggiornamento mirato, ricerca nel registro locale, evento `osservaprezzi_carburanti_price_changed` e blueprint pronti all'uso.
- **Resilienza e Riparazioni** — mantiene l'ultimo payload valido tra riavvii e disservizi temporanei, apre riparazioni guidate quando una stazione non esiste più (404) e segnala se l'anagrafica CSV condivisa è obsoleta.

---

## Installazione

### Marketplace (Home Assistant 2026.11 e successivi)

1. Apri **Impostazioni → Marketplace** e accetta l'avviso se richiesto.
2. Cerca **Osservaprezzi Carburanti** e seleziona **Installa**.
3. Riavvia Home Assistant se richiesto.

Marketplace sostituisce HACS a partire da Home Assistant 2026.11; le installazioni HACS esistenti vengono migrate automaticamente. Vedi la [documentazione Marketplace](https://www.home-assistant.io/integrations/marketplace/).

### HACS (Home Assistant 2026.10 e precedenti)

1. Installa [HACS](https://hacs.xyz/docs/installation/installation/) se necessario.
2. Cerca **Osservaprezzi Carburanti** in HACS e scaricala.
3. Riavvia Home Assistant.

<details>
<summary>Provare le pre-release</summary>

Le pre-release disponibili sono elencate nella [pagina delle release](https://github.com/casungo/osservaprezzi-carburanti-ha/releases).

1. Vai su **Impostazioni → Dispositivi e servizi → Marketplace** (HA 2026.11+) oppure **HACS** (versioni precedenti).
2. Apri la pagina del dispositivo del repository **Osservaprezzi Carburanti**.
3. Mostra le entità disabilitate, abilita lo switch **Pre-release** e attivalo.
4. Installa la pre-release dalla pagina del repository o dall'entità di aggiornamento.

Disattiva lo switch per tornare alle sole release stabili negli aggiornamenti futuri. Per tornare a una versione precedente, ripristina un backup creato prima dell'aggiornamento.

</details>

---

## Configurazione

Home Assistant ha un solo Hub **Osservaprezzi Carburanti** con una sottovoce (subentry) per ogni stazione monitorata. Ogni stazione ha il proprio dispositivo e le proprie entità.

Per configurare l’Hub, vai su **Impostazioni → Dispositivi e servizi → + Aggiungi integrazione** e cerca **Osservaprezzi Carburanti**. Puoi anche usare questo collegamento.

[![Apri la tua istanza di Home Assistant e avvia la configurazione di una nuova integrazione.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=osservaprezzi_carburanti)

### Metodi di configurazione

- **Trova stazioni vicino a Casa** — usa la posizione di Casa in Home Assistant con raggio personalizzabile (0,1–200 km).
- **Trova stazioni vicino a coordinate** — scegli la posizione e il raggio di ricerca (fino a 200 km) direttamente sulla mappa interattiva di Home Assistant (`LocationSelector`). Le coordinate vengono usate solo in memoria.
- **Trova stazioni vicino a una zona** — seleziona qualsiasi entità `zone.*` di Home Assistant.
- **Cerca nel registro delle stazioni** — filtra per comune, provincia, testo libero e tipologia impianto (senza distinzione tra maiuscole/accenti, 1–100 risultati).
- **Inserisci ID stazione** — inserimento diretto usando l'ID nell'URL `https://carburanti.mise.gov.it/ospzSearch/dettaglio/<ID>`.

Scegli una o più stazioni durante la configurazione dell’Hub. Per aggiungerne una in seguito, apri l’Hub e scegli **Aggiungi stazione**. Usa **Configura stazione** sulla sottovoce per modificare l’ID o le impostazioni della stazione.

### Opzioni dell’Hub e delle stazioni

Nelle opzioni dell’Hub imposta la frequenza di aggiornamento globale, la soglia di obsolescenza dei prezzi e i carburanti e le modalità di servizio da monitorare. Le stazioni ereditano questi valori, salvo impostazioni specifiche nella sottovoce.

- **Frequenza di aggiornamento** — nelle opzioni dell’Hub e in **Configura stazione** trovi le stesse scelte. Puoi aggiornare ogni giorno alle 08:30 (impostazione predefinita), due volte al giorno alle 07:30 e 19:30, ogni 6 ore, nei giorni feriali alle 08:00 oppure con la **pianificazione MIMIT** alle 08:45, 13:45 e 19:45. Entrambi i moduli mostrano il prossimo aggiornamento previsto dalla pianificazione corrente. Scegli **Personalizzata** per inserire un’espressione cron a 5 campi nel fuso orario di Home Assistant. [Crontab Guru](https://crontab.guru/)
- **Soglia di obsolescenza** — per impostazione predefinita, i prezzi sono considerati obsoleti dopo 168 ore (7 giorni).
- **Carburanti e modalità monitorati** — limita il monitoraggio ai carburanti selezionati e/o alle modalità Self e Servito. Un filtro vuoto include tutti i valori del campo.
- **Finestra dello storico prezzi** — conserva un prezzo registrato al giorno per ogni carburante e modalità di erogazione per 30, 60 o 90 giorni (30 per impostazione predefinita). I sensori dei carburanti mostrano medie ed estremi della finestra configurata.
- **Profilo del veicolo** — quantità di rifornimento e consumo medio per 100 km facoltativi. `compare_stations` li usa quando attivi `use_vehicle_profile` e lasci vuoti quei campi.
- **Festività aggiuntive** — date ricorrenti nel formato `MM-GG` (per esempio `06-24`) che la pianificazione degli orari tratta come festività, configurabili sull’Hub o sulla singola stazione.
- **Market Summary** — attiva o disattiva il riepilogo (attivo per impostazione predefinita) e scegli la modalità di servizio (`any`, `self` o `served`). Lascia vuota la selezione dei carburanti per includere automaticamente Benzina, Gasolio, GPL e Metano se presenti nelle stazioni configurate. Puoi anche selezionare carburanti speciali o personalizzati come HVO, HVOlution, GNL e Blue Diesel. **Escludi i prezzi obsoleti** è disattivato per impostazione predefinita. Filtra il riepilogo per **tipo di impianto** del registro, limitalo ai **soli distributori aperti** (il riepilogo si aggiorna così quando aprono e chiudono) oppure ai dispositivi assegnati ad **aree** o **etichette** selezionate. L’Hub espone i sensori **Più economico** e **Media** per i carburanti inclusi.

### Aggiornamento da v2.x a v3.0

La [guida alla migrazione a v3](./docs/migration-v3.md) descrive i passaggi dell’aggiornamento e cosa verificare nelle dashboard e nelle automazioni esistenti.

- Home Assistant sposta automaticamente le stazioni esistenti nelle sottovoci dell’Hub. Conserva gli ID e lo storico Recorder delle entità mantenute, oltre agli ID dei dispositivi delle stazioni.
- Anche le voci di configurazione v1 con un ID stazione valido possono passare direttamente a v3. Un orario di aggiornamento precedente valido viene convertito in una pianificazione cron giornaliera se non è già impostata un’espressione cron.
- Sostituisci i riferimenti ai sensori rimossi di nome, ID Osservaprezzi e marchio nelle dashboard, nei template e nelle automazioni. Nome e marchio sono disponibili come attributi dei sensori di prezzo e del sensore Posizione.
- **Prossimo cambio orario** ora ha una data e ora come stato e indica il tipo di cambio in `change_type`. Leggi la data e l’ora dallo stato al posto di `next_change_time`. Per i calcoli, usa lo stato al posto di `minutes_until_change` e l’attributo `last_update` del sensore di prezzo al posto di `price_age_minutes`. Usa `price_is_stale` per sapere se un prezzo è obsoleto. Rimuovi eventuali riferimenti a `service_id`, `service_name` e `service_icon` sui sensori binari dei servizi.
- I prezzi di Metano, GNL, CNG e LNG passano da `€/L` a `€/kg`. Se Home Assistant ha già statistiche per un sensore interessato, può segnalare il cambio di unità in **Riparazioni**. Apri **Strumenti per sviluppatori → Statistiche** e scegli la prima opzione, **Aggiorna l’unità dei valori storici senza convertirli**. Così correggi l’unità e conservi i valori registrati. Verifica le unità nei tuoi template e nelle dashboard.
- Usa `target:` di Home Assistant per selezionare dispositivi o entità nelle azioni di aggiornamento e confronto. Nei template che leggono le classifiche, usa `subentry_id` per la sottovoce di Home Assistant e `station_id` per l’ID Osservaprezzi.
- In `compare_stations`, sostituisci `liters` con `quantity` (litri o chilogrammi a seconda del carburante) e usa `served` al posto di `servito` in `service_mode`.
- In `compare_stations` e `search_registry`, sostituisci i campi di primo livello `latitude` e `longitude` con `location` o `zone`.
- `station_id` è sempre una stringa (`str`) nelle azioni, negli eventi e negli attributi del Market Summary.
- Usa `service_mode` (`self` o `served`) al posto di `is_self_service` sui sensori dei prezzi carburante e al posto di `is_self` nell’evento `osservaprezzi_carburanti_price_changed` e nei risultati di `compare_stations`.
- In `compare_stations`, `sort_by: distance` richiede `location` o `zone`. Se mancano entrambi, l’azione genera l’errore di validazione `distance_sort_requires_origin`.
- `force_csv_update`, `clear_cache` e `clear_station_cache` richiedono privilegi di amministratore Home Assistant quando invocati da un utente (le automazioni eseguite in contesto di sistema continuano a funzionare normalmente).

---

## Entità create

| Piattaforma | Entità | Dettagli |
| --- | --- | --- |
| **Sensor** | Prezzi carburante (uno per carburante e modalità Self/Servito) | Stato in `€/L` o in `€/kg` per Metano, GNL, CNG e LNG (3 decimali). Attributi: `fuel_type_name`, `service_mode`, `last_update`, `validity_date`, `previous_price`, `price_changed_at`, `price_delta`, `price_direction`, `price_is_stale`, `min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct`, `is_30d_low`, più metadati stazione. |
| **Sensor** | Market Summary (Più economico e Media per carburante) | Sull’Hub. Stato in `€/L` o in `€/kg` per Metano, GNL, CNG e LNG (3 decimali). Il sensore del prezzo più economico indica anche stazione e modalità di servizio. |
| **Sensor** | `Ultimo aggiornamento anagrafica impianti`, `Impianti monitorati` | Sensori diagnostici dell’Hub che mostrano l’ultimo aggiornamento del registro (`TIMESTAMP`) e il numero di stazioni monitorate. |
| **Sensor** | Informazioni stazione (`Società`, `Telefono`, `Email`, `Sito web`, `Posizione`) | Metadati diagnostici. `Posizione` è abilitato di default ed espone le coordinate GPS per le schede mappa. |
| **Sensor** | `Prossimo cambio orario` | Data e ora (`TIMESTAMP` di Home Assistant) della prossima apertura o chiusura, tenendo conto delle festività nazionali italiane. Se non è previsto alcun cambio, la data e l’ora sono assenti. L’attributo `change_type` indica `opens_at`, `closes_at`, `always_open`, `no_schedule` o `no_opening`. |
| **Binary sensor** | `Aperta` | Stato aperto/chiuso corrente con gli attributi `today_schedule`, `today_schedule_status` localizzato, `self_service_available` e `served_available`. Gli attributi `today_schedule` e `today_schedule_status` si aggiornano automaticamente alla mezzanotte locale. |
| **Binary sensor** | Servizi stazione (disabilitati di default, diagnostici) | Food & Beverage, Officina, Sosta camper/tir, Scarico camper, Area bambini, Bancomat, Servizi per disabili, Wi-Fi, Gommista, Autolavaggio, Ricarica elettrica. |
| **Button** | `Aggiorna prezzi` | Aggiorna manualmente quella stazione e consente di riprovare dopo errori temporanei. |
| **Button** | `Aggiorna tutti i prezzi`, `Aggiorna anagrafica impianti` | Pulsanti dell’Hub per aggiornare i prezzi di tutte le stazioni monitorate o il registro condiviso. |
| **Event** | `Variazione prezzo` | Un’entità `event.*` per stazione, con i tipi di evento `price_up` e `price_down`. |

Il numero di serie (`serial_number`) di ogni dispositivo associato a una stazione corrisponde all’ID Osservaprezzi della stazione.

---

## Azioni (Servizi)

Tutte le azioni sono registrate globalmente sotto `osservaprezzi_carburanti`. Le operazioni sulla cache CSV condivisa vengono eseguite una sola volta e sincronizzano tutte le stazioni caricate.

| Azione | Risposta | Descrizione |
| --- | --- | --- |
| `compare_stations` | Obbligatoria (`stations`, `ranking`, `summary`) | Confronta le stazioni caricate e restituisce una classifica con `subentry_id` e l’unità di prezzo `unit`. Usa `target:` (incluso `exclude` su HA 2026.11+) per limitare il confronto per entità, dispositivo, area, piano o etichetta, oppure `station_ids` e `limit` (1–100). Supporta `fuel_type`, `fuel_family` (`petrol`/`diesel`/`lpg`/`methane`), `service_mode` (`any`/`self`/`served`), `brands`, `exclude_brands`, `station_type`, `required_services`, `exclude_stale`, `exclude_suspect`, `only_open`, `open_for_minutes`, `quantity`, `consumption_per_100km` con `round_trip`, `use_vehicle_profile` e origine (`origin_entity`, `location` o `zone`). `sort_by` accetta `price`, `distance`, `net_cost`, `vs_avg_30d` e `freshness`. Le righe includono coordinate, link, apertura, variazione del prezzo, minimo a 30 giorni e data del prezzo; il blocco `summary` riassume l’offerta più economica/cara, la media e lo spread. |
| `refresh_prices` | Opzionale (`refreshed_station_ids`, `refreshed_count`) | Aggiorna tutte le stazioni attive, oppure solo quelle selezionate con `target:` (incluso `exclude`) o `data.station_ids`. Segnala errore se non riesce a recuperare dati aggiornati. Con `continue_on_error: true`, restituisce anche `failed_station_ids` e `failed_count`. |
| `search_registry` | Obbligatoria (`results`, `result_count`, `registry_updated`, `registry_is_stale`) | Cerca nel registro locale in cache con filtri (`municipality`, `province`, `query`, `station_type`, `brands`, `exclude_brands`) e ricerca facoltativa per vicinanza (`origin_entity`, `location` o `zone`, con `radius_km`) o corridoio (`origin`, `destination`, `corridor_width_km`), fino a `limit` (1–50), indicando le stazioni già configurate (`exclude_configured: true`, `total_matches`, `truncated`). |
| `preview_station` | Obbligatoria | Recupera i dati MIMIT aggiornati di un `station_id` e li completa con la scheda del registro locale senza creare una sottovoce. |
| `get_price_history` | Obbligatoria | Restituisce i prezzi giornalieri salvati per le stazioni e i carburanti selezionati, con filtri facoltativi `fuel_type` e `service_mode`. |
| `force_csv_update` | Nessuna | Solo amministratori. Scarica subito il CSV ufficiale dell'anagrafica MIMIT e aggiorna tutte le stazioni caricate. |
| `clear_cache` | Nessuna | Solo amministratori. Svuota la cache CSV condivisa, scarica una copia nuova e aggiorna tutte le stazioni caricate. |
| `clear_station_cache` | Nessuna | Solo amministratori. Elimina la copia locale e azzera lo storico prezzi delle stazioni caricate indicate in `station_ids`. |

La [guida per Assist e gli annunci vocali](./docs/assist.md) include un’automazione e due script in italiano.

<details>
<summary>Esempi YAML per le azioni</summary>

Sostituisci gli ID delle entità di esempio con i tuoi. Ometti `target:` per confrontare tutte le stazioni caricate.

```yaml
# Confronta 50 L di gasolio self-service nelle stazioni selezionate aperte
action: osservaprezzi_carburanti.compare_stations
target:
  entity_id:
    - sensor.station_one_diesel
    - sensor.station_two_diesel
data:
  fuel_type: gasolio
  service_mode: self
  only_open: true
  exclude_stale: true
  quantity: 50
  sort_by: price
response_variable: station_comparison
```

```yaml
# Aggiorna la stazione a cui appartiene questa entità
action: osservaprezzi_carburanti.refresh_prices
target:
  entity_id: sensor.station_one_diesel
response_variable: refresh_result
```

```yaml
# Cerca nel registro locale entro 5 km da Casa
action: osservaprezzi_carburanti.search_registry
data:
  zone: zone.home
  radius_km: 5
  query: Eni
  limit: 10
response_variable: registry_results
```

```yaml
# Confronta un rifornimento da 40 L includendo il costo del tragitto da Casa
action: osservaprezzi_carburanti.compare_stations
data:
  origin_entity: zone.home
  fuel_family: petrol
  exclude_suspect: true
  quantity: 40
  consumption_per_100km: 6.2
  round_trip: true
  sort_by: net_cost
response_variable: comparison
```

```yaml
# Esamina una stazione prima di configurarla
action: osservaprezzi_carburanti.preview_station
data:
  station_id: "12345"
response_variable: preview
```

```yaml
# Consulta i prezzi registrati di una stazione
action: osservaprezzi_carburanti.get_price_history
target:
  entity_id: sensor.station_one_diesel
response_variable: history
```

</details>

---

## Eventi e Blueprint per automazioni

### Evento cambio prezzo

Quando il prezzo di un carburante monitorato cambia durante un aggiornamento, l’integrazione emette `osservaprezzi_carburanti_price_changed` con:

`station_id`, `subentry_id`, `station_name`, `fuel`, `fuel_key`, `fuel_name`, `service_mode` (`self` o `served`), `old_price`, `new_price`, `delta`, `unit` (`€/L` o `€/kg`), `direction` (`up` o `down`), `is_30d_low` e `vs_avg_30d_pct`.

L’evento sul bus e l’entità **Variazione prezzo** della stazione rispettano i filtri effettivi `tracked_fuels` e `tracked_service_modes`. L’entità espone gli attributi pubblici della stazione, del carburante (`fuel_key`), della modalità di servizio e dei prezzi. Usala per avviare automazioni con `price_up` o `price_down`.

### Cambio della stazione più economica

Quando cambia la stazione più economica per un carburante nel Riepilogo prezzi, l’evento `osservaprezzi_carburanti_cheapest_changed` espone `fuel`, `unit`, `old_station_id`, `old_station_name`, `old_price`, `new_station_id`, `new_station_name` e `new_price`.

### Automazioni dispositivo

Ogni dispositivo stazione espone anche automazioni native di dispositivo in Home Assistant:

- **Trigger**: **Il prezzo del carburante cambia** (`price_changed`), **Il prezzo del carburante diminuisce** (`price_decreased`) **Il prezzo del carburante aumenta** (`price_increased`) e **Il prezzo del carburante scende al minimo degli ultimi 30 giorni** (`reached_30d_low`). Puoi filtrare per carburante e modalità di servizio. Sono disponibili anche **La stazione apre** e **La stazione chiude**, basati sul sensore di apertura. Leggi i dati dell’evento in `trigger.event.data`.
- **Condizioni**: **Il distributore è aperto** (`is_open`) e **Il distributore è chiuso** (`is_closed`), valutate sugli orari locali della stazione (restituiscono falso se la stazione non è caricata o non ha orari validi). Puoi anche verificare se almeno un prezzo è obsoleto, se tutti i prezzi sono aggiornati o se la stazione offre un servizio.
- **Azione** **Aggiorna i prezzi della stazione** (`refresh_prices`).

### Blueprint

Importa il blueprint nella lingua che preferisci. Puoi anche copiare i file nella directory `<config>/blueprints/automation/osservaprezzi_carburanti/` della tua installazione.

| Blueprint | Descrizione | Italiano | English |
| --- | --- | --- | --- |
| Calo del prezzo | Filtra per distributore, ID Osservaprezzi, carburante e modalità di servizio. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Ffuel_price_drop_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Ffuel_price_drop_alert.yaml) |
| Variazione del prezzo di un distributore | Usa l’entità Variazione prezzo del distributore e filtra per soglia o variazione minima. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fstation_price_change_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fstation_price_change_alert.yaml) |
| Classifica programmata | Ordina per prezzo o distanza. Indica una quantità per stimare costo e risparmio. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fcheapest_station_digest.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fcheapest_station_digest.yaml) |
| Prezzo sotto soglia nel riepilogo di mercato | Avvisa quando il sensore scelto scende sotto la soglia. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fmarket_summary_price_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fmarket_summary_price_alert.yaml) |
| Minimo a 30 giorni | Avvisa al minimo a 30 giorni, con filtro facoltativo per l’apertura. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fthirty_day_low_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fthirty_day_low_alert.yaml) |
| Assistente al rifornimento | Trova un distributore aperto ed economico quando il livello di carburante è basso. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Flow_fuel_refuel_assistant.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Flow_fuel_refuel_assistant.yaml) |
| Cambio del distributore più economico | Avvisa quando cambia il distributore indicato dal sensore Più economico. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fcheapest_station_changed_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fcheapest_station_changed_alert.yaml) |
| Prezzi obsoleti | Controlla ogni giorno l’età dei prezzi selezionati. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fstale_prices_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fstale_prices_alert.yaml) |
| Riepilogo settimanale dei prezzi | Confronta il minimo con la media della rilevazione settimanale. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fweekly_price_recap.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fweekly_price_recap.yaml) |

Negli avvisi di calo e di variazione, imposta l’orario di silenzio anche a cavallo della mezzanotte. Gli orari uguali disattivano il silenzio. Per limitare la frequenza degli avvisi, imposta l’intervallo minimo in minuti per ciascuna automazione.

In **Azione di notifica**, usa `{{ title }}` e `{{ message }}`. Puoi personalizzare il testo nell’input **Modello del messaggio** usando `{{ default_message }}`, `{{ title }}` e `{{ maps_url }}`. Il link a Google Maps richiede il sensore **Posizione** del distributore. Per classifiche e riepiloghi il link punta al primo distributore.

Per la [Companion App](https://companion.home-assistant.io/docs/notifications/notifications-basic/#opening-a-url), sostituisci `notify.mobile_app_mio_telefono` con l’azione del tuo telefono. Toccando la notifica si apre Google Maps se il link è disponibile, altrimenti si apre la dashboard predefinita.

```yaml
- action: notify.mobile_app_mio_telefono
  data:
    title: "{{ title }}"
    message: "{{ message }}"
    data:
      url: "{{ maps_url or '/lovelace/0' }}"
      clickAction: "{{ maps_url or '/lovelace/0' }}"
```

---

## Esempi Dashboard

Gli [esempi di dashboard](./docs/dashboards.md) includono il riepilogo dell’Hub, il dettaglio di una stazione, la mappa e la classifica dei prezzi.

<details>
<summary>Schede Lovelace integrate (Mappa, classifica Markdown, Entità)</summary>

Sostituisci gli ID di esempio con quelli delle tue stazioni. Usa direttamente il sensore `Posizione` della stazione nella scheda mappa.

```yaml
type: map
entities:
  - entity: sensor.station_location
```

```yaml
type: markdown
title: Gasolio self-service più economico
content: |-
  {%- set ns = namespace(rows=[]) -%}
  {%- for price in expand(integration_entities('osservaprezzi_carburanti')) -%}
    {%- if price.attributes.get('fuel_type_name') == 'Gasolio'
        and price.attributes.get('service_mode') == 'self'
        and price.attributes.get('unit_of_measurement') == '€/L'
        and is_number(price.state) and price.state | float > 0
        and price.attributes.get('price_is_stale') is not true -%}
      {%- set station = price.attributes.get('station_name') or price.name -%}
      {%- set ns.rows = ns.rows + [(price.state | float, station | replace('|', '&#124;'))] -%}
    {%- endif -%}
  {%- endfor -%}
  {%- if ns.rows %}
  | Posizione | Distributore | Gasolio (€/L) |
  | ---: | --- | ---: |
  {%- for price, station in ns.rows %}
  | {{ loop.index }} | {{ station }} | {{ '%.3f' | format(price) }} |
  {%- endfor %}
  {%- else -%}
  Nessun prezzo da confrontare.
  {%- endif %}
```

```yaml
type: entities
entities:
  - entity: sensor.station_one_diesel_self
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: price_direction
    name: Direzione del prezzo
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: price_is_stale
    name: Prezzo non aggiornato
```

</details>

<details>
<summary>Custom Battery State Card (elenco prezzi ordinato)</summary>

Con la custom card [Battery State Card](https://github.com/maxwroc/battery-state-card):

```yaml
grid_options:
  columns: full
  rows: auto
type: custom:battery-state-card
title: Diesel
unit: "€/L"
secondary_info: "{attributes.station_brand} - {attributes.station_address}"
icon: mdi:fuel
filter:
  include:
    - and:
        - or:
            - name: attributes.fuel_type_name
              value: Gasolio
            - name: attributes.fuel_type_name
              value: Blue*
        - name: entity.platform
          value: osservaprezzi_carburanti
  exclude:
    - and:
        - name: state
          operator: exists
        - name: attributes.price_is_stale
          value: true
sort:
  - by: state
    desc: false
collapse: 6
colors:
  steps:
    - value: 1.6
      color: "#00ff00"
    - value: 2
      color: "#ffff00"
    - value: 2.4
      color: "#ff0000"
  gradient: true
tap_action:
  action: navigate
  navigation_path: /config/devices/device/{entity.device_id}
```

La scheda nasconde i prezzi che superano la soglia di obsolescenza configurata per la stazione.

</details>

---

## Diagnostica e risoluzione dei problemi

- **Scaricare la diagnostica** — apri il dispositivo dell’Hub o di una singola stazione per scaricarne la diagnostica. Il file include le opzioni pertinenti, lo stato degli aggiornamenti e lo stato del registro condiviso. ID delle stazioni, nomi, indirizzi e coordinate vengono oscurati o esclusi.
- **I prezzi risultano obsoleti** — controlla la frequenza di aggiornamento, la soglia di obsolescenza e le eventuali impostazioni specifiche della stazione. Premi **Aggiorna prezzi** sulla stazione o **Aggiorna tutti i prezzi** sull’Hub, oppure esegui `osservaprezzi_carburanti.refresh_prices`.
- **La ricerca nel registro non trova nulla** — premi **Aggiorna anagrafica impianti** sull’Hub, oppure esegui `osservaprezzi_carburanti.force_csv_update` o `clear_cache`, poi riprova.
- **Stazione non trovata (404)** — apri **Impostazioni → Sistema → Riparazioni**. Nella riparazione `station_not_found`, cerca una stazione sostitutiva nel registro locale, inserisci l’ID della nuova stazione o rimuovi la sottovoce.

---

## Aggiornamento dei dati

- **Dati delle stazioni** — Home Assistant interroga il servizio in base alla pianificazione cron effettiva. Usa il pulsante di aggiornamento della stazione o dell’Hub per aggiornare subito i dati. Al ricaricamento, l’integrazione salta la richiesta iniziale per una stazione se la cache ripristinata è stata aggiornata negli ultimi 15 minuti.
- **Registro delle stazioni** — l’integrazione verifica il CSV MIMIT condiviso ogni 24 ore usando `ETag` e `Last-Modified` quando disponibili. Rimuove il registro dalla memoria dopo cinque minuti di inattività e conserva la cache su disco per le ricerche successive.

## Limitazioni note

- La copertura è limitata alle stazioni italiane presenti nel registro MIMIT.
- I prezzi sono comunicati dai gestori delle stazioni. Usa la soglia di obsolescenza per individuare le comunicazioni meno recenti.
- Orari, servizi e recapiti possono mancare per alcune stazioni.
- Le richieste al servizio per i dati delle stazioni sono distanziate di almeno due secondi per rispettare i suoi limiti.

## Rimozione dell’integrazione

1. Apri **Impostazioni → Dispositivi e servizi → Osservaprezzi Carburanti**. Per rimuovere una sola stazione, scegli **Elimina** dal menu della sottovoce. Per rimuovere tutte le stazioni e l’Hub, scegli **Elimina** dal menu dell’Hub.
2. Home Assistant rimuove automaticamente le cache salvate e le segnalazioni di riparazione delle stazioni interessate.
3. Per disinstallare i file dell’integrazione, apri **Osservaprezzi Carburanti** in Marketplace o in HACS, scegli l’opzione di rimozione e riavvia Home Assistant.

---

## Sviluppo e supporto

- **Documentazione** · [Guida alla migrazione a v3](./docs/migration-v3.md) · [Esempi di dashboard](./docs/dashboards.md)
- **Segnalazioni e suggerimenti**: apri una [issue su GitHub](https://github.com/casungo/osservaprezzi-carburanti-ha/issues/new) indicando versione dell'integrazione, metodo di configurazione usato e allegando il download diagnostico di Home Assistant.

## Licenza

Rilasciato sotto [Licenza MIT](./LICENSE).
