from __future__ import annotations

from enum import StrEnum


class ServiceMode(StrEnum):
    """Service modes used to filter fuel prices."""

    ANY = "any"
    SELF = "self"
    SERVED = "served"


class PriceDirection(StrEnum):
    """Direction of a fuel price change."""

    UP = "up"
    DOWN = "down"
    UNCHANGED = "unchanged"
    NEW = "new"


class ScheduleChangeType(StrEnum):
    """Result of evaluating the next opening-hours transition."""

    OPENS_AT = "opens_at"
    CLOSES_AT = "closes_at"
    ALWAYS_OPEN = "always_open"
    NO_SCHEDULE = "no_schedule"
    NO_OPENING = "no_opening"


DOMAIN = "osservaprezzi_carburanti"
HUB_UNIQUE_ID = "hub"
CSV_REGISTRY_STALE_ISSUE = "csv_registry_stale"
SUBENTRY_TYPE_STATION = "station"
CONF_MIGRATED_TO_HUB = "_migrated_to_hub"
EVENT_PRICE_CHANGED = "osservaprezzi_carburanti_price_changed"
EVENT_STATION_OPENING_CHANGED = "osservaprezzi_carburanti_station_opening_changed"
EVENT_CHEAPEST_CHANGED = "osservaprezzi_carburanti_cheapest_changed"

# Station config
CONF_STATION_ID = "station_id"

# Options
CONF_CRON_EXPRESSION = "cron_expression"
CONF_PRICE_STALE_HOURS = "price_stale_hours"
DEFAULT_CRON_EXPRESSION = "30 8 * * *"  # Daily at 08:30
DEFAULT_PRICE_STALE_HOURS = 168
PRICE_STALE_HOUR_OPTIONS = (6, 12, 24, 48, 72, 120, 168, 336)
CONF_CUSTOM_NAME = "custom_name"

# API
BASE_URL = "https://carburanti.mise.gov.it/ospzApi"
STATION_ENDPOINT = "/registry/servicearea/{station_id}"
API_REQUEST_INTERVAL_SECONDS = 2

# CSV data source
CSV_URL = "https://www.mimit.gov.it/images/exportCSV/anagrafica_impianti_attivi.csv"
CSV_UPDATE_INTERVAL = 24  # hours

# Identify the integration to MIMIT without impersonating a browser.
DEFAULT_HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
    "User-Agent": "osservaprezzi-carburanti-ha",
}

# Sensor attributes
ATTR_STATION_NAME = "station_name"
ATTR_STATION_ADDRESS = "station_address"
ATTR_STATION_BRAND = "station_brand"
ATTR_LAST_UPDATE = "last_update"
ATTR_VALIDITY_DATE = "validity_date"
ATTR_FUEL_TYPE_NAME = "fuel_type_name"
ATTR_SERVICE_MODE = "service_mode"
ATTR_LATITUDE = "latitude"
ATTR_LONGITUDE = "longitude"
ATTR_PREVIOUS_PRICE = "previous_price"
ATTR_PRICE_CHANGED_AT = "price_changed_at"
ATTR_PRICE_DELTA = "price_delta"
ATTR_PRICE_DIRECTION = "price_direction"
ATTR_PRICE_IS_STALE = "price_is_stale"

SERVICE_FORCE_CSV_UPDATE = "force_csv_update"
SERVICE_CLEAR_CACHE = "clear_cache"
SERVICE_CLEAR_STATION_CACHE = "clear_station_cache"
SERVICE_COMPARE_STATIONS = "compare_stations"
SERVICE_REFRESH_PRICES = "refresh_prices"
SERVICE_SEARCH_REGISTRY = "search_registry"

CONF_TRACKED_FUELS = "tracked_fuels"
CONF_TRACKED_SERVICE_MODES = "tracked_service_modes"

CONF_MARKET_SUMMARY_ENABLED = "market_summary_enabled"
CONF_MARKET_SUMMARY_FUELS = "market_summary_fuels"
CONF_MARKET_SUMMARY_SERVICE_MODE = "market_summary_service_mode"
CONF_MARKET_SUMMARY_EXCLUDE_STALE = "market_summary_exclude_stale"
DEFAULT_MARKET_SUMMARY_ENABLED = True
DEFAULT_MARKET_SUMMARY_SERVICE_MODE = ServiceMode.ANY
DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE = False
MARKET_SUMMARY_FUELS = {
    "benzina": "Benzina",
    "gasolio": "Gasolio",
    "gpl": "GPL",
    "metano": "Metano",
}


STATION_SERVICE_KEYS = {
    "1": "food_beverage",
    "2": "workshop",
    "3": "parking",
    "4": "dump_station",
    "5": "playground",
    "6": "atm",
    "7": "disabled_access",
    "8": "wifi",
    "9": "tire_service",
    "10": "car_wash",
    "11": "ev_charging",
}
