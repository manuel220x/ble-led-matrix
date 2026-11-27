#!/usr/bin/env python3
"""
PoC CLI & Interactive Tool for 32x32 BLE RGB LED Matrix (iDotMatrix / IDM-* / JieLi TR2306H101-7).

Architecture designed for portability to Orange Pi 4 Pro / Home Assistant:
- Pure async Python with `bleak`, `Pillow`, and `idotmatrix-api-client`
- No heavy GUI dependencies
- Supports both subcommand CLI usage and an interactive menu
"""

import argparse
import asyncio
import io
import logging
import math
import os
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from bleak import BleakClient, BleakScanner
from PIL import Image, ImageDraw

from idotmatrix.client import IDotMatrixClient
from idotmatrix.modules.clock import ClockStyle
from idotmatrix.modules.effect import EffectStyle
from idotmatrix.modules.image import ImageMode
from idotmatrix.modules.text import TextColorMode, TextMode
from idotmatrix.screensize import ScreenSize
from idotmatrix.util.image_utils import ResizeMode

DEFAULT_MAC: Optional[str] = None
ASSETS_DIR = Path(__file__).parent / "assets"
CONFIG_PATHS = [
    Path(__file__).parent / ".env",
    Path.home() / ".config" / "ble-led-matrix" / "config.env",
    Path.home() / ".config" / "ble-led-matrix" / ".env",
    Path.home() / "config" / "ble-led-matrix" / "config.env",
    Path.home() / "config" / "ble-led-matrix" / ".env",
]


def load_configured_mac() -> Optional[str]:
    """
    Resolve the BLE MAC address without hardcoding sensitive hardware identifiers in git.
    Priority:
      1. Environment variable `BLE_MATRIX_MAC` (or `IDOTMATRIX_MAC`)
      2. Local `.env` file in the project directory
      3. User config file `~/.config/ble-led-matrix/config.env`
      4. None (falls back to automatic BLE discovery for `IDM-*` devices)
    """
    for env_key in ("BLE_MATRIX_MAC", "IDOTMATRIX_MAC"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val

    for cfg_path in CONFIG_PATHS:
        if cfg_path.is_file():
            try:
                for raw_line in cfg_path.read_text(encoding="utf-8").splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip('"').strip("'")
                        if k in ("BLE_MATRIX_MAC", "IDOTMATRIX_MAC", "MAC") and v:
                            return v
                    elif len(line) == 17 and line.count(":") == 5:
                        return line
            except OSError:
                pass
    return DEFAULT_MAC


def parse_rgb(color_str: str) -> Tuple[int, int, int]:
    """Parse '#RRGGBB', 'RRGGBB', 'R,G,B', or named colors into (R, G, B)."""
    named = {
        "red": (255, 0, 0),
        "green": (0, 255, 0),
        "blue": (0, 0, 255),
        "white": (255, 255, 255),
        "black": (0, 0, 0),
        "yellow": (255, 255, 0),
        "cyan": (0, 255, 255),
        "magenta": (255, 0, 255),
        "orange": (255, 128, 0),
        "purple": (128, 0, 255),
    }
    s = color_str.strip().lower()
    if s in named:
        return named[s]
    if "," in s:
        parts = [int(x.strip()) for x in s.split(",")]
        if len(parts) != 3 or not all(0 <= c <= 255 for c in parts):
            raise ValueError(f"Invalid RGB tuple: {color_str}")
        return (parts[0], parts[1], parts[2])
    s = s.lstrip("#")
    if s.startswith("0x"):
        s = s[2:]
    if len(s) == 6:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    raise ValueError(f"Cannot parse color '{color_str}'. Use #RRGGBB, R,G,B, or a color name.")


def generate_test_image_32x32(output_path: Path, pattern: str = "testcard") -> Path:
    """Generates a 32x32 test PNG image on the fly using Pillow."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    if pattern == "testcard":
        # Outer 1px border in white, corners in distinct colors
        draw.rectangle([0, 0, 31, 31], outline=(80, 80, 80))
        # Color bars in top half
        bars = [
            (255, 0, 0),
            (255, 165, 0),
            (255, 255, 0),
            (0, 255, 0),
            (0, 255, 255),
            (0, 0, 255),
            (255, 0, 255),
            (255, 255, 255),
        ]
        for idx, col in enumerate(bars):
            x0 = 2 + idx * 3
            draw.rectangle([x0, 2, x0 + 2, 13], fill=col)

        # RGB gradient + geometric circle in bottom half
        for y in range(15, 30):
            for x in range(2, 16):
                r = int((x - 2) / 13 * 255)
                b = int((y - 15) / 14 * 255)
                img.putpixel((x, y), (r, 40, b))

        # Cyber smiley / icon on bottom-right
        draw.ellipse([17, 15, 29, 27], fill=(0, 40, 90), outline=(0, 255, 200))
        img.putpixel((21, 19), (255, 255, 0))
        img.putpixel((25, 19), (255, 255, 0))
        draw.line([20, 23, 22, 25, 24, 25, 26, 23], fill=(0, 255, 128), width=1)

        # Corner orientation markers: Top-Left=Red, Top-Right=Green, Bottom-Left=Blue, Bottom-Right=Yellow
        img.putpixel((0, 0), (255, 0, 0))
        img.putpixel((31, 0), (0, 255, 0))
        img.putpixel((0, 31), (0, 0, 255))
        img.putpixel((31, 31), (255, 255, 0))

    elif pattern == "heart":
        # 32x32 glowing pixel heart
        cx, cy = 15.5, 16.5
        for y in range(32):
            for x in range(32):
                nx = (x - cx) / 11.0
                ny = (cy - y) / 11.0
                # Heart implicit equation: (x^2 + y^2 - 1)^3 - x^2 * y^3 <= 0
                val = (nx * nx + ny * ny - 1.0) ** 3 - (nx * nx) * (ny ** 3)
                if val <= 0:
                    dist = math.sqrt(nx * nx + ny * ny)
                    r = min(255, int(255 - dist * 60))
                    g = max(0, int(40 - dist * 30))
                    b = max(0, int(90 - dist * 50))
                    img.putpixel((x, y), (r, g, b))

    elif pattern == "ha":
        # Home Assistant style house icon for Phase 2 preview
        draw.rectangle([0, 0, 31, 31], fill=(3, 169, 244))
        # White house polygon
        draw.polygon([(16, 4), (4, 16), (8, 16), (8, 27), (24, 27), (24, 16), (28, 16)], fill=(255, 255, 255))
        # Central antenna/tree node in HA cyan
        draw.line([(16, 27), (16, 15)], fill=(3, 169, 244), width=2)
        draw.line([(16, 20), (12, 16)], fill=(3, 169, 244), width=2)
        draw.line([(16, 18), (20, 14)], fill=(3, 169, 244), width=2)
        draw.ellipse([10, 14, 13, 17], fill=(3, 169, 244))
        draw.ellipse([19, 12, 22, 15], fill=(3, 169, 244))
        draw.ellipse([14, 12, 18, 15], fill=(3, 169, 244))

    img.save(output_path, format="PNG")
    return output_path


def generate_test_gif_32x32(output_path: Path, num_frames: int = 12) -> Path:
    """Generates a 32x32 animated GIF (radar / plasma pulse) on the fly using Pillow."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    frames = []
    for f in range(num_frames):
        img = Image.new("RGB", (32, 32), (0, 0, 0))
        phase = (f / num_frames) * 2.0 * math.pi
        for y in range(32):
            for x in range(32):
                dx = x - 15.5
                dy = y - 15.5
                dist = math.sqrt(dx * dx + dy * dy)
                wave = math.sin(dist * 0.6 - phase)
                angle = math.atan2(dy, dx)
                r = int((math.sin(angle + phase) * 0.5 + 0.5) * 255 * max(0.2, wave))
                g = int((math.cos(dist * 0.3 - phase) * 0.5 + 0.5) * 255)
                b = int((math.sin(dist * 0.5 + phase) * 0.5 + 0.5) * 255)
                img.putpixel((x, y), (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b))))
        frames.append(img)

    frames[0].save(
        output_path,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        loop=0,
        duration=80,
        disposal=2,
    )
    return output_path


async def cmd_scan(timeout: float = 6.0):
    """Scan for nearby BLE devices and highlight IDM-* candidates."""
    print(f"[*] Scanning BLE devices for {timeout:.1f}s...")
    devices = await BleakScanner.discover(timeout=timeout, return_adv=True)
    sorted_devs = sorted(
        devices.values(),
        key=lambda x: x[1].rssi if x[1].rssi is not None else -999,
        reverse=True,
    )
    idm_candidates = []
    print(f"{'MAC Address':<20} | {'RSSI':<9} | {'Name':<18} | {'Manufacturer Data'}")
    print("-" * 80)
    for d, adv in sorted_devs:
        name = d.name or adv.local_name or "<Unknown>"
        mfg = {k: v.hex() for k, v in adv.manufacturer_data.items()}
        is_idm = name.startswith("IDM-") or 21076 in mfg
        marker = "👉 " if is_idm else "   "
        print(f"{marker}{d.address:<17} | {str(adv.rssi) + ' dBm':<9} | {name:<18} | {mfg}")
        if is_idm:
            idm_candidates.append((d.address, name, adv.rssi, mfg))

    if idm_candidates:
        print(f"\n[+] Found {len(idm_candidates)} iDotMatrix candidate(s): {idm_candidates[0][1]} ({idm_candidates[0][0]})")
    else:
        print("\n[!] No IDM-* devices detected. Check if the panel is powered on and disconnected from your phone.")


async def cmd_gatt(mac: Optional[str]):
    """Connect via Bleak and list all GATT services, characteristics, and descriptors."""
    target_mac = mac
    if not target_mac:
        print("[*] No MAC specified; scanning for first IDM-* device...")
        devices = await BleakScanner.discover(timeout=6.0, return_adv=True)
        for d, adv in devices.values():
            name = d.name or adv.local_name or ""
            if name.startswith("IDM-") or 21076 in adv.manufacturer_data:
                target_mac = d.address
                print(f"[+] Auto-discovered {name} at {target_mac}")
                break
    if not target_mac:
        raise RuntimeError("No IDM-* device found. Specify --mac or configure BLE_MATRIX_MAC in .env")
    print(f"[*] Connecting to {target_mac} for GATT inspection...")
    async with BleakClient(target_mac, timeout=15.0) as client:
        print(f"[+] Connected! MTU: {client.mtu_size}")
        for service in client.services:
            print(f"\n[Service] {service.uuid} ({service.description})")
            for char in service.characteristics:
                props = ", ".join(char.properties)
                print(f"  ├── [Char] {char.uuid} (Handle: 0x{char.handle:04x}) | Props: [{props}]")
                for desc in char.descriptors:
                    print(f"  │     └── [Desc] {desc.uuid} (Handle: 0x{desc.handle:04x})")


async def get_client(mac: Optional[str]) -> IDotMatrixClient:
    """Create and connect an IDotMatrixClient configured for 32x32 (uses MAC or auto-discovery)."""
    resolved_mac = mac or load_configured_mac()
    if resolved_mac:
        print(f"[*] Target BLE MAC: {resolved_mac}")
    else:
        print("[*] No BLE MAC configured; using automatic BLE discovery (IDM-*)...")
    client = IDotMatrixClient(
        screen_size=ScreenSize.SIZE_32x32,
        mac_address=resolved_mac,
        install_signal_handlers=False,
    )
    await client.connect()
    return client


async def run_cli():
    configured_mac = load_configured_mac()
    parser = argparse.ArgumentParser(
        description="PoC Controller for 32x32 BLE RGB LED Matrix (iDotMatrix / IDM-* / JieLi TR2306H101-7)"
    )
    parser.add_argument(
        "--mac",
        default=configured_mac,
        help="BLE MAC address of the matrix (reads BLE_MATRIX_MAC from .env / ~/.config/ble-led-matrix/config.env, or auto-discovers if unset)",
    )
    parser.add_argument("--debug", action="store_true", help="Enable verbose BLE logging")

    subparsers = parser.add_subparsers(dest="command", help="Command to execute")

    # 1. scan
    p_scan = subparsers.add_parser("scan", help="Scan for BLE devices and identify matrix")
    p_scan.add_argument("--timeout", type=float, default=6.0, help="Scan timeout in seconds")

    # 2. gatt
    subparsers.add_parser("gatt", help="Inspect GATT Services and Characteristics")

    # 3. info
    subparsers.add_parser("info", help="Query device firmware/screen info and sync RTC clock")

    # 4. power
    p_power = subparsers.add_parser("power", help="Turn screen on or off")
    p_power.add_argument("state", choices=["on", "off"], help="Desired power state")

    # 5. brightness
    p_bright = subparsers.add_parser("brightness", help="Adjust screen brightness (5-100%%)")
    p_bright.add_argument("level", type=int, help="Brightness percentage (5 to 100)")

    # 6. color
    p_color = subparsers.add_parser("color", help="Fill screen with a solid RGB color")
    p_color.add_argument("rgb", help="Color as #RRGGBB, R,G,B, or name (red, green, blue, cyan...)")

    # 7. pixel
    p_pixel = subparsers.add_parser("pixel", help="Paint individual pixel(s) in Graffiti mode")
    p_pixel.add_argument("x", type=int, help="X coordinate (0-31)")
    p_pixel.add_argument("y", type=int, help="Y coordinate (0-31)")
    p_pixel.add_argument("rgb", help="Color as #RRGGBB, R,G,B, or name")

    # 8. pixels-demo
    subparsers.add_parser("pixels-demo", help="Draw a multi-pixel pattern using individual pixel commands")

    # 9. text
    p_text = subparsers.add_parser("text", help="Display scrolling or animated text")
    p_text.add_argument("message", help="Text string to display")
    p_text.add_argument("--color", default="cyan", help="Text RGB color (default: cyan)")
    p_text.add_argument("--bg", default=None, help="Optional background RGB color (default: black/off)")
    p_text.add_argument("--speed", type=int, default=80, help="Scroll speed 5-100 (default: 80)")
    p_text.add_argument(
        "--mode",
        choices=["replace", "marquee", "reverse", "up", "down", "blink", "fade", "tetris", "fill"],
        default="marquee",
        help="Text animation mode (default: marquee)",
    )
    p_text.add_argument(
        "--rainbow",
        type=int,
        choices=[0, 1, 2, 3, 4],
        default=0,
        help="Rainbow color mode 1-4 (0 = use --color RGB)",
    )

    # 10. image
    p_img = subparsers.add_parser("image", help="Generate or upload a 32x32 image")
    p_img.add_argument(
        "--file",
        default=None,
        help="Path to custom image file (if omitted, generates a 32x32 test image with Pillow)",
    )
    p_img.add_argument(
        "--pattern",
        choices=["testcard", "heart", "ha"],
        default="testcard",
        help="Generated pattern when --file is not specified",
    )
    p_img.add_argument(
        "--diy",
        action="store_true",
        help="Use raw RGB DIY upload mode instead of PNG static image mode",
    )

    # 11. gif
    p_gif = subparsers.add_parser("gif", help="Generate or upload a 32x32 animated GIF")
    p_gif.add_argument(
        "--file",
        default=None,
        help="Path to custom GIF file (if omitted, generates an animated 32x32 plasma GIF)",
    )

    # 12. clock
    p_clock = subparsers.add_parser("clock", help="Switch panel to built-in clock mode")
    p_clock.add_argument("--style", type=int, default=0, choices=range(0, 8), help="Clock style 0-7")
    p_clock.add_argument("--color", default="white", help="Clock RGB color")

    # 13. demo-all
    subparsers.add_parser("demo-all", help="Run an automated validation suite across all panel capabilities")

    # 14. interactive
    subparsers.add_parser("interactive", help="Launch interactive CLI menu")

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    if args.command == "scan":
        await cmd_scan(args.timeout)
        return
    if args.command == "gatt":
        await cmd_gatt(args.mac)
        return
    if args.command in (None, "interactive"):
        await run_interactive(args.mac)
        return

    client = await get_client(args.mac)
    try:
        await execute_action(client, args)
    finally:
        await client.disconnect()


async def execute_action(client: IDotMatrixClient, args: argparse.Namespace):
    cmd = args.command

    if cmd == "info":
        info = await client.common.get_device_info()
        print(f"[+] Device Info & RTC Synced: {info}")

    elif cmd == "power":
        if args.state == "on":
            await client.turn_on()
            print("[+] Screen turned ON")
        else:
            await client.turn_off()
            print("[+] Screen turned OFF")

    elif cmd == "brightness":
        await client.set_brightness(args.level)
        print(f"[+] Brightness set to {args.level}%")

    elif cmd == "color":
        rgb = parse_rgb(args.rgb)
        await client.color.show_color(rgb)
        print(f"[+] Fullscreen color set to RGB{rgb}")

    elif cmd == "pixel":
        rgb = parse_rgb(args.rgb)
        await client.graffiti.set_pixel(rgb, (args.x, args.y))
        print(f"[+] Pixel ({args.x}, {args.y}) set to RGB{rgb}")

    elif cmd == "pixels-demo":
        print("[*] Clearing canvas to black and drawing diagonal cross + corners via Graffiti protocol...")
        await client.color.show_color((0, 0, 0))
        await asyncio.sleep(0.3)
        diag1 = [(i, i) for i in range(0, 32, 2)]
        diag2 = [(31 - i, i) for i in range(0, 32, 2)]
        center_box = [(x, y) for x in range(13, 19) for y in range(13, 19)]
        await client.graffiti.set_pixels((0, 255, 255), diag1)
        await client.graffiti.set_pixels((255, 0, 255), diag2)
        await client.graffiti.set_pixels((255, 255, 0), center_box)
        print("[+] Graffiti multi-pixel batch drawn!")

    elif cmd == "text":
        mode_map = {
            "replace": TextMode.REPLACE,
            "marquee": TextMode.MARQUEE,
            "reverse": TextMode.REVERSED_MARQUEE,
            "up": TextMode.VERTICAL_RISING_MARQUEE,
            "down": TextMode.VERTICAL_LOWERING_MARQUEE,
            "blink": TextMode.BLINKING,
            "fade": TextMode.FADING,
            "tetris": TextMode.TETRIS,
            "fill": TextMode.FILLING,
        }
        color_mode_map = {
            0: TextColorMode.RGB,
            1: TextColorMode.RAINBOW_1,
            2: TextColorMode.RAINBOW_2,
            3: TextColorMode.RAINBOW_3,
            4: TextColorMode.RAINBOW_4,
        }
        rgb = parse_rgb(args.color)
        bg_rgb = parse_rgb(args.bg) if args.bg else None
        await client.text.show_text(
            text=args.message,
            text_mode=mode_map[args.mode],
            speed=args.speed,
            text_color_mode=color_mode_map[args.rainbow],
            text_color=rgb,
            text_bg_color=bg_rgb,
        )
        print(f"[+] Sent text: '{args.message}' (mode={args.mode}, speed={args.speed}, color={rgb})")

    elif cmd == "image":
        if args.file:
            img_path = Path(args.file)
        else:
            img_path = generate_test_image_32x32(ASSETS_DIR / f"test_{args.pattern}_32x32.png", args.pattern)
            print(f"[+] Generated 32x32 test image at: {img_path}")

        if args.diy:
            await client.image.set_mode(ImageMode.EnableDIY)
            await client.image.upload_image_file(img_path, resize_mode=ResizeMode.FIT, palletize=False)
            print(f"[+] Uploaded {img_path.name} via DIY raw RGB mode")
        else:
            await client.image.show_image_file(img_path, resize_mode=ResizeMode.FIT, png=True)
            print(f"[+] Displayed {img_path.name} via static PNG upload")

    elif cmd == "gif":
        if args.file:
            gif_path = Path(args.file)
        else:
            gif_path = generate_test_gif_32x32(ASSETS_DIR / "test_plasma_32x32.gif")
            print(f"[+] Generated 32x32 animated GIF at: {gif_path}")

        await client.gif.upload_gif_file(gif_path, resize_mode=ResizeMode.FIT)
        print(f"[+] Uploaded animated GIF: {gif_path.name}")

    elif cmd == "clock":
        rgb = parse_rgb(args.color)
        await client.common.set_time(
            __import__("datetime").datetime.now()
        )
        await client.clock.show(style=args.style, show_date=True, hour24=True, color=rgb)
        print(f"[+] Switched to Clock mode (style={args.style}, color={rgb})")

    elif cmd == "demo-all":
        print("=== Starting Full Capability Validation Suite on 32x32 Matrix ===")
        info = await client.common.get_device_info()
        print(f"[1/7] Device Info & Time Sync: {info}")
        await asyncio.sleep(1.0)

        print("[2/7] Power On & Brightness test (30% -> 100% -> 75%)...")
        await client.turn_on()
        await client.set_brightness(30)
        await client.color.show_color((255, 0, 0))
        await asyncio.sleep(1.2)
        await client.set_brightness(100)
        await client.color.show_color((0, 255, 0))
        await asyncio.sleep(1.2)
        await client.set_brightness(75)
        await client.color.show_color((0, 0, 255))
        await asyncio.sleep(1.2)

        print("[3/7] Graffiti individual pixel & batch drawing...")
        await client.color.show_color((0, 0, 0))
        await asyncio.sleep(0.3)
        diag1 = [(i, i) for i in range(0, 32)]
        diag2 = [(31 - i, i) for i in range(0, 32)]
        await client.graffiti.set_pixels((0, 255, 255), diag1)
        await client.graffiti.set_pixels((255, 0, 128), diag2)
        await client.graffiti.set_pixel((255, 255, 255), (15, 15))
        await asyncio.sleep(2.5)

        print("[4/7] Custom scrolling text ('HOLA LINUX 32x32')...")
        await client.text.show_text(
            text="HOLA LINUX 32x32",
            text_mode=TextMode.MARQUEE,
            speed=85,
            text_color_mode=TextColorMode.RGB,
            text_color=(0, 255, 200),
        )
        await asyncio.sleep(4.5)

        print("[5/7] 32x32 Pillow-generated Test Card & Home Assistant icon...")
        p1 = generate_test_image_32x32(ASSETS_DIR / "test_testcard_32x32.png", "testcard")
        await client.image.show_image_file(p1, png=True)
        await asyncio.sleep(3.0)

        p2 = generate_test_image_32x32(ASSETS_DIR / "test_ha_32x32.png", "ha")
        await client.image.show_image_file(p2, png=True)
        await asyncio.sleep(3.0)

        print("[6/7] 32x32 Animated GIF upload...")
        g1 = generate_test_gif_32x32(ASSETS_DIR / "test_plasma_32x32.gif")
        await client.gif.upload_gif_file(g1)
        await asyncio.sleep(3.5)

        print("[7/7] Leaving panel on Heart 32x32 test image...")
        p3 = generate_test_image_32x32(ASSETS_DIR / "test_heart_32x32.png", "heart")
        await client.image.show_image_file(p3, png=True)
        print("=== Validation Suite Complete! ===")


async def run_interactive(mac: str):
    print(f"Connecting to 32x32 Matrix at {mac}...")
    client = await get_client(mac)
    print(f"Connected to {mac}!")
    try:
        while True:
            print(
                "\n--- iDotMatrix 32x32 PoC Menu ---\n"
                "1) Turn ON                  2) Turn OFF\n"
                "3) Set Brightness (5-100)   4) Solid Color (R,G,B / name)\n"
                "5) Paint Pixel (X, Y, RGB)  6) Graffiti Multi-Pixel Demo\n"
                "7) Send Scrolling Text      8) Send 32x32 Pillow Test Image\n"
                "9) Send 32x32 Animated GIF  10) Built-in Clock Mode\n"
                "11) Device Info & Sync RTC  0) Exit"
            )
            choice = (await asyncio.to_thread(input, "Select option: ")).strip()
            if choice == "0":
                break
            elif choice == "1":
                await client.turn_on()
                print("[+] Screen ON")
            elif choice == "2":
                await client.turn_off()
                print("[+] Screen OFF")
            elif choice == "3":
                val = int((await asyncio.to_thread(input, "Brightness (5-100): ")).strip())
                await client.set_brightness(val)
                print(f"[+] Brightness set to {val}%")
            elif choice == "4":
                c = (await asyncio.to_thread(input, "Color (#RRGGBB, R,G,B or name): ")).strip()
                await client.color.show_color(parse_rgb(c))
            elif choice == "5":
                raw = (await asyncio.to_thread(input, "Enter 'X Y COLOR' (e.g. 15 15 red): ")).strip().split()
                await client.graffiti.set_pixel(parse_rgb(raw[2]), (int(raw[0]), int(raw[1])))
            elif choice == "6":
                ns = argparse.Namespace(command="pixels-demo")
                await execute_action(client, ns)
            elif choice == "7":
                msg = (await asyncio.to_thread(input, "Text: ")).strip()
                col = (await asyncio.to_thread(input, "Color (default cyan): ")).strip() or "cyan"
                spd = int((await asyncio.to_thread(input, "Speed 5-100 (default 80): ")).strip() or "80")
                await client.text.show_text(
                    text=msg,
                    text_mode=TextMode.MARQUEE,
                    speed=spd,
                    text_color_mode=TextColorMode.RGB,
                    text_color=parse_rgb(col),
                )
            elif choice == "8":
                pat = (await asyncio.to_thread(input, "Pattern [testcard/heart/ha] (default testcard): ")).strip() or "testcard"
                p = generate_test_image_32x32(ASSETS_DIR / f"test_{pat}_32x32.png", pat)
                await client.image.show_image_file(p, png=True)
            elif choice == "9":
                g = generate_test_gif_32x32(ASSETS_DIR / "test_plasma_32x32.gif")
                await client.gif.upload_gif_file(g)
            elif choice == "10":
                st = int((await asyncio.to_thread(input, "Clock style 0-7 (default 0): ")).strip() or "0")
                await client.clock.show(style=st, show_date=True, hour24=True, color=(0, 255, 200))
            elif choice == "11":
                info = await client.common.get_device_info()
                print(f"[+] Device Info: {info}")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(run_cli())
