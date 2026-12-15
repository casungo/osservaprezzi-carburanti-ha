# Dashboard examples for v3.0

[🇮🇹 Leggi in Italiano](./dashboards.md)

In dashboard edit mode, add a **Manual** card and paste one YAML block at a time. Replace the sample entity IDs with those from the Hub or station device in **Settings → Devices & services → Osservaprezzi Carburanti**.

## Hub Market Summary

The **Cheapest** and **Average** tiles show diesel prices across monitored stations. Each station contributes its lowest eligible price for that fuel and the selected service mode. **Exclude stale prices** is off by default in the Hub options.

```yaml
type: vertical-stack
cards:
  - type: tile
    entity: sensor.osservaprezzi_carburanti_cheapest_gasolio
    name: Cheapest diesel
  - type: tile
    entity: sensor.osservaprezzi_carburanti_average_gasolio
    name: Average diesel
  - type: entities
    show_header_toggle: false
    entities:
      - type: attribute
        entity: sensor.osservaprezzi_carburanti_cheapest_gasolio
        attribute: station_name
        name: Cheapest station
      - type: button
        entity: button.osservaprezzi_carburanti_refresh_all_prices
        action_name: Refresh
        tap_action:
          action: perform-action
          perform_action: button.press
          target:
            entity_id: button.osservaprezzi_carburanti_refresh_all_prices
```

## Station detail

This example uses one station's self-service diesel sensor. Change the fuel sensor ID in the price and attribute rows together. Use the **Open** and **Next schedule change** entities if the station publishes opening hours. The next change is a timestamp and can be empty when no transition is scheduled.

```yaml
type: entities
title: Station one
show_header_toggle: false
entities:
  - entity: sensor.station_one_diesel_self
    name: Self-service diesel
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: min_30d
    name: 30-day minimum
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: avg_30d
    name: 30-day average
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: is_30d_low
    name: At the 30-day low
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: price_direction
    name: Price direction
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: price_is_stale
    name: Price is stale
  - entity: binary_sensor.station_one_open
  - type: attribute
    entity: binary_sensor.station_one_open
    attribute: today_schedule
    name: Today's opening hours
  - entity: sensor.station_one_next_schedule_change
  - type: button
    entity: button.station_one_refresh_prices
    action_name: Refresh
    tap_action:
      action: perform-action
      perform_action: button.press
      target:
        entity_id: button.station_one_refresh_prices
```

`price_is_stale` is a boolean when a valid `last_update` is available. It can be empty when the update time is unknown. The default threshold is 168 hours (7 days).

## Map and cheapest diesel ranking

Use **Location** sensors on the Map card. Stations appear when their sensors have `latitude` and `longitude` attributes.

```yaml
type: map
entities:
  - entity: sensor.station_one_location
  - entity: sensor.station_two_location
```

Add a Markdown card alongside the map. This ranking uses one self-service diesel price sensor per station. It skips unavailable states and prices marked stale. For another fuel, choose matching sensors and update the column unit.

```yaml
type: markdown
title: Cheapest self-service diesel
content: |-
  {%- set ns = namespace(rows=[]) -%}
  {%- for sensor in expand('sensor.station_one_diesel_self', 'sensor.station_two_diesel_self') -%}
    {%- if is_number(sensor.state) and sensor.state | float > 0 and sensor.attributes.get('price_is_stale') is not true -%}
      {%- set station = sensor.attributes.get('station_name') or sensor.name -%}
      {%- set ns.rows = ns.rows + [(sensor.state | float, station | replace('|', '&#124;'))] -%}
    {%- endif -%}
  {%- endfor -%}
  {%- if ns.rows -%}
  | Rank | Station | Diesel (€/L) |
  | ---: | --- | ---: |
  {%- for price, station in ns.rows | sort %}
  | {{ loop.index }} | {{ station }} | {{ '%.3f' | format(price) }} |
  {%- endfor %}
  {%- else -%}
  No prices to compare.
  {%- endif %}
```

## Battery State Card

Install [Battery State Card](https://github.com/maxwroc/battery-state-card) to use this custom card. It discovers Gasolio and Blue Diesel sensors from the integration, hides prices with `price_is_stale: true`, and sorts by price.

The exclusion checks `state` so the card can show the price again when it becomes fresh. [Battery State Card filter implementation](https://github.com/maxwroc/battery-state-card/blob/v4.3.0/src/filter.ts#L111-L140)

```yaml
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
