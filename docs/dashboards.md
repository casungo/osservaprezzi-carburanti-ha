# Esempi di dashboard per la v3.0

[🇬🇧 Read in English](./dashboards.en.md)

In modalità di modifica della dashboard, aggiungi una scheda **Manuale** e incolla un blocco YAML alla volta. Sostituisci gli ID entità di esempio con quelli dell’Hub o del dispositivo della stazione in **Impostazioni → Dispositivi e servizi → Osservaprezzi Carburanti**.

## Riepilogo di mercato dell’Hub

Le schede **Miglior prezzo** e **Media** mostrano i prezzi del gasolio tra le stazioni monitorate. Per ogni stazione viene considerato il prezzo più basso per quel carburante e per la modalità di servizio selezionata. L’opzione **Escludi i prezzi obsoleti dal riepilogo di mercato** è disattivata per impostazione predefinita.

```yaml
type: vertical-stack
cards:
  - type: tile
    entity: sensor.osservaprezzi_carburanti_cheapest_gasolio
    name: Miglior prezzo gasolio
  - type: tile
    entity: sensor.osservaprezzi_carburanti_average_gasolio
    name: Media gasolio
  - type: entities
    show_header_toggle: false
    entities:
      - type: attribute
        entity: sensor.osservaprezzi_carburanti_cheapest_gasolio
        attribute: station_name
        name: Stazione con il prezzo più basso
      - type: button
        entity: button.osservaprezzi_carburanti_refresh_all_prices
        action_name: Aggiorna
        tap_action:
          action: perform-action
          perform_action: button.press
          target:
            entity_id: button.osservaprezzi_carburanti_refresh_all_prices
```

## Dettaglio di una stazione

Questo esempio usa il sensore del gasolio self-service di una stazione. Sostituisci l’ID del sensore sia nella riga del prezzo sia in quelle degli attributi. Se la stazione pubblica gli orari, usa le entità **Aperta** e **Prossimo cambio orario**. Quest’ultima contiene la data e l’ora del prossimo cambio e può essere vuota se non ne è previsto uno.

```yaml
type: entities
title: Stazione 1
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
    attribute: is_30d_low
    name: Al minimo degli ultimi 30 giorni
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: price_direction
    name: Andamento del prezzo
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

`price_is_stale` vale vero o falso quando `last_update` contiene una data valida. Può essere vuoto quando la data dell’aggiornamento è sconosciuta. La soglia predefinita è di 168 ore (7 giorni).

## Mappa e classifica dei prezzi del gasolio

Aggiungi i sensori **Posizione** alla scheda Mappa. Le stazioni compaiono quando i sensori hanno gli attributi `latitude` e `longitude`.

```yaml
type: map
entities:
  - entity: sensor.station_one_location
  - entity: sensor.station_two_location
```

Aggiungi una scheda Markdown accanto alla mappa. La classifica usa un sensore di prezzo del gasolio self-service per stazione e salta i sensori indisponibili e i prezzi obsoleti. Per un altro carburante, scegli i sensori corrispondenti e aggiorna l’unità della colonna.

```yaml
type: markdown
title: Gasolio self-service al prezzo più basso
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

## Battery State Card

Installa [Battery State Card](https://github.com/maxwroc/battery-state-card) per usare questa scheda personalizzata. Rileva i sensori Gasolio e Blue Diesel dell’integrazione, nasconde i prezzi con `price_is_stale: true` e li ordina per prezzo.

Il filtro di esclusione verifica `state` per mostrare di nuovo il prezzo dopo un aggiornamento. [Implementazione del filtro di Battery State Card](https://github.com/maxwroc/battery-state-card/blob/v4.3.0/src/filter.ts#L111-L140)

```yaml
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
