# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.1.0-beta.2] - 2026-12-18

Second beta pre-release of the `3.1.0` series, focused on discovery performance, reload memory
cleanup, test coverage, and updated README screenshots ahead of the stable `3.1.0` release.

### Changed

- **Faster nearby & registry search:** `find_nearby_stations` now validates coordinates and
  applies the latitude/longitude bounding box (and corridor latitude bounds) before running text,
  brand, and station-type filters, with an ASCII fast-path in `normalize_search_text` and direct
  slot access on `StationRecord`. Median `nearby_search_ms` drops from `37.6 ms` (`v3.0.0`) to
  `9.7 ms` (`-74.3%`), and `search_service_ms` drops from `54.8 ms` to `10.4 ms` (`-81.0%`).
- **Updated README screenshots:** Regenerated all 14 Italian dark/light screenshots in
  `docs/images/` against the `3.1.0` UI (collapsible options sections, event entity, and new
  diagnostic sensors) with lossless `oxipng` compression (`-25.1%`) and updated
  `scripts/capture_readme_screenshots.py` for the `confirm_stations` step and `--theme light`
  filename suffixes.
- **Expanded test coverage:** Brought every integration module above 92% combined branch coverage
  (97% overall), adding targeted tests for `cron_helper`, `runtime`, `csv_cache`, `repairs`,
  `device_condition`, `device_action`, `config_flow`, `discovery`, and reload cleanup.

### Fixed

- **Immediate memory release on Hub reload/unload:** `CSVStationManager.async_close()` now clears
  all in-memory station caches, snapshots, indices, and listeners; `MarketSummaryState.async_stop()`
  breaks the entity/coordinator reference cycle; and `_async_release_stations()` clears stored
  listener and task references. Reload RSS growth drops by `60.3%` vs `v3.0.0` (`105.0 MiB` →
  `41.7 MiB`) with a `22.4%` lower process peak.

## [3.1.0-beta.1] - 2026-12-16

First beta pre-release of the `3.1.0` series, integrating improvements across product features,
diagnostic entities, setup UX, actions/events/Assist, blueprints & dashboards, reliability,
internal architecture, Italian-first documentation & translations, visual assets, and CI.

### Added

- **Detour-aware comparisons, filters, and new actions:**
  - `compare_stations` supports `brands`/`exclude_brands`, `fuel_family`, `station_type`,
    `required_services`, `exclude_suspect`, `open_for_minutes`, `station_ids`, `limit` (1–100),
    `origin_entity` (zone, person, or device tracker), `consumption_per_100km`, `round_trip`,
    `use_vehicle_profile`, `detour_cost_eur`, `net_total_eur`, `net_savings_eur`, `sort_by`
    (`price`, `distance`, `net_cost`, `vs_avg_30d`, `freshness`), enriched row metadata
    (coordinates, navigation URLs, `is_open`, `price_delta`, `price_direction`, `is_30d_low`,
    `vs_avg_30d_pct`, `self_served_spread_eur`), and a `summary` block.
  - `search_registry` adds `brands`/`exclude_brands`, `origin_entity`, corridor search
    (`origin`, `destination`, `corridor_width_km`), `exclude_configured`, coordinates,
    `google_maps_url`, `osservaprezzi_url`, `total_matches`, and `truncated`.
  - `refresh_prices` adds `continue_on_error` returning `failed_station_ids` and `failed_count`.
  - New actions: `preview_station`, `get_price_history`, and admin-only `clear_station_cache`.
- **New diagnostic entities and richer attributes:**
  - Hub diagnostic sensors (`registry_station_count`, `stale_prices_count`, `last_refresh`) and
    binary sensor (`csv_registry_stale`); per-station `next_refresh` sensor and
    `using_cached_data` binary sensor.
  - Fuel sensors expose `history_days`, `is_30d_high`, `price_delta_pct`, `avg_7d`,
    `vs_avg_7d_pct`, `delta_7d`, `best_weekday_30d`, `price_is_suspect`, and optional
    60-day / 90-day statistics (`min_60d`/`max_60d`/`avg_60d`, `min_90d`/`max_90d`/`avg_90d`).
  - Market Summary supports `only_open`, `station_type`, `areas`, and `labels` filters,
    deterministic tie-breaking (newest update, then station ID), `median_price`, `price_spread`,
    `stale_excluded_count`, `second_cheapest_price`, `savings_vs_average`, and the
    `osservaprezzi_carburanti_cheapest_changed` bus event.
  - Location and opening-hours entities add `distance_from_home_km`, `available_services`,
    `osservaprezzi_url`, `is_holiday_today`, and `weekly_schedule`.
- **Device automations and Assist guide:**
  - New device triggers (`station_opened`, `station_closed`, `reached_30d_low`), device conditions
    (`is_price_stale`, `has_fresh_prices`, `has_service`), and device action (`refresh_prices`).
  - `osservaprezzi_carburanti_price_changed` adds `is_30d_low` and `vs_avg_30d_pct`.
  - Added Italian [Assist and voice guide](./docs/assist.md).
- **Config flow, subentry, and options UX:**
  - Multi-station selection in `StationSubentryFlow`, multi-ID and Osservaprezzi URL paste in the
    station ID step, validated payload reuse on initial setup, optional `custom_name`,
    `reset_to_hub_defaults`, search refinement & confirmation steps, optional `municipality`,
    province dropdown, `person`/`device_tracker` support in zone search, collapsible
    `advanced_filters` and `market_summary` sections, 3-run custom cron preview, 120 h / 336 h
    staleness presets, `mimit_smart` refresh preset (08:45, 13:45, 19:45), configurable
    30/60/90-day history window, vehicle profile defaults, custom `MM-DD` holidays, and nearby
    station lookup in the 404 repair flow.
- **9 Italian-first blueprints, dashboards, translations, and visual assets:**
  - Expanded to 9 Italian blueprints in `blueprints/automation/osservaprezzi_carburanti/` with
    9 English counterparts in `en/`, `source_url`, My HA import badges, quiet hours, cooldown,
    custom `title`, and `maps_url` support.
  - Modern Italian-first [dashboards guide](./docs/dashboards.md) (`docs/dashboards.en.md` in
    English), Italian-first `README.md` (`README.en.md`), `docs/migration-v3.md`
    (`docs/migration-v3.en.md`), `CONTRIBUTING.md`, `SECURITY.md`, Italian GitHub issue templates,
    and German (`de.json`) + French (`fr.json`) UI translations.
  - 14 Italian dark/light Home Assistant screenshots (`docs/images/`), reproducible capture
    script (`scripts/capture_readme_screenshots.py`), lossless PNG optimization, and `1600x512`
    `@2x` brand logos.

### Changed

- **Italian-first default docs and blueprints:** `README.md`, `docs/dashboards.md`,
  `docs/migration-v3.md`, primary blueprints, and GitHub issue templates are now in Italian by
  default, with English equivalents at `README.en.md`, `docs/dashboards.en.md`,
  `docs/migration-v3.en.md`, and `blueprints/automation/osservaprezzi_carburanti/en/`.
  `README.it.md` has been replaced by `README.md`.
- **Gaseous fuel units (`€/kg`):** `GNC` and hydrogen (`H2`, `idrogeno`, `hydrogen`) now use
  `€/kg` alongside `Metano`, `Biometano`, `L-GNC`, `GNL`, `LNG`, and `CNG`.
- **30-day low/high threshold:** `is_30d_low` and `is_30d_high` now return `None` until at least
  2 distinct days of price history are recorded.
- **Custom cron guardrail:** The UI rejects custom cron expressions with consecutive runs less
  than 15 minutes apart.
- **Reliability, performance, and internal architecture:**
  - Deterministic cron stagger and retry jitter, CSV download size cap (50 MiB) and 120 s timeout,
    UTF-8-SIG / CP1252 decoding with dynamic header detection and tolerant malformed-row skipping,
    `410 Gone` handling, province index for registry search, coalesced `MarketSummaryState`
    refreshes, UTC DST-safe staleness deadlines, and holiday `flagNonComunicato` fallback fix.
  - Modularized internal layout (`migrations.py`, `csv_cache.py`, `market_summary.py`,
    `options_helpers.py`, `schema.py`), expanded fuel acronyms, version metadata in diagnostics
    (`integration_version`, `ha_version`, `python_version`), stricter Ruff lint rules (`C90`,
    `DTZ`, `PIE`, `RET`, `TC`), and dual `v2.8.0`/`v3.0.0` Docker upgrade + release draft CI.

## [3.0.0] - 2026-12-06

Major general availability release consolidating all changes validated across `v3.0.0-beta.1`,
`v3.0.0-beta.2`, and final pre-GA refinements on top of `v2.8.0`.

### Breaking Changes since `v2.8.0`

- **Hub + `ConfigSubentry` architecture (`VERSION = 3`):** Station entries are automatically
  consolidated into a single **Osservaprezzi Carburanti** Hub with one `station` subentry per
  station, preserving device IDs, entity IDs, cached payloads, and Recorder history.
- **Units (`€/kg` for gaseous fuels):** Metano, GNL, CNG, and LNG use `€/kg` across sensors,
  actions, and price-change events.
- **Timestamp schedule sensor:** The next opening-hours change sensor uses
  `SensorDeviceClass.TIMESTAMP` returning a UTC `datetime` (or `None`) instead of a formatted
  string.
- **Removed legacy sensors and attributes:** Removed duplicate static station sensors (display
  name, ID, brand, legacy name) and redundant attributes (`is_self_service`, `price_age_minutes`,
  `next_change_time`, `minutes_until_change`, `service_id`, `service_name`, `service_icon`).
- **Action, event, and blueprint breaking changes:** `compare_stations` and `search_registry`
  replace top-level `latitude`/`longitude` with `location`/`zone`; `compare_stations` replaces
  `liters` with `quantity` and `servito` with `served`, uses `subentry_id` in rankings, and
  requires an origin for `sort_by: distance`; `osservaprezzi_carburanti_price_changed` uses
  `service_mode` (`self`/`served`) instead of `is_self`; `station_id` is always `str`;
  `clear_cache` and `force_csv_update` require administrator privileges; service validation errors
  raise translated `ServiceValidationError`.

### Highlights & Final Refinements

- **Native Hub Device & Market Summary:** Native Hub device with registry freshness/monitored
  station diagnostics, Hub-level defaults (schedule presets, cron, staleness, tracked fuels/modes),
  configurable Market Summary cheapest/average sensors (including custom fuels like HVO/GNL), and
  **Refresh all prices** / **Update station registry** buttons.
- **Native Automations & Blueprints:** Per-station **Price change** event entity, native device
  triggers (`price_changed`, `price_decreased`, `price_increased`) and device conditions
  (`is_open`, `is_closed`), plus updated blueprints (**Market Summary alert**, **Station price
  change alert**, **Fuel price drop alert**, **Cheapest station digest**).
- **Default Staleness & Formatting:** Default price staleness threshold set to 168 hours (7 days),
  Market Summary **Exclude stale prices** off by default, and `HVOlution` casing preserved.
- **Home Assistant 2026.12+ Compatibility:** Avoid unpacking `DeviceInfo` dataclass instances when
  registering the Hub device (`hub_device_kwargs()`) and pass `via_device_id` directly to
  `DeviceInfo(...)`, preventing HA 2026.12 deprecation warnings.

## [3.0.0-beta.2] - 2026-12-01

### Breaking Changes

- Metano, GNL, CNG and LNG prices use `€/kg` across sensors, action responses and price-change events. Update templates and thresholds that assume `€/L`.
- Remove the remaining legacy station name sensor and the `is_self_service`, `price_age_minutes`, `next_change_time`, `minutes_until_change`, `service_id`, `service_name` and `service_icon` attributes. Use `service_mode` (`self` or `served`), station metadata, `last_update` or `price_is_stale`, and the schedule sensor's timestamp state as applicable.
- Comparison rankings use `subentry_id` in place of `entry_id`.
- `station_id` is always a string (`str`), including in actions, events, and Market Summary attributes.
- The `osservaprezzi_carburanti_price_changed` event and `compare_stations` results no longer include `is_self`. Use `service_mode` (`self` or `served`).
- In `compare_stations`, replace `liters` with `quantity` (liters or kilograms depending on the fuel) and use `served` in place of `servito` for `service_mode`. The total `savings_eur` now uses the highest price in the ranking with the same price unit (`€/L` or `€/kg`) as its reference.
- In `compare_stations` and `search_registry`, replace the top-level `latitude` and `longitude` fields with `location` or `zone`.
- In `compare_stations`, `sort_by: distance` requires `location` or `zone`. Omitting both raises `distance_sort_requires_origin`.
- Restrict `clear_cache` and `force_csv_update` to Home Assistant administrators (automations running in system context continue to work unchanged).
- Update automations based on `cheapest_station_digest.yaml` to use the `quantity` input in place of `liters`.

### Added

- Register a native Hub device with registry freshness and monitored-station diagnostics, plus **Refresh all prices** and **Update station registry** buttons.
- Add Hub defaults for refresh schedules, staleness and tracked fuels and service modes. Make Market Summary configurable by fuel, service mode and staleness, with an on/off option.
- Offer the same refresh schedule presets, custom five-field cron and next-run preview (`next_run`) in Hub options and **Configure station**. Hub fuel selectors include fuels reported by configured stations.
- Support special and custom fuels such as HVO and GNL in Market Summary. Use translation placeholders for their sensor names and preserve the four standard fuels' unique IDs.
- Add per-device diagnostic downloads for the Hub and each station.
- Accept a `location` map selection in comparison and registry search actions. Search for replacement stations directly from the station-not-found repair.
- Select the location and search radius up to 200 km directly on the interactive map during coordinate discovery.
- Add a per-station **Price change** event entity (including `fuel_key`), native station device triggers (`price_changed`, `price_decreased`, `price_increased`) and device conditions (`is_open`, `is_closed`), and the **Market Summary alert** and **Station price change alert** automation blueprints.
- Add `service_mode` to fuel price sensors. Translate the `price_direction` and `service_mode` state attributes on fuel price sensors, and `service_mode` on the Market Summary cheapest sensor and the **Price change** event entity.
- Set each station device's `DeviceInfo.serial_number` to its Osservaprezzi station ID.
- Bundle local integration brand images (`brand/`) for Home Assistant 2026.3+ and Marketplace.

### Changed

- Use typed station subentries throughout setup, platforms and actions. Share local discovery across setup, reconfiguration and Repairs, and reuse opening-hours logic across entities and actions.
- Use Home Assistant targets (including `exclude`, `all`, and `none` in HA 2026.11+) in comparison and refresh actions, and include the canonical `service_mode` in comparison results.
- Include `subentry_id`, `service_mode` and `fuel_name` in price-change bus events and respect the station's effective fuel and service-mode filters. The **Price change** event entity exposes a public subset of station, fuel (`fuel_key`), service mode and price attributes, with icons for `price_up` and `price_down`.
- Localize fuel price entity names and today's schedule status. Use entity descriptions for platform metadata and remove obsolete translation keys.
- Store the CSV station cache as compact rows in format `3.0`, migrate existing `2.0` caches in-place on load (supporting offline upgrades), cache misses for stations absent from the CSV, and persist `station_types` metadata.
- Refresh `today_schedule` and `today_schedule_status` at local midnight, including across daylight saving time changes.
- When `radius_km` is omitted, `search_registry` uses a valid `location.radius` if supplied, with a 5 km fallback.
- Use typed `HassKey` entries for domain storage and `EntityDescription` for `StationInfoSensor` metadata. Keep action descriptions in `strings.json` and remove their duplicates from `services.yaml`.
- Filter price drops by station and fuel name. In `cheapest_station_digest.yaml`, use `target_stations` to limit the ranking, `quantity` to estimate refuel costs and savings, and `zone` or `location` for distance calculation and sorting. Blueprint notifications display fuel or sensor names and format prices to three decimal places.
- Reduce Recorder writes from volatile attributes (including Market Summary sensors), disable unnecessary polling on `MarketSummarySensor`, and omit long-term statistics (`state_class`) on the `Monitored stations` diagnostic sensor. Release the shared registry from RAM after five idle minutes and skip the initial fetch when a restored station cache is at most 15 minutes old.
- Wake an in-flight scheduled retry backoff immediately when a manual station refresh is requested or the coordinator shuts down.
- Move Market Summary sensors from their virtual device to the Hub device while preserving registered entity IDs.
- Use `via_device_id`, `new_config_entry_id`/`new_config_subentry_id`, `async_remove_device`, and `DeviceEntry.config_entry_id` on Home Assistant 2026.8–2026.11+, while keeping compatibility with Home Assistant 2026.3+.
- Complete the Home Assistant Quality Scale requirements through Platinum. Log when station updates become unavailable and recover, provide icon translations for five fuel categories, support device removal via `async_remove_config_entry_device` and enforce strict mypy checks.

### Fixed

- Fix station subentry reconfiguration on loaded Hubs (`async_update_and_abort` instead of `async_update_reload_and_abort`) and clear obsolete `station_not_found` repair issues when replacing a station.
- Restore station subentry reconfiguration and apply Hub option inheritance consistently across entities, actions and diagnostics.
- Clean up persisted station caches and station repair issues when their subentries or the Hub are removed.
- Remove excluded fuel price and Market Summary sensors from the entity registry on reload, and avoid auto-discovering permanently unavailable Market Summary sensors for non-matching service modes or non-positive prices.
- Harden `CronSimError` and `StopIteration` handling in diagnostics and Hub station scheduling, and report configured `station_count` consistently when the Hub is unloaded.
- Apply `municipality` and `province` filters in `search_registry` proximity searches using `location` or `zone`.
- Share HTTP 429 backoff across all station coordinators and honor the server's `Retry-After` delay when present.
- Limit interactive requests to a 10-second maximum wait (`max_wait`) during HTTP 429 backoff.
- Keep selected custom Market Summary fuels available at startup and sanitize custom fuel inputs.
- Ignore non-positive prices in `compare_stations`, `price_history`, and price-change bus events (`EVENT_PRICE_CHANGED`).
- Set the `quantity` selector to `step: any` and the `radius_km` selector to 0.1–200 km in `services.yaml`. Report `invalid_radius` for invalid map picker radii.
- Preserve one line per station in digest notifications and show `distance_km` when available. Display prices to three decimal places and title-case `service_mode` in both the digest and price-drop alert. A `minimum_drop` of 0 allows any price drop.
- Return diagnostics for unloaded Hubs, reset `_in_outage_fallback` on HTTP 404, and strip station options that match defaults during v2-to-v3 migration.
- Preserve selected fuels and service modes in Hub options, and compare station filter overrides with Hub defaults using normalized values.
- Resolve Hub device and entity targets to all stations under that Hub. Clear stale registry repair issues after a successful manual registry update or cache reset.
- Restore station registry freshness metadata on Hub startup and discard pinned stations that disappear from the registry.
- Update fuel price staleness at the configured deadline. Show the station name and ID in the station-not-found repair menu and removal confirmation.
- Preserve cached station prices during the upgrade to subentries and normalize legacy service-mode options.
- Preserve automatic migration of valid v1 station entries to v3, convert legacy update times to daily schedules and remove retired station entities during migration. Continue moving the legacy root registry cache into Home Assistant storage when needed.

## [3.0.0-beta.1] - 2026-11-28

### Breaking Changes

- Consolidate station entries into a version 3 Hub with one `station` ConfigSubentry per station. Automatic v2 migration preserves device IDs, entity IDs, and Recorder history.
- The next opening-hours change sensor now uses the timestamp device class and returns a UTC datetime or `None` instead of a formatted string.
- Remove the duplicate station display name, ID, and brand diagnostic sensors, with automatic cleanup of their legacy entity registry entries.
- Service input validation failures now raise translated `ServiceValidationError` exceptions instead of generic `HomeAssistantError` exceptions.
- Clean up additional service metadata by removing external GIF URLs and mixed descriptions.

### Added

- A Market Summary virtual device hosted on the Hub, with `OsservaprezziCheapestFuelSensor` and `OsservaprezziAverageFuelSensor` sensors for Benzina, Gasolio, GPL, and Metano.
- `StationSubentryFlow` for adding and reconfiguring stations.
- Entity and service icons in `icons.json`.

### Changed

- Extend typed `entry.runtime_data` (`OsservaprezziRuntimeData` / `StationRuntimeData`) to manage all Hub station subentries.
- Set `PARALLEL_UPDATES = 0` on sensor, binary sensor, and button platforms.
- Consolidate the four station selection steps into `select_station` using description placeholders.

## [2.8.0] - 2026-11-28

General availability release promoting all changes validated across `v2.8.0-beta.1` through
`v2.8.0-beta.4` after a 7-day zero-error soak period.

### Highlights since `v2.7.0`

- **Minimum Home Assistant version:** Requires Home Assistant `2026.3.0` or newer (Python 3.14).
- **Interactive Map Picker, Zone Discovery & Reconfigure:** Search stations with Home Assistant's
  `LocationSelector` map picker or near any configured Zone, including during station
  reconfiguration.
- **30-Day Rolling Price History & Trends:** Track up to 30 calendar days of daily prices per fuel
  with `min_30d`, `max_30d`, `avg_30d`, `vs_avg_30d_pct`, and `is_30d_low` attributes.
- **Fuel & Service-Mode Filtering:** Limit created fuel sensors per station via `tracked_fuels` and
  `tracked_service_modes` options.
- **Price-Change Events & Blueprints:** Emit `osservaprezzi_carburanti_price_changed` events and
  include two ready-to-use automation blueprints (`fuel_price_drop_alert.yaml` and
  `cheapest_station_digest.yaml`).
- **Enhanced Services:** Ranked `compare_stations` with filters, distance sorting, and refuel cost
  calculator; nearby `search_registry`; `device_id`/`entity_id` selectors on `refresh_prices`;
  entry-independent cache services.
- **Guided Repairs & Real-Time Staleness:** Fixable repair flow for `404` stations, stale CSV
  warning repair, opening-hours `self_service_available`/`servito_available` flags, and real-time
  `price_is_stale` timer.
- **Typed `entry.runtime_data` & Memory Optimizations:** Migrated runtime state to
  `entry.runtime_data`, added idle full-registry RAM eviction, and direct `StationRecord` parsing.

## [2.8.0-beta.4] - 2026-11-22

### Changed

- **Minimum Home Assistant version (`2026.3.0+` / Python 3.14):** Declared `"homeassistant": "2026.3.0"`
  in `hacs.json` and standardized the integration, tests, and CI workflows on Python 3.14.
- **Typed `entry.runtime_data`:** Migrated per-entry runtime state from `hass.data[DOMAIN][entry_id]`
  to typed `entry.runtime_data` (`OsservaprezziRuntimeData` / `OsservaprezziConfigEntry`) while
  preserving existing setup, rollback, reload, service, and unload behavior.
- **Translations & Blueprints:** Added 15 missing service field translations across `strings.json`,
  `translations/en.json`, and `translations/it.json`, removed stale wording from
  `fuel_price_drop_alert.yaml`, and rewrote `README.md` / `README.it.md` with 1:1 parity.
- **Tooling & CI:** Hardened strict mypy against real Home Assistant types, expanded Ruff lint
  checks, unified tests under `tests/unit/` and `tests/ha/` with architecture, translation-parity,
  and blueprint contract tests, added automated `release.yml` and `security.yml` workflows, and
  optimized CI execution (~5x faster PR runs).

### Tests and validation

- 594 unit tests passed (7 optional-environment skips), 100% statement and branch coverage, 21 real
  Home Assistant tests passed, Ruff, mypy, codespell, actionlint, Hassfest, and HACS validation
  passed.
- Full Home Assistant Docker regression (`upgrade`, `fresh`, `lived`, `outage`, `recovery`) and
  release KPI guardrails passed with 0 correctness failures.

## [2.8.0-beta.3] - 2026-11-21

### Fixed

- Prune `price_history` entries older than 30 calendar days relative to the current date (instead
  of retaining up to 30 arbitrary historical entries when updates are sporadic) and safely ignore
  malformed date entries.

### Tests and validation

- 587 unit tests passed (7 optional-environment skips), 100% statement and branch coverage, 18
  real Home Assistant tests passed, Ruff, mypy, and Hassfest passed (`Invalid integrations: 0`).

## [2.8.0-beta.2] - 2026-11-21

Consolidates all planned `v2.9` features into `v2.8.0-beta.2` ahead of the `v2.8.0` GA release.

### Added

- **30-Day Rolling Price History & Trend Indicators:** Persist up to 30 daily prices per fuel
  inside each station's `Store` and expose derived attributes (`min_30d`, `max_30d`, `avg_30d`,
  `vs_avg_30d_pct`, `is_30d_low`, excluded from Recorder) on fuel price sensors.
- **Fixable `RepairsFlow` & Stale CSV Warning:** Station-not-found (`404`) repair issues are now
  fixable directly from the Home Assistant Repair card (replace station ID with validation or
  remove the defunct entry). Added a `WARNING` repair issue (`csv_registry_stale`) when periodic
  CSV updates fail and the cached registry is older than 7 days, cleared automatically on recovery.
- **Reconfigure Flow with Discovery Menu:** Reconfiguring an existing station now offers the full
  discovery menu (Home, Map Coordinates, Zone, Area, or Station ID) in single-select mode.
- **Fuel-Type & Service-Mode Filtering in Options:** Added translated `tracked_fuels` and
  `tracked_service_modes` options so users can limit which fuel sensors are created per station
  (empty = all fuels tracked, preserving existing behavior).
- **Idle Full-Registry RAM Eviction:** Added `CSVStationManager.async_evict_full_registry()` with
  pinned station caching, cached station-type metadata, and transparent disk reload on
  `async_ensure_registry()`.

### Changed

- Construct `StationRecord` instances directly in `_parse_csv_content_to_cache` without building
  intermediate per-row dictionaries (reducing CSV parse time from 281.6 ms to 223.7 ms).

### Tests and validation

- 586 unit tests passed (7 optional-environment skips), 100% statement and branch coverage
  (2,591 statements, 766 branches across 18 modules), 18 real Home Assistant tests passed, Ruff,
  mypy, and Hassfest passed (`Invalid integrations: 0`).
- Full Home Assistant Docker regression (`upgrade`, `fresh`, `lived`, `outage`, `recovery`) passed
  with exit code 0.
- Local KPI replay against `v2.7.0` passed with 0 correctness failures, 22/23 metrics within
  guardrails (`process_lifetime_peak_mib` -12.5%, `rss_steady_mib` -11.1%, `rss_reload_growth_mib`
  -50.4%, `recorder_rows_total` -57.5%, `database_bytes` -13.3%, `refresh_cpu_ms` -8.3%), and 1
  provisional investigate flag on 24h CSV parse (`registry_parse_ms` 176.7 ms → 223.7 ms).

## [2.8.0-beta.1] - 2026-11-21

### Added

- **Interactive Map Picker & Zone Discovery:** Coordinate search now uses Home Assistant's built-in
  `LocationSelector` map pin picker (coordinates stay strictly local and unpersisted), and a new
  *Zone* setup flow option lets users search near any configured Home Assistant Zone.
- **Price-Change Event Bus & Automation Blueprints:** Emit `osservaprezzi_carburanti_price_changed`
  events whenever a station's fuel price increases or decreases, and ship two ready-to-use
  automation blueprints (`fuel_price_drop_alert.yaml` and `cheapest_station_digest.yaml`) plus
  native Lovelace dashboard card examples in the READMEs.
- **Smart `compare_stations` Ranking & Cost Calculator:** Add optional filters (`fuel_type`,
  `service_mode`, `exclude_stale`, `only_open`), origin distance sorting (`sort_by`, `zone`,
  `latitude`/`longitude`), refuel cost/savings calculation (`liters`), and a sorted `ranking` list
  alongside the existing `stations` response.
- **Nearby `search_registry` & Target Selectors on `refresh_prices`:** Support radius queries
  (`latitude`, `longitude`, `radius_km`, `zone`) in `search_registry`, `device_id`/`entity_id`
  selectors in `refresh_prices`, and allow `force_csv_update`/`clear_cache` without active entries.
- **Opening-Hours Service Flags & Real-Time Staleness Timer:** Expose `self_service_available`
  (`flagSelf`), `served_available` (`flagServito`), and `today_schedule` on the open/closed binary
  sensor, and schedule a one-shot timer on fuel sensors to flip `price_is_stale` in real time.
- **Canonical `strings.json` & Translated `price_stale_hours` Selector:** Add `strings.json` and
  replace the raw numeric staleness list with a translated dropdown selector.

### Changed

- **Lower Memory & Cleaner New Installs:** Store the ~23.8k-station registry as immutable slotted
  `StationRecord` dataclasses (eliminating snapshot dict copies; -6.6% steady RSS, -5.1% peak RSS),
  disable redundant static diagnostic sensors and service binary sensors by default on new setups
  (-57.4% Recorder rows, -14.5% database size; existing installations keep enabled entities intact),
  remove confirmed-404 candidates during multi-station selection, and adopt typed
  `SensorEntityDescription` and generic coordinator/entity typing.

### Tests and validation

- 574 unit tests passed (7 optional-environment skips), 100% statement and branch coverage
  (2,469 statements, 728 branches), 18 real Home Assistant tests passed, Ruff, mypy, and Hassfest
  passed.
- Full Home Assistant Docker regression (`upgrade`, `fresh`, `lived`, `outage`, `recovery`) passed
  with exit code 0.
- Local KPI replay against `v2.7.0` passed with 0 correctness failures, 22/23 metrics within
  guardrails (`rss_steady_mib` -6.6%, `recorder_rows_total` -57.4%, `database_bytes` -14.5%,
  `registry_conditional_update_ms` 0.844 ms, `nearby_search_ms` 25.302 ms), and 1 provisional
  investigate flag on 24h CSV parse (`registry_parse_ms` 183.5 ms → 281.6 ms in executor thread).

## [2.7.0] - 2026-11-21

Stable release consolidating all quality, performance, resilience, and Home Assistant compliance
improvements validated across `v2.7.0-beta.1` through `v2.7.0-beta.4`. Existing entity IDs and
config-entry data remain compatible with no breaking changes.

### Highlights

- **Per-station refresh & fast-fail manual refresh:** Dedicated *Refresh prices* button entity per
  station, schedule presets, and single-attempt fast-fail for interactive manual refreshes while
  retaining retry backoff for scheduled updates.
- **Drastically lower disk & Recorder overhead:** Exact one-shot `async_track_point_in_utc_time`
  opening-hours scheduling (replacing 1-minute polling), `_unrecorded_attributes` for volatile and
  static metadata, sidecar CSV metadata JSON for HTTP `304 Not Modified` (-99.8% conditional update
  time), and skipped per-station `Store` writes when payloads are unchanged (-100% writes on
  unchanged refreshes).
- **Faster discovery & better concurrency:** Latitude/longitude bounding-box pre-filter in
  `find_nearby_stations` (-48.7% median search time), per-Home-Assistant-instance API rate-limiter
  releasing its lock before HTTP I/O, and eliminated duplicate CSV lookups.
- **Stronger validation & reliability:** Explicit cache fallback reporting, strict payload/price/date
  validation, `Retry-After` capping, safe setup cancellation rollback, consistent `super().available`
  and discontinued-fuel checks, modernized `OptionsFlow`, and enriched privacy-safe diagnostics.

## [2.7.0-beta.4] - 2026-11-21

### Changed

- Replace the 1-minute `ScheduleAwareEntity` polling timer with exact one-shot
  `async_track_point_in_utc_time` scheduling at the next opening-hours transition, and exclude
  volatile/static attributes (`minutes_until_change`, `price_age_minutes`, static station metadata)
  from Home Assistant Recorder writes.
- Split CSV registry cache metadata into a small sidecar JSON file so HTTP `304 Not Modified`
  updates avoid rewriting the ~6.6 MB stations JSON (-99.8% conditional update time), and keep
  conditional headers active on stale cache initialization.
- Skip redundant per-station `Store` writes when the meaningful station payload (excluding
  `last_update`) has not changed (-100% cache writes on unchanged refreshes).
- Add a latitude/longitude bounding-box pre-filter to `find_nearby_stations` (-48.7% median nearby
  search time).
- Add a fast-fail single-attempt refresh path for interactive manual refreshes (refresh button and
  `refresh_prices` service) while preserving full retry backoff for scheduled refreshes.
- Scope the API request rate-limiter to each Home Assistant instance (`hass.data`) and release the
  lock before awaiting HTTP I/O.
- Migrate `OptionsFlowHandler` from deprecated `OptionsFlowWithConfigEntry` to `OptionsFlow`.
- Enrich privacy-safe diagnostics with `last_refresh_from_cache`, `station_not_found`,
  `data_last_update`, `stale_fuel_count`, and `next_scheduled_refresh`.

### Fixed

- Check `super().available` on location, opening-hours, and next-change entities, and mark fuel
  sensors unavailable if a discontinued fuel disappears from coordinator data.
- Cache `StationOpenClosedBinarySensor.is_on` on coordinator updates and scheduled transitions
  instead of recomputing on every property read.
- Remove the duplicate back-to-back `csv_manager.get_station_by_id()` lookup during station payload
  processing, move fixed Italian holidays to a module-level `frozenset`, and prune the obsolete
  `station_address` translation key and README entry.

### Tests and validation

- 566 unit tests passed (7 optional-environment skips), 100% statement and branch coverage
  (2,239 statements, 624 branches), 18 real Home Assistant tests passed, Ruff, mypy, and Hassfest
  passed.
- Full Home Assistant Docker regression (`upgrade`, `fresh`, `lived`, `outage`, `recovery`) passed
  with exit code 0.
- Local KPI replay against `v2.6.0` passed with 0 correctness failures, 23/23 performance metrics
  within guardrails, and 49/49 shared entity IDs preserved (`registry_conditional_update_ms`
  515.505 ms → 0.864 ms, `station_cache_writes` 40 → 0, `nearby_search_ms` 46.151 ms → 23.660 ms).

## [2.7.0-beta.3] - 2026-11-21

### Fixed

- Avoid treating cached fallback refreshes as live refreshes in initial-refresh and listener
  issue-clearing checks, clean up orphaned devices on station reconfigure, and remove persisted
  entry storage when a config entry is deleted.
- URL-encode station IDs in API requests and convert malformed JSON station responses into
  `InvalidStationPayloadError`.
- Mark the CSV manager initialized after a successful update and handle `UnicodeDecodeError` when
  decoding downloaded CSV data.
- Cap `Retry-After` delays in the coordinator at 300 seconds.
- Accept integer station IDs in `refresh_prices` service calls and distinguish omitted
  `station_ids` from explicitly empty or blank lists.
- Support `"24:00"` and single-digit hours in opening-hours time parsing, and schedule
  `ScheduleAwareEntity` updates with `@callback` and `async_write_ha_state()`.
- Compute the 7-day next-change horizon against the end of day +7 so closings on day +7 are not
  reported as always open.
- Handle `None` optional search filters in the config flow, guard `OptionsFlowHandler._save_schedule()`
  when `_stale_hours` is unset, handle non-string falsy names in discovery, and add missing
  `invalid_station` abort translations.

## [2.7.0-beta.2] - 2026-10-18

### Fixed

- Finish config-entry setup rollback through repeated cancellation, unloading only newly created
  platforms for the affected entry and releasing its listeners and timers before retry.
- Preserve the shared CSV manager and update timer when another station is still restoring storage.
  Pending entries remain unavailable to services until restoration finishes.
- Reject non-string fuel names and non-finite nearby-search radii.
- Keep derived price metadata finite and representable while preserving rounded-delta direction.
- Reduce duplicate retry and terminal station API warnings while retaining useful failure context.

### Tests and validation

- Enforce 100% statement and branch coverage locally and in CI; preserve all existing test functions.
- Add real Home Assistant regressions for partial platform setup cancellation, repeated cancellation,
  concurrent cache restoration and service calls during restoration.
- Require the initial listener/timer sample and one sample after each configured reload in KPI checks.
- Keep live cache/entity migrations and remove only the obsolete geo-location test stubs.
- The isolated audit checkout passes 544 unit tests (7 optional-environment skips), 18 real Home
  Assistant tests, Ruff and mypy; all 2,101 statements and 592 branches are covered. Cron/config-flow
  checks also pass with the real Core-managed cronsim package.
- Upgrade, fresh, lived, outage and recovery Docker profiles pass locally with a clean runner exit.
- The final local replay against v2.6.0 has no correctness failures, all 23 performance metrics within
  guardrails, and no identity changes on 49 common entities. Nearby median of run medians is
  38.824 ms baseline versus 38.573 ms candidate (-0.65%). This measures short replay behavior,
  not long-running memory or live upstream latency. The measured integration predates only this
  release version change.
- Remote unit, HA contract, static, Hassfest and HACS checks pass. Remote Docker/KPI checks are
  blocked by TCP connection timeouts to MIMIT before TLS or HTTP, confirmed with curl from hosted
  runners. The audit merge was explicitly approved with these failures recorded.

## [2.7.0-beta.1] - 2026-10-07

This prerelease includes all 50 changes from the quality audit. It adds station-level refresh,
useful schedule presets, clearer price freshness, stronger validation, and lower repeated work in
entity reads. Existing entity IDs and config-entry data remain compatible, with no migration.

### Complete change list

1. Services check the coordinator result after each refresh, so failed updates reach the caller.
2. Cache fallback is explicit, and manual refresh reports when fresh data was not retrieved.
3. Cache restore validates payload shape and station ID, preventing cross-station or malformed data.
4. `allow_stale=False` rejects an initialized but expired registry cache.
5. API prices must be numeric, finite, and non-negative.
6. API `isSelf` values must be booleans.
7. Invalid dates return `None` instead of interrupting coordinator work.
8. Naive dates use the Home Assistant time zone.
9. `Retry-After` accepts both delay seconds and HTTP dates.
10. Selected station IDs are deduplicated while preserving selection order.
11. Registry freshness and next-refresh times use readable local dates.
12. Coordinate fields use numeric selectors with geographic bounds.
13. Home Assistant's configured coordinates receive the same bounds validation.
14. Station ID errors are attached to the relevant config field.
15. Multi-station selection identifies which station could not be verified.
16. Rate-limit responses have a dedicated config-flow message.
17. Service errors have translatable messages.
18. Service field names and descriptions are translated.
19. Static entity names use translation keys.
20. Fuel abbreviations preserve their expected uppercase spelling.
21. Fuel prices suggest three decimal places in Home Assistant.
22. Registry search reports when the result limit truncates its results.
23. Registry station types are suggested while still allowing custom text.
24. Station devices link to the public MIMIT station page.
25. Station comparisons include price delta, direction, age, and stale state.
26. Redundant API exception handlers that only re-raised exceptions were removed.
27. Required fuel fields are defined once for consistent validation.
28. Coordinate validation is shared across setup paths.
29. Station-name selection is shared across entities and flows.
30. Fuel display labels and service modes are prepared in entity constructors.
31. Payload contracts use explicit `TypedDict` models.
32. Service handlers are separated from integration lifecycle code.
33. Service registration and removal use the same service list.
34. Integration setup uses the shared registry factory.
35. An unused opening-hours helper was removed.
36. Registry cache loading indentation was corrected.
37. Periodic registry refresh returns its actual result to callers.
38. Coordinator retry delays are defined in one tuple.
39. Config-flow state is initialized explicitly.
40. Reconfiguration rejects duplicate station IDs before making an API request.
41. Available station IDs are collected once per validation.
42. Discovery filters are normalized once per search.
43. Previously registered entities are not reconstructed during discovery.
44. Immutable registry snapshots are reused until registry data changes.
45. Next opening-hours changes are computed on refresh and timer ticks, not property reads.
46. Cache fallback avoids rewriting the same station payload.
47. Registry cache JSON is compact while writes remain atomic.
48. CI runs the unit suite once under coverage instead of running it twice.
49. Python CI jobs cache pip downloads.
50. `make` provides local commands for tests and development checks.

### Benchmark and validation results

- Compared with parent `96dbdd7`, unit tests increased from 389 to 481 passing (7 skipped in
  both runs). Integration statement coverage remained at 100%, from 1,759 to 2,051 statements.
- Real Home Assistant contract tests increased from 6 to 15 passing.
- On 20,000 synthetic station records and 30 alternating samples, compact cache JSON used
  4,155,632 bytes instead of 5,975,648 (30.5% less). Median serialization was 38.435 ms versus
  40.779 ms. Both encodings decoded to the same data.
- On 1,000 synthetic next-change property-read pairs and 30 alternating samples, cached reads
  took a median 3.823 ms versus 103.258 ms when recomputing both properties (27.0x faster).
- A repeatable real-Home-Assistant comparison against `v2.6.0` used two alternating runs per
  version, the same HA image, four stations, and the same captured MIMIT responses. All price,
  registry, request-count, listener, timer, task, reload, and upgrade guardrails passed; the
  upgrade preserved all existing entity IDs. The candidate exposed 53 entities versus 49 because
  this release adds entities.
- In that short replay, the registry cache file fell from 8,821,562 to 6,658,828 bytes (-24.5%),
  the search service median fell from 78.207 to 56.285 ms (-28.0%), and 1,000 cached next-change
  reads fell from 149.966 to 6.362 ms (-95.8%). Full refresh and reload medians were effectively
  unchanged (8,002.313 vs 8,002.665 ms; 2,001.832 vs 2,002.058 ms). No metric crossed the
  provisional regression guardrails; the registry parse median rose 10.4%, still within its
  guardrail. Two runs are directional evidence, not a statistical confidence interval.
- The live MIMIT payload contract passed. The Home Assistant Docker regression passed `fresh`,
  `lived`, `upgrade`, `outage`, and `recovery`, including upgrade from `v2.6.0-beta.1`.
- Ruff, mypy, and hassfest passed locally. The release comparison procedure is documented in
  [docs/release-validation.md](https://github.com/casungo/osservaprezzi-carburanti-ha/blob/v2.7.0-beta.1/docs/release-validation.md); raw samples accompanied the
  `v2.7.0-beta.1` release.
- Add `make soak` for a separately supervised duration comparison of the two versions. It
  records cron timing, reload behavior, controlled outage and recovery, RSS, and Recorder growth.
  An eight-minute replay with two planned HTTP 503 outages passed for both versions. Each kept
  prices valid on all four stations during the outage and recovered with four successful station
  responses in about eight seconds after service returned. Both observed eight cron callbacks,
  three reloads, and no leftover timers, listeners or named tasks. This run is too short to
  estimate memory slope; no 24-hour result is claimed. See
  [docs/release-validation.md](https://github.com/casungo/osservaprezzi-carburanti-ha/blob/v2.7.0-beta.1/docs/release-validation.md).

The performance numbers are synthetic microbenchmarks, not end-to-end startup or MIMIT latency
measurements.

## [2.6.0] - 2026-10-03

### Added
- Add multi-station setup from Home location, coordinates, and municipality/province searches
- Add configurable nearby-search radius and result limit controls
- Report missing stations through Home Assistant Repairs
- Restore cached station data after restarts and during temporary upstream outages
- Add real Home Assistant regression checks for fresh profiles, persisted history, upgrades, outages, and recovery

### Changed
- Run initial station refreshes in the background without blocking Home Assistant startup
- Skip already configured stations in batch setup
- Retry transient initial-refresh failures and clean up background tasks on unload and reload
- Add release checks for version, branch, target commit, and tag consistency
- Update the hassfest validation action

## [2.6.0-beta.3] - 2026-09-08

### Added
- Restore the last successful station payload before entity setup so cached station data survives restarts and temporary upstream outages
- Add a real Home Assistant Docker regression for lived profiles, upgrades, outages, and recovery

### Changed
- Make the Docker upgrade regression fetch release tags in CI

## [2.6.0-beta.2] - 2026-09-07

### Added
- Add multi-station setup from Home location, coordinates, and municipality/province searches while keeping direct station-ID setup available
- Add configurable nearby-search radius and result limit controls
- Report 404 stations through a translated Home Assistant Repairs issue
- Add a developer testing guide covering both test lanes, validators, and the Docker smoke regression

### Changed
- Keep the initial station refresh in the background so Home Assistant startup is not blocked
- Skip stations already configured when adding a batch
- Retry transient initial-refresh failures every 30 minutes
- Clean up and restart initial-refresh tasks safely across unload and reload
- Add release checks for version, branch, target commit, and tag consistency
- Rework the English and Italian READMEs with HACS pre-release testing instructions, a troubleshooting section, and a slimmed development pointer

## [2.5.1] - 2026-09-01

### Changed
- Allow custom search radii and result limits instead of fixed presets

## [2.5.0] - 2026-08-29

### Added
- Add multi-select station setup from Home location, coordinates, and area searches

### Changed
- Skip stations already configured when adding a batch, while creating the remaining selections

### Fixed
- Keep long station labels inside the multi-select view

## [2.4.0] - 2026-07-31

### Added
- Add four setup methods: Home location, manual coordinates, municipality/province registry search, and direct station ID
- Add local text and station-type filters, configurable result limits, and accent-insensitive matching to station discovery
- Add in-place station reconfiguration from the integration settings
- Add a preview of the next cron execution and a configurable stale-price threshold
- Add `refresh_prices` with optional station selection and the response-only `search_registry` service
- Add privacy-safe config-entry diagnostics with coordinator and shared-registry health
- Add price delta, direction, age, and stale-state attributes to fuel sensors
- Add municipality, province, station type, operator, and coordinate source to the location sensor

### Changed
- Keep manual station-ID setup available alongside local registry discovery

### Fixed
- Reject non-finite and out-of-range coordinates from the station registry before they reach Home Assistant

## [2.3.0] - 2026-07-19

### Added
- Discover newly available station, opening-hours, and service entities after coordinator refreshes without requiring an integration reload
- Add lifecycle contract tests against Home Assistant and regression coverage for reloads, dynamic entity discovery, shared cache behavior, and service responses
- Add design documents for nearby-station discovery and ranked station comparisons

### Changed
- Share one station registry and cache state across all configured entries instead of loading and maintaining a separate copy for every station
- Validate station API payloads before publishing coordinator data and reduce verbose logging of raw upstream responses
- Write cache metadata atomically and stop retaining the redundant raw station record in coordinator data
- Pin GitHub Actions dependencies, add Dependabot updates, run the live upstream contract check daily, and run the Home Assistant Docker regression twice monthly
- Expand the English and Italian documentation for global services, local validation, and release checks

### Fixed
- Prevent an unloaded config entry from rearming its scheduled refresh while an update is still in progress
- Preserve previous fuel prices and price-change timestamps across refreshes when prices do not change
- Reject malformed or truncated CSV downloads without replacing the last valid station registry
- Report cache update and clear failures as Home Assistant service errors instead of returning error fields
- Handle opening-hours ranges that cross midnight and calculate their next state change correctly
- Keep the Docker regression import check aligned with the current entity helper module

### Removed
- Remove superseded scheduling helpers and the redundant raw station cache

## [2.2.0] - 2026-06-08

### Added
- Add Battery State Card dashboard examples for displaying and grouping fuel prices
- Add a Docker-based smoke regression against a real Home Assistant runtime and a documented release-validation checklist
- Add broader regression coverage for API, config flow, coordinator, CSV cache, entity, and live upstream behavior

### Changed
- Move opening-hours and station-service entities to dedicated shared entity and binary-sensor implementations with translated diagnostic names
- Strengthen shared CSV cache update and clear operations across all configured station entries
- Refresh time-sensitive opening-hours entity state independently of price polling

### Removed
- Remove legacy service sensor registry entries superseded by service binary sensors

## [2.1.6] - 2026-04-30

### Fixed
- Keep opening-hours entities fresh during the day instead of only updating them on price refresh
- Normalize service payload handling so binary service sensors are created for mixed API formats
- Compute H24 opening-hours next changes from the current schedule instead of any H24 day in the payload
- Parse quoted CSV fields correctly when a station field contains the detected separator

### Changed
- Refactor sensor entities around shared station helpers and translated diagnostic entity names
- Tighten exception handling in config flow, cron helpers, setup scheduling, and CSV cache management
- Remove unused geolocation platform code, unused translation keys, and debug-only CSV helper methods
- Deduplicate service coordinator iteration during service handling

## [2.1.5] - 2026-03-22

### Added
- HA services: `force_csv_update` and `clear_cache` for manual CSV data management
- `geo_location` platform: stations appear on the HA map panel
- Price change detection: `previous_price` and `price_changed_at` attributes on fuel sensors
- Multi-station comparison service: `compare_stations` returns price data for all configured stations
- Retry with exponential backoff (3 retries: 30s, 60s, 120s) for transient API failures

### Changed
- Improved error resilience in API and coordinator

## [2.1.4] - 2025-01-18

### Fixed
- Fix indentation in CSV cache loader
- Fix resilient dict parsing and KeyError avoidance in service sensors
- Fix TypeError when subtracting naive datetimes loaded from storage

### Changed
- Replace aiofiles with `asyncio.to_thread` file I/O (remove external dependency)
- Remove cronsim requirement from manifest (soft dependency)
- Require cronsim and use HA dt_util for timezone handling
- Normalize git line endings for translation mappings
- Extract HTTP communication and error handling to `api.py`

## [2.1.3] - 2025-01-12

### Added
- Migrate CSV and cache files to Home Assistant `.storage` directory with legacy file migration support

### Changed
- Auto-detect CSV separator (pipe `|` or semicolon `;`) and bump cache version to 2.0

## [2.1.0] - 2024-12-XX

### Added
- Map integration with station location sensor and GPS coordinates
- Flexible cron-based update scheduling via options flow

### Changed
- Remove zone search functionality and hardcoded fuel type mapping
- Remove FUEL_TYPES mapping; use dynamic fuel names from API

## [2.0.0] - 2024-11-XX

### Added
- Station opening hours sensors (open/closed status, next schedule change)
- Binary sensors for station additional services (food, workshop, Wi-Fi, EV charging, etc.)
- Italian holiday detection for opening hours

### Changed
- Refactor integration to `osservaprezzi_carburanti` domain
- Refactor update scheduling and options flow

## [1.0.0] - 2024-10-XX

### Added
- Initial release
- Fuel price sensors for Italian gas stations via MISE Osservaprezzi API
- Station information sensors (name, address, brand, contact info)
- Config flow with station ID input
- HACS integration support
- Italian and English translations
