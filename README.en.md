# Osservaprezzi Carburanti for Home Assistant

[🇮🇹 Leggi in Italiano](./README.md)

<picture>
  <source media="(prefers-color-scheme: light)" srcset="custom_components/osservaprezzi_carburanti/brand/logo.png">
  <img src="custom_components/osservaprezzi_carburanti/brand/dark_logo.png" width="360" alt="Osservaprezzi Carburanti">
</picture>

[![Release](https://img.shields.io/github/v/release/casungo/osservaprezzi-carburanti-ha)](https://github.com/casungo/osservaprezzi-carburanti-ha/releases/latest)
[![Requires Home Assistant 2026.3+](https://img.shields.io/badge/Home%20Assistant-2026.3%2B-18BCF2)](./hacs.json)
[![Marketplace / HACS](https://img.shields.io/badge/Marketplace%20%2F%20HACS-Install-1689AA)](#installation)
[![CI checks](https://github.com/casungo/osservaprezzi-carburanti-ha/actions/workflows/main.yml/badge.svg)](https://github.com/casungo/osservaprezzi-carburanti-ha/actions/workflows/main.yml)
[![Quality Scale Platinum](https://img.shields.io/badge/Quality%20Scale-Platinum-595F69)](./custom_components/osservaprezzi_carburanti/quality_scale.yaml)
[![MIT](https://img.shields.io/badge/license-MIT-6B7280)](./LICENSE)

Home Assistant custom integration that tracks Italian fuel station prices, schedules, and services from the official [MIMIT Osservaprezzi](https://carburanti.mise.gov.it/) data sources.

This guide covers v3.1. The integration requires Home Assistant 2026.3 or newer.

## Preview

Home Assistant dashboard with self-service diesel prices, station opening status, and 30-day history.

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/fuel-dashboard-light.png">
  <img src="docs/images/fuel-dashboard.png" alt="Fuel dashboard with market summary, rankings, a map, and 30-day price history">
</picture>

<details>
<summary>Station discovery and selection</summary>

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/setup-methods-light.png">
  <img src="docs/images/setup-methods.png" alt="Five station discovery methods">
</picture>

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/map-picker-light.png">
  <img src="docs/images/map-picker.png" alt="Map selector for the search location and radius">
</picture>

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/station-selection-light.png">
  <img src="docs/images/station-selection.png" alt="Search results with three stations selected">
</picture>

</details>

<details>
<summary>Hub, station device, and options</summary>

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/hub-overview-light.png">
  <img src="docs/images/hub-overview.png" alt="Osservaprezzi Carburanti Hub with its configured stations">
</picture>

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/station-device-light.png">
  <img src="docs/images/station-device.png" alt="Testaccio station device and its entities">
</picture>

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/hub-options-light.png">
  <img src="docs/images/hub-options.png" alt="Hub options for updates and Market Summary">
</picture>

</details>

Screenshots of v3.0.0 on Home Assistant 2026.12.2, in Italian, with demo data set in Rome. [Regenerate the screenshots](docs/capture-readme-screenshots.md).

---

## Features

- **Fuel price sensors** — automatic price sensors (3-decimal precision) for each available fuel and service mode (Self / Servito), with price delta, direction (`up`/`down`/`unchanged`/`new`), staleness tracking, and rolling 30-day stats (`min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct`, `is_30d_low`).
- **Market Summary** — cheapest and average fuel prices across the stations configured on the Hub.
- **5 station setup & discovery methods** — search locally over the cached official MIMIT registry near Home, a point on the map, a Home Assistant zone, or by municipality/province, or enter a station ID directly. Supports multi-station selection and station settings via **Configure station**.
- **Privacy-first local search** — coordinates and zones are used only in memory inside Home Assistant to compute distances; they are never persisted by the integration or sent to MIMIT.
- **Flexible refresh & filtering** — schedules based on 5-field cron expressions (Home Assistant time zone), configurable staleness threshold (6–168 h), optional fuel and service-mode filters, plus a per-station **Refresh prices** button.
- **Schedules, services & metadata** — open/closed binary sensor, next opening/closing change sensor (with Italian national holidays), station info & GPS location sensors, and diagnostic binary sensors for 11 station services.
- **Actions, events & blueprints** — ranked price comparison (with cost/savings for a refuel quantity in liters or kilograms (`quantity`) and distance sorting), targeted refresh, local registry search, `osservaprezzi_carburanti_price_changed` event, and ready-to-use automation blueprints.
- **Resilience & Repairs** — persists the last known payload across restarts and temporary upstream outages, exposes fixable Repairs issues when a station disappears (404), and warns if the shared CSV registry becomes stale.

---

## Installation

### Home Assistant compatibility

| Version | Integration support |
| --- | --- |
| 2026.3+ | Minimum version. Use HACS on versions up to 2026.10. |
| 2026.8+ | Uses the direct Home Assistant Hub device reference to link station devices. |
| 2026.10+ | Setup forms support the new Home Assistant schema library (Probatio). |
| 2026.11+ | Install through Marketplace. Comparison and refresh actions support `target.exclude`. |

### Marketplace (Home Assistant 2026.11 and newer)

1. Open **Settings → Marketplace** and accept the notice if prompted.
2. Search for **Osservaprezzi Carburanti** and select **Install**.
3. Restart Home Assistant if prompted.

Marketplace replaces HACS starting in Home Assistant 2026.11; existing HACS installs migrate automatically. See the [Marketplace documentation](https://www.home-assistant.io/integrations/marketplace/).

### HACS (Home Assistant 2026.10 and older)

1. Install [HACS](https://hacs.xyz/docs/installation/installation/) if needed.
2. Search for **Osservaprezzi Carburanti** in HACS and download it.
3. Restart Home Assistant.

<details>
<summary>Testing pre-releases</summary>

Available pre-releases are listed on the [Releases page](https://github.com/casungo/osservaprezzi-carburanti-ha/releases).

1. Go to **Settings → Devices & services → Marketplace** (HA 2026.11+) or **HACS** (older versions).
2. Open the **Osservaprezzi Carburanti** repository device page.
3. Show disabled entities, enable the **Pre-release** switch, and turn it on.
4. Install the pre-release from the repository page or update entity.

Turn the switch off to return to stable releases for future updates. To revert an installed pre-release, restore a backup created before updating.

</details>

---

## Configuration

Home Assistant has one **Osservaprezzi Carburanti** Hub with one subentry for each monitored station. Each station has its own device and entities.

To set up the Hub, go to **Settings → Devices & services → + Add integration** and search for **Osservaprezzi Carburanti**. You can also use this shortcut.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=osservaprezzi_carburanti)

### Setup methods

- **Find stations near Home** — uses Home Assistant's Home location with a custom radius (0.1–200 km).
- **Find stations near coordinates** — select the location and search radius (up to 200 km) directly on Home Assistant's interactive map (`LocationSelector`). The coordinates are used only in memory.
- **Find stations near a zone** — pick any Home Assistant `zone.*` entity.
- **Search the station registry** — filter by municipality, province, free text, and station type (case- and accent-insensitive, 1–100 results).
- **Enter a station ID** — direct entry using the ID from `https://carburanti.mise.gov.it/ospzSearch/dettaglio/<ID>`.

Select one or more stations when setting up the Hub. To add a station later, open the Hub and choose **Add station**. Use **Configure station** on a subentry to change its station ID or station-specific settings.

### Hub and station options

Set the global refresh schedule, price staleness threshold, and default tracked fuels and service modes in the Hub options. Stations inherit these defaults unless their subentry defines an override.

- **Refresh schedule** — Hub options and **Configure station** offer the same choices. You can refresh daily at 08:30 (the default), twice daily at 07:30 and 19:30, every 6 hours, or on weekdays at 08:00. Both forms show the next run for the current schedule. Choose **Custom** to enter a 5-field cron expression in Home Assistant's time zone. [Crontab Guru](https://crontab.guru/)
- **Price staleness threshold** — mark prices stale after 168 hours (7 days) by default.
- **Tracked fuels and service modes** — limit tracking to selected fuels and/or Self and Servito. An empty filter includes all values for that field.
- **Market Summary** — turn the summary on or off (on by default) and choose the service mode (`any`, `self`, or `served`). Leave the fuel selection empty to automatically include Benzina, Gasolio, GPL, and Metano when they are available at configured stations. You can also select special or custom fuels such as HVO, HVOlution, GNL, and Blue Diesel. **Exclude stale prices** is off by default. The Hub exposes **Cheapest** and **Average** sensors for the included fuels.

### Upgrading from v2.x to v3.0

See the [v3 migration guide](./docs/migration-v3.en.md) for the upgrade steps and a checklist for existing dashboards and automations.

- Home Assistant automatically moves existing stations into subentries under the Hub. It preserves the entity IDs and Recorder history of retained entities, as well as the station device IDs.
- Version 1 config entries with a valid station ID can also upgrade directly to v3. A valid legacy update time becomes a daily cron schedule if no cron expression is already set.
- Replace references to the removed station name, Osservaprezzi ID and brand sensors in dashboards, templates and automations. Station name and brand are available as attributes on fuel price and Location sensors.
- **Next schedule change** now has a timestamp as its state and reports the kind of change in `change_type`. Read the timestamp from the state in place of `next_change_time`. For time calculations, use the timestamp state in place of `minutes_until_change` and the fuel sensor's `last_update` in place of `price_age_minutes`. Use `price_is_stale` to check whether a price is stale. Remove any references to `service_id`, `service_name`, and `service_icon` on station service binary sensors.
- Metano, GNL, CNG and LNG prices change from `€/L` to `€/kg`. Home Assistant can flag this unit change in **Repairs** when it has historical statistics for an affected sensor. Open **Developer tools → Statistics** and choose the first option, **Update the unit of the historic statistic values without converting**. This corrects the unit label and preserves the recorded values. Check the units in your templates and dashboards.
- Use Home Assistant's `target:` for device or entity selection in refresh and comparison actions. In templates that read comparison rankings, use `subentry_id` for the Home Assistant station subentry and `station_id` for the Osservaprezzi ID.
- In `compare_stations`, replace `liters` with `quantity` (liters or kilograms depending on the fuel) and use `served` in place of `servito` in `service_mode`.
- In `compare_stations` and `search_registry`, replace the top-level `latitude` and `longitude` fields with `location` or `zone`.
- `station_id` is always a string (`str`) in actions, events, and Market Summary attributes.
- Use `service_mode` (`self` or `served`) in place of `is_self_service` on fuel price sensors and in place of `is_self` in the `osservaprezzi_carburanti_price_changed` event and in `compare_stations` results.
- In `compare_stations`, `sort_by: distance` requires `location` or `zone`. If both are omitted, the action raises the `distance_sort_requires_origin` validation error.
- `force_csv_update` and `clear_cache` require Home Assistant administrator privileges when called by a user (automations running in system context continue to work unchanged).

---

## Entities

| Platform | Entities | Notes |
| --- | --- | --- |
| **Sensor** | Fuel prices (one per fuel & Self/Servito mode) | State in `€/L` or `€/kg` for Metano, GNL, CNG and LNG (3 decimals). Attributes: `fuel_type_name`, `service_mode`, `last_update`, `validity_date`, `previous_price`, `price_changed_at`, `price_delta`, `price_direction`, `price_is_stale`, `min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct`, `is_30d_low`, plus station metadata. |
| **Sensor** | Market Summary (Cheapest and Average per fuel) | On the Hub. The state is in `€/L` or `€/kg` for Metano, GNL, CNG and LNG (3 decimals). The cheapest sensor also identifies the station and service mode. |
| **Sensor** | `Station registry last update`, `Monitored stations` | Hub diagnostics showing the latest registry update (`TIMESTAMP`) and the number of monitored stations. |
| **Sensor** | Station info (`Company`, `Phone`, `Email`, `Website`, `Location`) | Diagnostic metadata. `Location` is enabled by default and exposes GPS coordinates for map cards. |
| **Sensor** | `Next schedule change` | Next opening or closing as a Home Assistant timestamp (`TIMESTAMP`), accounting for Italian holidays. This includes October 4 from 2026 onward. If no transition is scheduled, the timestamp has no value. The `change_type` attribute reports `opens_at`, `closes_at`, `always_open`, `no_schedule`, or `no_opening`. |
| **Binary sensor** | `Open` | Current open/closed status with `today_schedule`, the localized `today_schedule_status`, `self_service_available`, and `served_available` attributes. `today_schedule` and `today_schedule_status` refresh automatically at local midnight. |
| **Binary sensor** | Station services (disabled by default, diagnostic) | Food & beverage, Workshop, Camper/truck parking, Camper dump station, Children's area, ATM, Disabled services, Wi-Fi, Tire service, Car wash, EV charging. |
| **Button** | `Refresh prices` | Manually refreshes that station and can retry after transient errors. |
| **Button** | `Refresh all prices`, `Update station registry` | Hub buttons to refresh all monitored station prices or update the shared station registry. |
| **Event** | `Price change` | One `event.*` entity per station, with `price_up` and `price_down` event types. |

Each station device uses its Osservaprezzi station ID as its `serial_number`.

---

## Actions (Services)

All actions are registered globally under `osservaprezzi_carburanti`. Shared CSV operations execute once and synchronize all loaded stations.

| Action | Response | Description |
| --- | --- | --- |
| `compare_stations` | Required (`stations`, `ranking`, `summary`) | Compares loaded stations and returns a ranked list with `subentry_id`, `unit`, coordinates, links, opening state, price delta, 30-day low, and a `summary` block. Supports `target:` (including `exclude` on HA 2026.11+), `station_ids`, `limit` (1–100), `fuel_type`, `fuel_family`, `service_mode`, `brands`, `exclude_brands`, `station_type`, `required_services`, `exclude_stale`, `exclude_suspect`, `only_open`, `open_for_minutes`, `quantity`, `consumption_per_100km`, `round_trip`, `use_vehicle_profile`, origin (`origin_entity`, `location`, or `zone`), and `sort_by` (`price`/`distance`/`net_cost`/`vs_avg_30d`/`freshness`). |
| `refresh_prices` | Optional (`refreshed_station_ids`, `refreshed_count`) | Refreshes all active stations or those selected via `target:` or `station_ids`. With `continue_on_error: true`, also returns `failed_station_ids` and `failed_count`. |
| `search_registry` | Required (`results`, `result_count`, `total_matches`, `truncated`, `registry_updated`, `registry_is_stale`) | Searches the cached local station registry by text, municipality, province, station type, brand, proximity (`origin_entity`, `location`, `zone`, `radius_km`), or route corridor (`origin`, `destination`, `corridor_width_km`), with `exclude_configured` and `limit` (1–50). |
| `preview_station` | Required | Fetches live MIMIT station details for a `station_id` enriched with the local registry record without creating a subentry. |
| `get_price_history` | Required | Returns stored daily prices for selected stations and fuels, with optional `fuel_type` and `service_mode` filters. |
| `force_csv_update` | None | Admin-only. Immediately downloads the official MIMIT station registry CSV and refreshes all loaded stations. |
| `clear_cache` | None | Admin-only. Clears the shared CSV cache, downloads a fresh copy, and refreshes all loaded stations. |
| `clear_station_cache` | None | Admin-only. Clears the stored snapshot and resets price history for the selected loaded `station_ids`. |

See the [Assist and voice guide](./docs/assist.md) (in Italian) for voice automation and script examples.
<details>
<summary>Action YAML examples</summary>

Replace the example entity IDs with your own. Omit `target:` to compare all loaded stations.

```yaml
# Compare self-service diesel prices for a 50 L refuel at selected open stations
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
# Refresh the station that owns this entity
action: osservaprezzi_carburanti.refresh_prices
target:
  entity_id: sensor.station_one_diesel
response_variable: refresh_result
```

```yaml
# Search the local registry within 5 km of Home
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

## Events & Automation Blueprints

### Price-changed event

When a tracked fuel price changes during a refresh, the integration fires `osservaprezzi_carburanti_price_changed` with:

`station_id`, `subentry_id`, `station_name`, `fuel`, `fuel_key`, `fuel_name`, `service_mode` (`self` or `served`), `old_price`, `new_price`, `delta`, `unit` (`€/L` or `€/kg`), and `direction` (`up` or `down`).

The bus event and the station's **Price change** event entity respect the effective `tracked_fuels` and `tracked_service_modes` filters. The entity exposes public station, fuel (`fuel_key`), service mode, and price attributes. Use it to trigger automations on `price_up` or `price_down`.

### Device triggers and conditions

Each station device also exposes native Home Assistant device automations:

- **Triggers**: **Fuel price changes** (`price_changed`), **Fuel price decreases** (`price_decreased`), and **Fuel price increases** (`price_increased`), with the price-change event payload available in `trigger.event.data`.
- **Conditions**: **Station is open** (`is_open`) and **Station is closed** (`is_closed`), evaluated against the station's local opening-hours schedule (returning false if the station is unloaded or has no valid schedule).

### Blueprints

Import the blueprint in your preferred language. You can also copy the files into `<config>/blueprints/automation/osservaprezzi_carburanti/` in your Home Assistant configuration.

| Blueprint | Description | Italiano | English |
| --- | --- | --- | --- |
| Fuel price drop | Filter by station device, station ID, fuel, and service mode. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Ffuel_price_drop_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Ffuel_price_drop_alert.yaml) |
| Station price change | Use a station’s Price Change event with a price threshold or minimum change. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fstation_price_change_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fstation_price_change_alert.yaml) |
| Scheduled price ranking | Sort by price or distance. Enter a quantity for estimated cost and savings. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fcheapest_station_digest.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fcheapest_station_digest.yaml) |
| Market Summary price threshold | Notify when the selected sensor drops below a threshold. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fmarket_summary_price_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fmarket_summary_price_alert.yaml) |
| 30-day low | Notify at a 30-day low, optionally during opening hours. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fthirty_day_low_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fthirty_day_low_alert.yaml) |
| Low fuel refuel assistant | Find an inexpensive open station when the vehicle is low on fuel. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Flow_fuel_refuel_assistant.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Flow_fuel_refuel_assistant.yaml) |
| Cheapest station changed | Notify when the Cheapest sensor reports a different station. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fcheapest_station_changed_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fcheapest_station_changed_alert.yaml) |
| Stale prices | Check the age of selected prices daily. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fstale_prices_alert.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fstale_prices_alert.yaml) |
| Weekly price recap | Compare the lowest price with the market average in a weekly snapshot. | [![Importa Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fweekly_price_recap.yaml) | [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fcasungo%2Fosservaprezzi-carburanti-ha%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fosservaprezzi_carburanti%2Fen%2Fweekly_price_recap.yaml) |

For drop and change alerts, quiet hours can cross midnight. Equal start and end times disable quiet hours. Set the minimum interval in minutes to limit how often each automation sends alerts.

In **Notification action**, use `{{ title }}` and `{{ message }}`. You can customize the text in **Message template** with `{{ default_message }}`, `{{ title }}`, and `{{ maps_url }}`. The Google Maps link requires the station’s **Location** sensor. Rankings and recaps link to the first station.

For the [Companion App](https://companion.home-assistant.io/docs/notifications/notifications-basic/#opening-a-url), replace `notify.mobile_app_mio_telefono` with your phone’s action. Tapping the notification opens Google Maps when available or the default dashboard otherwise.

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

## Dashboard Examples

See the [dashboard examples](./docs/dashboards.en.md) for the Hub overview, station detail, map, and price ranking.

<details>
<summary>Built-in Lovelace cards (Map, Markdown ranking, Entities)</summary>

Replace the example entity IDs with your own. Use the station's `Location` sensor directly on a map card.

```yaml
type: map
entities:
  - entity: sensor.station_location
```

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

```yaml
type: entities
entities:
  - entity: sensor.station_one_diesel_self
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: price_direction
    name: Price direction
  - type: attribute
    entity: sensor.station_one_diesel_self
    attribute: price_is_stale
    name: Price is stale
```

</details>

<details>
<summary>Custom Battery State Card (sorted price list)</summary>

Using [Battery State Card](https://github.com/maxwroc/battery-state-card):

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

The card hides prices that exceed the station's configured staleness threshold.

</details>

---

## Diagnostics & Troubleshooting

- **Download diagnostics** — open the Hub device or an individual station device to download diagnostics for that device. The download includes relevant options, update status, and shared registry health. Station IDs, names, addresses, and coordinates are redacted or omitted.
- **Prices look stale** — check the refresh schedule, staleness threshold and any station overrides. Press **Refresh prices** on the station or **Refresh all prices** on the Hub, or run `osservaprezzi_carburanti.refresh_prices`.
- **Registry search finds nothing** — press **Update station registry** on the Hub, or run `osservaprezzi_carburanti.force_csv_update` or `clear_cache`, then try again.
- **Station not found (404)** — open **Settings → System → Repairs**. In the `station_not_found` repair, search the local registry for a replacement, enter a replacement station ID, or remove the station subentry.

---

## Data updates

- **Station data** — Home Assistant polls live station data on the effective cron schedule. Use the station or Hub refresh button for an immediate update. On reload, the integration skips the initial fetch for a station if its restored cache was updated within the last 15 minutes.
- **Station registry** — the integration checks the shared MIMIT CSV every 24 hours using `ETag` and `Last-Modified` when available. It releases the in-memory registry after five minutes of inactivity and keeps the disk cache for later searches.

<details>
<summary>Integration architecture</summary>

```mermaid
flowchart TD
    hub[Hub] --> subentries[Station subentries]
    subentries --> coordinators[One coordinator per station]
    coordinators --> registry["Shared station registry (CSV)"]
    coordinators --> limiter[Shared rate limiter]
    limiter --> api[Osservaprezzi API]
```

</details>

## Known limitations

- Coverage is limited to Italian stations listed by MIMIT.
- Station operators report their own prices. Use the price staleness threshold to flag older reports.
- Opening hours, services and contact details may be missing for some stations.
- Outbound station requests are spaced by at least two seconds to respect upstream rate limits.

## Frequently asked questions

**How do I find a station ID?** Open the station details on [Osservaprezzi](https://carburanti.mise.gov.it/ospzSearch/zona) and copy the number after `/dettaglio/` in the address.

**Why can't I find a station?** Increase the radius or remove filters. If the station appears on the official site, update the station registry from the Hub or try the station ID.

**Can I compare only some stations?** Yes. Select them in the `target` field of the [`compare_stations`](#actions-services) action.

**Why hasn't a price changed after a refresh?** The integration reads prices reported by station operators. The last reported price stays in place until a newer one is available. See `last_update` for its timestamp.

**Does Market Summary exclude stale prices?** It includes them by default. You can exclude them in the Hub options.

**Why are methane prices in €/kg?** GNL, CNG and LNG are also priced by the kilogram. Follow the [migration guide](./docs/migration-v3.en.md#keep-gas-price-statistics) to correct the unit of existing statistics without converting the values.

**What happens to my stations when I upgrade to v3?** They move to a single Hub automatically. Station devices and retained entities keep their IDs, and entity history stays available. See the [migration guide](./docs/migration-v3.en.md).

**Why can't I see opening hours or services?** Stations may omit this information. Where they report services, you can enable the service binary sensors on the station device page.

## Removing the integration

1. Open **Settings → Devices & services → Osservaprezzi Carburanti**. To remove one station, choose **Delete** from its subentry menu. To remove all stations and the Hub, choose **Delete** from the Hub menu.
2. Home Assistant removes the corresponding persisted station caches and station repair issues automatically.
3. To uninstall the integration files, open **Osservaprezzi Carburanti** in Marketplace or HACS, choose the removal option, and restart Home Assistant.

---

## Development & Support

- [Contributing](./CONTRIBUTING.md) · [Reporting a vulnerability](./SECURITY.md) (in Italian)
- **Docs** · [v3 migration guide](./docs/migration-v3.en.md) · [Dashboard examples](./docs/dashboards.en.md)
- **Issues & requests**: open a [GitHub issue](https://github.com/casungo/osservaprezzi-carburanti-ha/issues/new) including the integration version, setup method, and the Home Assistant diagnostics download.

## License

Released under the [MIT License](./LICENSE).
