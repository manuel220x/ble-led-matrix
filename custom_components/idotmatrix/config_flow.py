"""Config flow for the iDotMatrix 32x32 LED Matrix integration."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers import device_registry as dr
import voluptuous as vol

from .const import CONF_MAC, CONF_NAME, DEFAULT_NAME, DOMAIN

_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")


class IDotMatrixConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle config flow for iDotMatrix BLE LED matrix."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovered_devices: dict[str, str] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle Bluetooth discovery of an IDM-* device."""
        if not discovery_info.connectable:
            return self.async_abort(reason="not_supported")
        name = discovery_info.name or ""
        if not name.startswith("IDM-"):
            return self.async_abort(reason="not_supported")

        mac = dr.format_mac(discovery_info.address).upper()
        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured()

        self._discovery_info = discovery_info
        self.context["title_placeholders"] = {"name": name or DEFAULT_NAME}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm Bluetooth discovery in the UI."""
        assert self._discovery_info is not None
        mac = dr.format_mac(self._discovery_info.address).upper()
        name = self._discovery_info.name or DEFAULT_NAME

        if user_input is not None:
            return self.async_create_entry(
                title=name,
                data={CONF_MAC: mac, CONF_NAME: name},
            )

        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": name, "mac_address": mac},
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Handle automatic import from configuration.yaml."""
        raw_mac = str(import_data.get(CONF_MAC, "")).strip()
        if not _MAC_RE.match(raw_mac):
            return self.async_abort(reason="invalid_mac")

        mac = dr.format_mac(raw_mac).upper()
        name = str(import_data.get(CONF_NAME, DEFAULT_NAME)).strip() or DEFAULT_NAME
        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=name,
            data={CONF_MAC: mac, CONF_NAME: name},
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle manual setup or picking a discovered IDM-* panel."""
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_mac = str(user_input.get(CONF_MAC, "")).strip()
            if not _MAC_RE.match(raw_mac):
                errors["base"] = "invalid_mac"
            else:
                mac = dr.format_mac(raw_mac).upper()
                name = str(user_input.get(CONF_NAME, DEFAULT_NAME)).strip() or DEFAULT_NAME
                await self.async_set_unique_id(mac, raise_on_progress=False)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=name,
                    data={CONF_MAC: mac, CONF_NAME: name},
                )

        current_ids = self._async_current_ids()
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=True):
            mac = dr.format_mac(info.address).upper()
            if mac in current_ids:
                continue
            if (info.name or "").startswith("IDM-"):
                self._discovered_devices[mac] = f"{info.name} ({mac})"

        default_mac = next(iter(self._discovered_devices), "")
        schema = vol.Schema(
            {
                vol.Required(CONF_MAC, default=default_mac): str,
                vol.Optional(CONF_NAME, default=DEFAULT_NAME): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)
