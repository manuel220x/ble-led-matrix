"""Pure-Pillow 32x32 pixel-art dashboard renderers for the iDotMatrix panel."""

from __future__ import annotations

import math
from typing import Iterable, Tuple

from PIL import Image, ImageDraw

RGB = Tuple[int, int, int]

# Clean 7px-tall bitmap font tuned for 32x32 LED matrix legibility.
FONT_5X7: dict[str, list[str]] = {
    "0": ["0110", "1001", "1001", "1001", "1001", "1001", "0110"],
    "1": ["010", "110", "010", "010", "010", "010", "111"],
    "2": ["0110", "1001", "0001", "0010", "0100", "1000", "1111"],
    "3": ["1110", "0001", "0001", "0110", "0001", "0001", "1110"],
    "4": ["1001", "1001", "1001", "1111", "0001", "0001", "0001"],
    "5": ["1111", "1000", "1000", "1110", "0001", "0001", "1110"],
    "6": ["0111", "1000", "1000", "1110", "1001", "1001", "0110"],
    "7": ["1111", "0001", "0010", "0010", "0100", "0100", "0100"],
    "8": ["0110", "1001", "1001", "0110", "1001", "1001", "0110"],
    "9": ["0110", "1001", "1001", "0111", "0001", "0001", "1110"],
    ".": ["00", "00", "00", "00", "00", "11", "11"],
    "-": ["000", "000", "000", "111", "000", "000", "000"],
    "+": ["000", "000", "010", "111", "010", "000", "000"],
    "°": ["010", "101", "010", "000", "000", "000", "000"],
    "%": ["11001", "11010", "00010", "00100", "01000", "01011", "10011"],
    ":": ["0", "1", "1", "0", "1", "1", "0"],
    "/": ["001", "001", "010", "010", "010", "100", "100"],
    "!": ["1", "1", "1", "1", "1", "0", "1"],
    "?": ["0110", "1001", "0001", "0010", "0100", "0000", "0100"],
    " ": ["00", "00", "00", "00", "00", "00", "00"],
    "A": ["0110", "1001", "1001", "1111", "1001", "1001", "1001"],
    "B": ["1110", "1001", "1001", "1110", "1001", "1001", "1110"],
    "C": ["0111", "1000", "1000", "1000", "1000", "1000", "0111"],
    "D": ["1110", "1001", "1001", "1001", "1001", "1001", "1110"],
    "E": ["1111", "1000", "1000", "1110", "1000", "1000", "1111"],
    "F": ["1111", "1000", "1000", "1110", "1000", "1000", "1000"],
    "G": ["0111", "1000", "1000", "1011", "1001", "1001", "0111"],
    "H": ["1001", "1001", "1001", "1111", "1001", "1001", "1001"],
    "I": ["111", "010", "010", "010", "010", "010", "111"],
    "J": ["0011", "0001", "0001", "0001", "1001", "1001", "0110"],
    "K": ["1001", "1010", "1100", "1000", "1100", "1010", "1001"],
    "L": ["1000", "1000", "1000", "1000", "1000", "1000", "1111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["0110", "1001", "1001", "1001", "1001", "1001", "0110"],
    "P": ["1110", "1001", "1001", "1110", "1000", "1000", "1000"],
    "Q": ["0110", "1001", "1001", "1001", "1011", "1010", "0101"],
    "R": ["1110", "1001", "1001", "1110", "1010", "1001", "1001"],
    "S": ["0111", "1000", "1000", "0110", "0001", "0001", "1110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["1001", "1001", "1001", "1001", "1001", "1001", "0110"],
    "V": ["10001", "10001", "10001", "10001", "01010", "01010", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "11011", "10001"],
    "X": ["10001", "01010", "00100", "00100", "00100", "01010", "10001"],
    "Y": ["10001", "01010", "00100", "00100", "00100", "00100", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
}


def _safe_put(img: Image.Image, x: int, y: int, color: RGB) -> None:
    if 0 <= x < img.width and 0 <= y < img.height:
        img.putpixel((x, y), color)


def _draw_sprite(img: Image.Image, x0: int, y0: int, rows: Iterable[str], palette: dict[str, RGB]) -> None:
    for dy, row in enumerate(rows):
        for dx, ch in enumerate(row):
            color = palette.get(ch)
            if color is not None:
                _safe_put(img, x0 + dx, y0 + dy, color)


def measure_pixel_text(text: str, spacing: int = 1) -> int:
    """Measure pixel width of a string rendered in FONT_5X7."""
    if not text:
        return 0
    total = 0
    upper = text.upper()
    for idx, ch in enumerate(upper):
        glyph = FONT_5X7.get(ch, FONT_5X7["?"])
        total += len(glyph[0])
        if idx < len(upper) - 1:
            total += spacing
    return total


def draw_pixel_text(
    img: Image.Image,
    x: int,
    y: int,
    text: str,
    color: RGB,
    spacing: int = 1,
) -> None:
    """Draw crisp bitmap text onto img at (x, y)."""
    cursor = x
    for ch in text.upper():
        glyph = FONT_5X7.get(ch, FONT_5X7["?"])
        width = len(glyph[0])
        for dy, row in enumerate(glyph):
            for dx, bit in enumerate(row):
                if bit == "1":
                    _safe_put(img, cursor + dx, y + dy, color)
        cursor += width + spacing


def draw_centered_text(img: Image.Image, y: int, text: str, color: RGB, spacing: int = 1) -> None:
    """Draw centered bitmap text horizontally within a 32px canvas."""
    width = measure_pixel_text(text, spacing=spacing)
    if width > img.width and spacing > 0:
        spacing = 0
        width = measure_pixel_text(text, spacing=0)
    x = max(0, (img.width - width) // 2)
    draw_pixel_text(img, x, y, text, color, spacing=spacing)


def _parse_progress(value: object) -> int:
    try:
        pct = int(round(float(value)))  # type: ignore[arg-type]
        return max(0, min(100, pct))
    except (TypeError, ValueError):
        return 0


def render_printer_screen(
    status: str | None,
    progress: float | int | str | None,
    online: bool = True,
) -> Image.Image:
    """Render a 32x32 Bambu Lab printer status & progress dashboard image."""
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    norm_status = (status or "unknown").strip().lower()
    if not online or norm_status == "offline":
        norm_status = "offline"

    pct = _parse_progress(progress)

    frame_silver = (150, 165, 180)
    frame_top = (195, 210, 225)
    interior_bg = (14, 18, 26)
    gantry_gray = (120, 130, 145)
    plate_gray = (110, 120, 135)

    active_states = {
        "running": ((0, 230, 118), (0, 255, 170), (255, 160, 40)),
        "prepare": ((0, 210, 255), (80, 235, 255), (255, 140, 0)),
        "slicing": ((0, 210, 255), (80, 235, 255), (255, 140, 0)),
        "pause": ((255, 179, 0), (255, 213, 79), (255, 179, 0)),
    }

    if norm_status in active_states:
        accent, part_color, nozzle_color = active_states[norm_status]
        # Compact 14x11 enclosed 3D printer centered at x=9..22, y=1..11
        draw.rectangle([9, 1, 22, 11], fill=interior_bg, outline=frame_silver)
        draw.line([(9, 1), (22, 1)], fill=frame_top)
        # Gantry & hotend carriage
        draw.line([(10, 4), (21, 4)], fill=gantry_gray)
        draw.rectangle([14, 3, 17, 5], fill=(220, 225, 235))
        _safe_put(img, 15, 6, nozzle_color)
        _safe_put(img, 16, 6, nozzle_color)
        # Print bed & miniature print growing with percentage
        draw.line([(11, 10), (20, 10)], fill=plate_gray)
        part_h = 1 if pct < 35 else (2 if pct < 75 else 3)
        draw.rectangle([13, 10 - part_h, 18, 9], fill=part_color)
        if norm_status == "pause":
            # Tiny amber pause indicator on top-right of chamber
            draw.line([(19, 2), (19, 4)], fill=accent)
            draw.line([(21, 2), (21, 4)], fill=accent)

        # Big percentage readout
        draw_centered_text(img, 13, f"{pct}%", accent)

        # Visual progress bar at bottom (y=23..28)
        draw.rectangle([2, 23, 29, 28], outline=(65, 75, 90), fill=(12, 14, 20))
        fill_w = round((26 * pct) / 100)
        if pct > 0 and fill_w == 0:
            fill_w = 1
        if fill_w > 0:
            draw.rectangle([3, 24, 2 + fill_w, 27], fill=accent)
            if 0 < pct < 100:
                draw.line([(2 + fill_w, 24), (2 + fill_w, 27)], fill=(220, 255, 240))
        return img

    # Non-printing states get a taller 16x13 printer icon + crisp status label
    if norm_status == "finish":
        green = (0, 230, 118)
        draw.rectangle([8, 1, 23, 13], fill=(10, 28, 18), outline=frame_silver)
        draw.line([(8, 1), (23, 1)], fill=frame_top)
        draw.line([(10, 12), (21, 12)], fill=plate_gray)
        # Pixel checkmark inside chamber
        _draw_sprite(
            img,
            12,
            4,
            [
                "......1",
                ".....11",
                "1...11.",
                "11.11..",
                ".111...",
                "..1....",
            ],
            {"1": green},
        )
        draw_centered_text(img, 16, "DONE", green)
        draw.rectangle([2, 25, 29, 28], outline=(30, 120, 70), fill=green)
        return img

    if norm_status == "failed":
        red = (255, 82, 82)
        draw.rectangle([8, 1, 23, 13], fill=(32, 10, 12), outline=(170, 95, 100))
        draw.line([(10, 12), (21, 12)], fill=(140, 80, 85))
        _draw_sprite(
            img,
            13,
            4,
            [
                "1....1",
                ".1..1.",
                "..11..",
                "..11..",
                ".1..1.",
                "1....1",
            ],
            {"1": red},
        )
        draw_centered_text(img, 18, "FAIL", red)
        draw.line([(4, 28), (27, 28)], fill=(120, 25, 25))
        return img

    if norm_status == "offline":
        gray = (130, 145, 160)
        draw.rectangle([8, 1, 23, 13], fill=(15, 17, 22), outline=(80, 90, 102))
        draw.line([(10, 12), (21, 12)], fill=(70, 78, 88))
        for i in range(6):
            _safe_put(img, 13 + i, 4 + i, (180, 90, 90))
        draw_centered_text(img, 18, "OFF", gray)
        draw.line([(6, 28), (25, 28)], fill=(50, 56, 65))
        return img

    # Idle / init / unknown -> dormant Bambu printer + IDLE badge
    idle_blue = (64, 196, 255)
    draw.rectangle([8, 1, 23, 13], fill=interior_bg, outline=(120, 136, 154))
    draw.line([(8, 1), (23, 1)], fill=(170, 185, 200))
    draw.line([(9, 4), (22, 4)], fill=(95, 105, 120))
    draw.rectangle([14, 3, 17, 5], fill=(165, 180, 195))
    _safe_put(img, 15, 6, idle_blue)
    _safe_put(img, 16, 6, idle_blue)
    draw.line([(10, 12), (21, 12)], fill=(95, 105, 120))
    # Subtle Z sleep accent in upper right corner
    _draw_sprite(img, 25, 1, ["111", "..1", ".1.", "111"], {"1": (100, 155, 220)})
    draw_centered_text(img, 18, "IDLE", idle_blue)
    draw.line([(5, 28), (26, 28)], fill=(25, 75, 115))
    return img


def _temp_palette(temp_c: float) -> tuple[RGB, RGB]:
    """Return (primary_color, bulb_color) for a Celsius temperature."""
    if temp_c < 18.0:
        return (41, 182, 246), (2, 136, 209)
    if temp_c < 25.0:
        return (0, 230, 118), (0, 200, 83)
    if temp_c < 29.0:
        return (255, 167, 38), (251, 140, 0)
    return (255, 82, 82), (213, 0, 0)


def _parse_temperature(value: object) -> float | None:
    """Parse a numeric temperature or return None for unknown/unavailable states."""
    try:
        if value is None or str(value).strip().lower() in ("unknown", "unavailable", "none", ""):
            return None
        parsed = float(value)  # type: ignore[arg-type]
        if math.isnan(parsed) or math.isinf(parsed):
            return None
        return parsed
    except (TypeError, ValueError):
        return None


def _format_temp_label(val: float, unit: str) -> str:
    u = unit.strip().lstrip("°").upper() or "C"
    candidates = [f"{val:.1f}°{u}", f"{val:.1f}°", f"{round(val)}°{u}"]
    for label in candidates:
        if measure_pixel_text(label, spacing=1) <= 32:
            return label
    for label in candidates:
        if measure_pixel_text(label, spacing=0) <= 32:
            return label
    return f"{round(val)}°"


def _format_compact_temp_label(val: float | None, max_width: int = 22) -> tuple[str, int]:
    """Format compact temperature text ('17.5°') and spacing to fit within max_width."""
    if val is None:
        return "--°", 1
    for label in (f"{val:.1f}°", f"{round(val)}°"):
        for spacing in (1, 0):
            if measure_pixel_text(label, spacing=spacing) <= max_width:
                return label, spacing
    return f"{round(val)}°", 0


def _draw_weather_icon(img: Image.Image, x0: int, y0: int, condition: str | None) -> None:
    """Draw an 8x8 pixel-art weather condition icon."""
    cond = (condition or "partlycloudy").strip().lower()
    palette: dict[str, RGB] = {
        "Y": (255, 213, 79),
        "M": (255, 241, 150),
        "S": (225, 245, 254),
        "C": (205, 222, 238),
        "F": (150, 170, 190),
        "R": (41, 182, 246),
        "L": (255, 235, 59),
    }

    if cond == "sunny":
        rows = [
            "...YY...",
            ".Y.YY.Y.",
            "..YYYY..",
            "YYYYYYYY",
            "YYYYYYYY",
            "..YYYY..",
            ".Y.YY.Y.",
            "...YY...",
        ]
    elif cond == "clear-night":
        rows = [
            "..MMM...",
            ".MMMM.S.",
            "MMMM....",
            "MMM.....",
            "MMM....S",
            "MMMM....",
            ".MMMM...",
            "..MMM...",
        ]
    elif cond in ("rainy", "pouring", "hail"):
        rows = [
            "..CCC...",
            ".CCCCC..",
            "CCCCCCCC",
            "CCCCCCCC",
            ".CCCCCC.",
            ".R..R.R.",
            "R..R.R..",
            "........",
        ]
    elif cond in ("lightning", "lightning-rainy"):
        rows = [
            "..CCC...",
            ".CCCCC..",
            "CCCCCCCC",
            "CCCCCCCC",
            ".CCCCCC.",
            "..LL.R..",
            ".LL...R.",
            "..L.....",
        ]
    elif cond in ("snowy", "snowy-rainy"):
        rows = [
            "..CCC...",
            ".CCCCC..",
            "CCCCCCCC",
            "CCCCCCCC",
            ".CCCCCC.",
            ".S..S.S.",
            "S..S..S.",
            "........",
        ]
    elif cond in ("cloudy", "windy", "windy-variant"):
        rows = [
            "........",
            "..CCC...",
            ".CCCCC..",
            "CCCCCCC.",
            "CCCCCCCC",
            "CCCCCCCC",
            ".CCCCCC.",
            "........",
        ]
    elif cond == "fog":
        rows = [
            "........",
            "..CCC...",
            ".CCCCC..",
            "CCCCCCCC",
            ".CCCCCC.",
            "FFFFFFFF",
            ".FFFFFF.",
            "FFFFFFFF",
        ]
    else:
        # partlycloudy / default
        rows = [
            ".YY.....",
            "YYYY....",
            "YYCCCC..",
            ".CCCCCC.",
            "CCCCCCCC",
            "CCCCCCCC",
            ".CCCCCC.",
            "........",
        ]

    _draw_sprite(img, x0, y0, rows, palette)


def _render_dual_temperature_screen(
    indoor_val: float | None,
    outdoor_val: float | None,
    unit: str,
    outdoor_condition: str | None,
) -> Image.Image:
    """Render indoor (top) and outdoor (bottom) temperatures on a 32x32 canvas."""
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    u = unit.strip().lstrip("°").upper() or "C"

    def _color_for(val: float | None) -> RGB:
        if val is None:
            return (120, 130, 142)
        temp_c = (val - 32.0) * 5.0 / 9.0 if u == "F" else val
        return _temp_palette(temp_c)[0]

    indoor_color = _color_for(indoor_val)
    outdoor_color = _color_for(outdoor_val)

    # Top row: 7x8 pixel house icon (x=1..7, y=3..10) + indoor temp (right-aligned)
    _draw_sprite(
        img,
        1,
        3,
        [
            "...R...",
            "..RRR..",
            ".RRRRR.",
            "RRRRRRR",
            ".WWWWW.",
            ".WW.WW.",
            ".WW.WW.",
            ".WWDWW.",
        ],
        {
            "R": indoor_color,
            "W": (210, 222, 234),
            "D": (255, 193, 7),
        },
    )
    in_label, in_spacing = _format_compact_temp_label(indoor_val, max_width=22)
    in_width = measure_pixel_text(in_label, spacing=in_spacing)
    draw_pixel_text(img, max(9, 31 - in_width), 4, in_label, indoor_color, spacing=in_spacing)

    # Subtle center horizontal divider
    draw.line([(2, 15), (29, 15)], fill=(34, 42, 54))

    # Bottom row: 8x8 weather condition icon (x=1..8, y=20..27) + outdoor temp
    _draw_weather_icon(img, 1, 20, outdoor_condition)
    out_label, out_spacing = _format_compact_temp_label(outdoor_val, max_width=22)
    out_width = measure_pixel_text(out_label, spacing=out_spacing)
    draw_pixel_text(img, max(9, 31 - out_width), 21, out_label, outdoor_color, spacing=out_spacing)

    return img


def render_temperature_screen(
    temperature: float | int | str | None,
    unit: str = "C",
    outdoor_temperature: float | int | str | None = None,
    outdoor_condition: str | None = None,
    show_outdoor: bool = False,
) -> Image.Image:
    """Render a 32x32 indoor temperature screen, optionally paired with outdoor weather."""
    parsed = _parse_temperature(temperature)
    parsed_outdoor = _parse_temperature(outdoor_temperature)

    if show_outdoor or outdoor_temperature is not None:
        return _render_dual_temperature_screen(
            indoor_val=parsed,
            outdoor_val=parsed_outdoor,
            unit=unit,
            outdoor_condition=outdoor_condition,
        )

    img = Image.new("RGB", (32, 32), (0, 0, 0))

    glass = (205, 218, 228)
    tick = (120, 138, 155)

    if parsed is None:
        mercury = (110, 120, 132)
        bulb = (80, 90, 100)
        fill_rows = 2
        ratio = 0.0
        label = "--°C"
    else:
        u = unit.strip().lstrip("°").upper() or "C"
        temp_c = (parsed - 32.0) * 5.0 / 9.0 if u == "F" else parsed
        mercury, bulb = _temp_palette(temp_c)
        ratio = max(0.0, min(1.0, (temp_c - 10.0) / 25.0))
        fill_rows = max(1, min(7, round(1 + ratio * 6)))
        label = _format_temp_label(parsed, u)

    # Pixel-art thermometer centered around x=14..17, y=1..14
    _draw_sprite(
        img,
        13,
        1,
        [
            ".GGGG.",
            ".G..G.TT",
            ".G..G.",
            ".G..G.TT",
            ".G..G.",
            ".G..G.TT",
            ".G..G.",
            ".G..G.",
            "GG..GG",
            "G....G",
            "G....G",
            "G....G",
            ".GGGG.",
        ],
        {"G": glass, "T": tick},
    )
    # Fill bulb (y=10..12, x=14..17) and highlight
    for by in range(10, 13):
        for bx in range(14, 18):
            _safe_put(img, bx, by, bulb)
    _safe_put(img, 14, 10, (235, 245, 255))

    # Fill mercury column up from y=9
    for step in range(fill_rows):
        my = 9 - step
        _safe_put(img, 15, my, mercury)
        _safe_put(img, 16, my, mercury)

    # Temperature readout (y=17..23)
    draw_centered_text(img, 17, label, mercury)

    # Bottom 24px thermal scale bar (y=27..28, x=4..27)
    scale_colors = [
        (41, 182, 246),
        (0, 229, 255),
        (0, 230, 118),
        (255, 214, 0),
        (255, 145, 0),
        (255, 82, 82),
    ]
    for i in range(24):
        seg = min(len(scale_colors) - 1, i // 4)
        c = scale_colors[seg]
        dim = (c[0] // 3, c[1] // 3, c[2] // 3)
        _safe_put(img, 4 + i, 27, dim)
        _safe_put(img, 4 + i, 28, dim)

    if parsed is not None:
        cursor_x = 4 + round(ratio * 22)
        _safe_put(img, cursor_x, 26, (255, 255, 255))
        _safe_put(img, cursor_x + 1, 26, (255, 255, 255))
        _safe_put(img, cursor_x, 27, mercury)
        _safe_put(img, cursor_x + 1, 27, mercury)
        _safe_put(img, cursor_x, 28, mercury)
        _safe_put(img, cursor_x + 1, 28, mercury)
        _safe_put(img, cursor_x, 29, (255, 255, 255))
        _safe_put(img, cursor_x + 1, 29, (255, 255, 255))

    return img


def render_preset_image(preset: str) -> Image.Image:
    """Render one of the built-in 32x32 test presets ('ha', 'heart', 'testcard')."""
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    name = preset.strip().lower()

    if name == "ha":
        draw.rectangle([0, 0, 31, 31], fill=(3, 169, 244))
        draw.polygon(
            [(16, 4), (4, 16), (8, 16), (8, 27), (24, 27), (24, 16), (28, 16)],
            fill=(255, 255, 255),
        )
        draw.line([(16, 27), (16, 15)], fill=(3, 169, 244), width=2)
        draw.line([(16, 20), (12, 16)], fill=(3, 169, 244), width=2)
        draw.line([(16, 18), (20, 14)], fill=(3, 169, 244), width=2)
        draw.ellipse([10, 14, 13, 17], fill=(3, 169, 244))
        draw.ellipse([19, 12, 22, 15], fill=(3, 169, 244))
        draw.ellipse([14, 12, 18, 15], fill=(3, 169, 244))
        return img

    if name == "heart":
        cx, cy = 15.5, 16.5
        for y in range(32):
            for x in range(32):
                nx = (x - cx) / 11.0
                ny = (cy - y) / 11.0
                val = (nx * nx + ny * ny - 1.0) ** 3 - (nx * nx) * (ny**3)
                if val <= 0:
                    dist = math.sqrt(nx * nx + ny * ny)
                    r = min(255, int(255 - dist * 60))
                    g = max(0, int(40 - dist * 30))
                    b = max(0, int(90 - dist * 50))
                    img.putpixel((x, y), (r, g, b))
        return img

    # Default: testcard
    draw.rectangle([0, 0, 31, 31], outline=(80, 80, 80))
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
    for y in range(15, 30):
        for x in range(2, 16):
            r = int((x - 2) / 13 * 255)
            b = int((y - 15) / 14 * 255)
            img.putpixel((x, y), (r, 40, b))
    draw.ellipse([17, 15, 29, 27], fill=(0, 40, 90), outline=(0, 255, 200))
    img.putpixel((21, 19), (255, 255, 0))
    img.putpixel((25, 19), (255, 255, 0))
    draw.line([20, 23, 22, 25, 24, 25, 26, 23], fill=(0, 255, 128), width=1)
    img.putpixel((0, 0), (255, 0, 0))
    img.putpixel((31, 0), (0, 255, 0))
    img.putpixel((0, 31), (0, 0, 255))
    img.putpixel((31, 31), (255, 255, 0))
    return img
