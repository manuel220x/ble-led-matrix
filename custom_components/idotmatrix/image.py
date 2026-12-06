"""Image platform exposing live 32x32 panel preview and the 24h 120-sprite contact sheet."""

from __future__ import annotations

import asyncio
from datetime import datetime

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .hub import IDotMatrixHub
from .modes.sprite_art import render_placeholder_preview_png


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up iDotMatrix Image entities for live frame preview and 24h sprite deck."""
    hub: IDotMatrixHub = entry.runtime_data
    async_add_entities(
        [
            IDotMatrixLivePreviewImage(hass, hub),
            IDotMatrixSpriteDeckImage(hass, hub),
        ]
    )


class _BaseIDotMatrixImage(ImageEntity):
    """Shared device metadata for iDotMatrix Image entities."""

    _attr_has_entity_name = True
    _attr_content_type = "image/png"

    def __init__(self, hass: HomeAssistant, hub: IDotMatrixHub, suffix: str, name: str, icon: str) -> None:
        super().__init__(hass)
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


class IDotMatrixLivePreviewImage(_BaseIDotMatrixImage):
    """Crisp upscaled PNG preview of the exact 32x32 frame displayed on this matrix."""

    def __init__(self, hass: HomeAssistant, hub: IDotMatrixHub) -> None:
        super().__init__(hass, hub, "live_preview", "Live Preview", "mdi:led-strip-variant")
        self._last_seen_ts: datetime | None = hub.last_preview_updated
        self._attr_image_last_updated = hub.last_preview_updated

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._hub.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        if self._hub.last_preview_updated != self._last_seen_ts:
            self._last_seen_ts = self._hub.last_preview_updated
            self._attr_image_last_updated = self._hub.last_preview_updated
            self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        if self._hub.last_preview_png is not None:
            return self._hub.last_preview_png
        return await asyncio.to_thread(render_placeholder_preview_png)


class IDotMatrixSpriteDeckImage(_BaseIDotMatrixImage):
    """Labeled visual contact sheet containing all sprites in today's 24h deck."""

    def __init__(self, hass: HomeAssistant, hub: IDotMatrixHub) -> None:
        super().__init__(hass, hub, "sprite_deck", "Sprite Deck", "mdi:view-grid-outline")
        self._last_seen_db_ts: datetime | None = hub.sprite_db_updated_dt
        self._attr_image_last_updated = hub.sprite_db_updated_dt

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._hub.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        if self._hub.sprite_db_updated_dt != self._last_seen_db_ts:
            self._last_seen_db_ts = self._hub.sprite_db_updated_dt
            self._attr_image_last_updated = self._hub.sprite_db_updated_dt
            self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        return await asyncio.to_thread(self._read_sheet_or_placeholder)

    def _read_sheet_or_placeholder(self) -> bytes:
        sheet_path = self._hub._sprite_store.ensure_contact_sheet()
        if sheet_path is not None and sheet_path.is_file():
            try:
                data = sheet_path.read_bytes()
                if data:
                    return data
            except OSError:
                pass
        return render_placeholder_preview_png()
