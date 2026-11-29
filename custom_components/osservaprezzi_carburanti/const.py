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
SUBENTRY_TYPE_STATION = "station"
CONF_MIGRATED_TO_HUB = "_migrated_to_hub"
EVENT_PRICE_CHANGED = "osservaprezzi_carburanti_price_changed"

# Station config
CONF_STATION_ID = "station_id"

# Options
CONF_CRON_EXPRESSION = "cron_expression"
CONF_PRICE_STALE_HOURS = "price_stale_hours"
DEFAULT_CRON_EXPRESSION = "30 8 * * *"  # Daily at 08:30
DEFAULT_PRICE_STALE_HOURS = 24
PRICE_STALE_HOUR_OPTIONS = (6, 12, 24, 48, 72, 168)

# API
BASE_URL = "https://carburanti.mise.gov.it/ospzApi"
STATION_ENDPOINT = "/registry/servicearea/{station_id}"
API_REQUEST_INTERVAL_SECONDS = 2

# CSV data source
CSV_URL = "https://www.mimit.gov.it/images/exportCSV/anagrafica_impianti_attivi.csv"
CSV_UPDATE_INTERVAL = 24  # hours

# Additional services mapping
ADDITIONAL_SERVICES = {
    "1": {
        "name": "Food&Beverage",
        "icon": "mdi:food",
    },
    "2": {
        "name": "Officina",
        "icon": "mdi:car-wrench",
    },
    "3": {
        "name": "Sosta Camper/Tir",
        "icon": "mdi:truck",
    },
    "4": {
        "name": "Scarico per camper",
        "icon": "mdi:water-pump",
    },
    "5": {
        "name": "Area bambini",
        "icon": "mdi:human-child",
    },
    "6": {
        "name": "Bancomat",
        "icon": "mdi:cash-multiple",
    },
    "7": {
        "name": "Servizi per disabili",
        "icon": "mdi:wheelchair-accessibility",
    },
    "8": {
        "name": "Wi-Fi",
        "icon": "mdi:wifi",
    },
    "9": {
        "name": "Gommista",
        "icon": "mdi:tire",
    },
    "10": {
        "name": "Autolavaggio",
        "icon": "mdi:car-wash",
    },
    "11": {
        "name": "Ricarica elettrica",
        "icon": "mdi:ev-station",
    },
}

# Map service IDs to translation keys for entity localization
SERVICE_ID_TO_TRANSLATION_KEY = {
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

# Headers for API calls
DEFAULT_HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
    "Connection": "keep-alive",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36",
}

# Sensor attributes
ATTR_STATION_NAME = "station_name"
ATTR_STATION_ADDRESS = "station_address"
ATTR_STATION_BRAND = "station_brand"
ATTR_LAST_UPDATE = "last_update"
ATTR_VALIDITY_DATE = "validity_date"
ATTR_FUEL_TYPE_NAME = "fuel_type_name"
ATTR_IS_SELF = "is_self_service"
ATTR_LATITUDE = "latitude"
ATTR_LONGITUDE = "longitude"
ATTR_PREVIOUS_PRICE = "previous_price"
ATTR_PRICE_CHANGED_AT = "price_changed_at"
ATTR_PRICE_DELTA = "price_delta"
ATTR_PRICE_DIRECTION = "price_direction"
ATTR_PRICE_IS_STALE = "price_is_stale"

SERVICE_FORCE_CSV_UPDATE = "force_csv_update"
SERVICE_CLEAR_CACHE = "clear_cache"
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
DEFAULT_MARKET_SUMMARY_EXCLUDE_STALE = True
MARKET_SUMMARY_FUELS = {
    "benzina": "Benzina",
    "gasolio": "Gasolio",
    "gpl": "GPL",
    "metano": "Metano",
}
