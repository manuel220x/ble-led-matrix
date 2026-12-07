"""Select platform for per-device screen overrides, rotation modes, and sprite topics."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN, ROTATION_MODES, SCREEN_OPTIONS, SPRITE_TOPIC_OPTIONS
from .hub import IDotMatrixHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up iDotMatrix select entities."""
    hub: IDotMatrixHub = entry.runtime_data
    async_add_entities(
        [
            IDotMatrixScreenSelect(hub),
            IDotMatrixRotationModeSelect(hub),
            IDotMatrixSpriteTopicSelect(hub),
        ]
    )


def _device_info(hub: IDotMatrixHub) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, hub.mac)},
        connections={(dr.CONNECTION_BLUETOOTH, hub.mac)},
        name=hub.name,
        manufacturer="iDotMatrix (JieLi TR2306H101-7)",
        model="32x32 RGB LED Matrix",
    )


class IDotMatrixScreenSelect(SelectEntity):
    """Allows quick manual switching between built-in dashboard screens."""

    _attr_has_entity_name = True
    _attr_name = "Screen"
    _attr_options = SCREEN_OPTIONS
    _attr_icon = "mdi:monitor-dashboard"

    def __init__(self, hub: IDotMatrixHub) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_screen"
        self._attr_device_info = _device_info(hub)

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


class IDotMatrixRotationModeSelect(RestoreEntity, SelectEntity):
    """Selects which independent screen cycle this panel follows."""

    _attr_has_entity_name = True
    _attr_name = "Rotation Mode"
    _attr_options = ROTATION_MODES
    _attr_icon = "mdi:view-carousel-outline"
    _attr_should_poll = False

    def __init__(self, hub: IDotMatrixHub) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_rotation_mode"
        self._attr_device_info = _device_info(hub)

    @property
    def current_option(self) -> str | None:
        return self._hub.rotation_mode

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ROTATION_MODES:
            self._hub.restore_rotation_mode(last_state.state)
        self.async_on_remove(self._hub.async_add_listener(self._handle_update))
        self.async_write_ha_state()

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        await self._hub.async_set_rotation_mode(option)


class IDotMatrixSpriteTopicSelect(RestoreEntity, SelectEntity):
    """Selects the sprite topic filter used by this panel's rotation and Next Sprite button."""

    _attr_has_entity_name = True
    _attr_name = "Sprite Topic"
    _attr_options = SPRITE_TOPIC_OPTIONS
    _attr_icon = "mdi:tag-multiple-outline"
    _attr_should_poll = False

    def __init__(self, hub: IDotMatrixHub) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_sprite_topic"
        self._attr_device_info = _device_info(hub)

    @property
    def current_option(self) -> str | None:
        return self._hub.sprite_topic

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in SPRITE_TOPIC_OPTIONS:
            self._hub.restore_sprite_topic(last_state.state)
        self.async_on_remove(self._hub.async_add_listener(self._handle_update))
        self.async_write_ha_state()

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        await self._hub.async_set_sprite_topic(option)
