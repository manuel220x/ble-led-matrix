"""Home Assistant integration for iDotMatrix 32x32 BLE RGB LED Matrix panels."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, device_registry as dr, entity_registry as er
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from .const import (
    CONF_MAC,
    CONF_NAME,
    DEFAULT_NAME,
    DEFAULT_OUTDOOR_WEATHER_ENTITY,
    DEFAULT_PRINTER_ONLINE_ENTITY,
    DEFAULT_PRINTER_PROGRESS_ENTITY,
    DEFAULT_PRINTER_STATUS_ENTITY,
    DEFAULT_TEMPERATURE_ENTITY,
    DOMAIN,
)
from .hub import IDotMatrixHub

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.BUTTON,
    Platform.SENSOR,
]

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required(CONF_MAC): cv.string,
                vol.Optional(CONF_NAME, default=DEFAULT_NAME): cv.string,
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)

_TARGET_FIELDS = {
    vol.Optional("entity_id"): cv.entity_ids,
    vol.Optional("device_id"): cv.ensure_list,
    vol.Optional("mac_address"): cv.string,
}

SERVICE_SHOW_TEXT_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Required("message"): cv.string,
        vol.Optional("color", default=[0, 255, 200]): object,
        vol.Optional("bg_color"): object,
        vol.Optional("speed", default=80): vol.All(vol.Coerce(int), vol.Range(min=5, max=100)),
        vol.Optional("mode", default="marquee"): cv.string,
        vol.Optional("rainbow", default="rgb"): vol.Any(cv.string, int),
        vol.Optional("font_size", default=16): vol.All(vol.Coerce(int), vol.Range(min=8, max=32)),
    }
)

SERVICE_SHOW_IMAGE_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Optional("preset"): cv.string,
        vol.Optional("file_path"): cv.string,
        vol.Optional("resize_mode", default="fit"): vol.In(["fit", "fill", "stretch"]),
        vol.Optional("diy", default=False): cv.boolean,
    }
)

SERVICE_SHOW_GIF_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Optional("preset"): cv.string,
        vol.Optional("file_path"): cv.string,
        vol.Optional("resize_mode", default="fit"): vol.In(["fit", "fill", "stretch"]),
    }
)

SERVICE_SHOW_CLOCK_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Optional("style", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=7)),
        vol.Optional("color", default=[0, 255, 200]): object,
        vol.Optional("show_date", default=True): cv.boolean,
        vol.Optional("hour24", default=True): cv.boolean,
    }
)

SERVICE_SHOW_EFFECT_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Optional("style", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=6)),
        vol.Optional("colors"): list,
    }
)

SERVICE_SET_PIXEL_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Required("x"): vol.All(vol.Coerce(int), vol.Range(min=0, max=31)),
        vol.Required("y"): vol.All(vol.Coerce(int), vol.Range(min=0, max=31)),
        vol.Optional("color", default=[255, 255, 0]): object,
    }
)

SERVICE_SHOW_PRINTER_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Optional("status_entity", default=DEFAULT_PRINTER_STATUS_ENTITY): cv.entity_id,
        vol.Optional("progress_entity", default=DEFAULT_PRINTER_PROGRESS_ENTITY): cv.entity_id,
        vol.Optional("online_entity", default=DEFAULT_PRINTER_ONLINE_ENTITY): cv.entity_id,
        vol.Optional("status_override"): cv.string,
        vol.Optional("progress_override"): vol.Coerce(float),
    }
)

SERVICE_SHOW_TEMP_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Optional("temperature_entity", default=DEFAULT_TEMPERATURE_ENTITY): cv.entity_id,
        vol.Optional("outdoor_entity", default=DEFAULT_OUTDOOR_WEATHER_ENTITY): vol.Any(None, "", cv.entity_id),
        vol.Optional("unit", default="C"): vol.In(["C", "F", "c", "f"]),
        vol.Optional("temperature_override"): vol.Coerce(float),
        vol.Optional("outdoor_temperature_override"): vol.Coerce(float),
        vol.Optional("outdoor_condition_override"): cv.string,
    }
)

SERVICE_RESET_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Optional("clear_storage", default=True): cv.boolean,
    }
)

SERVICE_SHOW_MAZE_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Optional("seed"): vol.All(vol.Coerce(int), vol.Range(min=0, max=5)),
    }
)


def _resolve_hubs(hass: HomeAssistant, call: ServiceCall) -> list[IDotMatrixHub]:
    hubs: dict[str, IDotMatrixHub] = hass.data.get(DOMAIN, {})
    if not hubs:
        raise HomeAssistantError("No iDotMatrix devices are currently loaded")

    mac_arg = call.data.get("mac_address")
    if mac_arg:
        formatted = dr.format_mac(str(mac_arg)).upper()
        matched = [h for h in hubs.values() if h.mac == formatted]
        if not matched:
            raise HomeAssistantError(f"No configured iDotMatrix device with MAC {formatted}")
        return matched

    target_entry_ids: set[str] = set()
    ent_reg = er.async_get(hass)
    for eid in call.data.get("entity_id", []):
        entry = ent_reg.async_get(eid)
        if entry and entry.config_entry_id in hubs:
            target_entry_ids.add(entry.config_entry_id)

    dev_reg = dr.async_get(hass)
    for did in call.data.get("device_id", []):
        dev = dev_reg.async_get(did)
        if dev:
            for eid in dev.config_entries:
                if eid in hubs:
                    target_entry_ids.add(eid)

    if target_entry_ids:
        return [hubs[eid] for eid in target_entry_ids]

    if call.data.get("entity_id") or call.data.get("device_id"):
        raise HomeAssistantError("Target entity/device does not belong to an active iDotMatrix entry")

    return list(hubs.values())


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "show_text"):
        return

    async def _handle_show_text(call: ServiceCall) -> None:
        for hub in _resolve_hubs(hass, call):
            await hub.async_show_text(
                message=call.data["message"],
                color=call.data["color"],
                bg_color=call.data.get("bg_color"),
                speed=call.data["speed"],
                mode=call.data["mode"],
                rainbow=call.data["rainbow"],
                font_size=call.data["font_size"],
            )

    async def _handle_show_image(call: ServiceCall) -> None:
        for hub in _resolve_hubs(hass, call):
            await hub.async_show_image(
                file_path=call.data.get("file_path"),
                preset=call.data.get("preset"),
                resize_mode=call.data["resize_mode"],
                diy=call.data["diy"],
            )

    async def _handle_show_gif(call: ServiceCall) -> None:
        for hub in _resolve_hubs(hass, call):
            await hub.async_show_gif(
                file_path=call.data.get("file_path"),
                preset=call.data.get("preset"),
                resize_mode=call.data["resize_mode"],
            )

    async def _handle_show_clock(call: ServiceCall) -> None:
        for hub in _resolve_hubs(hass, call):
            await hub.async_show_clock(
                style=call.data["style"],
                color=call.data["color"],
                show_date=call.data["show_date"],
                hour24=call.data["hour24"],
            )

    async def _handle_show_effect(call: ServiceCall) -> None:
        for hub in _resolve_hubs(hass, call):
            await hub.async_show_effect(
                style=call.data["style"],
                colors=call.data.get("colors"),
            )

    async def _handle_set_pixel(call: ServiceCall) -> None:
        for hub in _resolve_hubs(hass, call):
            await hub.async_set_pixel(
                x=call.data["x"],
                y=call.data["y"],
                color=call.data["color"],
            )

    async def _handle_show_printer_status(call: ServiceCall) -> None:
        for hub in _resolve_hubs(hass, call):
            await hub.async_show_printer_status(
                status_entity=call.data["status_entity"],
                progress_entity=call.data["progress_entity"],
                online_entity=call.data["online_entity"],
                status_override=call.data.get("status_override"),
                progress_override=call.data.get("progress_override"),
            )

    async def _handle_show_temperature(call: ServiceCall) -> None:
        for hub in _resolve_hubs(hass, call):
            await hub.async_show_temperature(
                temperature_entity=call.data["temperature_entity"],
                outdoor_entity=call.data.get("outdoor_entity") or None,
                unit=call.data["unit"].upper(),
                temperature_override=call.data.get("temperature_override"),
                outdoor_temperature_override=call.data.get("outdoor_temperature_override"),
                outdoor_condition_override=call.data.get("outdoor_condition_override"),
            )

    async def _handle_reset_device(call: ServiceCall) -> None:
        for hub in _resolve_hubs(hass, call):
            await hub.async_reset_device(clear_storage=call.data["clear_storage"])

    async def _handle_show_maze(call: ServiceCall) -> None:
        for hub in _resolve_hubs(hass, call):
            await hub.async_show_maze(seed=call.data.get("seed"))

    hass.services.async_register(DOMAIN, "show_text", _handle_show_text, schema=SERVICE_SHOW_TEXT_SCHEMA)
    hass.services.async_register(DOMAIN, "show_image", _handle_show_image, schema=SERVICE_SHOW_IMAGE_SCHEMA)
    hass.services.async_register(DOMAIN, "show_gif", _handle_show_gif, schema=SERVICE_SHOW_GIF_SCHEMA)
    hass.services.async_register(DOMAIN, "show_clock", _handle_show_clock, schema=SERVICE_SHOW_CLOCK_SCHEMA)
    hass.services.async_register(DOMAIN, "show_effect", _handle_show_effect, schema=SERVICE_SHOW_EFFECT_SCHEMA)
    hass.services.async_register(DOMAIN, "set_pixel", _handle_set_pixel, schema=SERVICE_SET_PIXEL_SCHEMA)
    hass.services.async_register(
        DOMAIN, "show_printer_status", _handle_show_printer_status, schema=SERVICE_SHOW_PRINTER_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "show_temperature", _handle_show_temperature, schema=SERVICE_SHOW_TEMP_SCHEMA
    )
    hass.services.async_register(DOMAIN, "reset_device", _handle_reset_device, schema=SERVICE_RESET_SCHEMA)
    hass.services.async_register(DOMAIN, "show_maze", _handle_show_maze, schema=SERVICE_SHOW_MAZE_SCHEMA)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the iDotMatrix component and import YAML configuration if present."""
    hass.data.setdefault(DOMAIN, {})
    _register_services(hass)

    if DOMAIN in config:
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_IMPORT},
                data=dict(config[DOMAIN]),
            )
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up an iDotMatrix config entry."""
    hass.data.setdefault(DOMAIN, {})
    _register_services(hass)

    mac = str(entry.data[CONF_MAC])
    name = str(entry.data.get(CONF_NAME, DEFAULT_NAME))
    hub = IDotMatrixHub(hass=hass, mac_address=mac, name=name)
    hub.async_start()

    entry.runtime_data = hub
    hass.data[DOMAIN][entry.entry_id] = hub

    async def _on_hass_stop(_event: Any) -> None:
        await hub.async_shutdown()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _on_hass_stop))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _initial_sync() -> None:
        await asyncio.sleep(6)
        try:
            await hub.async_sync_info()
            if hub.firmware_version:
                dev_reg = dr.async_get(hass)
                device = dev_reg.async_get_device_by_identifier((DOMAIN, hub.mac), entry.entry_id)
                if device is not None:
                    dev_reg.async_update_device(device.id, sw_version=hub.firmware_version)
        except Exception as err:  # noqa: BLE001
            _LOGGER.info("Initial iDotMatrix sync skipped (%s): %s", hub.mac, err)

    entry.async_create_background_task(hass, _initial_sync(), f"idotmatrix_sync_{hub.mac}")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload an iDotMatrix config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    hub: IDotMatrixHub | None = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if hub is not None:
        await hub.async_shutdown()
    return unload_ok
