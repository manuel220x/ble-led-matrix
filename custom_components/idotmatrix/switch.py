"""Switch platform for iDotMatrix orientation and per-device sleep schedule."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN
from .hub import IDotMatrixHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up iDotMatrix switch entities."""
    hub: IDotMatrixHub = entry.runtime_data
    async_add_entities(
        [
            IDotMatrixFlipSwitch(hub),
            IDotMatrixSleepScheduleSwitch(hub),
            IDotMatrixAutoRotateSwitch(hub),
        ]
    )


class IDotMatrixFlipSwitch(SwitchEntity):
    """Switch to rotate the 32x32 LED matrix display 180 degrees."""

    _attr_has_entity_name = True
    _attr_name = "Flip 180"
    _attr_icon = "mdi:rotate-180"

    def __init__(self, hub: IDotMatrixHub) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_flip_180"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.mac)},
            connections={(dr.CONNECTION_BLUETOOTH, hub.mac)},
            name=hub.name,
            manufacturer="iDotMatrix (JieLi TR2306H101-7)",
            model="32x32 RGB LED Matrix",
        )

    @property
    def is_on(self) -> bool:
        return self._hub.flipped

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._hub.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._hub.async_set_flipped(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._hub.async_set_flipped(False)


class IDotMatrixSleepScheduleSwitch(RestoreEntity, SwitchEntity):
    """Per-device toggle enabling automatic turn-off/wake during the configured sleep window."""

    _attr_has_entity_name = True
    _attr_name = "Sleep Schedule"
    _attr_icon = "mdi:weather-night"
    _attr_should_poll = False

    def __init__(self, hub: IDotMatrixHub) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_sleep_schedule"
        self._is_on = True
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.mac)},
            connections={(dr.CONNECTION_BLUETOOTH, hub.mac)},
            name=hub.name,
            manufacturer="iDotMatrix (JieLi TR2306H101-7)",
            model="32x32 RGB LED Matrix",
        )

    @property
    def is_on(self) -> bool:
        return self._is_on

    async def async_added_to_hass(self) -> None:
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            self._is_on = last_state.state == "on"
        else:
            self._is_on = True
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._is_on = False
        self.async_write_ha_state()


class IDotMatrixAutoRotateSwitch(RestoreEntity, SwitchEntity):
    """Per-device toggle enabling independent automatic screen rotation."""

    _attr_has_entity_name = True
    _attr_name = "Auto Rotate"
    _attr_icon = "mdi:autorenew"
    _attr_should_poll = False

    def __init__(self, hub: IDotMatrixHub) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_auto_rotate"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.mac)},
            connections={(dr.CONNECTION_BLUETOOTH, hub.mac)},
            name=hub.name,
            manufacturer="iDotMatrix (JieLi TR2306H101-7)",
            model="32x32 RGB LED Matrix",
        )

    @property
    def is_on(self) -> bool:
        return self._hub.auto_rotate

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            self._hub.restore_auto_rotate(last_state.state == "on")
        self.async_on_remove(self._hub.async_add_listener(self._handle_update))
        self.async_write_ha_state()

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._hub.async_set_auto_rotate(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._hub.async_set_auto_rotate(False)
