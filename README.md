# Matriz LED RGB 32x32 BLE (`IDM-*` / Placa `TR2306H101-7`) — Documentación de Ingeniería Inversa y PoC

Documentación técnica completa de la Fase 1 (descubrimiento BLE, protocolo GATT confirmado, payloads validados y herramienta CLI/PoC en Python con `uv` y `bleak`), lista para la migración en la **Fase 2 a Orange Pi 4 Pro (Home Assistant)** (ver [`agent-handover.md`](./agent-handover.md)).

---

## 1. Identificación de Hardware y BLE

* **Placa PCB:** `TR2306H101-7`
* **Microcontrolador BLE:** JieLi (arquitectura dual-service GATT `0x00FA` + `0xAE00`)
* **Drivers de Matriz:** Columnas `SM16208SJ` + Multiplexores de Fila `SM5166PF` (32x32 píxeles RGB)
* **Nombre BLE Anunciado (`local_name`):** `IDM-<XXXXXX>` (prefijo `IDM-` + últimos 3 bytes hexadecimales de la MAC)
* **Dirección MAC:** Configurable mediante variable de entorno `BLE_MATRIX_MAC`, archivo local `.env` o `~/.config/ble-led-matrix/config.env` (si no se define, el script descubre automáticamente el primer dispositivo `IDM-*` cercano).
* **Manufacturer Data:**
  * Company ID: `0x5254` (`21076` decimal, ASCII `"RT"`)
  * Payload de anuncio: `00 70 03 04 0c 00 01 04`
* **Información reportada por el Firmware (vía comando `SET_TIME` `01 80`):**
  * **Versión de Firmware:** `4.12` (`0x04`, `0x0C`)
  * **Screen Type:** `3` (`ScreenSize.SIZE_32x32` — Matriz 32x32)
  * **Protección por contraseña:** `False` (`0x00`)
  * **MTU Negociado en Linux (BlueZ):** `512 bytes` (tamaño máximo de paquete de escritura sin respuesta: `509 bytes`)

---

## 2. Tabla GATT (Servicios y Características)

| Servicio UUID | Característica UUID | Handle | Propiedades | Descripción y Uso |
| :--- | :--- | :--- | :--- | :--- |
| `000000fa-0000-1000-8000-00805f9b34fb` | **`0000fa02-0000-1000-8000-00805f9b34fb`** | `0x0005` | `write-without-response`, `write` | **Canal TX Principal:** Todos los comandos de control y transferencia de bloques (texto, PNG, DIY RGB, GIF) se escriben en esta característica. |
| `000000fa-0000-1000-8000-00805f9b34fb` | **`0000fa03-0000-1000-8000-00805f9b34fb`** | `0x0008` | `notify` (CCCD `0x000a`) | **Canal RX de Notificaciones (ACK):** El panel envía confirmaciones de cada comando y control de flujo por cada bloque de 4 KB subido. |
| `0000ae00-0000-1000-8000-00805f9b34fb` | `0000ae01-0000-1000-8000-00805f9b34fb` | `0x0081` | `write-without-response` | Canal secundario propietario del SDK JieLi (OTA / diagnóstico interno, no requerido para control de pantalla). |
| `0000ae00-0000-1000-8000-00805f9b34fb` | `0000ae02-0000-1000-8000-00805f9b34fb` | `0x0083` | `notify` (CCCD `0x0085`) | Notificaciones del canal secundario JieLi. |

---

## 3. Protocolo Confirmado y Payloads Validados

Todos los paquetes enviados a `0000fa02-0000-1000-8000-00805f9b34fb` siguen una estructura de encabezado en **Little-Endian**:
`[Length_LSB, Length_MSB, Opcode, Subcommand, ...Payload]` donde `Length` es el tamaño total del mensaje en bytes.

### 3.1. Comandos de Control Directo

| Función | Payload TX (Hex) | Notificación RX en `fa03` (Hex) | Detalles de Parámetros |
| :--- | :--- | :--- | :--- |
| **Sync RTC + Info Dispositivo** | `0b 00 01 80 <YY> <MM> <DD> <WD> <hh> <mm> <ss>` | `09 00 01 80 04 0c 01 03 00` | `YY`=Año%100, `WD`=Día semana (1=Lun..7=Dom). RX devuelve: FW `4.12` (`04 0c`), switch `01`, screen_type `03` (32x32), pwd `00`. |
| **Encender Pantalla (ON)** | `05 00 07 01 01` | `05 00 07 01 01` |Último byte `01` = Encendido. |
| **Apagar Pantalla (OFF)** | `05 00 07 01 00` | `05 00 07 01 00` | Último byte `00` = Apagado. |
| **Ajustar Brillo (5–100%)** | `05 00 04 80 <BR>` | `05 00 04 80 01` | `<BR>` entre `0x05` (5%) y `0x64` (100%). Ej.: `1e` (30%), `4b` (75%), `64` (100%). |
| **Rotar Pantalla 180°** | `05 00 06 80 <FLIP>` | `05 00 06 80 01` | `<FLIP>`: `00` = Normal, `01` = Rotado 180°. |
| **Congelar Pantalla** | `04 00 03 00` | `05 00 03 00 01` | Alterna pausa/reproducción de animación. |
| **Color Sólido Pantalla Completa** | `07 00 02 02 <R> <G> <B>` | `05 00 02 02 01` | `<R> <G> <B>` de `0x00` a `0xFF`. |
| **Pintar Píxel(es) (Modo Graffiti)** | `<LEN_LO> <LEN_HI> 05 01 00 <R> <G> <B> <X1> <Y1> ...` | *(Sin ACK o `05 00 05 01 01`)* | Permite pintar 1 píxel (`0a 00 05 01 00 FF 00 00 0F 0F`) o hasta 255 coordenadas `(X, Y)` del mismo color `(R, G, B)` en un solo paquete. |
| **Modo Reloj Integrado** | `08 00 06 01 <FLAGS> <R> <G> <B>` | `05 00 06 01 01` | `<FLAGS>` = `style (0..7) \| (0x80 si fecha) \| (0x40 si 24h)`. |
| **Entrar a Modo DIY Dibujo** | `05 00 04 01 <MODE>` | `05 00 04 01 01` | `<MODE>`: `01` = Habilitar DIY, `00` = Salir DIY. |

### 3.2. Transferencias Multi-Bloque (Texto, Imágenes PNG/RGB y GIFs)

Para payloads grandes, el protocolo divide los datos en **chunks lógicos de 4096 bytes**, les antepone una cabecera de **16 bytes** (o 9 bytes en DIY Raw RGB), y fragmenta cada chunk en paquetes BLE de hasta **509 bytes** (con 20 ms de pausa entre escrituras GATT):

* **Cabecera de 16 bytes:**
  * `Bytes 0..1`: Longitud del chunk actual + 16 (`uint16_le`)
  * `Byte 2`: Tipo de transferencia (`0x01` = GIF animado, `0x02` = Imagen estática PNG, `0x03` = Texto con bitmaps)
  * `Byte 3`: `0x00`
  * `Byte 4`: Flag de continuación (`0x00` para el primer chunk de 4 KB, `0x02` para chunks subsiguientes)
  * `Bytes 5..8`: Longitud total del payload completo (`uint32_le`)
  * `Bytes 9..12`: Checksum `CRC32` del payload completo (`uint32_le`)
  * `Bytes 13..15`: Metadatos de visualización / slot (`00 00 0C` para texto, `05 00 0D` para mostrar imagen/GIF inmediatamente)
* **Notificaciones de Control de Flujo en `0000fa03`:**
  * `05 00 <TYPE> 00 01`: Chunk de 4 KB recibido correctamente, listo para el siguiente chunk.
  * `05 00 <TYPE> 00 03`: Transferencia completa finalizada y renderizada en pantalla (confirmado en nuestras pruebas para Texto `0500030003`, PNG `0500020003` y GIF `0500010003`).

---

## 4. Uso del Proyecto y Script PoC (`uv`)

El entorno se encuentra en `/home/manuel/idotmatrix-poc` y utiliza `uv` con `bleak`, `pillow` e `idotmatrix-api-client` (fork mantenido que corrige el manejo de ACKs GATT, fuentes empaquetadas y reconexión automática).

### Comandos de Prueba Rápidos

```bash
cd /home/manuel/idotmatrix-poc

# 1. Escanear dispositivos BLE cercanos e identificar la matriz
uv run python poc_matrix.py scan

# 2. Inspeccionar la tabla GATT completa del panel
uv run python poc_matrix.py gatt

# 3. Consultar firmware (4.12), tipo de pantalla (32x32) y sincronizar hora
uv run python poc_matrix.py info

# 4. Encender y apagar la pantalla
uv run python poc_matrix.py power on
uv run python poc_matrix.py power off

# 5. Ajustar brillo (5 a 100%)
uv run python poc_matrix.py brightness 80

# 6. Pintar colores sólidos
uv run python poc_matrix.py color red
uv run python poc_matrix.py color "#00FF88"

# 7. Pintar un píxel individual (X, Y, Color) o patrón multi-píxel
uv run python poc_matrix.py pixel 15 15 yellow
uv run python poc_matrix.py pixels-demo

# 8. Enviar texto en scroll con color, velocidad y modo
uv run python poc_matrix.py text "HOLA ORANGE PI" --color cyan --speed 85 --mode marquee

# 9. Generar con Pillow y enviar imágenes de prueba 32x32 (testcard, heart, ha)
uv run python poc_matrix.py image --pattern testcard
uv run python poc_matrix.py image --pattern ha
uv run python poc_matrix.py image --pattern heart

# 10. Generar con Pillow y enviar un GIF animado 32x32
uv run python poc_matrix.py gif

# 11. Ejecutar la suite completa de validación o el menú interactivo
uv run python poc_matrix.py demo-all
uv run python poc_matrix.py interactive
```

---

## 5. Notas para Fase 2 (Migración a Orange Pi 4 Pro + Home Assistant)

1. **Portabilidad:** Todo el código en `poc_matrix.py` es Python puro asíncrono (`asyncio` + `bleak` + `Pillow` + `idotmatrix-api-client`), sin dependencias de X11/Wayland, listo para correr en ARM64 (`aarch64`) sobre la Orange Pi 4 Pro.
2. **Integración con Home Assistant:**
   * `IDotMatrixClient` acepta directamente un objeto `BLEDevice` proveniente del scanner Bluetooth nativo de Home Assistant o de un proxy ESPHome (`ble_device=...`, `install_signal_handlers=False`), evitando conflictos de escaneo con `org.bluez.Error.InProgress`.
   * Si en algún momento el adaptador HCI de Linux queda con un escaneo bloqueado (`InProgress`), basta con ejecutar `sudo hciconfig hci0 reset && sudo systemctl restart bluetooth`.
