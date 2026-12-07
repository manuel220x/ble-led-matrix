"""Sensor platform reporting current display mode and diagnostics for iDotMatrix."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .hub import IDotMatrixHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up iDotMatrix sensor entity."""
    hub: IDotMatrixHub = entry.runtime_data
    async_add_entities([IDotMatrixModeSensor(hub)])


class IDotMatrixModeSensor(SensorEntity):
    """Exposes current active mode and metadata attributes."""

    _attr_has_entity_name = True
    _attr_name = "Mode"
    _attr_icon = "mdi:information-outline"

    def __init__(self, hub: IDotMatrixHub) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_mode"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.mac)},
            connections={(dr.CONNECTION_BLUETOOTH, hub.mac)},
            name=hub.name,
            manufacturer="iDotMatrix (JieLi TR2306H101-7)",
            model="32x32 RGB LED Matrix",
        )

    @property
    def native_value(self) -> str:
        return self._hub.active_mode

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "asleep_by_schedule": self._hub.asleep_by_schedule,
            "active_screen": self._hub.active_screen,
            "firmware_version": self._hub.firmware_version,
            "mac_address": self._hub.mac,
            "last_updated": self._hub.last_updated,
            "last_error": self._hub.last_error,
            "sprite_title": self._hub.last_sprite_title,
            "sprite_topic": self._hub.last_sprite_topic,
            "sprite_source": self._hub.last_sprite_source,
            "sprite_db_count": self._hub.sprite_db_count,
            "sprite_db_remaining": self._hub.sprite_db_remaining,
            "sprite_db_updated": self._hub.sprite_db_updated,
            "rotation_mode": self._hub.rotation_mode,
            "auto_rotate": self._hub.auto_rotate,
            "rotation_interval_min": self._hub.rotation_interval_min,
            "rotation_sprite_topic": self._hub.sprite_topic,
        }

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._hub.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()
