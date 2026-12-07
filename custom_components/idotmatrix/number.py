"""Number platform for per-device iDotMatrix rotation interval."""

from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    DOMAIN,
    MAX_ROTATION_INTERVAL_MIN,
    MIN_ROTATION_INTERVAL_MIN,
)
from .hub import IDotMatrixHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up iDotMatrix number entities."""
    hub: IDotMatrixHub = entry.runtime_data
    async_add_entities([IDotMatrixRotationIntervalNumber(hub)])


class IDotMatrixRotationIntervalNumber(RestoreNumber):
    """Per-panel rotation interval slider/box in minutes (1–60)."""

    _attr_has_entity_name = True
    _attr_name = "Rotation Interval"
    _attr_icon = "mdi:timer-outline"
    _attr_native_min_value = float(MIN_ROTATION_INTERVAL_MIN)
    _attr_native_max_value = float(MAX_ROTATION_INTERVAL_MIN)
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "min"
    _attr_mode = NumberMode.BOX
    _attr_should_poll = False

    def __init__(self, hub: IDotMatrixHub) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_rotation_interval"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.mac)},
            connections={(dr.CONNECTION_BLUETOOTH, hub.mac)},
            name=hub.name,
            manufacturer="iDotMatrix (JieLi TR2306H101-7)",
            model="32x32 RGB LED Matrix",
        )

    @property
    def native_value(self) -> float | None:
        return float(self._hub.rotation_interval_min)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_data = await self.async_get_last_number_data()
        if last_data is not None and last_data.native_value is not None:
            clamped = max(
                MIN_ROTATION_INTERVAL_MIN,
                min(MAX_ROTATION_INTERVAL_MIN, int(round(last_data.native_value))),
            )
            self._hub.restore_rotation_interval(clamped)
        self.async_on_remove(self._hub.async_add_listener(self._handle_update))
        self.async_write_ha_state()

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        await self._hub.async_set_rotation_interval(int(round(value)))
