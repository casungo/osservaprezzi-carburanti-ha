"""API helper functions for Osservaprezzi Carburanti."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC
from email.utils import parsedate_to_datetime
from math import ceil, isfinite
from typing import TYPE_CHECKING, cast
from urllib.parse import quote

import aiohttp
from multidict import CIMultiDict, CIMultiDictProxy
from yarl import URL

from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import (
    API_REQUEST_INTERVAL_SECONDS,
    BASE_URL,
    DEFAULT_HEADERS,
    STATION_ENDPOINT,
)
from .data_helpers import clean_text
from .runtime import get_domain_data

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.core import HomeAssistant

    from .models import StationPayload

_LOGGER = logging.getLogger(__name__)
MAX_RETRY_AFTER_SECONDS = 300
INTERACTIVE_MAX_WAIT_SECONDS = 10.0
STATION_NOT_FOUND_STATUSES = frozenset({404, 410})
REQUIRED_FUEL_FIELDS = frozenset({"name", "price", "fuelId", "isSelf", "serviceAreaId"})


class InvalidStationPayloadError(aiohttp.ClientError):
    """Raised when a successful station response has an unusable structure."""


def normalize_station_data(data: object, station_id: str) -> StationPayload:
    """Validate and normalize the station fields consumed by the integration."""
    if not isinstance(data, dict):
        raise InvalidStationPayloadError("station response is not a mapping")

    response_id = data.get("id")
    if (
        isinstance(response_id, bool)
        or not isinstance(response_id, (int, str))
        or str(response_id) != str(station_id)
    ):
        raise InvalidStationPayloadError("station response has an invalid id")
    if not isinstance(data.get("name"), str) or not data["name"].strip():
        raise InvalidStationPayloadError("station response has an invalid name")

    normalized = dict(data)
    for key in ("fuels", "services", "orariapertura"):
        value = data.get(key)
        if value is None:
            normalized[key] = []
        elif not isinstance(value, list):
            raise InvalidStationPayloadError(f"station response {key} is not a list")

    normalized_fuels: list[dict[str, object]] = []
    for fuel in normalized["fuels"]:
        if (
            not isinstance(fuel, dict)
            or not fuel.keys() >= REQUIRED_FUEL_FIELDS
            or not isinstance(fuel.get("name"), str)
            or (cleaned_name := clean_text(fuel.get("name"))) is None
            or not isinstance(fuel.get("isSelf"), bool)
            or not _is_valid_fuel_price(fuel.get("price"))
        ):
            raise InvalidStationPayloadError("station response contains an invalid fuel")
        normalized_fuels.append(
            fuel if fuel["name"] == cleaned_name else {**fuel, "name": cleaned_name}
        )
    normalized["fuels"] = normalized_fuels
    if not all(isinstance(item, dict) for item in normalized["orariapertura"]):
        raise InvalidStationPayloadError("station response contains invalid opening hours")
    if not all(
        isinstance(item, (dict, int, str)) and not isinstance(item, bool)
        for item in normalized["services"]
    ):
        raise InvalidStationPayloadError("station response contains an invalid service")

    return cast("StationPayload", normalized)


def _is_valid_fuel_price(value: object) -> bool:
    """Return whether an API fuel price is a finite, non-negative number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return isfinite(float(value)) and value >= 0
    except OverflowError, TypeError, ValueError:
        return False


def parse_retry_after_seconds(headers: Mapping[str, str] | None) -> int | None:
    """Return the positive, capped delay from a Retry-After header."""
    retry_after = headers.get("Retry-After") if headers is not None else None
    if not retry_after:
        return None

    try:
        seconds = float(retry_after)
    except TypeError, ValueError, OverflowError:
        seconds = None
    if seconds is not None and isfinite(seconds):
        parsed_delay = int(seconds)
        if parsed_delay > 0:
            return min(parsed_delay, MAX_RETRY_AFTER_SECONDS)
    try:
        retry_at = parsedate_to_datetime(retry_after)
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=UTC)
        now = dt_util.now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        delay = (retry_at.astimezone(UTC) - now.astimezone(UTC)).total_seconds()
    except TypeError, ValueError, OverflowError, IndexError:
        return None
    if isfinite(delay) and delay > 0:
        return min(ceil(delay), MAX_RETRY_AFTER_SECONDS)
    return None


async def fetch_station_data(
    hass: HomeAssistant,
    station_id: str,
    timeout: int = 30,  # noqa: ASYNC109 - passed to the HTTP client
    *,
    max_wait: float | None = None,
) -> StationPayload:
    """Fetch station data from the API.

    Args:
        hass: Home Assistant instance
        station_id: The station ID to fetch
        timeout: Request timeout in seconds
        max_wait: Maximum delay to accept while waiting for a request slot

    Returns:
        The station data as a dictionary

    Raises:
        aiohttp.ClientResponseError: If the API returns an error status or backoff exceeds max_wait
        aiohttp.ClientError: If there's a connection error
    """
    session = async_get_clientsession(hass)
    encoded_station_id = quote(str(station_id).strip(), safe="")
    url = f"{BASE_URL}{STATION_ENDPOINT.format(station_id=encoded_station_id)}"

    _LOGGER.debug("Fetching station data from: %s", url)

    await _wait_for_request_slot(hass, url, max_wait=max_wait)
    _request_limit(hass).total_requests += 1
    async with session.get(
        url,
        headers=DEFAULT_HEADERS,
        timeout=aiohttp.ClientTimeout(
            total=timeout,
            connect=min(10, timeout),
            sock_read=min(20, timeout),
        ),
    ) as response:
        _LOGGER.debug("Station API response for %s: status=%s", station_id, response.status)

        if response.status == 200:
            try:
                data = await response.json()
            except json.JSONDecodeError as err:
                raise InvalidStationPayloadError(
                    f"Invalid JSON in station response: {err}"
                ) from err
            if _LOGGER.isEnabledFor(logging.DEBUG):
                values = data.values() if isinstance(data, dict) else (data,)
                collection_counts = {
                    "lists": sum(isinstance(value, list) for value in values),
                    "mappings": sum(isinstance(value, dict) for value in values),
                }
                _LOGGER.debug(
                    "Station API response for %s: status=%s, payload_type=%s, "
                    "field_count=%s, collection_counts=%s",
                    station_id,
                    response.status,
                    type(data).__name__,
                    len(data) if isinstance(data, dict) else "n/a",
                    collection_counts,
                )
            try:
                return normalize_station_data(data, station_id)
            except InvalidStationPayloadError as err:
                _LOGGER.debug("Invalid station API response structure: %s", err)
                raise
        if response.status in STATION_NOT_FOUND_STATUSES:
            raise aiohttp.ClientResponseError(
                request_info=response.request_info,
                history=response.history,
                status=response.status,
                message=f"Station with ID {station_id} not found",
                headers=response.headers,
            )
        if response.status == 429:
            retry_after = parse_retry_after_seconds(response.headers)
            backoff = retry_after or API_REQUEST_INTERVAL_SECONDS * 2
            await _apply_rate_limit_backoff(hass, backoff)
            _LOGGER.debug("Applied a shared station API backoff of %s seconds", backoff)
            raise aiohttp.ClientResponseError(
                request_info=response.request_info,
                history=response.history,
                status=response.status,
                message="Rate limit exceeded. Please try again later.",
                headers=response.headers,
            )
        raise aiohttp.ClientResponseError(
            request_info=response.request_info,
            history=response.history,
            status=response.status,
            message=f"Service error: {response.status} - {response.reason}",
            headers=response.headers,
        )


class _RequestLimit:
    """Request timing shared by one Home Assistant instance."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.slot_lock = asyncio.Lock()
        self.next_allowed = 0.0
        self.backoff_until = 0.0
        self.rate_limit_429_count = 0
        self.total_requests = 0

    @property
    def backoff_remaining_seconds(self) -> float:
        """Return the remaining time from upstream 429 responses."""
        return max(0.0, self.backoff_until - time.monotonic())


def _request_limit(hass: HomeAssistant) -> _RequestLimit:
    domain_data = get_domain_data(hass)
    if domain_data.api_request_limit is None:
        domain_data.api_request_limit = _RequestLimit()
    return domain_data.api_request_limit


def api_request_status(hass: HomeAssistant) -> dict[str, int | float | bool]:
    """Return aggregate API request statistics for diagnostics."""
    limit = _request_limit(hass)
    remaining = limit.backoff_remaining_seconds
    return {
        "rate_limit_429_count": limit.rate_limit_429_count,
        "backoff_active": remaining > 0,
        "backoff_remaining_seconds": remaining,
        "total_requests": limit.total_requests,
    }


def api_backoff_remaining_seconds(hass: HomeAssistant) -> float:
    """Return the shared 429 backoff without counting ordinary request spacing."""
    return _request_limit(hass).backoff_remaining_seconds


async def _apply_rate_limit_backoff(hass: HomeAssistant, delay_seconds: float) -> None:
    """Defer new station requests until at least the requested deadline."""
    limit = _request_limit(hass)
    async with limit.lock:
        limit.rate_limit_429_count += 1
        limit.backoff_until = max(limit.backoff_until, time.monotonic() + delay_seconds)
        limit.next_allowed = max(limit.next_allowed, limit.backoff_until)


def _rate_limit_exceeded_error(url: str) -> aiohttp.ClientResponseError:
    """Build a synthetic 429 error when waiting would exceed max_wait."""
    request_url = URL(url)
    return aiohttp.ClientResponseError(
        request_info=aiohttp.RequestInfo(
            url=request_url,
            method="GET",
            headers=CIMultiDictProxy(CIMultiDict(DEFAULT_HEADERS)),
            real_url=request_url,
        ),
        history=(),
        status=429,
        message="Rate limit exceeded. Please try again later.",
    )


async def _wait_for_request_slot(
    hass: HomeAssistant, url: str, *, max_wait: float | None = None
) -> None:
    """Reserve an outbound request slot in FIFO order without holding locks during I/O."""
    limit = _request_limit(hass)
    if (
        max_wait is not None
        and limit.backoff_until > 0.0
        and limit.backoff_remaining_seconds > max_wait
    ):
        raise _rate_limit_exceeded_error(url)
    async with limit.slot_lock:
        while True:
            async with limit.lock:
                now = time.monotonic()
                wait_time = limit.next_allowed - now
                if wait_time <= 0:
                    limit.next_allowed = now + API_REQUEST_INTERVAL_SECONDS
                    return
            if max_wait is not None and wait_time > max_wait:
                _LOGGER.debug(
                    "Skipping station API request to %s: %.2fs wait exceeds %.2fs limit",
                    url,
                    wait_time,
                    max_wait,
                )
                raise _rate_limit_exceeded_error(url)
            _LOGGER.debug(
                "Waiting %.2fs before requesting %s to avoid API bursts",
                wait_time,
                url,
            )
            # Recheck the deadline after sleeping in case a 429 extended it.
            await asyncio.sleep(wait_time)
