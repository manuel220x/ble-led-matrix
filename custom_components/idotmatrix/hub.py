"""Device hub managing BLE connectivity and commands for an iDotMatrix 32x32 panel."""

from __future__ import annotations

import asyncio
from datetime import datetime
import hashlib
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable, TypeVar

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_call_later,
    async_track_state_change_event,
)
from homeassistant.core import Event
from homeassistant.util import dt as dt_util
from idotmatrix.client import IDotMatrixClient
from idotmatrix.connection_manager import ConnectionListener, UploadError
from idotmatrix.modules.image import ImageMode
from idotmatrix.modules.text import TextColorMode, TextMode
from idotmatrix.screensize import ScreenSize
from idotmatrix.transport import BleakTransport
from idotmatrix.util.image_utils import ResizeMode
from PIL import Image

from .const import (
    DEFAULT_EFFECT_COLORS,
    DEFAULT_OUTDOOR_WEATHER_ENTITY,
    DEFAULT_PRINTER_ONLINE_ENTITY,
    DEFAULT_PRINTER_PROGRESS_ENTITY,
    DEFAULT_PRINTER_STATUS_ENTITY,
    DEFAULT_ROTATION_INTERVAL_MIN,
    DEFAULT_ROTATION_MODE,
    DEFAULT_TEMPERATURE_ENTITY,
    IDLE_DISCONNECT_SECONDS,
    LIGHT_EFFECT_TO_CLOCK,
    LIGHT_EFFECT_TO_EFFECT,
    MAX_ROTATION_INTERVAL_MIN,
    MIN_ROTATION_INTERVAL_MIN,
    NAMED_COLORS,
    ROTATION_MODE_SLOTS,
    SPRITE_TOPIC_OPTIONS,
    TEXT_COLOR_MODES,
    TEXT_MODES,
)
from .renderer import (
    render_preset_image,
    render_printer_screen,
    render_temperature_screen,
)
from .modes.maze import (
    MAZE_COLORS,
    MAZE_MAX_SIZE_KB,
    MAZE_POOL_SIZE,
    get_or_compile_maze_gif,
)
from .modes.sprite_art import SPRITE_TOPICS, render_live_preview_png
from .modes.sprite_db import SpriteRecord, SpriteStore

_LOGGER = logging.getLogger(__name__)
_T = TypeVar("_T")

ASSETS_DIR = Path(__file__).parent / "assets"

_RESIZE_MODES: dict[str, ResizeMode] = {
    "fit": ResizeMode.FIT,
    "fill": ResizeMode.FILL,
    "stretch": ResizeMode.STRETCH,
}

_TEXT_MODE_ENUMS: dict[int, TextMode] = {
    0: TextMode.REPLACE,
    1: TextMode.MARQUEE,
    2: TextMode.REVERSED_MARQUEE,
    3: TextMode.VERTICAL_RISING_MARQUEE,
    4: TextMode.VERTICAL_LOWERING_MARQUEE,
    5: TextMode.BLINKING,
    6: TextMode.FADING,
    7: TextMode.TETRIS,
    8: TextMode.FILLING,
}

_TEXT_COLOR_ENUMS: dict[int, TextColorMode] = {
    0: TextColorMode.WHITE,
    1: TextColorMode.RGB,
    2: TextColorMode.RAINBOW_1,
    3: TextColorMode.RAINBOW_2,
    4: TextColorMode.RAINBOW_3,
    5: TextColorMode.RAINBOW_4,
}


def parse_color(value: Any, default: tuple[int, int, int] = (0, 255, 200)) -> tuple[int, int, int]:
    """Parse an RGB list/tuple, hex string, 'R,G,B', or named color into (R, G, B)."""
    if value is None:
        return default
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return tuple(max(0, min(255, int(c))) for c in value)  # type: ignore[return-value]
    if isinstance(value, str):
        s = value.strip().lower()
        if s in NAMED_COLORS:
            return NAMED_COLORS[s]
        if "," in s:
            parts = [int(p.strip()) for p in s.split(",")]
            if len(parts) == 3:
                return tuple(max(0, min(255, p)) for p in parts)  # type: ignore[return-value]
        hex_str = s.lstrip("#")
        if hex_str.startswith("0x"):
            hex_str = hex_str[2:]
        if len(hex_str) == 6:
            return (
                int(hex_str[0:2], 16),
                int(hex_str[2:4], 16),
                int(hex_str[4:6], 16),
            )
    raise HomeAssistantError(f"Invalid RGB color value: {value!r}")


class IDotMatrixHub:
    """Thread-safe async controller for a single 32x32 iDotMatrix LED matrix."""

    def __init__(
        self,
        hass: HomeAssistant,
        mac_address: str,
        name: str,
        *,
        shared_ble_lock: asyncio.Lock | None = None,
        sprite_store: SpriteStore | None = None,
        sprite_refresh_lock: asyncio.Lock | None = None,
    ) -> None:
        self.hass = hass
        self.mac = dr.format_mac(mac_address).upper()
        self.name = name

        self._cmd_lock = asyncio.Lock()
        self._ble_lock = shared_ble_lock or asyncio.Lock()
        self._listeners: list[Callable[[], None]] = []
        self._idle_handle: asyncio.TimerHandle | None = None
        self._unsub_bt: CALLBACK_TYPE | None = None
        self._is_connected = False
        self._in_diy_mode = False
        self._last_frame_digest: str | None = None
        self._maze_seed_index: int = 0
        self._cache_dir = Path(hass.config.path(".idotmatrix_cache"))
        self._sprite_store = sprite_store or SpriteStore(self._cache_dir / "sprites")
        self._sprite_refresh_lock = sprite_refresh_lock or asyncio.Lock()
        self._sprite_bg_task: asyncio.Task[Any] | None = None
        self._shutting_down = False

        # Per-device independent rotation scheduler state
        self.auto_rotate: bool = True
        self.rotation_interval_min: int = DEFAULT_ROTATION_INTERVAL_MIN
        self.rotation_mode: str = DEFAULT_ROTATION_MODE
        self.sprite_topic: str = "all"
        self._rotation_step: int = 0
        self._rotation_active: bool = False
        self._rotation_timer_unsub: CALLBACK_TYPE | None = None
        self._sensor_unsub: CALLBACK_TYPE | None = None
        self._sensor_debounce_unsub: CALLBACK_TYPE | None = None
        self._wake_render_unsub: CALLBACK_TYPE | None = None
        self._rotation_task: asyncio.Task[Any] | None = None

        # Tracked entity state
        self.is_on: bool = True
        self.asleep_by_schedule: bool = False
        self.brightness_pct: int = 80
        self.rgb_color: tuple[int, int, int] = (0, 255, 200)
        self.effect: str | None = None
        self.flipped: bool = False
        self.active_mode: str = "idle"
        self.active_screen: str | None = None
        self.firmware_version: str | None = None
        self.last_error: str | None = None
        self.last_updated: str | None = None
        self.last_sprite_title: str | None = None
        self.last_sprite_topic: str | None = None
        self.last_sprite_source: str | None = None
        self.sprite_db_count: int = 0
        self.sprite_db_remaining: int = 0
        self.sprite_db_updated: str | None = None
        self.sprite_db_updated_dt: datetime | None = None
        self.last_preview_png: bytes | None = None
        self.last_preview_updated: datetime | None = None

        ble_device = bluetooth.async_ble_device_from_address(hass, self.mac, connectable=True)
        self._client = IDotMatrixClient(
            screen_size=ScreenSize.SIZE_32x32,
            mac_address=None if ble_device is not None else self.mac,
            ble_device=ble_device,
            transport_factory=self._create_transport,
            install_signal_handlers=False,
        )
        self._client.add_connection_listener(
            ConnectionListener(
                on_connected=self._on_client_connected,
                on_disconnected=self._on_client_disconnected,
            )
        )

    def _create_transport(
        self,
        address_or_device: str | BLEDevice,
        on_disconnected: Callable[[], None],
    ) -> BleakTransport:
        return BleakTransport(
            address_or_device=address_or_device,
            on_disconnected=on_disconnected,
            connector=self._async_bleak_connector,
        )

    def is_ble_visible(self) -> bool:
        """Return True if this panel is connected or currently advertising in HA Bluetooth."""
        return self._is_connected or bluetooth.async_address_present(
            self.hass,
            self.mac,
            connectable=True,
        )

    async def _async_bleak_connector(
        self,
        address_or_device: str | BLEDevice,
        disconnect_cb: Callable[[Any], None],
    ) -> BleakClientWithServiceCache:
        """Connect via Home Assistant's Bluetooth stack & bleak-retry-connector."""
        if not bluetooth.async_address_present(self.hass, self.mac, connectable=True):
            for _ in range(4):
                await asyncio.sleep(0.5)
                if bluetooth.async_address_present(self.hass, self.mac, connectable=True):
                    break

        if not bluetooth.async_address_present(self.hass, self.mac, connectable=True):
            raise BleakError(
                f"iDotMatrix device {self.mac} is currently not advertising / out of BLE range"
            )

        ble_dev = bluetooth.async_ble_device_from_address(self.hass, self.mac, connectable=True)
        if ble_dev is None and isinstance(address_or_device, BLEDevice):
            ble_dev = address_or_device

        if ble_dev is None:
            raise BleakError(
                f"iDotMatrix device {self.mac} is currently not visible in Home Assistant Bluetooth"
            )

        return await establish_connection(
            BleakClientWithServiceCache,
            ble_dev,
            self.name,
            disconnected_callback=disconnect_cb,
            max_attempts=3,
            ble_device_callback=lambda: bluetooth.async_ble_device_from_address(
                self.hass, self.mac, connectable=True
            )
            or ble_dev,
        )

    async def _on_client_connected(self) -> None:
        self._is_connected = True

    async def _on_client_disconnected(self) -> None:
        self._is_connected = False
        self._in_diy_mode = False

    def async_start(self) -> None:
        """Start passive/active Bluetooth advertisement tracking for fresh BLEDevice updates."""
        if self._unsub_bt is None:
            self._unsub_bt = bluetooth.async_register_callback(
                self.hass,
                self._async_handle_bt_event,
                bluetooth.BluetoothCallbackMatcher(address=self.mac, connectable=True),
                bluetooth.BluetoothScanningMode.ACTIVE,
            )

    @callback
    def _async_handle_bt_event(
        self,
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        self._client.set_ble_device(service_info.device)

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(listener)

        def _remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _remove

    @callback
    def _notify_listeners(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _cancel_idle_timer(self) -> None:
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None

    def _schedule_idle_disconnect(self) -> None:
        self._cancel_idle_timer()
        if self._shutting_down:
            return
        self._idle_handle = self.hass.loop.call_later(
            IDLE_DISCONNECT_SECONDS,
            lambda: self.hass.async_create_task(self._async_idle_disconnect()),
        )

    async def _async_idle_disconnect(self) -> None:
        if self._cmd_lock.locked():
            self._schedule_idle_disconnect()
            return
        async with self._cmd_lock:
            if self._is_connected:
                async with self._ble_lock:
                    try:
                        await self._client.disconnect()
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.debug("Idle disconnect warning for %s: %s", self.mac, err)
                    finally:
                        self._is_connected = False
                        self._in_diy_mode = False

    def _cancel_pending_renders(self) -> None:
        for attr in ("_sensor_debounce_unsub", "_wake_render_unsub"):
            unsub = getattr(self, attr, None)
            if unsub is not None:
                unsub()
                setattr(self, attr, None)

    def _cancel_rotation_handles(self) -> None:
        self._cancel_pending_renders()
        if self._rotation_timer_unsub is not None:
            self._rotation_timer_unsub()
            self._rotation_timer_unsub = None
        if self._sensor_unsub is not None:
            self._sensor_unsub()
            self._sensor_unsub = None
        if self._rotation_task is not None and not self._rotation_task.done():
            self._rotation_task.cancel()

    async def async_shutdown(self) -> None:
        """Cleanly disconnect and release Bluetooth and rotation callbacks."""
        self._shutting_down = True
        self._cancel_idle_timer()
        self._cancel_rotation_handles()
        if self._sprite_bg_task is not None and not self._sprite_bg_task.done():
            self._sprite_bg_task.cancel()
        if self._unsub_bt is not None:
            self._unsub_bt()
            self._unsub_bt = None
        async with self._cmd_lock:
            if self._is_connected:
                async with self._ble_lock:
                    try:
                        await self._client.disconnect()
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.debug("Shutdown disconnect warning for %s: %s", self.mac, err)
                    finally:
                        self._is_connected = False
                        self._in_diy_mode = False

    def _refresh_ble_device(self) -> None:
        ble_dev = bluetooth.async_ble_device_from_address(self.hass, self.mac, connectable=True)
        if ble_dev is not None:
            self._client.set_ble_device(ble_dev)

    async def _ensure_connected(self) -> None:
        self._refresh_ble_device()
        if not self._is_connected:
            await self._client.connect()
            self._is_connected = True

    async def _recover_from_upload_error(self) -> None:
        """Clear storage and soft-reset the MCU after an UploadError (0500020000)."""
        _LOGGER.info("Attempting storage clear & MCU reset recovery for %s...", self.mac)
        try:
            await self._ensure_connected()
            await self._client.gif.clear_storage()
            await asyncio.sleep(0.3)
            await self._client.common.reset()
            await asyncio.sleep(1.5)
            await self._client.set_brightness(self.brightness_pct)
            self._in_diy_mode = False
        except Exception as rec_err:  # noqa: BLE001
            _LOGGER.warning("Upload recovery failed for %s (%s); forcing BLE reconnect", self.mac, rec_err)
            self._is_connected = False
            self._in_diy_mode = False
            try:
                await self._client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(0.5)

    async def _run_command(self, action: Callable[[IDotMatrixClient], Awaitable[_T]]) -> _T:
        """Serialize BLE operations across this hub & shared radio, recovering cleanly on error."""
        async with self._cmd_lock:
            self._cancel_idle_timer()
            last_exc: Exception | None = None
            async with self._ble_lock:
                for attempt in range(2):
                    try:
                        await self._ensure_connected()
                        result = await action(self._client)
                        self.last_error = None
                        self.last_updated = dt_util.now().isoformat(timespec="seconds")
                        self._schedule_idle_disconnect()
                        self._notify_listeners()
                        return result
                    except UploadError as err:
                        last_exc = err
                        self._last_frame_digest = None
                        self._in_diy_mode = False
                        _LOGGER.warning(
                            "Upload rejected by %s on attempt %d: %s",
                            self.mac,
                            attempt + 1,
                            err,
                        )
                        if attempt == 0:
                            await self._recover_from_upload_error()
                            continue
                    except (
                        BleakError,
                        TimeoutError,
                        OSError,
                        EOFError,
                        AssertionError,
                        RuntimeError,
                    ) as err:
                        last_exc = err
                        _LOGGER.warning(
                            "BLE command attempt %d failed for %s: %s",
                            attempt + 1,
                            self.mac,
                            err,
                        )
                        self._is_connected = False
                        self._in_diy_mode = False
                        try:
                            await self._client.disconnect()
                        except Exception:  # noqa: BLE001
                            pass
                        err_l = str(err).lower()
                        if any(
                            tok in err_l
                            for tok in (
                                "not advertising",
                                "not visible",
                                "no scanner currently has it",
                            )
                        ):
                            break
                        if attempt == 0:
                            await asyncio.sleep(0.5)

            self.last_error = str(last_exc)
            self._notify_listeners()
            raise HomeAssistantError(f"iDotMatrix BLE command failed ({self.mac}): {last_exc}") from last_exc

    @staticmethod
    def _local_naive_now() -> datetime:
        return dt_util.now().replace(tzinfo=None)

    async def async_sync_info(self) -> dict[str, Any]:
        """Query firmware info and sync RTC clock."""

        async def _action(client: IDotMatrixClient):
            return await client.common.get_device_info(self._local_naive_now())

        info = await self._run_command(_action)
        if info is not None:
            self.firmware_version = str(info.firmware_version)
            if info.switch_status == 1:
                self.is_on = True
                self.asleep_by_schedule = False
            elif info.switch_status == 0:
                self.is_on = False
            self._notify_listeners()
            return {
                "firmware_version": info.firmware_version,
                "screen_type": info.screen_type,
                "password_protected": info.password_protected,
                "switch_status": info.switch_status,
            }
        return {}

    async def async_turn_on(
        self,
        brightness_pct: int | None = None,
        rgb_color: tuple[int, int, int] | None = None,
        effect: str | None = None,
    ) -> None:
        """Turn screen on and optionally apply brightness, color, or effect."""
        was_off = not self.is_on

        async def _action(client: IDotMatrixClient) -> None:
            await client.turn_on()
            self.is_on = True
            self.asleep_by_schedule = False
            if brightness_pct is not None:
                pct = max(5, min(100, int(brightness_pct)))
                await client.set_brightness(pct)
                self.brightness_pct = pct
            if effect is not None:
                await self._apply_light_effect(client, effect, rgb_color or self.rgb_color)
            elif rgb_color is not None:
                rgb = parse_color(rgb_color)
                await client.color.show_color(rgb)
                self.rgb_color = rgb
                self.effect = None
                self.active_mode = "color"
                self.active_screen = None
                self._in_diy_mode = False
                self._last_frame_digest = None

        await self._run_command(_action)
        if (
            was_off
            and effect is None
            and rgb_color is None
            and self._rotation_active
            and not self._shutting_down
        ):
            self._schedule_wake_catchup_render()

    async def _apply_light_effect(
        self,
        client: IDotMatrixClient,
        effect_name: str,
        rgb: tuple[int, int, int],
    ) -> None:
        if effect_name in LIGHT_EFFECT_TO_CLOCK:
            style = LIGHT_EFFECT_TO_CLOCK[effect_name]
            await client.common.set_time(self._local_naive_now())
            await client.clock.show(style=style, show_date=True, hour24=True, color=rgb)
            self.effect = effect_name
            self.active_mode = "clock"
            self.active_screen = "Clock"
            self._in_diy_mode = False
            self._last_frame_digest = None
            return
        if effect_name in LIGHT_EFFECT_TO_EFFECT:
            style = LIGHT_EFFECT_TO_EFFECT[effect_name]
            await client.effect.show(style=style, colors=DEFAULT_EFFECT_COLORS)
            self.effect = effect_name
            self.active_mode = "effect"
            self.active_screen = None
            self._in_diy_mode = False
            self._last_frame_digest = None
            return
        raise HomeAssistantError(f"Unknown iDotMatrix light effect: {effect_name}")

    async def _async_power_off(self, *, asleep_by_schedule: bool) -> None:
        self._cancel_pending_renders()

        async def _action(client: IDotMatrixClient) -> None:
            await client.turn_off()
            self.is_on = False
            self.asleep_by_schedule = asleep_by_schedule
            self._in_diy_mode = False
            self._last_frame_digest = None

        await self._run_command(_action)

    async def async_turn_off(self) -> None:
        """Manually shut down this panel (stays off across scheduled wake-up)."""
        await self._async_power_off(asleep_by_schedule=False)

    async def async_enter_sleep(self) -> None:
        """Turn off this panel for the configured sleep window (eligible for wake at sleep_end)."""
        await self._async_power_off(asleep_by_schedule=True)

    async def async_set_brightness(self, brightness_pct: int) -> None:
        pct = max(5, min(100, int(brightness_pct)))

        async def _action(client: IDotMatrixClient) -> None:
            await client.set_brightness(pct)
            self.brightness_pct = pct
            self._last_frame_digest = None

        await self._run_command(_action)

    async def async_set_flipped(self, flip: bool) -> None:
        async def _action(client: IDotMatrixClient) -> None:
            await client.common.set_screen_flipped(flip)
            self.flipped = flip

        await self._run_command(_action)

    async def async_toggle_freeze(self) -> None:
        async def _action(client: IDotMatrixClient) -> None:
            await client.common.freeze_screen()

        await self._run_command(_action)

    async def async_show_clock(
        self,
        style: int = 0,
        show_date: bool = True,
        hour24: bool = True,
        color: Any = (0, 255, 200),
    ) -> None:
        rgb = parse_color(color)
        style_clamped = max(0, min(7, int(style)))

        async def _action(client: IDotMatrixClient) -> None:
            await client.common.set_time(self._local_naive_now())
            await client.clock.show(style=style_clamped, show_date=show_date, hour24=hour24, color=rgb)
            self.is_on = True
            self.asleep_by_schedule = False
            self.rgb_color = rgb
            self.active_mode = "clock"
            self.active_screen = "Clock"
            self._in_diy_mode = False
            self._last_frame_digest = None
            self.effect = next(
                (name for name, idx in LIGHT_EFFECT_TO_CLOCK.items() if idx == style_clamped),
                None,
            )

        await self._run_command(_action)

    async def async_show_effect(self, style: int = 0, colors: list[Any] | None = None) -> None:
        style_clamped = max(0, min(6, int(style)))
        palette = [parse_color(c) for c in colors] if colors else list(DEFAULT_EFFECT_COLORS)
        if not (2 <= len(palette) <= 7):
            raise HomeAssistantError("Effect palette must contain between 2 and 7 colors")

        async def _action(client: IDotMatrixClient) -> None:
            await client.effect.show(style=style_clamped, colors=palette)
            self.is_on = True
            self.asleep_by_schedule = False
            self.active_mode = "effect"
            self.active_screen = None
            self._in_diy_mode = False
            self._last_frame_digest = None
            self.effect = next(
                (name for name, idx in LIGHT_EFFECT_TO_EFFECT.items() if idx == style_clamped),
                None,
            )

        await self._run_command(_action)

    async def async_show_text(
        self,
        message: str,
        color: Any = (0, 255, 200),
        bg_color: Any = None,
        speed: int = 80,
        mode: str = "marquee",
        rainbow: str | int = "rgb",
        font_size: int = 16,
    ) -> None:
        rgb = parse_color(color)
        bg_rgb = parse_color(bg_color) if bg_color is not None else None
        mode_idx = TEXT_MODES.get(mode.strip().lower(), 1)
        if isinstance(rainbow, int) and not isinstance(rainbow, bool):
            color_mode_idx = 1 if rainbow == 0 else min(5, max(0, rainbow + 1))
        else:
            color_mode_idx = TEXT_COLOR_MODES.get(str(rainbow).strip().lower(), 1)

        text_mode = _TEXT_MODE_ENUMS.get(mode_idx, TextMode.MARQUEE)
        text_color_mode = _TEXT_COLOR_ENUMS.get(color_mode_idx, TextColorMode.RGB)
        spd = max(5, min(100, int(speed)))

        async def _action(client: IDotMatrixClient) -> None:
            await client.text.show_text(
                text=message,
                font_size=int(font_size),
                text_mode=text_mode,
                speed=spd,
                text_color_mode=text_color_mode,
                text_color=rgb,
                text_bg_color=bg_rgb,
            )
            self.is_on = True
            self.asleep_by_schedule = False
            self.rgb_color = rgb
            self.effect = None
            self.active_mode = "text"
            self.active_screen = None
            self._in_diy_mode = False
            self._last_frame_digest = None

        await self._run_command(_action)

    def _update_live_preview(self, img_32x32: Image.Image) -> None:
        self.last_preview_png = render_live_preview_png(img_32x32)
        self.last_preview_updated = dt_util.utcnow()

    def notify_listeners(self) -> None:
        """Notify all attached Home Assistant entities of state changes."""
        self._notify_listeners()

    async def async_show_pil_image(
        self,
        img: Image.Image,
        mode_label: str = "image",
        screen_label: str | None = None,
    ) -> None:
        rgb_img = img.convert("RGB")
        if rgb_img.size != (32, 32):
            rgb_img = rgb_img.resize((32, 32), Image.Resampling.NEAREST)
        digest = hashlib.md5(rgb_img.tobytes()).hexdigest()

        if (
            self.is_on
            and self.active_mode == mode_label
            and self.last_error is None
            and self._last_frame_digest == digest
        ):
            changed = False
            if self.last_preview_png is None:
                self._update_live_preview(rgb_img)
                changed = True
            if screen_label is not None and self.active_screen != screen_label:
                self.active_screen = screen_label
                changed = True
            if changed:
                self._notify_listeners()
            return

        get_pixels = getattr(rgb_img, "get_flattened_data", rgb_img.getdata)
        pixels = list(get_pixels())

        async def _action(client: IDotMatrixClient) -> None:
            if not self._in_diy_mode:
                await client.image.set_mode(ImageMode.EnableDIY)
                self._in_diy_mode = True
            await client.image.upload_image_pixeldata(pixels)
            self.is_on = True
            self.asleep_by_schedule = False
            self.effect = None
            self.active_mode = mode_label
            self._last_frame_digest = digest
            if screen_label is not None:
                self.active_screen = screen_label
            self._update_live_preview(rgb_img)

        await self._run_command(_action)

    async def async_show_image(
        self,
        file_path: str | None = None,
        preset: str | None = None,
        resize_mode: str = "fit",
        diy: bool = False,
    ) -> None:
        if file_path:
            path = Path(file_path)
            if not path.is_file():
                raise HomeAssistantError(f"Image file not found: {file_path}")
            rmode = _RESIZE_MODES.get(resize_mode.lower(), ResizeMode.FIT)

            async def _action(client: IDotMatrixClient) -> None:
                if diy:
                    if not self._in_diy_mode:
                        await client.image.set_mode(ImageMode.EnableDIY)
                        self._in_diy_mode = True
                    await client.image.upload_image_file(path, resize_mode=rmode, palletize=False)
                else:
                    self._in_diy_mode = False
                    await client.image.show_image_file(path, resize_mode=rmode, png=True)
                self.is_on = True
                self.asleep_by_schedule = False
                self.effect = None
                self.active_mode = "image"
                self.active_screen = None
                self._last_frame_digest = None

            await self._run_command(_action)
            return

        chosen_preset = (preset or "ha").strip().lower()
        img = render_preset_image(chosen_preset)
        screen_label = "Home Assistant" if chosen_preset == "ha" else None
        await self.async_show_pil_image(img, mode_label=f"preset_{chosen_preset}", screen_label=screen_label)

    async def async_show_gif(
        self,
        file_path: str | None = None,
        preset: str | None = None,
        resize_mode: str = "fit",
    ) -> None:
        if file_path:
            path = Path(file_path)
        else:
            name = (preset or "plasma").strip().lower()
            path = ASSETS_DIR / f"test_{name}_32x32.gif"
        if not path.is_file():
            raise HomeAssistantError(f"GIF file not found: {path}")
        rmode = _RESIZE_MODES.get(resize_mode.lower(), ResizeMode.FIT)

        async def _action(client: IDotMatrixClient) -> None:
            await client.gif.upload_gif_file(path, resize_mode=rmode)
            self.is_on = True
            self.asleep_by_schedule = False
            self.effect = None
            self.active_mode = "gif"
            self.active_screen = None
            self._in_diy_mode = False
            self._last_frame_digest = None

        await self._run_command(_action)

    async def async_set_pixel(self, x: int, y: int, color: Any) -> None:
        px = max(0, min(31, int(x)))
        py = max(0, min(31, int(y)))
        rgb = parse_color(color)

        async def _action(client: IDotMatrixClient) -> None:
            await client.graffiti.set_pixel(rgb, (px, py))
            self.is_on = True
            self.asleep_by_schedule = False
            self.active_mode = "graffiti"
            self.active_screen = None
            self._in_diy_mode = False
            self._last_frame_digest = None

        await self._run_command(_action)

    async def async_reset_device(self, clear_storage: bool = True) -> None:
        """Clear stored materials, reset the panel controller, and restore brightness."""

        async def _action(client: IDotMatrixClient) -> None:
            if clear_storage:
                await client.gif.clear_storage()
                await asyncio.sleep(0.3)
            await client.common.reset()
            await asyncio.sleep(1.5)
            await client.set_brightness(self.brightness_pct)
            self._in_diy_mode = False
            self._last_frame_digest = None
            self.is_on = True
            self.asleep_by_schedule = False
            self.effect = None
            self.active_mode = "idle"
            self.active_screen = None

        await self._run_command(_action)

    async def async_show_printer_status(
        self,
        status_entity: str = DEFAULT_PRINTER_STATUS_ENTITY,
        progress_entity: str = DEFAULT_PRINTER_PROGRESS_ENTITY,
        online_entity: str = DEFAULT_PRINTER_ONLINE_ENTITY,
        status_override: str | None = None,
        progress_override: float | int | None = None,
    ) -> None:
        """Render and upload the Bambu Lab 3D printer status & progress screen."""
        if status_override is not None:
            status_val = status_override
            online_val = status_override.strip().lower() != "offline"
        else:
            st = self.hass.states.get(status_entity)
            status_val = st.state if st is not None else "unknown"
            on_st = self.hass.states.get(online_entity)
            online_val = True if on_st is None else (on_st.state == "on")

        if progress_override is not None:
            progress_val: Any = progress_override
        else:
            prog_st = self.hass.states.get(progress_entity)
            progress_val = prog_st.state if prog_st is not None else 0

        img = render_printer_screen(status=status_val, progress=progress_val, online=online_val)
        await self.async_show_pil_image(img, mode_label="printer_status", screen_label="Printer Status")

    async def async_show_temperature(
        self,
        temperature_entity: str = DEFAULT_TEMPERATURE_ENTITY,
        outdoor_entity: str | None = DEFAULT_OUTDOOR_WEATHER_ENTITY,
        unit: str = "C",
        temperature_override: float | str | None = None,
        outdoor_temperature_override: float | str | None = None,
        outdoor_condition_override: str | None = None,
    ) -> None:
        """Render and upload the indoor + outdoor temperature dashboard screen."""
        if temperature_override is not None:
            temp_val: Any = temperature_override
        else:
            st = self.hass.states.get(temperature_entity)
            temp_val = st.state if st is not None else None
            if st is not None and unit == "C":
                uom = str(st.attributes.get("unit_of_measurement", "")).upper()
                if "F" in uom:
                    unit = "F"

        outdoor_val: Any = None
        outdoor_cond: str | None = outdoor_condition_override
        show_outdoor = False

        if outdoor_temperature_override is not None:
            outdoor_val = outdoor_temperature_override
            show_outdoor = True
        elif outdoor_entity:
            show_outdoor = True
            out_st = self.hass.states.get(outdoor_entity)
            if out_st is not None:
                if outdoor_entity.startswith("weather.") or "temperature" in out_st.attributes:
                    outdoor_val = out_st.attributes.get("temperature")
                    if outdoor_cond is None:
                        outdoor_cond = out_st.state
                else:
                    outdoor_val = out_st.state

        img = render_temperature_screen(
            temperature=temp_val,
            unit=unit,
            outdoor_temperature=outdoor_val,
            outdoor_condition=outdoor_cond,
            show_outdoor=show_outdoor,
        )
        await self.async_show_pil_image(img, mode_label="room_temperature", screen_label="Room Temperature")

    async def async_show_maze(self, seed: int | None = None) -> None:
        """Compile/load a bounded Maze Generator & Solver GIF and upload it."""
        if seed is None:
            chosen_seed = self._maze_seed_index
            self._maze_seed_index = (self._maze_seed_index + 1) % MAZE_POOL_SIZE
        else:
            chosen_seed = int(seed) % MAZE_POOL_SIZE

        gif_path = await asyncio.to_thread(
            get_or_compile_maze_gif,
            self._cache_dir / "maze",
            chosen_seed,
        )

        def _extract_maze_preview(path: Path) -> Image.Image:
            with Image.open(path) as im:
                im.seek(max(0, getattr(im, "n_frames", 1) - 1))
                return im.convert("RGB").copy()

        preview_img = await asyncio.to_thread(_extract_maze_preview, gif_path)

        async def _action(client: IDotMatrixClient) -> None:
            await client.gif.upload_gif_file(
                gif_path,
                resize_mode=ResizeMode.FIT,
                palletize=True,
                colors=MAZE_COLORS,
                shared_palette=True,
                max_size_kb=MAZE_MAX_SIZE_KB,
            )
            self.is_on = True
            self.asleep_by_schedule = False
            self.effect = None
            self.active_mode = "maze"
            self.active_screen = "Maze Solver"
            self._in_diy_mode = False
            self._last_frame_digest = None
            self._update_live_preview(preview_img)

        await self._run_command(_action)

    def sync_sprite_stats(self, stats: dict[str, Any]) -> None:
        """Update cached sprite database counts & timestamp from a stats dict."""
        self.sprite_db_count = int(stats.get("count", 0))
        self.sprite_db_remaining = int(stats.get("remaining", 0))
        refreshed_iso = stats.get("refreshed_iso")
        self.sprite_db_updated = str(refreshed_iso) if refreshed_iso else None
        if refreshed_iso:
            try:
                self.sprite_db_updated_dt = datetime.fromisoformat(str(refreshed_iso))
            except ValueError:
                self.sprite_db_updated_dt = None
        else:
            self.sprite_db_updated_dt = None

    def _broadcast_stats_all_hubs(self, stats: dict[str, Any]) -> None:
        hubs = self.hass.data.get("idotmatrix", {})
        if isinstance(hubs, dict) and hubs:
            for hub in hubs.values():
                if hasattr(hub, "sync_sprite_stats"):
                    hub.sync_sprite_stats(stats)
                    hub.notify_listeners()
        else:
            self.sync_sprite_stats(stats)
            self._notify_listeners()

    async def async_refresh_sprite_db(
        self,
        force: bool = True,
        topics: list[str] | None = None,
    ) -> dict[str, Any]:
        """Rebuild or refresh the 24-hour rotating sprite database."""
        async with self._sprite_refresh_lock:
            session = async_get_clientsession(self.hass)
            stats = await self._sprite_store.async_refresh_db(
                session=session,
                force=force,
                topics=topics,
            )
            self._broadcast_stats_all_hubs(stats)
            return stats

    async def async_schedule_sprite_db_check(self, force: bool = False) -> None:
        """Schedule a non-blocking background DB refresh if stale or offline-seeded."""
        if self._shutting_down:
            return
        stats = await asyncio.to_thread(self._sprite_store.get_stats)
        self.sync_sprite_stats(stats)
        await asyncio.to_thread(self._sprite_store.ensure_contact_sheet)
        self._notify_listeners()
        if self._sprite_bg_task is not None and not self._sprite_bg_task.done():
            return
        needs_refresh = force or await asyncio.to_thread(self._sprite_store.is_db_stale)
        if not needs_refresh:
            return

        async def _bg() -> None:
            try:
                await self.async_refresh_sprite_db(force=force)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Background sprite DB refresh failed: %s", err)

        self._sprite_bg_task = self.hass.async_create_background_task(
            _bg(),
            f"idotmatrix_sprite_refresh_{self.mac}",
        )

    async def async_prepare_sprite(
        self,
        topic: str | None = None,
        force_refresh: bool = False,
        reuse_record: SpriteRecord | None = None,
    ) -> tuple[SpriteRecord, Image.Image]:
        """Prepare/pick 1 32x32 sprite record and RGB image for display or mirroring."""
        raw_topic = (topic or "").strip().lower()
        chosen_topic = None if (not raw_topic or raw_topic == "all") else raw_topic
        if chosen_topic is not None and chosen_topic not in SPRITE_TOPICS:
            raise HomeAssistantError(
                f"Unknown sprite topic {chosen_topic!r}; expected one of: all, {', '.join(SPRITE_TOPICS)}"
            )

        if force_refresh:
            await self.async_refresh_sprite_db(force=True)

        record: SpriteRecord | None = None
        if (
            reuse_record is not None
            and Path(reuse_record.image_path).is_file()
            and (chosen_topic is None or reuse_record.topic == chosen_topic)
        ):
            record = reuse_record
        else:
            stats = await asyncio.to_thread(self._sprite_store.get_stats)
            if int(stats.get("count", 0)) == 0:
                stats = await asyncio.to_thread(self._sprite_store.seed_offline_deck)
                self._broadcast_stats_all_hubs(stats)
                await self.async_schedule_sprite_db_check(force=False)
            elif await asyncio.to_thread(self._sprite_store.is_db_stale):
                await self.async_schedule_sprite_db_check(force=False)

            record = await asyncio.to_thread(
                self._sprite_store.pick_next_sprite,
                chosen_topic,
                self.last_sprite_topic,
            )
            if record is None or not Path(record.image_path).is_file():
                await asyncio.to_thread(self._sprite_store.seed_offline_deck)
                record = await asyncio.to_thread(
                    self._sprite_store.pick_next_sprite,
                    chosen_topic,
                    self.last_sprite_topic,
                )

        if record is None or not Path(record.image_path).is_file():
            raise HomeAssistantError("No sprite image available in 24h sprite database")

        def _load_rgb(path_str: str) -> Image.Image:
            with Image.open(path_str) as im:
                return im.convert("RGB").copy()

        img = await asyncio.to_thread(_load_rgb, record.image_path)
        return record, img

    async def async_display_sprite_record(self, record: SpriteRecord, img: Image.Image) -> None:
        """Upload a prepared sprite image to this panel and update sprite metadata."""
        await self.async_show_pil_image(
            img,
            mode_label="sprite",
            screen_label="Random Sprite",
        )
        self.last_sprite_title = record.title
        self.last_sprite_topic = record.topic
        self.last_sprite_source = record.source
        latest_stats = await asyncio.to_thread(self._sprite_store.get_stats)
        self.sync_sprite_stats(latest_stats)
        self._notify_listeners()

    async def async_show_sprite(
        self,
        topic: str | None = None,
        force_refresh: bool = False,
    ) -> None:
        """Pick 1 unshown 32x32 sprite from the 24h SQLite DB and display it once."""
        record, img = await self.async_prepare_sprite(topic=topic, force_refresh=force_refresh)
        await self.async_display_sprite_record(record, img)

    async def async_select_screen(self, option: str) -> None:
        """Switch the matrix to one of the predefined dashboard screens."""
        if option == "Printer Status":
            await self.async_show_printer_status()
        elif option == "Room Temperature":
            await self.async_show_temperature()
        elif option == "Random Sprite":
            await self.async_show_sprite()
        elif option == "Maze Solver":
            await self.async_show_maze()
        elif option == "Clock":
            await self.async_show_clock()
        elif option == "Home Assistant":
            await self.async_show_image(preset="ha")
        else:
            raise HomeAssistantError(f"Unsupported screen option: {option}")

    def restore_power_state(
        self,
        *,
        is_on: bool | None = None,
        asleep_by_schedule: bool = False,
    ) -> None:
        """Restore persisted power and scheduled-sleep state on HA startup without BLE I/O."""
        if is_on is not None:
            self.is_on = bool(is_on)
        self.asleep_by_schedule = bool(asleep_by_schedule) if not self.is_on else False

    def restore_auto_rotate(self, enabled: bool) -> None:
        """Restore persisted auto-rotate flag on HA startup without BLE I/O."""
        self.auto_rotate = bool(enabled)

    def restore_rotation_interval(self, minutes: int) -> None:
        """Restore persisted rotation interval (1–60 min) on HA startup."""
        self.rotation_interval_min = max(
            MIN_ROTATION_INTERVAL_MIN,
            min(MAX_ROTATION_INTERVAL_MIN, int(minutes)),
        )

    def restore_rotation_mode(self, mode: str) -> None:
        """Restore persisted rotation mode preset on HA startup."""
        if mode in ROTATION_MODE_SLOTS:
            self.rotation_mode = mode

    def restore_sprite_topic(self, topic: str) -> None:
        """Restore persisted sprite topic filter on HA startup."""
        norm = topic.strip().lower()
        if norm in SPRITE_TOPIC_OPTIONS:
            self.sprite_topic = norm

    def get_rotation_slots(self) -> tuple[str, ...]:
        """Return ordered screen slot names for this panel's current rotation mode."""
        return ROTATION_MODE_SLOTS.get(
            self.rotation_mode,
            ("printer", "temperature", "sprite"),
        )

    async def async_set_auto_rotate(self, enabled: bool) -> None:
        """Enable or pause automatic screen rotation for this panel."""
        self.auto_rotate = bool(enabled)
        self._reschedule_rotation_timer()
        self._notify_listeners()

    async def async_set_rotation_interval(self, minutes: int) -> None:
        """Update independent rotation interval in minutes and reschedule timer."""
        self.rotation_interval_min = max(
            MIN_ROTATION_INTERVAL_MIN,
            min(MAX_ROTATION_INTERVAL_MIN, int(minutes)),
        )
        self._reschedule_rotation_timer()
        self._notify_listeners()

    async def async_set_rotation_mode(self, mode: str) -> None:
        """Switch this panel's independent rotation mode preset."""
        if mode not in ROTATION_MODE_SLOTS:
            raise HomeAssistantError(f"Unsupported rotation mode: {mode}")
        self.rotation_mode = mode
        self._rotation_step = 0
        self._reschedule_rotation_timer()
        self._notify_listeners()
        if self.is_on and not self._shutting_down:
            await self.async_render_current_slot(advance=False)

    async def async_set_sprite_topic(self, topic: str) -> None:
        """Update this panel's sprite topic filter and refresh immediately if showing a sprite."""
        norm = topic.strip().lower()
        if norm not in SPRITE_TOPIC_OPTIONS:
            raise HomeAssistantError(f"Unsupported sprite topic: {topic}")
        self.sprite_topic = norm
        self._notify_listeners()
        if self.is_on and self.active_mode == "sprite" and not self._shutting_down:
            await self.async_show_sprite(topic=self.sprite_topic)

    def _reschedule_rotation_timer(self) -> None:
        if self._rotation_timer_unsub is not None:
            self._rotation_timer_unsub()
            self._rotation_timer_unsub = None
        if self._shutting_down or not self._rotation_active or not self.auto_rotate:
            return
        interval_sec = max(60, int(self.rotation_interval_min) * 60)
        self._rotation_timer_unsub = async_call_later(
            self.hass,
            interval_sec,
            self._on_rotation_timer,
        )

    @callback
    def _on_rotation_timer(self, _now: datetime) -> None:
        self._rotation_timer_unsub = None
        if self._shutting_down:
            return
        self._reschedule_rotation_timer()
        if not self.is_on or not self.auto_rotate:
            return
        if self._rotation_task is not None and not self._rotation_task.done():
            return
        self._rotation_task = self.hass.async_create_task(
            self._async_safe_render_slot(advance=True)
        )

    def _schedule_wake_catchup_render(self) -> None:
        if self._wake_render_unsub is not None:
            self._wake_render_unsub()
            self._wake_render_unsub = None

        @callback
        def _on_wake(_now: datetime) -> None:
            self._wake_render_unsub = None
            if self.is_on and not self._shutting_down:
                self._rotation_task = self.hass.async_create_task(
                    self._async_safe_render_slot(advance=False)
                )

        self._wake_render_unsub = async_call_later(self.hass, 1.5, _on_wake)

    @callback
    def _on_source_sensor_change(self, event: Event[EventStateChangedData]) -> None:
        if self._shutting_down or not self.is_on:
            return
        entity_id = event.data.get("entity_id")
        if entity_id in (DEFAULT_PRINTER_STATUS_ENTITY, DEFAULT_PRINTER_PROGRESS_ENTITY):
            if self.active_mode != "printer_status":
                return
        elif entity_id in (DEFAULT_TEMPERATURE_ENTITY, DEFAULT_OUTDOOR_WEATHER_ENTITY):
            if self.active_mode != "room_temperature":
                return
        else:
            return

        if self._sensor_debounce_unsub is not None:
            self._sensor_debounce_unsub()

        @callback
        def _refresh_cb(_now: datetime) -> None:
            self._sensor_debounce_unsub = None
            if self.is_on and not self._shutting_down:
                self._rotation_task = self.hass.async_create_task(
                    self._async_safe_render_slot(advance=False)
                )

        self._sensor_debounce_unsub = async_call_later(self.hass, 3.0, _refresh_cb)

    async def async_start_rotation_loop(self) -> None:
        """Start this panel's independent rotation timer and live telemetry listeners."""
        if self._shutting_down:
            return
        self._rotation_active = True
        if self._sensor_unsub is not None:
            self._sensor_unsub()
        self._sensor_unsub = async_track_state_change_event(
            self.hass,
            [
                DEFAULT_PRINTER_STATUS_ENTITY,
                DEFAULT_PRINTER_PROGRESS_ENTITY,
                DEFAULT_TEMPERATURE_ENTITY,
                DEFAULT_OUTDOOR_WEATHER_ENTITY,
            ],
            self._on_source_sensor_change,
        )
        self._reschedule_rotation_timer()
        if self.is_on:
            await self._async_safe_render_slot(advance=False)

    async def _async_safe_render_slot(self, *, advance: bool = False) -> None:
        try:
            await self.async_render_current_slot(advance=advance)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Scheduled rotation update skipped for %s (%s): %s", self.name, self.mac, err)

    async def async_render_current_slot(self, *, advance: bool = False) -> None:
        """Render the current (or next) slot in this panel's rotation sequence."""
        slots = self.get_rotation_slots()
        if not slots:
            return
        if advance:
            self._rotation_step = (self._rotation_step + 1) % len(slots)
        else:
            self._rotation_step = self._rotation_step % len(slots)

        slot = slots[self._rotation_step]
        if slot == "printer":
            await self.async_show_printer_status()
        elif slot == "temperature":
            await self.async_show_temperature()
        elif slot == "sprite":
            await self.async_show_sprite(topic=self.sprite_topic)
        elif slot == "maze":
            await self.async_show_maze()
        elif slot == "clock":
            if not (self.active_mode == "clock" and self.last_error is None):
                await self.async_show_clock()
