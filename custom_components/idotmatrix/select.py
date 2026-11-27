"""Select platform for switching active iDotMatrix dashboard screens."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, SCREEN_OPTIONS
from .hub import IDotMatrixHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up iDotMatrix select entity."""
    hub: IDotMatrixHub = entry.runtime_data
    async_add_entities([IDotMatrixScreenSelect(hub)])


class IDotMatrixScreenSelect(SelectEntity):
    """Allows quick manual switching between built-in dashboard screens."""

    _attr_has_entity_name = True
    _attr_name = "Screen"
    _attr_options = SCREEN_OPTIONS
    _attr_icon = "mdi:monitor-dashboard"

    def __init__(self, hub: IDotMatrixHub) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_screen"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.mac)},
            connections={(dr.CONNECTION_BLUETOOTH, hub.mac)},
            name=hub.name,
            manufacturer="iDotMatrix (JieLi TR2306H101-7)",
            model="32x32 RGB LED Matrix",
        )

    @property
    def current_option(self) -> str | None:
        return self._hub.active_screen

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._hub.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        await self._hub.async_select_screen(option)
