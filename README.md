# 32x32 BLE RGB LED Matrix (`IDM-*` / PCB `TR2306H101-7`) — Reverse Engineering & PoC

Complete technical documentation and Proof-of-Concept toolkit from **Phase 1** (BLE discovery, confirmed GATT protocol, validated payloads, and Python CLI/PoC built with `uv`, `bleak`, `Pillow`, and `idotmatrix-api-client`), ready for **Phase 2 migration to Orange Pi 4 Pro & Home Assistant** (see [`agent-handover.md`](./agent-handover.md)).

---

## 1. Hardware & BLE Identification

* **PCB Marking:** `TR2306H101-7`
* **BLE Microcontroller:** JieLi (dual-service GATT architecture: `0x00FA` + `0xAE00`)
* **Matrix Drivers:** `SM16208SJ` column drivers + `SM5166PF` row multiplexers (32x32 RGB pixels)
* **Advertised BLE Name (`local_name`):** `IDM-<XXXXXX>` (`IDM-` prefix + last 3 hex bytes of the BLE MAC)
* **BLE MAC Address:** Loaded dynamically from `BLE_MATRIX_MAC` environment variable, local `.env`, or `~/.config/ble-led-matrix/config.env` (if unset, the script automatically discovers the first nearby `IDM-*` device).
* **Manufacturer Data:**
  * Company ID: `0x5254` (`21076` decimal, ASCII `"RT"`)
  * Advertisement payload: `00 70 03 04 0c 00 01 04`
* **Device Info Reported by Firmware (via `SET_TIME` `01 80` command):**
  * **Firmware Version:** `4.12` (`0x04`, `0x0C`)
  * **Screen Type:** `3` (`ScreenSize.SIZE_32x32` — 32x32 matrix)
  * **Password Protected:** `False` (`0x00`)
  * **Negotiated BLE MTU on Linux (BlueZ):** `512 bytes` (max unacknowledged GATT write payload: `509 bytes`)

---

## 2. GATT Table (Services & Characteristics)

| Service UUID | Characteristic UUID | Handle | Properties | Role & Description |
| :--- | :--- | :--- | :--- | :--- |
| `000000fa-0000-1000-8000-00805f9b34fb` | **`0000fa02-0000-1000-8000-00805f9b34fb`** | `0x0005` | `write-without-response`, `write` | **Primary TX Channel:** All control commands and chunked transfers (text, PNG, DIY RGB, GIF) are written here. |
| `000000fa-0000-1000-8000-00805f9b34fb` | **`0000fa03-0000-1000-8000-00805f9b34fb`** | `0x0008` | `notify` (CCCD `0x000a`) | **Primary RX / ACK Notification Channel:** Emits command acknowledgments, device metadata, and 4 KB chunk flow-control status codes. |
| `0000ae00-0000-1000-8000-00805f9b34fb` | `0000ae01-0000-1000-8000-00805f9b34fb` | `0x0081` | `write-without-response` | Secondary JieLi vendor-specific write channel (OTA / internal SDK diagnostics; not used for display control). |
| `0000ae00-0000-1000-8000-00805f9b34fb` | `0000ae02-0000-1000-8000-00805f9b34fb` | `0x0083` | `notify` (CCCD `0x0085`) | Secondary JieLi vendor-specific notification channel. |

---

## 3. Confirmed Protocol & Validated Payloads

All packets written to `0000fa02-0000-1000-8000-00805f9b34fb` use a **Little-Endian** header format:
`[Length_LSB, Length_MSB, Opcode, Subcommand, ...Payload]` where `Length` is the total message size in bytes.

### 3.1. Direct Control Commands

| Feature | TX Payload (Hex) | RX Notification on `fa03` (Hex) | Parameter Details |
| :--- | :--- | :--- | :--- |
| **Sync RTC + Get Device Info** | `0b 00 01 80 <YY> <MM> <DD> <WD> <hh> <mm> <ss>` | `09 00 01 80 04 0c 01 03 00` | `YY`=Year%100, `WD`=Weekday (1=Mon..7=Sun). RX returns: FW `4.12` (`04 0c`), switch `01`, screen_type `03` (32x32), pwd `00`. |
| **Screen Power ON** | `05 00 07 01 01` | `05 00 07 01 01` | Last byte `01` = ON. |
| **Screen Power OFF** | `05 00 07 01 00` | `05 00 07 01 00` | Last byte `00` = OFF. |
| **Set Brightness (5–100%)** | `05 00 04 80 <BR>` | `05 00 04 80 01` | `<BR>` from `0x05` (5%) to `0x64` (100%). E.g., `1e` (30%), `4b` (75%), `64` (100%). |
| **Flip Screen 180°** | `05 00 06 80 <FLIP>` | `05 00 06 80 01` | `<FLIP>`: `00` = Normal, `01` = Rotated 180°. |
| **Freeze / Pause Screen** | `04 00 03 00` | `05 00 03 00 01` | Toggles animation pause/resume. |
| **Fullscreen Solid RGB Color** | `07 00 02 02 <R> <G> <B>` | `05 00 02 02 01` | `<R> <G> <B>` from `0x00` to `0xFF`. |
| **Draw Pixel(s) (Graffiti Mode)** | `<LEN_LO> <LEN_HI> 05 01 00 <R> <G> <B> <X1> <Y1> ...` | *(No ACK or `05 00 05 01 01`)* | Draws a single pixel (`0a 00 05 01 00 FF 00 00 0F 0F`) or up to 255 `(X, Y)` coordinates of the same `(R, G, B)` color in one packet. |
| **Built-in Clock Mode** | `08 00 06 01 <FLAGS> <R> <G> <B>` | `05 00 06 01 01` | `<FLAGS>` = `style (0..7) \| (0x80 if show_date) \| (0x40 if 24h)`. |
| **Toggle DIY Draw Mode** | `05 00 04 01 <MODE>` | `05 00 04 01 01` | `<MODE>`: `01` = Enable DIY mode, `00` = Disable DIY mode. |

### 3.2. Multi-Chunk Transfers (Text, PNG/RGB Images, and Animated GIFs)

For larger payloads, the protocol splits the payload into **4096-byte logical chunks**, prepends a **16-byte header** (or 9-byte header in DIY Raw RGB mode), and segments each 4 KB chunk into BLE packets of up to **509 bytes** (paced at `20 ms` intervals between BLE writes):

* **16-Byte Chunk Header Structure:**
  * `Bytes 0..1`: Current chunk length + 16 (`uint16_le`)
  * `Byte 2`: Transfer type (`0x01` = Animated GIF, `0x02` = Static PNG Image, `0x03` = Scrolling Text Bitmaps)
  * `Byte 3`: `0x00`
  * `Byte 4`: Continuation flag (`0x00` for the first 4 KB chunk, `0x02` for subsequent chunks)
  * `Bytes 5..8`: Total uncompressed payload length (`uint32_le`)
  * `Bytes 9..12`: `CRC32` checksum of the entire payload (`uint32_le`)
  * `Bytes 13..15`: Display time / slot metadata (`00 00 0C` for text, `05 00 0D` to display an image/GIF immediately)
* **Flow-Control Notifications on `0000fa03`:**
  * `05 00 <TYPE> 00 01`: 4 KB chunk received OK; ready for the next 4 KB chunk.
  * `05 00 <TYPE> 00 03`: Full transfer completed, verified, and rendered on screen (hardware-verified for Text `0500030003`, PNG `0500020003`, and GIF `0500010003`).

---

## 4. Setup & PoC Usage (`uv`)

This project uses `uv` for fast, isolated Python dependency management (`bleak`, `pillow`, and `idotmatrix-api-client`).

### Configuration (`.env` or `~/.config/ble-led-matrix/config.env`)

Set your device's BLE MAC address in `.env` or `~/.config/ble-led-matrix/config.env` (see [`.env.example`](./.env.example)):

```env
BLE_MATRIX_MAC='AA:BB:CC:DD:EE:FF'
```

### Quick Test Commands

```bash
# Install dependencies in an isolated .venv
uv sync

# 1. Scan for nearby BLE devices and highlight IDM-* candidates
uv run python poc_matrix.py scan

# 2. Inspect the full GATT service and characteristic table
uv run python poc_matrix.py gatt

# 3. Query firmware version (4.12), screen type (32x32), and sync RTC clock
uv run python poc_matrix.py info

# 4. Turn screen ON / OFF
uv run python poc_matrix.py power on
uv run python poc_matrix.py power off

# 5. Adjust brightness (5 to 100%)
uv run python poc_matrix.py brightness 80

# 6. Paint solid fullscreen RGB colors
uv run python poc_matrix.py color red
uv run python poc_matrix.py color "#00FF88"

# 7. Paint individual pixel(s) (X, Y, Color) or multi-pixel patterns
uv run python poc_matrix.py pixel 15 15 yellow
uv run python poc_matrix.py pixels-demo

# 8. Send scrolling text with color, speed, and animation mode
uv run python poc_matrix.py text "HELLO ORANGE PI" --color cyan --speed 85 --mode marquee

# 9. Generate on-the-fly with Pillow and upload 32x32 test images (testcard, heart, ha)
uv run python poc_matrix.py image --pattern testcard
uv run python poc_matrix.py image --pattern ha
uv run python poc_matrix.py image --pattern heart

# 10. Generate on-the-fly with Pillow and upload a 32x32 animated plasma GIF
uv run python poc_matrix.py gif

# 11. Run the complete validation suite or launch the interactive CLI menu
uv run python poc_matrix.py demo-all
uv run python poc_matrix.py interactive
```

---

## 5. Phase 2: Orange Pi 4 Pro & Home Assistant Integration (Implemented)

This repository now includes a native Home Assistant custom integration at [`custom_components/idotmatrix`](./custom_components/idotmatrix) designed around `idotmatrix-api-client==1.1.0`, Home Assistant's `bluetooth` (`habluetooth` + `bleak-retry-connector`), and a pure-Pillow 32x32 pixel-art renderer.

### Host Prerequisites (Orange Pi 4 Pro / Linux BlueZ)

Ensure the host BlueZ daemon is enabled and `hci0` is up before Home Assistant starts (HA mounts `/run/dbus:/run/dbus:ro`):

```bash
sudo systemctl enable --now bluetooth
hciconfig hci0
```

### Installation & Deployment into Home Assistant

Because the Home Assistant Docker container only mounts `/config`, deploy by copying (not symlinking) the component:

```bash
./scripts/deploy_ha.sh
```

Store your panel's BLE MAC address in Home Assistant's `secrets.yaml` (never in git), add the YAML import block or use the Home Assistant UI Bluetooth auto-discovery flow, and copy the example dashboard/automations from [`homeassistant_examples/`](./homeassistant_examples):

* [`homeassistant_examples/configuration.yaml.snippet`](./homeassistant_examples/configuration.yaml.snippet) — Multi-panel `idotmatrix:` YAML list (`Sala`, `Cuarto`, expandable for `Oficina`), `light.all_idotmatrix_panels` group, and `input_datetime` sleep window helpers
* [`homeassistant_examples/automations.yaml`](./homeassistant_examples/automations.yaml) — Daily 24h `sprites.db` refresh and configurable `01:00–07:00` sleep window schedule (each display runs its own independent HA rotation scheduler natively)
* [`homeassistant_examples/lovelace_matrix.yaml`](./homeassistant_examples/lovelace_matrix.yaml) — 3-tab Lovelace dashboard (`Overview`, `Sprite Deck`, `Schedule & System`)

### Exposed Entities & Services

* **Entities (per configured panel):**
  * `light.<panel>` — Power ON/OFF, brightness (5–100%), solid RGB color, and built-in clock/effect presets (plus `light.all_idotmatrix_panels` master group); persists power and `asleep_by_schedule` across restarts so manual room shutdown (`light.turn_off`) stays off past the 07:00 wake schedule
  * `select.<panel>_rotation_mode`, `switch.<panel>_auto_rotate`, `number.<panel>_rotation_interval`, `select.<panel>_sprite_topic` — Independent per-display rotation mode, on/off toggle, timer interval (1–60 min), and sprite topic filter (persisted across restarts)
  * `image.<panel>_live_preview` — Crisp 256×256 nearest-neighbor upscaled PNG preview of the current 32×32 frame
  * `image.<panel>_sprite_deck` — Labeled visual contact sheet PNG of all ~120 sprites in today's 24h deck
  * `select.<panel>_screen` — Instant screen override (`Printer Status`, `Room Temperature`, `Random Sprite`, `Maze Solver`, `Clock`, `Home Assistant`)
  * `switch.<panel>_flip_180`, `switch.<panel>_sleep_schedule` — Rotate screen 180° & opt each panel in/out of the configured sleep window (`01:00–07:00` default)
  * `button.<panel>_next_sprite`, `button.<panel>_refresh_sprite_db`, `button.<panel>_sync_time`, `button.<panel>_freeze_toggle`, and `button.<panel>_reset_clear_storage`
  * `sensor.<panel>_mode` — Current display mode, active screen, sprite metadata/deck count, firmware version, and diagnostics
* **Services (`idotmatrix.*`):**
  * `idotmatrix.show_printer_status` — Renders a 32x32 Bambu Lab printer status & completion percentage bar (`running`, `pause`, `prepare`, `finish`, `idle`, `failed`, `offline`)
  * `idotmatrix.show_temperature` — Renders a 32x32 dual indoor (`sensor.plant_temperature`) and outdoor (`weather.home` temperature + weather icon) screen (or indoor-only thermometer view when `outdoor_entity` is empty)
  * `idotmatrix.show_sprite` — Picks 1 unshown 32x32 sprite from today's 24h SQLite deck across 14 topics (`minecraft`, `mindustry`, `mario`, `cute_animals`, `memes`, `3ds_gaming`, `pop_culture`, `math`, `space`, `fun`, `retro_arcade`, `maker_3d`, `food_drinks`, `fantasy_rpg`)
  * `idotmatrix.refresh_sprite_db` — Pulls fresh sprites from online catalogs + daily procedural art into `sprites.db` and prunes old cycle PNGs
  * `idotmatrix.show_maze` — Modular pre-compiled GIF generator (`modes/maze.py`, 6-seed bounded pool, ≤ 96 frames, ≤ 28 KB) animating maze carving, BFS wave exploration, and shortest-path solving
  * `idotmatrix.sleep_panel` — Turns off target panel(s) for the configured sleep window (`asleep_by_schedule: true`) so `07:00` wake-up skips rooms manually shut down
  * `idotmatrix.show_text`, `idotmatrix.show_image`, `idotmatrix.show_gif`, `idotmatrix.show_clock`, `idotmatrix.show_effect`, `idotmatrix.set_pixel`, `idotmatrix.reset_device`

### Dashboard Frame Reliability

Frequent dashboard refreshes (`show_printer_status` and `show_temperature`) upload directly to the panel's RAM framebuffer using DIY raw RGB mode (`set_mode(EnableDIY)` + `upload_image_pixeldata`) and skip redundant uploads when the rendered 32x32 frame is identical. If a static image or GIF upload ever receives `0500020000` (`UploadError`), the hub automatically runs `clear_storage()` + `common.reset()` and retries.

### Running Unit Tests

```bash
uv run python -m unittest discover -s tests -v
```

See [`agent-handover.md`](./agent-handover.md) for full Phase 1 protocol notes and Phase 2 deployment/architecture details.
