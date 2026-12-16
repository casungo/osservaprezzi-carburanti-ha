"""Shared test fixtures and mock helpers."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4


class _MockEntity:
    """Minimal Home Assistant entity test double."""

    hass = None

    async def async_added_to_hass(self):
        """Mock add hook."""

    async def async_will_remove_from_hass(self):
        """Mock remove hook."""


@dataclass
class _MockSensorEntityDescription:
    key: str
    translation_key: str
    entity_category: str
    icon: str | None = None
    entity_registry_enabled_default: bool = True


class _MockSensorEntity(_MockEntity):
    """Minimal sensor entity test double."""

    _attr_should_poll = True

    @property
    def should_poll(self) -> bool:
        """Return the configured Home Assistant sensor polling behavior."""
        return self._attr_should_poll


@dataclass
class _MockBinarySensorEntityDescription:
    key: str
    translation_key: str
    entity_category: str
    entity_registry_enabled_default: bool
    icon: str | None = None


class _MockBinarySensorEntity(_MockEntity):
    """Minimal binary sensor entity test double."""


class _MockEventEntity(_MockEntity):
    """Minimal event entity test double."""

    def _trigger_event(self, event_type, event_attributes):
        """Mock event hook."""

    def async_on_remove(self, unsubscribe):
        """Mock removal callback registration."""

    def async_write_ha_state(self):
        """Mock state write."""


class _MockCoordinatorEntity(_MockEntity):
    """Minimal coordinator entity test double."""

    @classmethod
    def __class_getitem__(cls, item):
        return cls

    def __init__(self, coordinator=None, *args, **kwargs):
        """Store coordinator and hass like Home Assistant's CoordinatorEntity."""
        self.config_entry = kwargs.get("config_entry")
        self.coordinator = coordinator
        self.hass = coordinator if args or kwargs else getattr(coordinator, "hass", None)
        self.data = None

    def _handle_coordinator_update(self):
        """Mock the base coordinator entity state-write callback."""

    @property
    def available(self) -> bool:
        """Mirror CoordinatorEntity.available using last_update_success."""
        return bool(getattr(self.coordinator, "last_update_success", True))

    async def async_shutdown(self):
        """Mock shutdown hook."""


class _SentinelHomeAssistantError(Exception):
    """Stands in for homeassistant.exceptions.HomeAssistantError."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args)
        self.translation_domain = kwargs.get("translation_domain")
        self.translation_key = kwargs.get("translation_key")
        self.translation_placeholders = kwargs.get("translation_placeholders")


class _SentinelServiceValidationError(_SentinelHomeAssistantError):
    """Stands in for ServiceValidationError."""


class _SentinelUpdateFailed(_SentinelHomeAssistantError):
    """Stands in for homeassistant.helpers.update_coordinator.UpdateFailed."""


class _SentinelConfigEntryNotReady(_SentinelHomeAssistantError):
    """Stands in for homeassistant.exceptions.ConfigEntryNotReady."""


class _MockConfigFlow:
    """Minimal config flow test double."""

    def __class_getitem__(cls, parameters):
        return cls

    def add_suggested_values_to_schema(self, schema, values):
        """Leave schemas intact in lightweight tests."""
        return schema

    def __init_subclass__(cls, **kwargs):
        """Accept Home Assistant's domain keyword during subclassing."""
        super().__init_subclass__()


class _MockOptionsFlow(_MockConfigFlow):
    """Minimal options flow test double."""

    def __init__(self, config_entry=None):
        """Store the config entry like Home Assistant's options flow base."""
        self.config_entry = config_entry
        self.options = getattr(config_entry, "options", {}) if config_entry else {}

    def async_show_form(self, **kwargs):
        return {"type": "form", **kwargs}

    def async_create_entry(self, **kwargs):
        return {"type": "create_entry", **kwargs}


@dataclass
class _MockConfigSubentry:
    data: dict
    subentry_type: str
    title: str
    unique_id: str | None
    subentry_id: str = ""

    def __post_init__(self):
        if not self.subentry_id:
            self.subentry_id = uuid4().hex


class _MockConfigSubentryFlow(_MockConfigFlow):
    """Minimal station flow with entry and reconfiguration accessors."""

    def _get_entry(self):
        return self.config_entry

    def _get_reconfigure_subentry(self):
        return self.config_entry.subentries[self.context["subentry_id"]]

    def async_create_entry(self, **kwargs):
        return {"type": "create_entry", **kwargs}

    def async_update_and_abort(self, entry, subentry, **kwargs):
        self.hass.config_entries.async_update_subentry(
            entry,
            subentry,
            data=kwargs.get("data", {**subentry.data, **kwargs.get("data_updates", {})}),
            title=kwargs.get("title", subentry.title),
            unique_id=kwargs.get("unique_id", subentry.unique_id),
        )
        return {"type": "abort", "reason": "reconfigure_successful"}


class _MockConfigEntries:
    """In-memory subentry operations for lightweight tests."""

    def async_add_subentry(self, entry, subentry):
        entry.subentries[subentry.subentry_id] = subentry
        return True

    def async_update_subentry(self, entry, subentry, **changes):
        for key, value in changes.items():
            setattr(subentry, key, value)
        return True

    def async_remove_subentry(self, entry, subentry_id):
        del entry.subentries[subentry_id]
        return True


class _MockAddConfigEntryEntitiesCallback:
    """Record entity additions with their station association."""

    def __init__(self):
        self.calls = []

    def __call__(self, entities, update_before_add=False, *, config_subentry_id=None):
        self.calls.append((list(entities), update_before_add, config_subentry_id))


def _json_loads_object(raw):
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def _async_register_admin_service(hass, domain, service, handler, schema=None):
    hass.services.async_register(domain, service, handler, admin_only=True, schema=schema)


def _mock_ha_modules():
    ha_modules = [
        "homeassistant",
        "homeassistant.components",
        "homeassistant.components.diagnostics",
        "homeassistant.components.device_automation",
        "homeassistant.components.device_automation.exceptions",
        "homeassistant.components.homeassistant.triggers",
        "homeassistant.components.repairs",
        "homeassistant.components.sensor",
        "homeassistant.components.button",
        "homeassistant.components.event",
        "homeassistant.components.binary_sensor",
        "homeassistant.components.binary_sensor.const",
        "homeassistant.config_entries",
        "homeassistant.core",
        "homeassistant.helpers",
        "homeassistant.helpers.config_validation",
        "homeassistant.helpers.condition",
        "homeassistant.helpers.trigger",
        "homeassistant.helpers.device_registry",
        "homeassistant.helpers.entity",
        "homeassistant.helpers.entity_registry",
        "homeassistant.helpers.entity_platform",
        "homeassistant.helpers.selector",
        "homeassistant.helpers.issue_registry",
        "homeassistant.helpers.service",
        "homeassistant.helpers.storage",
        "homeassistant.helpers.target",
        "homeassistant.helpers.update_coordinator",
        "homeassistant.helpers.typing",
        "homeassistant.helpers.aiohttp_client",
        "homeassistant.helpers.event",
        "homeassistant.helpers.json",
        "homeassistant.util.json",
        "homeassistant.util",
        "homeassistant.util.dt",
        "homeassistant.util.hass_dict",
        "homeassistant.const",
        "homeassistant.exceptions",
        "homeassistant.data_entry_flow",
        "voluptuous",
    ]
    for mod_name in ha_modules:
        if mod_name not in sys.modules:
            sys.modules[mod_name] = MagicMock()

    sys.modules[
        "homeassistant.components.device_automation.exceptions"
    ].InvalidDeviceAutomationConfig = _SentinelHomeAssistantError
    sys.modules["homeassistant.components.repairs"].RepairsFlow = _MockConfigFlow
    sys.modules["homeassistant.components.button"].ButtonEntity = _MockEntity
    sys.modules["homeassistant.components.event"].EventEntity = _MockEventEntity
    sys.modules[
        "homeassistant.components.sensor"
    ].SensorEntityDescription = _MockSensorEntityDescription
    sys.modules["homeassistant.components.sensor"].SensorEntity = _MockSensorEntity
    sys.modules["homeassistant.components.sensor"].SensorDeviceClass = MagicMock(
        TIMESTAMP="timestamp"
    )
    sys.modules["homeassistant.components.sensor"].SensorStateClass = MagicMock(
        MEASUREMENT="measurement"
    )
    sys.modules[
        "homeassistant.components.binary_sensor.const"
    ].BinarySensorDeviceClass = SimpleNamespace(PROBLEM="problem")
    sys.modules[
        "homeassistant.components.binary_sensor"
    ].BinarySensorEntity = _MockBinarySensorEntity
    sys.modules[
        "homeassistant.components.binary_sensor"
    ].BinarySensorEntityDescription = _MockBinarySensorEntityDescription
    sys.modules["homeassistant.components.diagnostics"].async_redact_data = lambda data, keys: {
        key: "**REDACTED**" if key in keys else value for key, value in data.items()
    }
    sys.modules[
        "homeassistant.helpers.update_coordinator"
    ].CoordinatorEntity = _MockCoordinatorEntity
    sys.modules[
        "homeassistant.helpers.update_coordinator"
    ].DataUpdateCoordinator = _MockCoordinatorEntity
    sys.modules["homeassistant.helpers.update_coordinator"].UpdateFailed = _SentinelUpdateFailed
    sys.modules[
        "homeassistant.helpers.service"
    ].async_register_admin_service = _async_register_admin_service
    sys.modules["homeassistant.helpers.issue_registry"].IssueSeverity = MagicMock(
        ERROR="error", WARNING="warning"
    )
    store_cls = MagicMock()
    store_cls.return_value.async_remove = AsyncMock()
    sys.modules["homeassistant.helpers.storage"].Store = store_cls
    sys.modules["homeassistant.helpers.storage"].STORAGE_DIR = ".storage"
    sys.modules["homeassistant.helpers.issue_registry"].async_create_issue = MagicMock()
    sys.modules["homeassistant.helpers.issue_registry"].async_delete_issue = MagicMock()
    sys.modules["homeassistant.helpers.issue_registry"].async_get = MagicMock(
        return_value=MagicMock(issues={})
    )
    sys.modules["homeassistant.helpers.device_registry"].DeviceEntryType = MagicMock(
        SERVICE="service"
    )
    sys.modules["homeassistant.helpers.entity_registry"].async_entries_for_device = MagicMock(
        return_value=[]
    )
    sys.modules["homeassistant.helpers.device_registry"].DeviceInfo = dict
    sys.modules["homeassistant.helpers.entity"].DeviceInfo = dict
    entity_category = MagicMock(DIAGNOSTIC="diagnostic", CONFIG="config")
    sys.modules["homeassistant.const"].EntityCategory = entity_category
    sys.modules["homeassistant.const"].MAJOR_VERSION = 2026
    sys.modules["homeassistant.const"].MINOR_VERSION = 3
    sys.modules["homeassistant.const"].__version__ = "2026.3.0"
    sys.modules["homeassistant.const"].MATCH_ALL = "*"
    sys.modules["homeassistant.helpers.entity"].EntityCategory = entity_category
    sys.modules["homeassistant.helpers.typing"].StateType = object
    sys.modules["homeassistant.const"].Platform = MagicMock(
        SENSOR="sensor",
        BUTTON="button",
        EVENT="event",
        BINARY_SENSOR="binary_sensor",
    )
    sys.modules["homeassistant.exceptions"].HomeAssistantError = _SentinelHomeAssistantError
    sys.modules["homeassistant.exceptions"].ServiceValidationError = _SentinelServiceValidationError
    sys.modules["homeassistant.exceptions"].ConfigEntryNotReady = _SentinelConfigEntryNotReady
    sys.modules["homeassistant.data_entry_flow"].FlowResult = dict
    sys.modules["homeassistant.data_entry_flow"].FlowContext = dict
    sys.modules["homeassistant.data_entry_flow"].FlowHandler = _MockConfigFlow
    for name in ("ConfigFlowContext", "SubentryFlowContext", "SubentryFlowResult"):
        setattr(sys.modules["homeassistant.config_entries"], name, dict)
    sys.modules["homeassistant.config_entries"].ConfigEntry = _MockCoordinatorEntity
    sys.modules["homeassistant.config_entries"].ConfigFlow = _MockConfigFlow
    sys.modules["homeassistant.config_entries"].ConfigSubentry = _MockConfigSubentry
    sys.modules["homeassistant.config_entries"].ConfigSubentryData = dict
    sys.modules["homeassistant.config_entries"].ConfigSubentryFlow = _MockConfigSubentryFlow
    sys.modules["homeassistant.config_entries"].ConfigEntries = _MockConfigEntries
    sys.modules["homeassistant.config_entries"].SOURCE_RECONFIGURE = "reconfigure"
    sys.modules["homeassistant.config_entries"].ConfigFlowResult = dict
    sys.modules["homeassistant.config_entries"].OptionsFlow = _MockOptionsFlow
    sys.modules["homeassistant.config_entries"].SOURCE_IMPORT = "import"
    sys.modules["homeassistant.core"].Event = object
    sys.modules["homeassistant.core"].callback = lambda f: f
    sys.modules["homeassistant.helpers.selector"].SelectOptionDict = dict
    for name in (
        "LocationSelector",
        "EntitySelector",
        "BooleanSelector",
        "AreaSelector",
        "LabelSelector",
        "TextSelector",
    ):
        setattr(sys.modules["homeassistant.helpers.selector"], name, MagicMock)
    for name in ("LocationSelectorConfig", "EntitySelectorConfig"):
        setattr(sys.modules["homeassistant.helpers.selector"], name, dict)
    sys.modules["homeassistant.helpers.selector"].SelectSelector = MagicMock
    sys.modules["homeassistant.helpers.selector"].SelectSelectorConfig = dict

    sys.modules["homeassistant"].config_entries = sys.modules["homeassistant.config_entries"]
    sys.modules["homeassistant"].core = sys.modules["homeassistant.core"]
    sys.modules["homeassistant"].exceptions = sys.modules["homeassistant.exceptions"]
    sys.modules["homeassistant"].const = sys.modules["homeassistant.const"]
    sys.modules["homeassistant"].util = sys.modules["homeassistant.util"]
    sys.modules["homeassistant.util"].dt = sys.modules["homeassistant.util.dt"]

    class HassKey(str):
        __class_getitem__ = classmethod(lambda cls, _item: cls)

    sys.modules["homeassistant.util.hass_dict"].HassKey = HassKey
    sys.modules["homeassistant.util.hass_dict"].HassDict = dict
    # Explicit attributes let monkeypatch restore shared mocks between tests.
    for name in ("parse_datetime", "get_default_time_zone"):
        setattr(sys.modules["homeassistant.util.dt"], name, MagicMock())
    # Identity conversions keep real datetime arithmetic and strftime working.
    sys.modules["homeassistant.util.dt"].as_local = lambda value: value
    sys.modules["homeassistant.util.dt"].as_utc = lambda value: value
    sys.modules["homeassistant.util.dt"].now = MagicMock(
        return_value=datetime(2026, 10, 18, 12, tzinfo=UTC)
    )
    sys.modules["homeassistant.util.dt"].utcnow = MagicMock(
        return_value=datetime(2026, 10, 18, 12, tzinfo=UTC)
    )
    sys.modules["homeassistant.helpers.device_registry"].async_get = MagicMock()
    sys.modules["homeassistant.helpers.device_registry"].async_entries_for_config_entry = MagicMock(
        return_value=[]
    )
    sys.modules["homeassistant.helpers.target"].TargetSelection = dict
    sys.modules["homeassistant.helpers.target"].async_extract_referenced_entity_ids = MagicMock()
    sys.modules["homeassistant.helpers.entity_registry"].async_get = MagicMock()
    sys.modules["homeassistant.helpers.entity_registry"].async_entries_for_config_entry = (
        lambda registry, entry_id: [
            entity for entity in registry.entities.values() if entity.config_entry_id == entry_id
        ]
    )
    sys.modules["homeassistant.helpers.entity_platform"].async_get_platforms = MagicMock()
    sys.modules[
        "homeassistant.helpers.entity_platform"
    ].AddConfigEntryEntitiesCallback = _MockAddConfigEntryEntitiesCallback
    sys.modules["voluptuous"].Required = MagicMock()
    sys.modules["homeassistant"].helpers = sys.modules["homeassistant.helpers"]
    sys.modules["homeassistant.helpers"].entity_platform = sys.modules[
        "homeassistant.helpers.entity_platform"
    ]
    sys.modules["homeassistant.helpers"].device_registry = sys.modules[
        "homeassistant.helpers.device_registry"
    ]
    sys.modules["homeassistant.helpers"].entity_registry = sys.modules[
        "homeassistant.helpers.entity_registry"
    ]
    sys.modules["homeassistant.helpers"].issue_registry = sys.modules[
        "homeassistant.helpers.issue_registry"
    ]
    sys.modules["homeassistant.helpers"].storage = sys.modules["homeassistant.helpers.storage"]
    sys.modules["homeassistant.helpers"].aiohttp_client = sys.modules[
        "homeassistant.helpers.aiohttp_client"
    ]
    sys.modules["homeassistant.helpers"].config_validation = sys.modules[
        "homeassistant.helpers.config_validation"
    ]
    sys.modules["homeassistant.helpers.config_validation"].empty_config_schema = lambda domain: (
        MagicMock()
    )
    sys.modules["homeassistant.helpers.event"].async_call_later = MagicMock()
    sys.modules["homeassistant.helpers.json"].json_bytes = lambda data: json.dumps(
        data, ensure_ascii=False, separators=(",", ":")
    ).encode()
    sys.modules["homeassistant.util.json"].json_loads_object = _json_loads_object
    sys.modules["homeassistant.helpers"].event = sys.modules["homeassistant.helpers.event"]
    sys.modules["homeassistant.helpers"].update_coordinator = sys.modules[
        "homeassistant.helpers.update_coordinator"
    ]


_mock_ha_modules()
