"""Home Assistant integration for iDotMatrix 32x32 BLE RGB LED Matrix panels."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable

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
from .modes.maze import MAZE_POOL_SIZE
from .modes.sprite_db import SpriteStore

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.IMAGE,
]

_DEVICE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_MAC): cv.string,
        vol.Optional(CONF_NAME, default=DEFAULT_NAME): cv.string,
    }
)

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Any(_DEVICE_SCHEMA, [_DEVICE_SCHEMA]),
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
        vol.Optional("skip_if_off", default=False): cv.boolean,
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
        vol.Optional("skip_if_off", default=False): cv.boolean,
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
        vol.Optional("skip_if_off", default=False): cv.boolean,
        vol.Optional("reuse_current", default=False): cv.boolean,
    }
)

SERVICE_SHOW_SPRITE_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Optional("topic"): cv.string,
        vol.Optional("force_refresh", default=False): cv.boolean,
        vol.Optional("skip_if_off", default=False): cv.boolean,
        vol.Optional("reuse_current", default=False): cv.boolean,
    }
)

SERVICE_REFRESH_SPRITE_DB_SCHEMA = vol.Schema(
    {
        **_TARGET_FIELDS,
        vol.Optional("force", default=True): cv.boolean,
        vol.Optional("topics"): vol.All(cv.ensure_list, [cv.string]),
    }
)

SERVICE_SLEEP_PANEL_SCHEMA = vol.Schema({**_TARGET_FIELDS})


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


def _get_shared(hass: HomeAssistant) -> dict[str, Any]:
    """Return shared cross-panel locks, sprite store, and active mirror state."""
    shared_key = f"{DOMAIN}_shared"
    if shared_key not in hass.data:
        cache_dir = Path(hass.config.path(".idotmatrix_cache"))
        hass.data[shared_key] = {
            "ble_lock": asyncio.Lock(),
            "sprite_store": SpriteStore(cache_dir / "sprites"),
            "sprite_refresh_lock": asyncio.Lock(),
            "last_sprite_record": None,
            "last_maze_seed": None,
            "maze_seed_index": 0,
        }
    return hass.data[shared_key]


def _active_hubs(hubs: list[IDotMatrixHub], *, skip_if_off: bool) -> list[IDotMatrixHub]:
    """Filter out panels switched off in HA when skip_if_off is enabled."""
    if not skip_if_off:
        return hubs
    return [h for h in hubs if h.is_on]


async def _run_on_hubs(
    hubs: list[IDotMatrixHub],
    action: Callable[[IDotMatrixHub], Awaitable[Any]],
    *,
    skip_if_off: bool = False,
) -> None:
    """Execute action sequentially across hubs with per-panel fault isolation."""
    active = _active_hubs(hubs, skip_if_off=skip_if_off)
    if not active:
        return
    # Update BLE-reachable panels first so an unplugged matrix never delays active panels
    active = sorted(active, key=lambda h: not h.is_ble_visible())

    errors: list[tuple[str, Exception]] = []
    for hub in active:
        try:
            await action(hub)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Command failed on %s (%s): %s", hub.name, hub.mac, err)
            errors.append((hub.mac, err))

    if errors and len(errors) == len(active):
        raise HomeAssistantError(
            f"iDotMatrix command failed on all target panels ({errors[0][0]}): {errors[0][1]}"
        ) from errors[0][1]


def _broadcast_sprite_stats(hass: HomeAssistant, stats: dict[str, Any]) -> None:
    """Propagate sprite DB stats across all hubs so Sensor & Sprite Deck entities stay synced."""
    hubs: dict[str, IDotMatrixHub] = hass.data.get(DOMAIN, {})
    for hub in hubs.values():
        hub.sync_sprite_stats(stats)
        hub.notify_listeners()


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "show_text"):
        return

    async def _handle_show_text(call: ServiceCall) -> None:
        await _run_on_hubs(
            _resolve_hubs(hass, call),
            lambda hub: hub.async_show_text(
                message=call.data["message"],
                color=call.data["color"],
                bg_color=call.data.get("bg_color"),
                speed=call.data["speed"],
                mode=call.data["mode"],
                rainbow=call.data["rainbow"],
                font_size=call.data["font_size"],
            ),
        )

    async def _handle_show_image(call: ServiceCall) -> None:
        await _run_on_hubs(
            _resolve_hubs(hass, call),
            lambda hub: hub.async_show_image(
                file_path=call.data.get("file_path"),
                preset=call.data.get("preset"),
                resize_mode=call.data["resize_mode"],
                diy=call.data["diy"],
            ),
        )

    async def _handle_show_gif(call: ServiceCall) -> None:
        await _run_on_hubs(
            _resolve_hubs(hass, call),
            lambda hub: hub.async_show_gif(
                file_path=call.data.get("file_path"),
                preset=call.data.get("preset"),
                resize_mode=call.data["resize_mode"],
            ),
        )

    async def _handle_show_clock(call: ServiceCall) -> None:
        await _run_on_hubs(
            _resolve_hubs(hass, call),
            lambda hub: hub.async_show_clock(
                style=call.data["style"],
                color=call.data["color"],
                show_date=call.data["show_date"],
                hour24=call.data["hour24"],
            ),
        )

    async def _handle_show_effect(call: ServiceCall) -> None:
        await _run_on_hubs(
            _resolve_hubs(hass, call),
            lambda hub: hub.async_show_effect(
                style=call.data["style"],
                colors=call.data.get("colors"),
            ),
        )

    async def _handle_set_pixel(call: ServiceCall) -> None:
        await _run_on_hubs(
            _resolve_hubs(hass, call),
            lambda hub: hub.async_set_pixel(
                x=call.data["x"],
                y=call.data["y"],
                color=call.data["color"],
            ),
        )

    async def _handle_show_printer_status(call: ServiceCall) -> None:
        await _run_on_hubs(
            _resolve_hubs(hass, call),
            lambda hub: hub.async_show_printer_status(
                status_entity=call.data["status_entity"],
                progress_entity=call.data["progress_entity"],
                online_entity=call.data["online_entity"],
                status_override=call.data.get("status_override"),
                progress_override=call.data.get("progress_override"),
            ),
            skip_if_off=call.data["skip_if_off"],
        )

    async def _handle_show_temperature(call: ServiceCall) -> None:
        await _run_on_hubs(
            _resolve_hubs(hass, call),
            lambda hub: hub.async_show_temperature(
                temperature_entity=call.data["temperature_entity"],
                outdoor_entity=call.data.get("outdoor_entity") or None,
                unit=call.data["unit"].upper(),
                temperature_override=call.data.get("temperature_override"),
                outdoor_temperature_override=call.data.get("outdoor_temperature_override"),
                outdoor_condition_override=call.data.get("outdoor_condition_override"),
            ),
            skip_if_off=call.data["skip_if_off"],
        )

    async def _handle_reset_device(call: ServiceCall) -> None:
        await _run_on_hubs(
            _resolve_hubs(hass, call),
            lambda hub: hub.async_reset_device(clear_storage=call.data["clear_storage"]),
        )

    async def _handle_show_maze(call: ServiceCall) -> None:
        active = _active_hubs(_resolve_hubs(hass, call), skip_if_off=call.data["skip_if_off"])
        if not active:
            return
        shared = _get_shared(hass)
        if call.data["reuse_current"] and shared["last_maze_seed"] is not None:
            chosen_seed = int(shared["last_maze_seed"]) % MAZE_POOL_SIZE
        elif call.data.get("seed") is not None:
            chosen_seed = int(call.data["seed"]) % MAZE_POOL_SIZE
        else:
            chosen_seed = int(shared["maze_seed_index"]) % MAZE_POOL_SIZE
            shared["maze_seed_index"] = (chosen_seed + 1) % MAZE_POOL_SIZE
        shared["last_maze_seed"] = chosen_seed
        await _run_on_hubs(active, lambda hub: hub.async_show_maze(seed=chosen_seed))

    async def _handle_show_sprite(call: ServiceCall) -> None:
        active = _active_hubs(_resolve_hubs(hass, call), skip_if_off=call.data["skip_if_off"])
        if not active:
            return
        shared = _get_shared(hass)
        reuse = shared.get("last_sprite_record") if call.data["reuse_current"] else None
        record, img = await active[0].async_prepare_sprite(
            topic=call.data.get("topic"),
            force_refresh=call.data["force_refresh"],
            reuse_record=reuse,
        )
        shared["last_sprite_record"] = record
        await _run_on_hubs(active, lambda hub: hub.async_display_sprite_record(record, img))
        latest_stats = await asyncio.to_thread(shared["sprite_store"].get_stats)
        _broadcast_sprite_stats(hass, latest_stats)

    async def _handle_refresh_sprite_db(call: ServiceCall) -> None:
        hubs = _resolve_hubs(hass, call)
        stats = await hubs[0].async_refresh_sprite_db(
            force=call.data["force"],
            topics=call.data.get("topics"),
        )
        _broadcast_sprite_stats(hass, stats)

    async def _handle_sleep_panel(call: ServiceCall) -> None:
        await _run_on_hubs(
            _resolve_hubs(hass, call),
            lambda hub: hub.async_enter_sleep(),
        )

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
    hass.services.async_register(DOMAIN, "show_sprite", _handle_show_sprite, schema=SERVICE_SHOW_SPRITE_SCHEMA)
    hass.services.async_register(
        DOMAIN, "refresh_sprite_db", _handle_refresh_sprite_db, schema=SERVICE_REFRESH_SPRITE_DB_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "sleep_panel", _handle_sleep_panel, schema=SERVICE_SLEEP_PANEL_SCHEMA
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the iDotMatrix component and import single or multi-panel YAML config."""
    hass.data.setdefault(DOMAIN, {})
    _get_shared(hass)
    _register_services(hass)

    raw_cfg = config.get(DOMAIN)
    if raw_cfg is not None:
        entries = raw_cfg if isinstance(raw_cfg, list) else [raw_cfg]
        for item in entries:
            hass.async_create_task(
                hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={"source": SOURCE_IMPORT},
                    data=dict(item),
                )
            )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up an iDotMatrix config entry."""
    hass.data.setdefault(DOMAIN, {})
    shared = _get_shared(hass)
    _register_services(hass)

    mac = str(entry.data[CONF_MAC])
    name = str(entry.data.get(CONF_NAME, DEFAULT_NAME))
    hub = IDotMatrixHub(
        hass=hass,
        mac_address=mac,
        name=name,
        shared_ble_lock=shared["ble_lock"],
        sprite_store=shared["sprite_store"],
        sprite_refresh_lock=shared["sprite_refresh_lock"],
    )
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
        try:
            await hub.async_schedule_sprite_db_check()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Sprite DB startup check skipped (%s): %s", hub.mac, err)
        # Wait until after the 15s sleep-window automation finishes before initial rotation render
        await asyncio.sleep(22)
        try:
            await hub.async_start_rotation_loop()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Rotation loop startup skipped (%s): %s", hub.mac, err)

    entry.async_create_background_task(hass, _initial_sync(), f"idotmatrix_sync_{hub.mac}")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload an iDotMatrix config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    hub: IDotMatrixHub | None = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if hub is not None:
        await hub.async_shutdown()
    return unload_ok
