"""Schema backends for Home Assistant integration entry points.

FlowHandler expects Probatio forms from Home Assistant 2026.10 onward.
Device automation and service registration accept Voluptuous schemas through
Home Assistant's custom integration compatibility layer.
"""

from __future__ import annotations

import voluptuous as automation_schema

from homeassistant.const import MAJOR_VERSION, MINOR_VERSION

__all__ = ["automation_schema", "flow_schema"]

if (MAJOR_VERSION, MINOR_VERSION) >= (2026, 10):
    import probatio as flow_schema
else:
    import voluptuous as flow_schema  # type: ignore[no-redef]
