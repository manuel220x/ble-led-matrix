"""Button platform for iDotMatrix maintenance actions."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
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
    """Set up iDotMatrix button entities."""
    hub: IDotMatrixHub = entry.runtime_data
    async_add_entities(
        [
            IDotMatrixSyncButton(hub),
            IDotMatrixFreezeButton(hub),
            IDotMatrixResetButton(hub),
            IDotMatrixNextSpriteButton(hub),
            IDotMatrixRefreshSpriteDbButton(hub),
        ]
    )


class _BaseIDotMatrixButton(ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, hub: IDotMatrixHub, suffix: str, name: str, icon: str) -> None:
        self._hub = hub
        self._attr_unique_id = f"{hub.mac}_{suffix}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.mac)},
            connections={(dr.CONNECTION_BLUETOOTH, hub.mac)},
            name=hub.name,
            manufacturer="iDotMatrix (JieLi TR2306H101-7)",
            model="32x32 RGB LED Matrix",
        )


class IDotMatrixSyncButton(_BaseIDotMatrixButton):
    """Syncs RTC clock and refreshes firmware info."""

    def __init__(self, hub: IDotMatrixHub) -> None:
        super().__init__(hub, "sync_time", "Sync Time", "mdi:clock-check-outline")

    async def async_press(self) -> None:
        await self._hub.async_sync_info()


class IDotMatrixFreezeButton(_BaseIDotMatrixButton):
    """Toggles freeze/pause on the current animation."""

    def __init__(self, hub: IDotMatrixHub) -> None:
        super().__init__(hub, "freeze_toggle", "Freeze Toggle", "mdi:pause-circle-outline")

    async def async_press(self) -> None:
        await self._hub.async_toggle_freeze()


class IDotMatrixResetButton(_BaseIDotMatrixButton):
    """Clears stored materials, resets the matrix controller, and restores brightness."""

    def __init__(self, hub: IDotMatrixHub) -> None:
        super().__init__(hub, "reset", "Reset & Clear Storage", "mdi:restart-alert")

    async def async_press(self) -> None:
        await self._hub.async_reset_device(clear_storage=True)


class IDotMatrixNextSpriteButton(_BaseIDotMatrixButton):
    """Cycles immediately to another random 32x32 sprite from today's 24h deck."""

    def __init__(self, hub: IDotMatrixHub) -> None:
        super().__init__(hub, "next_sprite", "Next Sprite", "mdi:image-refresh-outline")

    async def async_press(self) -> None:
        await self._hub.async_show_sprite(topic=self._hub.sprite_topic)


class IDotMatrixRefreshSpriteDbButton(_BaseIDotMatrixButton):
    """Forces a fresh 24h pull from online sprite sources and clears old cache PNGs."""

    def __init__(self, hub: IDotMatrixHub) -> None:
        super().__init__(hub, "refresh_sprite_db", "Refresh Sprite DB", "mdi:database-refresh-outline")

    async def async_press(self) -> None:
        await self._hub.async_refresh_sprite_db(force=True)
