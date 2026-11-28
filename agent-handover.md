# Agent Handover Guide — Phase 2: Orange Pi 4 Pro & Home Assistant Integration

This document is written specifically for the AI Agent running on the **Orange Pi 4 Pro** (`aarch64` / Linux) where **Home Assistant** is hosted. It summarizes everything discovered, reverse-engineered, and hardware-validated in **Phase 1**, and provides exact instructions for completing **Phase 2**.

---

## 1. Context & Hardware Summary (Validated in Phase 1)

* **Physical Hardware:** 32x32 RGB LED Matrix panel
  * **PCB Marking:** `TR2306H101-7`
  * **Bluetooth SoC:** JieLi BLE Microcontroller
  * **LED Drivers:** `SM16208SJ` (column drivers) + `SM5166PF` (row multiplexers)
* **BLE Identity & Protocol:**
  * **Protocol Family:** **iDotMatrix** (`IDM-*`)
  * **Advertised Name:** `IDM-<XXXXXX>` (starts with `IDM-`)
  * **Manufacturer Data:** Company ID `0x5254` (`21076`), payload `00 70 03 04 0c 00 01 04`
  * **Confirmed Firmware & Screen Type:** Firmware `v4.12`, `screen_type = 3` (`ScreenSize.SIZE_32x32`), `password_protected = False`
  * **Negotiated BLE MTU:** `512 bytes` (max payload per unacknowledged GATT write = `509 bytes`)
* **GATT Services & Characteristics:**
  * **Primary Control Service:** `000000fa-0000-1000-8000-00805f9b34fb`
    * **TX Write Characteristic:** `0000fa02-0000-1000-8000-00805f9b34fb` (Handle `0x0005`, `write-without-response`, `write`)
    * **RX Notify/ACK Characteristic:** `0000fa03-0000-1000-8000-00805f9b34fb` (Handle `0x0008`, `notify`)
  * **Secondary JieLi Vendor Service:** `0000ae00-0000-1000-8000-00805f9b34fb` (`ae01` write, `ae02` notify — unused for display control)

---

## 2. How BLE MAC Configuration Works (No Hardcoded Secrets)

To keep the public repository free of device-specific MAC addresses, `poc_matrix.py` resolves the target BLE MAC address in this order:

1. CLI flag: `--mac AA:BB:CC:DD:EE:FF`
2. Environment variable: `BLE_MATRIX_MAC` (or `IDOTMATRIX_MAC`)
3. Project `.env` file: `<repo_root>/.env` (git-ignored)
4. User config file: `~/.config/ble-led-matrix/config.env`
5. **Fallback:** Automatic BLE scan for the first advertising `IDM-*` device.

### Step 1 on the Orange Pi 4 Pro: Verify Environment & BLE Connectivity

The user has already configured `BLE_MATRIX_MAC` on the Orange Pi 4 Pro (check `~/.config/ble-led-matrix/config.env`, `<repo_root>/.env`, or the `BLE_MATRIX_MAC` environment variable).Note: If the user created `~/config/...` instead of `~/.config/...`, check both `~/config` and `~/.config`!

```bash
# 1. Sync environment with uv (works natively on Python >= 3.12 / aarch64)
uv sync

# 2. Scan for the matrix from the Orange Pi 4 Pro's Bluetooth adapter
uv run python poc_matrix.py scan

# 3. Verify connectivity and RTC sync (reads .env / ~/.config/ble-led-matrix/config.env or auto-discovers)
uv run python poc_matrix.py info

# 4. Run a quick visual test (displays the 32x32 Home Assistant icon)
uv run python poc_matrix.py image --pattern ha
```

> **Linux BlueZ Troubleshooting Tip:**
> If BlueZ returns `org.bluez.Error.InProgress` (`Operation already in progress`) during BLE scan/connect, reset the HCI controller:
> ```bash
> sudo hciconfig hci0 reset && sudo systemctl restart bluetooth
> ```

---

## 3. Core Library Selection & Architecture Notes

During Phase 1 we evaluated existing Python libraries and found critical differences:

* ❌ **Do NOT use `idotmatrix==0.0.9` (`derkalle4/python3-idotmatrix-library`)**: It is archived, uses blocking `time.sleep()` inside async coroutines, has broken relative font paths (`./fonts/Rain-DRM3.otf`), and lacks GATT notification ACK flow control on `0000fa03`.
* ✅ **Use `idotmatrix-api-client>=1.1.0` (`markusressel/idotmatrix-api-client`)**: Already configured in `pyproject.toml`.
  * Properly waits for `0000fa03` ACK notifications (`05 00 <type> 00 01` per 4KB chunk and `05 00 <type> 00 03` on completion).
  * Paces BLE packets at `20 ms` intervals (`509 bytes` per packet when MTU=512) so the JieLi microcontroller never drops bytes.
  * Bundles `Rain-DRM3.otf` and automatically selects compact `8x16` (`0x02ffffff`) or `16x32` (`0x05ffffff`) character bitmaps.
  * Built with Home Assistant integration in mind: `IDotMatrixClient` accepts `ble_device: BLEDevice` (from HA's bluetooth scanner) and `install_signal_handlers=False`.

---

## 4. Phase 2 Roadmap: Wiring into Home Assistant on Orange Pi 4 Pro

Depending on how Home Assistant runs on the Orange Pi 4 Pro (Home Assistant OS, Supervised, Container/Docker, or Core), choose the cleanest integration approach below:

### Option A: Native Home Assistant Custom Component (`custom_components/idotmatrix`)
If Home Assistant has direct access to the Bluetooth adapter (or an ESPHome Bluetooth Proxy):
1. Locate the Home Assistant `config/custom_components/` directory on the Orange Pi 4 Pro.
2. Check if a community integration for `idotmatrix` is installed or create/adapt a lightweight custom component wrapping `idotmatrix-api-client==1.1.0`:
   * Instantiate `IDotMatrixClient(screen_size=ScreenSize.SIZE_32x32, ble_device=ble_device, install_signal_handlers=False)` using `bluetooth.async_ble_device_from_address(hass, mac, connectable=True)`.
   * Expose entities:
     * `light` entity: ON/OFF (`client.turn_on()` / `client.turn_off()`), Brightness (`client.set_brightness(pct)`), RGB Color (`client.color.show_color((r, g, b))`), and Effect modes (Clock, DIY Image, Effect).
     * `text` or `notify` service: `idotmatrix.show_text` (`client.text.show_text(...)`).
     * Services: `idotmatrix.show_image`, `idotmatrix.show_gif`, `idotmatrix.set_pixel`, `idotmatrix.show_clock`.

### Option B: MQTT / FastAPI / Webhook Bridge Daemon (Recommended if HA runs in Docker without D-Bus Bluetooth passthrough)
If Home Assistant runs inside a container where BlueZ D-Bus sharing is undesirable or unstable:
1. Build a lightweight async service in this repo (e.g., `ha_bridge.py`) managed by `systemd` (`ble-led-matrix.service`) on the Orange Pi host using `uv run`.
2. Connect it to Home Assistant via **MQTT Auto-Discovery** (`aiomqtt` / `paho-mqtt`) or a local HTTP REST API:
   * Publish MQTT Discovery payloads to `homeassistant/light/idm_matrix/config`, `homeassistant/text/idm_matrix_text/config`, `homeassistant/select/idm_matrix_mode/config`, etc.
   * Keep persistent or on-demand BLE connection management via `IDotMatrixClient` (`client.set_auto_reconnect(True)`).
3. Test all HA entity actions (toggle power, brightness slider, color wheel, sending notification text, displaying dynamic 32x32 status dashboards rendered with `Pillow`).

---

## 5. Key API Reference (`IDotMatrixClient` from `idotmatrix-api-client`)

```python
from idotmatrix.client import IDotMatrixClient
from idotmatrix.screensize import ScreenSize
from idotmatrix.modules.text import TextMode, TextColorMode
from idotmatrix.util.image_utils import ResizeMode

client = IDotMatrixClient(
    screen_size=ScreenSize.SIZE_32x32,
    mac_address=mac,  # loaded from .env or ~/.config/ble-led-matrix/config.env
    install_signal_handlers=False,
)
await client.connect()

# Power & Brightness (5..100)
await client.turn_on()
await client.set_brightness(75)
await client.turn_off()

# Solid Color
await client.color.show_color((0, 255, 128))

# Individual Pixel / Batch Pixels (0..31, 0..31)
await client.graffiti.set_pixel((255, 0, 0), (15, 15))
await client.graffiti.set_pixels((0, 255, 255), [(0, 0), (31, 31)])

# Scrolling Text
await client.text.show_text(
    text="HA READY",
    text_mode=TextMode.MARQUEE,
    speed=80,
    text_color_mode=TextColorMode.RGB,
    text_color=(0, 255, 200),
)

# Static 32x32 PNG Image or Raw RGB Pixel List (1024 tuples)
await client.image.show_image_file("assets/test_ha_32x32.png", resize_mode=ResizeMode.FIT, png=True)
# Or directly from in-memory RGB tuples (32*32 = 1024 pixels):
# await client.image.show_image_pixeldata(pixel_colors, png=True)

# Animated 32x32 GIF
await client.gif.upload_gif_file("assets/test_plasma_32x32.gif", resize_mode=ResizeMode.FIT)

# Built-in Clock (styles 0..7)
await client.clock.show(style=0, show_date=True, hour24=True, color=(255, 255, 255))

await client.disconnect()
```

---

## 6. Phase 2 Implementation Summary (Orange Pi 4 Pro + Home Assistant)

* **Architecture Selected:** **Option A — Native Home Assistant Custom Component** (`custom_components/idotmatrix/`), wrapped around `IDotMatrixClient` + `BleakTransport` + `bleak_retry_connector.establish_connection` using Home Assistant's `habluetooth` stack.
* **Host Fix Applied on Orange Pi 4 Pro:** Enabled `bluetooth.service` (`sudo systemctl enable --now bluetooth`) so `hci0` (`aic8800` UART via `hciattach_opi`) stays `UP RUNNING` and `/run/dbus` exposes `org.bluez` to the Home Assistant Docker container (`ghcr.io/home-assistant/home-assistant:stable`).
* **Docker Bind-Mount Deployment:** [`scripts/deploy_ha.sh`](./scripts/deploy_ha.sh) syncs `custom_components/idotmatrix/` into `/home/manuel220/homeassistant/config/custom_components/idotmatrix/` (owned by `root:root`; symlinks must not be used across the Docker bind mount).
* **Dashboard Renderer & 5-Minute Rotation Automation:**
  * [`custom_components/idotmatrix/renderer.py`](./custom_components/idotmatrix/renderer.py) generates 32x32 pixel-art PNG frames in memory via Pillow for:
    1. **Bambu Lab Printer Status** (`sensor.estancia_bambu_printer_print_status`, `sensor.estancia_bambu_printer_print_progress`, `binary_sensor.estancia_bambu_printer_online`)
    2. **Indoor + Outdoor Temperature** (`sensor.plant_temperature` from DHT22 via MQTT + `weather.home`)
  * `input_select.idotmatrix_active_screen` + two automations in `automations.yaml` rotate screens every 5 minutes (`time_pattern: minutes: "/5"`) and live-refresh when the currently visible sensor updates.
  * **DIY RAM Mode & Auto-Recovery:** Frequent dashboard frames use DIY raw RGB mode (`ImageMode.EnableDIY` + `upload_image_pixeldata`) with MD5 frame deduplication so repeated `TYPE_STATIC_IMAGE` (`0x02`) uploads cannot saturate internal storage (`0500020000`). If any upload raises `UploadError`, `_recover_from_upload_error()` automatically runs `clear_storage()` + `common.reset()` + brightness restore and retries; `button.idotmatrix_32x32_reset_clear_storage` / `idotmatrix.reset_device` also expose manual recovery.
  * Idle BLE auto-disconnect (`45s`) releases `hci0` between updates and reconnects cleanly via `habluetooth` on the next command.
