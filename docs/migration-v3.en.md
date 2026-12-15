# Upgrade to v3.0

[🇮🇹 Leggi in Italiano](./migration-v3.md)

## Upgrade an existing installation

1. Check that you run Home Assistant 2026.3 or newer and take a backup.
2. Update Osservaprezzi Carburanti in Marketplace or HACS and restart Home Assistant. Leave the existing integration configured so Home Assistant can migrate it.
3. Open **Settings → Devices & services → Osservaprezzi Carburanti**. Your stations now appear as subentries under one Hub. Use **Configure station** to review station-specific settings.

The migration preserves station device IDs, retained entity IDs and their Recorder history. Market Summary sensors move to the Hub device and keep their entity IDs. Station schedules, staleness thresholds and tracking filters that differ from the v3 defaults become station overrides.

You can also upgrade directly from v1 if the existing entry has a valid station ID. A valid legacy update time becomes a daily schedule when no cron expression is already set.

## Keep gas price statistics

Metano, GNL, CNG and LNG sensors now use `€/kg`. Home Assistant can flag the switch from `€/L` in **Settings → System → Repairs** for sensors with stored long-term statistics.

1. Open **Developer tools → Statistics** and select **Fix issue** for the affected sensor.
2. Choose the first option, **Update the unit of the historic statistic values without converting**.
3. Repeat for each affected sensor and check that your charts, thresholds and refuel calculations use kilograms.

The original prices were already per kilogram. Updating the unit label keeps their numeric values and long-term statistics intact.

## Update dashboards and automations

| What to check | Before v3 | In v3 |
| --- | --- | --- |
| Station name, ID and brand sensors | Separate diagnostic sensors | Use `station_name` and `station_brand` on fuel price or Location sensors. Find the Osservaprezzi ID in the station device's serial number. |
| Retired v1 sensors | Address, opening hours, services, open/closed and individual service sensors | Use `station_address` on fuel price or Location sensors, the **Open** binary sensor with `today_schedule`, and the individual service binary sensors. Enable the service sensors you need. |
| Next schedule change | Formatted text state, `next_change_time` and `minutes_until_change` | Read the timestamp from the sensor state and the transition type from `change_type`. Compute time remaining from the timestamp when it is available. |
| Price age and service metadata | `price_age_minutes`, `service_id`, `service_name`, `service_icon` | Read `price_is_stale` or calculate age from `last_update`. Use the service binary sensor's name, icon and state. |
| Service mode | Fuel attribute `is_self_service`, comparison and event field `is_self`, comparison input `servito` | Use `service_mode: self` or `service_mode: served`. Comparison input also accepts `any`. |
| `compare_stations` refill estimate | `data.liters` | Use `data.quantity` in liters or kilograms according to the fuel's `unit`. |
| `compare_stations` and `search_registry` origin | `data.latitude` and `data.longitude`, or `data.zone` | Put coordinates under `data.location` or keep using `data.zone`. Distance sorting in `compare_stations` requires one of these origins. |
| Station selection | Refresh could take device or entity IDs in `data`. Comparison covered all loaded stations. | Use `target:` in either action to select entities, devices, areas, floors or labels. Refresh also accepts Osservaprezzi IDs in `data.station_ids`. |
| IDs in action responses | Comparison keyed `stations` by config entry ID and reported `entry_id` in `ranking`. The type of `station_id` varied by payload. | Comparison keys `stations` by subentry ID and reports `subentry_id` in `ranking`. Treat `station_id` as a string in action responses, events and Market Summary attributes. Quote IDs such as `"37021"` in YAML filters. |
| Price-change events | `osservaprezzi_carburanti_price_changed` with `is_self` | Keep the event name and use `service_mode`. The payload adds `subentry_id`, `fuel_name` and `unit` and respects station tracking filters. You can also use the station's **Price change** entity (`price_up` or `price_down`) or its device triggers. |
| Automation blueprints | Cheapest station digest used `liters`. Fuel price drop alert read `is_self`. | Update both [blueprint files](../blueprints/automation/osservaprezzi_carburanti/). In existing digest automations, change the `liters` input to `quantity` and review station and distance settings. Set the alert's station ID if you want to monitor one station. The **Station price change alert** and **Market Summary alert** blueprints are also available. |

Use the [action examples in the README](../README.en.md#actions-services) to update calls and the [dashboard examples](./dashboards.en.md) to replace retired entities. User calls to `force_csv_update` and `clear_cache` require Home Assistant administrator privileges.

The default staleness threshold is 168 hours (7 days). Market Summary includes stale prices by default. Turn on **Exclude stale prices** in the Hub options to filter them from the summary.
