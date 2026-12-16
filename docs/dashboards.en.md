# Osservaprezzi Carburanti dashboards

[🇮🇹 Leggi in Italiano](./dashboards.md)

Replace the sample entity IDs with those for your Hub and stations in **Settings → Devices & services → Osservaprezzi Carburanti**. To add an individual card, edit the dashboard, add a **Manual** card, and paste its YAML block.

## Import a blueprint

See the [Blueprints section](../README.en.md#blueprints) for import buttons and notification setup.

## Sections view with summary, map, and ranking

Paste this block into a new dashboard’s **Raw configuration editor**. For an existing dashboard, append the view under `views:`. The map uses the stations’ **Location** sensors. The summary uses each station’s lowest eligible price for the fuel and service mode configured in the Hub.

```yaml
views:
  - title: Fuel prices
    path: carburanti
    type: sections
    max_columns: 2
    sections:
      - type: grid
        cards:
          - type: heading
            heading: Market Summary
            icon: mdi:fuel
          - type: tile
            entity: sensor.osservaprezzi_carburanti_cheapest_gasolio
            name: Cheapest diesel
          - type: tile
            entity: sensor.osservaprezzi_carburanti_average_gasolio
            name: Average diesel
          - type: tile
            entity: button.osservaprezzi_carburanti_refresh_all_prices
            name: Refresh prices
      - type: grid
        cards:
          - type: heading
            heading: Stations
            icon: mdi:map-marker
          - type: map
            entities:
              - entity: sensor.station_one_location
              - entity: sensor.station_two_location
          - type: markdown
            title: Cheapest self-service diesel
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
              | Rank | Station | Diesel (€/L) |
              | ---: | --- | ---: |
              {%- for price, station in ns.rows %}
              | {{ loop.index }} | {{ station }} | {{ '%.3f' | format(price) }} |
              {%- endfor %}
              {%- else -%}
              No prices to compare.
              {%- endif %}
```

## Station detail

The **Open** and **Next Schedule Change** entities require published opening hours. `price_is_stale` can be empty when the update time is unknown. The default threshold is 168 hours (7 days).

```yaml
type: entities
title: Station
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
    attribute: price_is_stale
    name: Stale price
  - entity: binary_sensor.station_one_open
  - type: attribute
    entity: binary_sensor.station_one_open
    attribute: today_schedule
    name: Today’s opening hours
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

## 7-day history and 30-day statistics

The history graph shows states saved by Recorder. The statistics graph uses daily means from long-term statistics. Use sensors with the same unit on a shared graph.

```yaml
type: history-graph
title: Diesel over the last 7 days
hours_to_show: 168
entities:
  - sensor.station_one_diesel_self
  - sensor.osservaprezzi_carburanti_average_gasolio
```

```yaml
type: statistics-graph
title: Diesel over the last 30 days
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

Install [ApexCharts Card](https://github.com/RomRider/apexcharts-card) to compare a station’s price with the Hub average over seven days. Set the Hub to self-service if you want both series to use the same service mode.

```yaml
type: custom:apexcharts-card
graph_span: 7d
header:
  show: true
  title: Station and Hub average
series:
  - entity: sensor.station_one_diesel_self
    name: Station
    curve: stepline
  - entity: sensor.osservaprezzi_carburanti_average_gasolio
    name: Hub average
    curve: stepline
```

## Auto-Entities

Install [Auto-Entities](https://github.com/thomasloven/lovelace-auto-entities) to list and sort eligible prices as stations are added or removed.

```yaml
type: custom:auto-entities
card:
  type: entities
  title: Self-service diesel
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

## Dynamic Markdown ranking

The card uses `integration_entities()` to find self-service diesel sensors. For another fuel, change the `fuel_type_name` filter and the unit in both the filter and the table heading.

```yaml
type: markdown
title: Cheapest self-service diesel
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
  | Rank | Station | Diesel (€/L) |
  | ---: | --- | ---: |
  {%- for price, station in ns.rows %}
  | {{ loop.index }} | {{ station }} | {{ '%.3f' | format(price) }} |
  {%- endfor %}
  {%- else -%}
  No prices to compare.
  {%- endif %}
```

## Trigger-based template sensor fed by compare_stations

Add this block to `configuration.yaml`. If it already has a `template:` key, append the entry to that list. The sensor updates at startup and every 30 minutes. It displays the lowest price and stores the first ten rows in the `ranking` attribute.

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
      - name: Best self-service diesel price
        unique_id: osservaprezzi_best_diesel_self
        unit_of_measurement: '€/L'
        state_class: measurement
        availability: "{{ ranking | count > 0 }}"
        state: "{{ ranking[0].price if ranking else none }}"
        attributes:
          ranking: "{{ ranking[:10] }}"
```

## Conditional card for a 30-day low

Add this entry to the `template:` list in `configuration.yaml`. Use the entity ID Home Assistant assigns to the binary sensor in the next block.

```yaml
template:
  - binary_sensor:
      - name: Diesel at a 30-day low
        unique_id: osservaprezzi_station_diesel_30d_low
        state: >-
          {{ has_value('sensor.station_one_diesel_self')
             and state_attr('sensor.station_one_diesel_self', 'is_30d_low') is true }}
```

```yaml
type: conditional
conditions:
  - condition: state
    entity: binary_sensor.diesel_at_a_30_day_low
    state: 'on'
card:
  type: tile
  entity: sensor.station_one_diesel_self
  name: 'Deal: 30-day low'
  icon: mdi:tag
```

## Mushroom Template Card

Install [Mushroom](https://github.com/piitaya/lovelace-mushroom) to display the name of the cheapest station.

```yaml
type: custom:mushroom-template-card
entity: sensor.osservaprezzi_carburanti_cheapest_gasolio
icon: mdi:fuel
primary: "{{ state_attr(entity, 'station_name') or 'No station' }}"
secondary: >-
  {{ states(entity, with_unit=true) if has_value(entity) else 'Price unavailable' }}
tap_action:
  action: more-info
```

## Bubble Card

Install [Bubble Card](https://github.com/Clooos/Bubble-Card) to display a station’s price on a button that opens its details.

```yaml
type: custom:bubble-card
card_type: button
button_type: state
entity: sensor.station_one_diesel_self
name: Self-service diesel
icon: mdi:fuel
show_state: true
button_action:
  tap_action:
    action: more-info
```

## Battery State Card

Install [Battery State Card](https://github.com/maxwroc/battery-state-card). This example lists diesel and Blue Diesel prices, skips stale prices, and opens the device on tap. For LPG, use `GPL` as the sole `fuel_type_name` value, keep `€/L`, and adjust the color thresholds to LPG prices.

```yaml
type: custom:battery-state-card
title: Diesel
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

### CNG in €/kg

```yaml
type: custom:battery-state-card
title: CNG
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
