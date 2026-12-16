# Dashboard di Osservaprezzi Carburanti

[🇬🇧 Read in English](./dashboards.en.md)

Sostituisci gli ID di esempio con quelli del tuo Hub e dei tuoi distributori in **Impostazioni → Dispositivi e servizi → Osservaprezzi Carburanti**. Per aggiungere una singola scheda, modifica la dashboard, aggiungi una scheda **Manuale** e incolla il relativo blocco YAML.

## Importa un blueprint

Per i pulsanti di importazione e la configurazione delle notifiche, consulta la [sezione Blueprint](../README.it.md#blueprint).

## Vista Sezioni con riepilogo, mappa e classifica

Incolla il blocco nell’**Editor di configurazione grezza** di una nuova dashboard. Per una dashboard esistente, aggiungi la voce sotto `views:`. La mappa usa i sensori **Posizione** dei distributori. Il riepilogo considera il prezzo valido più basso per ogni distributore e carburante, secondo la modalità di servizio configurata nell’Hub.

```yaml
views:
  - title: Carburanti
    path: carburanti
    type: sections
    max_columns: 2
    sections:
      - type: grid
        cards:
          - type: heading
            heading: Riepilogo di mercato
            icon: mdi:fuel
          - type: tile
            entity: sensor.osservaprezzi_carburanti_cheapest_gasolio
            name: Gasolio più economico
          - type: tile
            entity: sensor.osservaprezzi_carburanti_average_gasolio
            name: Media gasolio
          - type: tile
            entity: button.osservaprezzi_carburanti_refresh_all_prices
            name: Aggiorna prezzi
      - type: grid
        cards:
          - type: heading
            heading: Distributori
            icon: mdi:map-marker
          - type: map
            entities:
              - entity: sensor.station_one_location
              - entity: sensor.station_two_location
          - type: markdown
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

## Dettaglio del distributore

I sensori **Aperto** e **Prossima variazione di orario** richiedono orari pubblicati. `price_is_stale` può essere vuoto quando manca una data di aggiornamento valida. La soglia predefinita è di 168 ore (7 giorni).

```yaml
type: entities
title: Distributore
show_header_toggle: false
entities:
  - entity: sensor.station_one_diesel_self
    name: Gasolio self-service
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: min_30d
    name: Minimo a 30 giorni
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: avg_30d
    name: Media a 30 giorni
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: price_is_stale
    name: Prezzo obsoleto
  - entity: binary_sensor.station_one_open
  - type: attribute
    entity: binary_sensor.station_one_open
    attribute: today_schedule
    name: Orari di oggi
  - entity: sensor.station_one_next_schedule_change
  - type: button
    entity: button.station_one_refresh_prices
    action_name: Aggiorna
    tap_action:
      action: perform-action
      perform_action: button.press
      target:
        entity_id: button.station_one_refresh_prices
```

## Storico a 7 giorni e statistiche a 30 giorni

Il grafico della cronologia mostra gli stati registrati da Recorder. Il grafico delle statistiche usa le medie giornaliere dalle statistiche a lungo termine. Usa sensori con la stessa unità nello stesso grafico.

```yaml
type: history-graph
title: Gasolio negli ultimi 7 giorni
hours_to_show: 168
entities:
  - sensor.station_one_diesel_self
  - sensor.osservaprezzi_carburanti_average_gasolio
```

```yaml
type: statistics-graph
title: Gasolio negli ultimi 30 giorni
days_to_show: 30
period: day
chart_type: line
stat_types:
  - mean
entities:
  - sensor.station_one_diesel_self
  - sensor.osservaprezzi_carburanti_average_gasolio
```

## ApexCharts Card

Installa [ApexCharts Card](https://github.com/RomRider/apexcharts-card) per confrontare il prezzo del distributore e la media dell’Hub negli ultimi sette giorni. Imposta la modalità self-service anche nell’Hub se vuoi confrontare prezzi con lo stesso servizio.

```yaml
type: custom:apexcharts-card
graph_span: 7d
header:
  show: true
  title: Distributore e media Hub
series:
  - entity: sensor.station_one_diesel_self
    name: Distributore
    curve: stepline
  - entity: sensor.osservaprezzi_carburanti_average_gasolio
    name: Media Hub
    curve: stepline
```

## Auto-Entities

Installa [Auto-Entities](https://github.com/thomasloven/lovelace-auto-entities) per elencare e ordinare i prezzi validi mentre aggiungi o rimuovi distributori.

```yaml
type: custom:auto-entities
card:
  type: entities
  title: Gasolio self-service
  show_header_toggle: false
filter:
  include:
    - integration: osservaprezzi_carburanti
      domain: sensor
      state: '> 0'
      attributes:
        fuel_type_name: Gasolio
        service_mode: self
        unit_of_measurement: '€/L'
  exclude:
    - attributes:
        price_is_stale: true
sort:
  method: state
  numeric: true
```

## Classifica Markdown dinamica

La scheda usa `integration_entities()` per trovare i sensori del gasolio self-service. Per un altro carburante, modifica il filtro `fuel_type_name` e l’unità sia nel filtro sia nell’intestazione della tabella.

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

## Sensore template alimentato da compare_stations

Aggiungi il blocco a `configuration.yaml`. Se hai già una chiave `template:`, aggiungi la voce alla sua lista. Il sensore si aggiorna all’avvio e ogni 30 minuti. Mostra il prezzo minimo e conserva i primi dieci risultati nell’attributo `ranking`.

```yaml
template:
  - triggers:
      - trigger: homeassistant
        event: start
      - trigger: time_pattern
        minutes: '/30'
    actions:
      - action: osservaprezzi_carburanti.compare_stations
        data:
          fuel_type: Gasolio
          service_mode: self
          exclude_stale: true
          sort_by: price
        response_variable: comparison
      - variables:
          ranking: "{{ comparison.ranking | selectattr('fuel_name', 'eq', 'Gasolio') | list }}"
    sensor:
      - name: Miglior prezzo gasolio self-service
        unique_id: osservaprezzi_best_diesel_self
        unit_of_measurement: '€/L'
        state_class: measurement
        availability: "{{ ranking | count > 0 }}"
        state: "{{ ranking[0].price if ranking else none }}"
        attributes:
          ranking: "{{ ranking[:10] }}"
```

## Scheda condizionale per il minimo a 30 giorni

Aggiungi questa voce alla lista `template:` in `configuration.yaml`. Usa nel blocco successivo l’ID che Home Assistant assegna al sensore binario.

```yaml
template:
  - binary_sensor:
      - name: Gasolio al minimo a 30 giorni
        unique_id: osservaprezzi_station_diesel_30d_low
        state: >-
          {{ has_value('sensor.station_one_diesel_self')
             and state_attr('sensor.station_one_diesel_self', 'is_30d_low') is true }}
```

```yaml
type: conditional
conditions:
  - condition: state
    entity: binary_sensor.gasolio_al_minimo_a_30_giorni
    state: 'on'
card:
  type: tile
  entity: sensor.station_one_diesel_self
  name: 'Occasione: minimo a 30 giorni'
  icon: mdi:tag
```

## Mushroom Template Card

Installa [Mushroom](https://github.com/piitaya/lovelace-mushroom) per visualizzare il nome del distributore con il miglior prezzo.

```yaml
type: custom:mushroom-template-card
entity: sensor.osservaprezzi_carburanti_cheapest_gasolio
icon: mdi:fuel
primary: "{{ state_attr(entity, 'station_name') or 'Nessun distributore' }}"
secondary: >-
  {{ states(entity, with_unit=true) if has_value(entity) else 'Prezzo non disponibile' }}
tap_action:
  action: more-info
```

## Bubble Card

Installa [Bubble Card](https://github.com/Clooos/Bubble-Card) per mostrare il prezzo del distributore in un pulsante che apre i dettagli.

```yaml
type: custom:bubble-card
card_type: button
button_type: state
entity: sensor.station_one_diesel_self
name: Gasolio self-service
icon: mdi:fuel
show_state: true
button_action:
  tap_action:
    action: more-info
```

## Battery State Card

Installa [Battery State Card](https://github.com/maxwroc/battery-state-card). L’esempio elenca il gasolio e il Blue Diesel, esclude i prezzi obsoleti e apre il dispositivo al tocco. Per il GPL, usa `GPL` come unico valore di `fuel_type_name`, mantieni `€/L` e adatta le soglie colore ai prezzi del GPL.

```yaml
type: custom:battery-state-card
title: Gasolio
unit: '€/L'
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
    - name: state
      value: unavailable
    - name: state
      value: unknown
sort:
  - by: state
    desc: false
collapse: 6
colors:
  steps:
    - value: 1.6
      color: '#00ff00'
    - value: 2
      color: '#ffff00'
    - value: 2.4
      color: '#ff0000'
  gradient: true
tap_action:
  action: navigate
  navigation_path: /config/devices/device/{entity.device_id}
```

### Metano in €/kg

```yaml
type: custom:battery-state-card
title: Metano
unit: '€/kg'
secondary_info: "{attributes.station_brand} - {attributes.station_address}"
icon: mdi:fuel
filter:
  include:
    - and:
        - name: attributes.fuel_type_name
          value: Metano
        - name: entity.platform
          value: osservaprezzi_carburanti
  exclude:
    - and:
        - name: state
          operator: exists
        - name: attributes.price_is_stale
          value: true
    - name: state
      value: unavailable
    - name: state
      value: unknown
sort:
  - by: state
    desc: false
collapse: 6
colors:
  steps:
    - value: 1.2
      color: '#00ff00'
    - value: 1.5
      color: '#ffff00'
    - value: 1.8
      color: '#ff0000'
  gradient: true
tap_action:
  action: navigate
  navigation_path: /config/devices/device/{entity.device_id}
```
