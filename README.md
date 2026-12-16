# Osservaprezzi Carburanti per Home Assistant

[🇬🇧 Read in English](./README.en.md)

Integrazione personalizzata per Home Assistant che monitora prezzi, orari e servizi delle stazioni di servizio italiane dalle fonti ufficiali [Osservaprezzi del MIMIT](https://carburanti.mise.gov.it/).

Questa guida descrive la v3.0. L’integrazione richiede Home Assistant 2026.3 o successivo.

## Anteprima

Prezzi di due stazioni pubbliche mostrati con le schede integrate di Home Assistant:

![Dashboard Home Assistant con i prezzi di benzina e gasolio di due stazioni](docs/images/fuel-dashboard.png)

<details>
<summary>Ricerca e configurazione di più stazioni</summary>

Cerca una stazione vicino a casa, a un punto sulla mappa o a una zona di Home Assistant. Puoi anche usare l’anagrafica impianti o inserire l’ID della stazione.

![Dialogo di configurazione con i metodi di ricerca delle stazioni](docs/images/setup-methods.png)

Seleziona una o più stazioni dai risultati in un unico flusso di configurazione:

![Risultati della ricerca di stazioni vicine con due stazioni selezionate](docs/images/station-selection.png)

</details>

<sub>Immagini acquisite il 3 ottobre 2026 in un profilo demo isolato usando il centro di Roma per la ricerca. Metadati e prezzi provengono dal MIMIT e sono esempi illustrativi, non quotazioni attuali.</sub>

---

## Funzionalità principali

- **Sensori dei prezzi carburante** — sensori automatici dei prezzi (3 decimali) per ogni carburante e modalità (Self / Servito), con variazione, direzione (`up`/`down`/`unchanged`/`new`), rilevamento prezzi obsoleti e statistiche mobili a 30 giorni (`min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct`, `is_30d_low`).
- **Riepilogo di mercato** (Market Summary) — prezzo più economico e prezzo medio tra le stazioni configurate nell’Hub.
- **5 metodi di ricerca e configurazione** — ricerca locale sull'anagrafica ufficiale MIMIT in cache vicino a Casa, a un punto sulla mappa, a una zona Home Assistant o per comune/provincia, oltre all'inserimento diretto dell'ID stazione. Puoi selezionare più stazioni e modificare le impostazioni tramite **Configura stazione**.
- **Privacy locale** — coordinate e zone vengono usate solo in memoria in Home Assistant per calcolare le distanze; non vengono mai salvate dall'integrazione né inviate al MIMIT.
- **Aggiornamento e filtri flessibili** — frequenze basate su espressioni cron a 5 campi (nel fuso di Home Assistant), soglia di obsolescenza configurabile (6–168 ore), filtri opzionali su carburanti e modalità Self/Servito, più pulsante **Aggiorna prezzi** per ogni stazione.
- **Orari, servizi e metadati** — sensore binario aperto/chiuso, sensore prossimo cambio orario (con festività nazionali italiane), sensori informativi e posizione GPS, e sensori binari diagnostici per 11 servizi di stazione.
- **Azioni, eventi e blueprint** — confronto con classifica ordinata (incluso costo/risparmio per una quantità di rifornimento in litri o chilogrammi (`quantity`) e ordinamento per distanza), aggiornamento mirato, ricerca nell’anagrafica impianti locale, evento `osservaprezzi_carburanti_price_changed` e blueprint pronti all'uso.
- **Resilienza e Riparazioni** — mantiene l'ultimo payload valido tra riavvii e disservizi temporanei, apre riparazioni guidate quando una stazione non esiste più (404) e segnala se l’anagrafica impianti condivisa è obsoleta.

---

## Installazione

### Compatibilità Home Assistant

| Versione | Supporto dell’integrazione |
| --- | --- |
| 2026.3+ | Versione minima. Installazione da HACS fino alla 2026.10. |
| 2026.8+ | Usa il riferimento diretto al dispositivo Hub in Home Assistant per collegare le stazioni. |
| 2026.10+ | I moduli di configurazione supportano i nuovi schemi di Home Assistant (Probatio). |
| 2026.11+ | Installazione da Marketplace e supporto di `target.exclude` nelle azioni di confronto e aggiornamento. |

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
- **Cerca nell’anagrafica impianti** — filtra per comune, provincia, testo libero e tipologia impianto (senza distinzione tra maiuscole/accenti, 1–100 risultati).
- **Inserisci ID stazione** — inserimento diretto usando l'ID nell'URL `https://carburanti.mise.gov.it/ospzSearch/dettaglio/<ID>`.

Scegli una o più stazioni durante la configurazione dell’Hub. Per aggiungerne una in seguito, apri l’Hub e scegli **Aggiungi stazione**. Usa **Configura stazione** sulla sottovoce per modificare l’ID o le impostazioni della stazione.

### Opzioni dell’Hub e delle stazioni

Nelle opzioni dell’Hub imposta la frequenza di aggiornamento globale, la soglia di obsolescenza dei prezzi e i carburanti e le modalità di servizio da monitorare. Le stazioni ereditano questi valori, salvo impostazioni specifiche nella sottovoce.

- **Frequenza di aggiornamento** — nelle opzioni dell’Hub e in **Configura stazione** trovi le stesse scelte. Puoi aggiornare ogni giorno alle 08:30 (impostazione predefinita), due volte al giorno alle 07:30 e 19:30, ogni 6 ore o nei giorni feriali alle 08:00. Entrambi i moduli mostrano il prossimo aggiornamento previsto dalla pianificazione corrente. Scegli **Personalizzata** per inserire un’espressione cron a 5 campi nel fuso orario di Home Assistant. [Crontab Guru](https://crontab.guru/)
- **Soglia di obsolescenza** — per impostazione predefinita, i prezzi sono considerati obsoleti dopo 168 ore (7 giorni).
- **Carburanti e modalità monitorati** — limita il monitoraggio ai carburanti selezionati e/o alle modalità Self e Servito. Un filtro vuoto include tutti i valori del campo.
- **Riepilogo di mercato** — attiva o disattiva il riepilogo (attivo per impostazione predefinita) e scegli la modalità di servizio (`any`, `self` o `served`). Lascia vuota la selezione dei carburanti per includere automaticamente Benzina, Gasolio, GPL e Metano se presenti nelle stazioni configurate. Puoi anche selezionare carburanti speciali o personalizzati come HVO, HVOlution, GNL e Blue Diesel. **Escludi i prezzi obsoleti dal riepilogo di mercato** è disattivato per impostazione predefinita. L’Hub espone i sensori **Miglior prezzo** e **Media** per i carburanti inclusi.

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
- `station_id` è sempre una stringa (`str`) nelle azioni, negli eventi e negli attributi del riepilogo di mercato.
- Usa `service_mode` (`self` o `served`) al posto di `is_self_service` sui sensori dei prezzi carburante e al posto di `is_self` nell’evento `osservaprezzi_carburanti_price_changed` e nei risultati di `compare_stations`.
- In `compare_stations`, `sort_by: distance` richiede `location` o `zone`. Se mancano entrambi, l’azione genera l’errore di validazione `distance_sort_requires_origin`.
- `force_csv_update` e `clear_cache` richiedono privilegi di amministratore Home Assistant quando invocati da un utente (le automazioni eseguite in contesto di sistema continuano a funzionare normalmente).

---

## Entità create

| Piattaforma | Entità | Dettagli |
| --- | --- | --- |
| **Sensore** | Prezzi carburante (uno per carburante e modalità Self/Servito) | Stato in `€/L` o in `€/kg` per Metano, GNL, CNG e LNG (3 decimali). Attributi: `fuel_type_name`, `service_mode`, `last_update`, `validity_date`, `previous_price`, `price_changed_at`, `price_delta`, `price_direction`, `price_is_stale`, `min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct`, `is_30d_low`, più metadati stazione. |
| **Sensore** | Riepilogo di mercato (Miglior prezzo e Media per carburante) | Sull’Hub. Stato in `€/L` o in `€/kg` per Metano, GNL, CNG e LNG (3 decimali). Il sensore del prezzo più economico indica anche stazione e modalità di servizio. |
| **Sensore** | `Ultimo aggiornamento anagrafica impianti`, `Impianti monitorati` | Sensori diagnostici dell’Hub che mostrano l’ultimo aggiornamento dell’anagrafica impianti (`TIMESTAMP`) e il numero di stazioni monitorate. |
| **Sensore** | Informazioni stazione (`Società`, `Telefono`, `Email`, `Sito web`, `Posizione`) | Metadati diagnostici. `Posizione` è abilitato di default ed espone le coordinate GPS per le schede mappa. |
| **Sensore** | `Prossimo cambio orario` | Data e ora (`TIMESTAMP` di Home Assistant) della prossima apertura o chiusura, tenendo conto delle festività nazionali italiane. Se non è previsto alcun cambio, la data e l’ora sono assenti. L’attributo `change_type` indica `opens_at`, `closes_at`, `always_open`, `no_schedule` o `no_opening`. |
| **Sensore binario** | `Aperta` | Stato aperto/chiuso corrente con gli attributi `today_schedule`, `today_schedule_status` localizzato, `self_service_available` e `served_available`. Gli attributi `today_schedule` e `today_schedule_status` si aggiornano automaticamente alla mezzanotte locale. |
| **Sensore binario** | Servizi stazione (disabilitati di default, diagnostici) | Bar e ristorazione, Officina, Sosta camper/tir, Scarico camper, Area bambini, Bancomat, Servizi per disabili, Wi-Fi, Gommista, Autolavaggio, Ricarica elettrica. |
| **Pulsante** | `Aggiorna prezzi` | Aggiorna manualmente quella stazione e consente di riprovare dopo errori temporanei. |
| **Pulsante** | `Aggiorna tutti i prezzi`, `Aggiorna anagrafica impianti` | Pulsanti dell’Hub per aggiornare i prezzi di tutte le stazioni monitorate o l’anagrafica impianti condivisa. |
| **Evento** | `Variazione prezzo` | Un’entità `event.*` per stazione, con i tipi di evento `price_up` e `price_down`. |

Il numero di serie (`serial_number`) di ogni dispositivo associato a una stazione corrisponde all’ID Osservaprezzi della stazione.

---

## Azioni (Servizi)

Tutte le azioni sono registrate globalmente sotto `osservaprezzi_carburanti`. Le operazioni sulla cache dell’anagrafica impianti vengono eseguite una sola volta e sincronizzano tutte le stazioni caricate.

| Azione | Risposta | Descrizione |
| --- | --- | --- |
| `compare_stations` | Obbligatoria (`stations`, `ranking`) | Confronta le stazioni caricate e restituisce una classifica con `subentry_id` e l’unità di prezzo `unit`. Usa `target:` (incluso `exclude` su HA 2026.11+) per limitare il confronto per entità, dispositivo, area, piano o etichetta. Supporta `fuel_type`, `service_mode` (`any`/`self`/`served`), `exclude_stale`, `only_open`, `quantity` (litri o chilogrammi a seconda del carburante, per calcolare `estimated_total_eur` e `savings_eur`, confrontando solo prezzi con la stessa unità), `sort_by` (`price`/`distance`) e origine (selettore mappa `location` o `zone`). `sort_by: distance` richiede `location` o `zone`. |
| `refresh_prices` | Opzionale (`refreshed_station_ids`, `refreshed_count`) | Aggiorna tutte le stazioni attive, oppure solo quelle selezionate con `target:` (incluso `exclude`) o `data.station_ids`. Segnala errore se non riesce a recuperare dati aggiornati. |
| `search_registry` | Obbligatoria (`results`, `result_count`, `registry_updated`, `registry_is_stale`) | Cerca nella copia locale dell’anagrafica impianti con filtri (`municipality`, `province`, `query`, `station_type`) e ricerca facoltativa per vicinanza (selettore mappa `location` o `zone`, con `radius_km`), fino a `limit` (1–50), indicando le stazioni già configurate. Se ometti `radius_km`, la ricerca usa il valore di `location.radius` (in metri) se presente e valido, altrimenti 5 km. I risultati per vicinanza includono `distance_km`. |
| `force_csv_update` | Nessuna | Solo amministratori. Scarica subito l’anagrafica impianti ufficiale del MIMIT e aggiorna tutte le stazioni caricate. |
| `clear_cache` | Nessuna | Solo amministratori. Svuota la cache dell’anagrafica impianti, scarica una copia nuova e aggiorna tutte le stazioni caricate. |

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
# Cerca nell’anagrafica impianti locale entro 5 km da Casa
action: osservaprezzi_carburanti.search_registry
data:
  zone: zone.home
  radius_km: 5
  query: Eni
  limit: 10
response_variable: registry_results
```

</details>

---

## Eventi e blueprint per automazioni

### Evento cambio prezzo

Quando il prezzo di un carburante monitorato cambia durante un aggiornamento, l’integrazione emette `osservaprezzi_carburanti_price_changed` con:

`station_id`, `subentry_id`, `station_name`, `fuel`, `fuel_key`, `fuel_name`, `service_mode` (`self` o `served`), `old_price`, `new_price`, `delta`, `unit` (`€/L` o `€/kg`) e `direction` (`up` o `down`).

L’evento sul bus e l’entità **Variazione prezzo** della stazione rispettano i filtri effettivi `tracked_fuels` e `tracked_service_modes`. L’entità espone gli attributi pubblici della stazione, del carburante (`fuel_key`), della modalità di servizio e dei prezzi. Usala per avviare automazioni con `price_up` o `price_down`.

### Trigger e condizioni del dispositivo

Ogni dispositivo stazione espone anche automazioni native di dispositivo in Home Assistant:

- **Trigger**: **Il prezzo del carburante cambia** (`price_changed`), **Il prezzo del carburante diminuisce** (`price_decreased`) e **Il prezzo del carburante aumenta** (`price_increased`), con il payload dell’evento disponibile in `trigger.event.data`.
- **Condizioni**: **Il distributore è aperto** (`is_open`) e **Il distributore è chiuso** (`is_closed`), valutate sugli orari locali della stazione (restituiscono falso se la stazione non è caricata o non ha orari validi).

### Blueprint

In [`blueprints/automation/osservaprezzi_carburanti/`](./blueprints/automation/osservaprezzi_carburanti/) trovi quattro blueprint pronti all'uso:

- **`station_price_change_alert.yaml`** — notifica quando l’entità **Variazione prezzo** (`event.*`) di una stazione segnala un calo o un aumento, con filtri per carburante, modalità di servizio, prezzo obiettivo e variazione minima.
- **`fuel_price_drop_alert.yaml`** — notifica quando un prezzo scende sotto una soglia o di una variazione minima tramite `osservaprezzi_carburanti_price_changed`. Puoi filtrare per ID stazione, carburante e modalità di servizio.
- **`cheapest_station_digest.yaml`** — invia una classifica programmata tramite `osservaprezzi_carburanti.compare_stations`. Usa `target_stations` per limitare il confronto alle stazioni selezionate e `quantity` (litri o kg) per stimare costo e risparmio. Imposta il numero massimo di risultati e ordina per prezzo o distanza da una zona o posizione sulla mappa.
- **`market_summary_price_alert.yaml`** — invia una notifica quando il valore di un sensore del riepilogo di mercato selezionato scende sotto una soglia.

Copia i file in `<config>/blueprints/automation/osservaprezzi_carburanti/` nella tua configurazione di Home Assistant, crea le automazioni dai blueprint e usa `{{ message }}` nell'azione di notifica.

---

## Esempi di dashboard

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
  {%- for sensor in expand('sensor.station_one_diesel_self', 'sensor.station_two_diesel_self') -%}
    {%- if is_number(sensor.state) and sensor.state | float > 0 and sensor.attributes.get('price_is_stale') is not true -%}
      {%- set station = sensor.attributes.get('station_name') or sensor.name -%}
      {%- set ns.rows = ns.rows + [(sensor.state | float, station | replace('|', '&#124;'))] -%}
    {%- endif -%}
  {%- endfor -%}
  {%- if ns.rows -%}
  | Posizione | Stazione | Gasolio (€/L) |
  | ---: | --- | ---: |
  {%- for price, station in ns.rows | sort %}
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
    name: Prezzo obsoleto
```

</details>

<details>
<summary>Battery State Card (classifica dei prezzi)</summary>

Con la custom card [Battery State Card](https://github.com/maxwroc/battery-state-card):

```yaml
grid_options:
  columns: full
  rows: auto
type: custom:battery-state-card
title: Gasolio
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

- **Scaricare la diagnostica** — apri il dispositivo dell’Hub o di una singola stazione per scaricarne la diagnostica. Il file include le opzioni pertinenti, lo stato degli aggiornamenti e lo stato dell’anagrafica impianti condivisa. ID delle stazioni, nomi, indirizzi e coordinate vengono oscurati o esclusi.
- **I prezzi risultano obsoleti** — controlla la frequenza di aggiornamento, la soglia di obsolescenza e le eventuali impostazioni specifiche della stazione. Premi **Aggiorna prezzi** sulla stazione o **Aggiorna tutti i prezzi** sull’Hub, oppure esegui `osservaprezzi_carburanti.refresh_prices`.
- **La ricerca nell’anagrafica impianti non trova nulla** — premi **Aggiorna anagrafica impianti** sull’Hub, oppure esegui `osservaprezzi_carburanti.force_csv_update` o `clear_cache`, poi riprova.
- **Stazione non trovata (404)** — apri **Impostazioni → Sistema → Riparazioni**. Nella riparazione `station_not_found`, cerca una stazione sostitutiva nell’anagrafica impianti locale, inserisci l’ID della nuova stazione o rimuovi la sottovoce.

---

## Aggiornamento dei dati

- **Dati delle stazioni** — Home Assistant interroga il servizio in base alla pianificazione cron effettiva. Usa il pulsante di aggiornamento della stazione o dell’Hub per aggiornare subito i dati. Al ricaricamento, l’integrazione salta la richiesta iniziale per una stazione se la cache ripristinata è stata aggiornata negli ultimi 15 minuti.
- **Anagrafica impianti** — l’integrazione verifica l’anagrafica impianti del MIMIT ogni 24 ore usando `ETag` e `Last-Modified` quando disponibili. Rimuove l’anagrafica impianti dalla memoria dopo cinque minuti di inattività e conserva la cache su disco per le ricerche successive.

<details>
<summary>Architettura dell’integrazione</summary>

```mermaid
flowchart TD
    hub[Hub] --> subentries[Sottovoci delle stazioni]
    subentries --> coordinators[Un coordinatore per stazione]
    coordinators --> registry["Anagrafica impianti condivisa (CSV)"]
    coordinators --> limiter[Limitatore di richieste condiviso]
    limiter --> api[API Osservaprezzi]
```

</details>

## Limitazioni note

- La copertura è limitata alle stazioni italiane presenti nell’anagrafica impianti del MIMIT.
- I prezzi sono comunicati dai gestori delle stazioni. Usa la soglia di obsolescenza per individuare le comunicazioni meno recenti.
- Orari, servizi e recapiti possono mancare per alcune stazioni.
- Le richieste al servizio per i dati delle stazioni sono distanziate di almeno due secondi per rispettare i suoi limiti.

## Domande frequenti

**Come trovo l’ID di una stazione?** Apri la scheda della stazione su [Osservaprezzi](https://carburanti.mise.gov.it/ospzSearch/zona) e copia il numero dopo `/dettaglio/` nell’indirizzo.

**Perché la ricerca non trova una stazione?** Allarga il raggio o rimuovi i filtri. Se la stazione è sul sito ufficiale, aggiorna l’anagrafica impianti dall’Hub o prova a usare l’ID.

**Posso confrontare solo alcune stazioni?** Sì. Selezionale nel campo `target` dell’azione [`compare_stations`](#azioni-servizi).

**Perché il prezzo non cambia dopo un aggiornamento?** L’integrazione legge i prezzi comunicati dai gestori. Se manca un prezzo più recente, resta quello comunicato l’ultima volta. L’attributo `last_update` indica a quando risale.

**Il riepilogo di mercato esclude i prezzi obsoleti?** Li include per impostazione predefinita. Puoi escluderli nelle opzioni dell’Hub.

**Perché il metano è in €/kg?** Anche GNL, CNG e LNG sono al chilogrammo. Per correggere l’unità delle statistiche esistenti senza convertire i valori, segui la [guida alla migrazione](./docs/migration-v3.md#conservare-le-statistiche-dei-prezzi-del-gas).

**Cosa succede alle stazioni quando aggiorno alla v3?** Passano automaticamente sotto un unico Hub. I dispositivi e le entità mantenute conservano gli ID e lo storico delle entità resta disponibile. Vedi la [guida alla migrazione](./docs/migration-v3.md).

**Perché non vedo orari o servizi?** I dati possono mancare alla fonte. Se la stazione li pubblica, puoi abilitare i sensori binari dei servizi dalla pagina del dispositivo.

## Rimozione dell’integrazione

1. Apri **Impostazioni → Dispositivi e servizi → Osservaprezzi Carburanti**. Per rimuovere una sola stazione, scegli **Elimina** dal menu della sottovoce. Per rimuovere tutte le stazioni e l’Hub, scegli **Elimina** dal menu dell’Hub.
2. Home Assistant rimuove automaticamente le cache salvate e le segnalazioni di riparazione delle stazioni interessate.
3. Per disinstallare i file dell’integrazione, apri **Osservaprezzi Carburanti** in Marketplace o in HACS, scegli l’opzione di rimozione e riavvia Home Assistant.

---

## Sviluppo e supporto

- [Come contribuire](./CONTRIBUTING.md) · [Segnalare una vulnerabilità](./SECURITY.md)
- **Documentazione** · [Guida alla migrazione a v3](./docs/migration-v3.md) · [Esempi di dashboard](./docs/dashboards.md)
- **Segnalazioni e suggerimenti**: apri una [issue su GitHub](https://github.com/casungo/osservaprezzi-carburanti-ha/issues/new) indicando versione dell'integrazione, metodo di configurazione usato e allegando il download diagnostico di Home Assistant.

## Licenza

Rilasciato sotto [Licenza MIT](./LICENSE).
