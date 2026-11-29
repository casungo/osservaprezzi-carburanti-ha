# Osservaprezzi Carburanti per Home Assistant

[🇬🇧 Read in English](./README.md)

Integrazione custom per Home Assistant che monitora prezzi, orari e servizi dei distributori italiani dalle fonti ufficiali [Osservaprezzi del MIMIT](https://carburanti.mise.gov.it/).

Questa guida descrive la v3.0 a partire dalla v3.0.0-beta.2. L’integrazione richiede Home Assistant 2026.3 o successivo.

## Anteprima

Prezzi di due stazioni pubbliche mostrati con le schede integrate di Home Assistant:

![Dashboard Home Assistant con i prezzi di benzina e gasolio di due stazioni](docs/images/fuel-dashboard.png)

<details>
<summary>Ricerca e configurazione di più stazioni</summary>

Scegli tra posizione di Casa, coordinate manuali, una zona Home Assistant, ricerca nel registro per comune/area oppure ID della stazione:

![Dialogo di configurazione con i metodi di ricerca delle stazioni](docs/images/setup-methods.png)

Seleziona una o più stazioni dai risultati in un unico flusso di configurazione:

![Risultati della ricerca di stazioni vicine con due stazioni selezionate](docs/images/station-selection.png)

</details>

<sub>Immagini acquisite il 3 ottobre 2026 in un profilo demo isolato usando il centro di Roma per la ricerca. Metadati e prezzi provengono dal MIMIT e sono esempi illustrativi, non quotazioni attuali.</sub>

---

## Funzionalità principali

- **Sensori dei prezzi carburante** — sensori automatici dei prezzi (3 decimali) per ogni carburante e modalità (Self / Servito), con variazione, direzione (`up`/`down`/`unchanged`/`new`), rilevamento prezzi obsoleti e statistiche mobili a 30 giorni (`min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct`, `is_30d_low`).
- **Market Summary** — prezzo più economico e prezzo medio tra le stazioni configurate nell’Hub.
- **5 metodi di ricerca e configurazione** — ricerca locale sull'anagrafica ufficiale MIMIT in cache vicino a Casa, a coordinate manuali, a una zona Home Assistant o per comune/provincia, oltre all'inserimento diretto dell'ID stazione. Puoi selezionare più stazioni e modificare le impostazioni tramite **Configura stazione**.
- **Privacy locale** — coordinate e zone vengono usate solo in memoria in Home Assistant per calcolare le distanze; non vengono mai salvate dall'integrazione né inviate al MIMIT.
- **Aggiornamento e filtri flessibili** — frequenze basate su espressioni cron a 5 campi (nel fuso di Home Assistant), soglia di obsolescenza configurabile (6–168 ore), filtri opzionali su carburanti e modalità Self/Servito, più pulsante **Aggiorna prezzi** per ogni stazione.
- **Orari, servizi e metadati** — sensore binario aperto/chiuso, sensore prossimo cambio orario (con festività nazionali italiane), sensori informativi e posizione GPS, e sensori binari diagnostici per 11 servizi di stazione.
- **Azioni, eventi e blueprint** — confronto con classifica ordinata (incluso costo/risparmio per litri di rifornimento e ordinamento per distanza), aggiornamento mirato, ricerca nel registro locale, evento `osservaprezzi_carburanti_price_changed` e blueprint pronti all'uso.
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
- **Trova stazioni vicino a coordinate** — inserisci latitudine e longitudine manualmente (usate solo in memoria).
- **Trova stazioni vicino a una zona** — seleziona qualsiasi entità `zone.*` di Home Assistant.
- **Cerca nel registro delle stazioni** — filtra per comune, provincia, testo libero e tipologia impianto (senza distinzione tra maiuscole/accenti, 1–100 risultati).
- **Inserisci ID stazione** — inserimento diretto usando l'ID nell'URL `https://carburanti.mise.gov.it/ospzSearch/dettaglio/<ID>`.

Scegli una o più stazioni durante la configurazione dell’Hub. Per aggiungerne una in seguito, apri l’Hub e scegli **Aggiungi stazione**. Usa **Configura stazione** sulla sottovoce per modificare l’ID o le impostazioni della stazione.

### Opzioni dell’Hub e delle stazioni

Apri le opzioni dell’Hub per impostare la frequenza di aggiornamento e la soglia di obsolescenza predefinite. Puoi impostare valori diversi nella sottovoce di ogni stazione.

- **Frequenza di aggiornamento** — inserisci un’espressione cron a 5 campi nel fuso orario di Home Assistant. Il valore predefinito è ogni giorno alle 08:30 (`30 8 * * *`). Ad esempio, `30 7,19 * * *` aggiorna i prezzi alle 07:30 e alle 19:30. [Crontab Guru](https://crontab.guru/)
- **Soglia di obsolescenza** — per impostazione predefinita, i prezzi sono considerati obsoleti dopo 24 ore.
- **Market Summary** — scegli quali carburanti riepilogare tra quelli rilevati nelle stazioni configurate e se escludere i prezzi obsoleti dal riepilogo. L’Hub espone i sensori **Più economico** e **Media** per i carburanti selezionati.
- **Carburanti e modalità tracciati** — nella sottovoce di ogni stazione puoi limitare i sensori di prezzo a determinati carburanti e/o modalità Self e Servito. Lascia vuota la selezione per tracciarli tutti.

### Aggiornamento da v2.x a v3.0

- Home Assistant sposta automaticamente le stazioni esistenti nelle sottovoci dell’Hub. Conserva gli ID e lo storico Recorder delle entità mantenute, oltre agli ID dei dispositivi delle stazioni.
- Sostituisci i riferimenti ai sensori rimossi di nome, ID Osservaprezzi e marchio nelle dashboard, nei template e nelle automazioni. Nome e marchio sono disponibili come attributi dei sensori di prezzo e del sensore Posizione.
- **Prossimo cambio orario** ora ha una data e ora come stato e indica il tipo di cambio in `change_type`. Leggi la data e l’ora dallo stato al posto di `next_change_time`. Per i calcoli, usa lo stato al posto di `minutes_until_change` e l’attributo `last_update` del sensore di prezzo al posto di `price_age_minutes`. Usa `price_is_stale` per sapere se un prezzo è obsoleto.
- Verifica le unità nei template che usano prezzi di Metano, GNL, CNG o LNG. Questi prezzi sono espressi in `€/kg`.
- Usa `target:` di Home Assistant per selezionare dispositivi o entità nelle azioni di aggiornamento e confronto. Nei template che leggono le classifiche, usa `subentry_id` per la sottovoce di Home Assistant e `station_id` per l’ID Osservaprezzi.

---

## Entità create

| Piattaforma | Entità | Dettagli |
| --- | --- | --- |
| **Sensor** | Prezzi carburante (uno per carburante e modalità Self/Servito) | Stato in `€/L` o in `€/kg` per Metano, GNL, CNG e LNG (3 decimali). Attributi: `fuel_type_name`, `is_self_service`, `last_update`, `validity_date`, `previous_price`, `price_changed_at`, `price_delta`, `price_direction`, `price_is_stale`, `min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct`, `is_30d_low`, più metadati stazione. |
| **Sensor** | Market Summary (Più economico e Media per carburante) | Sull’Hub. Stato in `€/L` o in `€/kg` per Metano, GNL, CNG e LNG (3 decimali). Il sensore del prezzo più economico indica anche stazione e modalità di servizio. |
| **Sensor** | Informazioni stazione (`Società`, `Telefono`, `Email`, `Sito Web`, `Posizione`) | Metadati diagnostici. `Posizione` è abilitato di default ed espone le coordinate GPS per le schede mappa. |
| **Sensor** | `Prossimo cambio orario` | Data e ora (`TIMESTAMP` di Home Assistant) della prossima apertura o chiusura, tenendo conto delle festività nazionali italiane. Se non è previsto alcun cambio, la data e l’ora sono assenti. L’attributo `change_type` indica `opens_at`, `closes_at`, `always_open`, `no_schedule` o `no_opening`. |
| **Binary sensor** | `Aperta` | Stato aperto/chiuso corrente con attributi `today_schedule`, `self_service_available` e `served_available`. |
| **Binary sensor** | Servizi stazione (disabilitati di default, diagnostici) | Food & Beverage, Officina, Area Sosta Camper/Tir, Scarico Camper, Area Bambini, Bancomat, Servizi per Disabili, Wi-Fi, Gommista, Autolavaggio, Ricarica Elettrica. |
| **Button** | `Aggiorna prezzi` | Aggiorna manualmente solo quella stazione; utile anche per riprovare dopo errori temporanei. |

---

## Azioni (Servizi)

Tutte le azioni sono registrate globalmente sotto `osservaprezzi_carburanti`. Le operazioni sulla cache CSV condivisa vengono eseguite una sola volta e sincronizzano tutte le stazioni caricate.

| Azione | Risposta | Descrizione |
| --- | --- | --- |
| `compare_stations` | Obbligatoria (`stations`, `ranking`) | Confronta le stazioni caricate e restituisce una classifica con `subentry_id` e l’unità di prezzo `unit`. Usa `target:` per limitare il confronto ai dispositivi o alle entità delle stazioni selezionate. Supporta `fuel_type`, `service_mode` (`any`/`self`/`served`), `exclude_stale`, `only_open`, `liters` (calcola `estimated_total_eur` e `savings_eur`), `sort_by` (`price`/`distance`) e origine (`latitude`/`longitude` o `zone`). |
| `refresh_prices` | Opzionale (`refreshed_station_ids`, `refreshed_count`) | Aggiorna tutte le stazioni attive, oppure solo quelle selezionate con `target:` (`device_id` o `entity_id`) o `data.station_ids`. Segnala errore se non riesce a recuperare dati aggiornati. |
| `search_registry` | Obbligatoria (`results`, `result_count`, `registry_updated`, `registry_is_stale`) | Cerca nel registro locale in cache per area (`municipality`, `province`, `query`, `station_type`) o vicinanza (`latitude`/`longitude` o `zone`, `radius_km`), fino a `limit` (1–50), indicando le stazioni già configurate. I risultati per vicinanza includono `distance_km`. |
| `force_csv_update` | Nessuna | Scarica subito il CSV ufficiale dell'anagrafica MIMIT e aggiorna tutte le stazioni caricate. |
| `clear_cache` | Nessuna | Svuota la cache CSV condivisa, scarica una copia nuova e aggiorna tutte le stazioni caricate. |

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
  liters: 50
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

</details>

---

## Eventi e Blueprint per automazioni

### Evento cambio prezzo

Ogni volta che un prezzo cambia durante un aggiornamento, l'integrazione emette `osservaprezzi_carburanti_price_changed` con:

`station_id`, `station_name`, `fuel`, `fuel_key`, `is_self`, `old_price`, `new_price`, `delta`, `unit` (`€/L` o `€/kg`) e `direction` (`up` / `down`).

### Blueprint

In [`blueprints/automation/osservaprezzi_carburanti/`](./blueprints/automation/osservaprezzi_carburanti/) trovi due blueprint pronti all'uso:

- **`fuel_price_drop_alert.yaml`** — notifica quando un prezzo scende sotto una soglia o di una variazione minima tramite `osservaprezzi_carburanti_price_changed`.
- **`cheapest_station_digest.yaml`** — invia un riepilogo programmato delle stazioni più economiche tramite `osservaprezzi_carburanti.compare_stations`.

Copia i file in `<config>/blueprints/automation/osservaprezzi_carburanti/` nella tua configurazione di Home Assistant, crea le automazioni dai blueprint e usa `{{ message }}` nell'azione di notifica.

---

## Esempi Dashboard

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
content: >-
  | Stazione | Gasolio (€/L) |
  |:--|--:|
  {% set ns = namespace(prices=[]) %}
  {% for price in [states.sensor.station_one_diesel, states.sensor.station_two_diesel] if price is defined and is_number(price.state) %}
  {% set ns.prices = ns.prices + [(price.state | float, price.attributes.station_name)] %}
  {% endfor %}
  {% for price, station in ns.prices | sort %}
  | {{ station }} | {{ price }} |
  {% endfor %}
```

```yaml
type: entities
entities:
  - entity: sensor.station_one_diesel
  - type: attribute
    entity: sensor.station_one_diesel
    attribute: price_direction
    name: Direzione del prezzo
  - type: attribute
    entity: sensor.station_one_diesel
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
    - name: attributes.validity_date
      operator: ">"
      value: 24h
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

Per mostrare tutti i carburanti raggruppati per nome, sostituisci `filter` con un wildcard (`value: "*"`) e aggiungi `group: [{ by: attributes.fuel_type_name }]`.

</details>

---

## Diagnostica e risoluzione dei problemi

- **Diagnostica sicura per la privacy**: il download diagnostico di Home Assistant include opzioni, stato/conteggi del coordinator e stato del registro condiviso; ID stazione, nomi, indirizzi e coordinate sono oscurati o esclusi.
- **I prezzi risultano obsoleti**: verifica l'espressione cron e la soglia di obsolescenza nelle opzioni dell’Hub e verifica eventuali valori specifici della stazione, poi esegui `osservaprezzi_carburanti.refresh_prices` (o premi il pulsante **Aggiorna prezzi** sul dispositivo).
- **La ricerca nel registro non trova nulla**: la copia locale del registro potrebbe essere datata — esegui `osservaprezzi_carburanti.force_csv_update` (o `clear_cache`) e riprova.
- **Stazione non trovata (404)**: apri **Impostazioni → Sistema → Riparazioni** per sostituire l’ID stazione o rimuovere la sottovoce.

---

## Sviluppo e supporto

- **Documentazione (in inglese)**: [Test e verifiche locali](./docs/testing.md) · [Validazione release](./docs/release-validation.md) · [Note API MIMIT](./docs/api-notes.md)
- **Segnalazioni e suggerimenti**: apri una [issue su GitHub](https://github.com/casungo/osservaprezzi-carburanti-ha/issues/new) indicando versione dell'integrazione, metodo di configurazione usato e allegando il download diagnostico di Home Assistant.

## Licenza

Rilasciato sotto [Licenza MIT](./LICENSE).
