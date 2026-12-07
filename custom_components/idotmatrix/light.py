"""Light platform for the iDotMatrix 32x32 BLE LED matrix."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN, LIGHT_EFFECTS
from .hub import IDotMatrixHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up iDotMatrix light entity."""
    hub: IDotMatrixHub = entry.runtime_data
    async_add_entities([IDotMatrixLight(hub)])


class IDotMatrixLight(RestoreEntity, LightEntity):
    """Represents the iDotMatrix 32x32 LED matrix power, brightness, solid color, and effects."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_color_mode = ColorMode.RGB
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = LIGHT_EFFECTS
    _attr_icon = "mdi:led-strip-variant"

    def __init__(self, hub: IDotMatrixHub) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_light"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.mac)},
            connections={(dr.CONNECTION_BLUETOOTH, hub.mac)},
            name=hub.name,
            manufacturer="iDotMatrix (JieLi TR2306H101-7)",
            model="32x32 RGB LED Matrix",
            sw_version=hub.firmware_version,
        )

    @property
    def is_on(self) -> bool:
        return self._hub.is_on

    @property
    def brightness(self) -> int:
        return max(1, min(255, round(self._hub.brightness_pct * 255 / 100)))

    @property
    def rgb_color(self) -> tuple[int, int, int]:
        return self._hub.rgb_color

    @property
    def effect(self) -> str | None:
        return self._hub.effect

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "asleep_by_schedule": self._hub.asleep_by_schedule,
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            restored_on = last_state.state == "on"
            restored_asleep = bool(last_state.attributes.get("asleep_by_schedule", False))
            self._hub.restore_power_state(
                is_on=restored_on,
                asleep_by_schedule=restored_asleep if not restored_on else False,
            )
        self.async_on_remove(self._hub.async_add_listener(self._handle_update))
        self.async_write_ha_state()

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        brightness_pct: int | None = None
        if ATTR_BRIGHTNESS in kwargs:
            brightness_pct = max(5, min(100, round(kwargs[ATTR_BRIGHTNESS] * 100 / 255)))
        rgb_color = kwargs.get(ATTR_RGB_COLOR)
        effect = kwargs.get(ATTR_EFFECT)
        await self._hub.async_turn_on(
            brightness_pct=brightness_pct,
            rgb_color=rgb_color,
            effect=effect,
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._hub.async_turn_off()
