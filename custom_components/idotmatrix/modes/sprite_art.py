"""Pure-Pillow 32x32 sprite normalization, procedural art, and curated fallback pack."""

from __future__ import annotations

import colorsys
import io
import math
import random
from typing import Iterable

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

RGB = tuple[int, int, int]

SPRITE_TOPICS: tuple[str, ...] = (
    "minecraft",
    "mindustry",
    "mario",
    "3ds_gaming",
    "cute_animals",
    "memes",
    "pop_culture",
    "math",
    "space",
    "fun",
    "retro_arcade",
    "maker_3d",
    "food_drinks",
    "fantasy_rpg",
)

TOPIC_LABELS: dict[str, str] = {
    "minecraft": "Minecraft",
    "mindustry": "Mindustry",
    "mario": "Mario Bros",
    "3ds_gaming": "3DS Gaming",
    "cute_animals": "Cute Animals",
    "memes": "Memes",
    "pop_culture": "Pop Culture",
    "math": "Math & Fractals",
    "space": "Space & Cosmos",
    "fun": "Fun & Party",
    "retro_arcade": "Retro Arcade",
    "maker_3d": "3D Printing & Maker",
    "food_drinks": "Food & Drinks",
    "fantasy_rpg": "Fantasy RPG",
}

# Total = 120 unique sprites/day (> 96 daily slots in a 3-screen 5-min rotation)
TOPIC_QUOTAS: dict[str, int] = {
    "minecraft": 10,
    "mindustry": 10,
    "mario": 10,
    "3ds_gaming": 10,
    "cute_animals": 10,
    "memes": 8,
    "pop_culture": 8,
    "math": 10,
    "space": 8,
    "fun": 8,
    "retro_arcade": 8,
    "maker_3d": 6,
    "food_drinks": 8,
    "fantasy_rpg": 6,
}


def _get_pixels(img: Image.Image) -> list[RGB]:
    """Return flattened RGB pixel list compatible across Pillow 10-13+."""
    getter = getattr(img, "get_flattened_data", img.getdata)
    return list(getter())


def _hsv_rgb(h: float, s: float, v: float) -> RGB:
    """Convert normalized HSV values in [0, 1] into an 8-bit RGB tuple."""
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))
    return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def normalize_to_32x32(
    raw_bytes: bytes,
    *,
    pixel_art: bool = False,
    reject_grayscale: bool = False,
) -> Image.Image | None:
    """Normalize an image/GIF byte payload into a crisp 32x32 RGB LED matrix frame."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as opened:
            if getattr(opened, "is_animated", False):
                opened.seek(0)
            rgba = opened.convert("RGBA")
    except Exception:  # noqa: BLE001
        return None

    w, h = rgba.size
    if w < 8 or h < 8 or min(w, h) <= 0:
        return None
    if max(w, h) / min(w, h) > 2.3:
        return None

    alpha = rgba.getchannel("A")
    mask = alpha.point(lambda a: 255 if a > 16 else 0)
    bbox = mask.getbbox()
    if bbox is None:
        return None

    cropped = rgba.crop(bbox)
    cw, ch = cropped.size
    if cw < 4 or ch < 4:
        return None

    if pixel_art and max(cw, ch) <= 32:
        if max(cw, ch) <= 16:
            int_scale = max(1, min(32 // cw, 32 // ch))
            tw, th = cw * int_scale, ch * int_scale
        else:
            scale = 32.0 / float(max(cw, ch))
            tw = max(1, min(32, round(cw * scale)))
            th = max(1, min(32, round(ch * scale)))
        resized = cropped.resize((tw, th), Image.Resampling.NEAREST)
    else:
        target_box = 32 if pixel_art else 30
        scale = float(target_box) / float(max(cw, ch))
        tw = max(1, min(32, round(cw * scale)))
        th = max(1, min(32, round(ch * scale)))
        resample = (
            Image.Resampling.BOX
            if (pixel_art and max(cw, ch) <= 64)
            else Image.Resampling.LANCZOS
        )
        resized = cropped.resize((tw, th), resample)

    # Clean semi-transparent dark fringes so LED black pixels stay truly off.
    r_alpha = resized.getchannel("A").point(lambda a: 0 if a < 24 else a)
    resized.putalpha(r_alpha)

    canvas = Image.new("RGBA", (32, 32), (0, 0, 0, 255))
    ox = (32 - tw) // 2
    oy = (32 - th) // 2
    canvas.alpha_composite(resized, dest=(ox, oy))
    rgb = canvas.convert("RGB")

    if not pixel_art:
        rgb = ImageEnhance.Color(rgb).enhance(1.15)

    pixels = _get_pixels(rgb)
    lit = [px for px in pixels if max(px) >= 24]
    if len(lit) < 30:
        return None

    if reject_grayscale:
        mean_chroma = sum(max(px) - min(px) for px in lit) / len(lit)
        if mean_chroma < 14.0:
            return None

    mean_lum = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in lit) / len(lit)
    if mean_lum < 45.0:
        rgb = ImageEnhance.Brightness(rgb).enhance(1.4)
        pixels = _get_pixels(rgb)
        lit = [px for px in pixels if max(px) >= 24]
        if len(lit) < 30:
            return None
        mean_lum = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in lit) / len(lit)
        if mean_lum < 32.0:
            return None

    return rgb


def _grid_to_32x32(rows: list[str], palette: dict[str, RGB], bg: RGB = (0, 0, 0)) -> Image.Image:
    """Render a 16x16 (or 32x32) ASCII grid into a sharp 32x32 RGB image."""
    h = len(rows)
    w = len(rows[0]) if rows else 0
    if (w, h) not in {(16, 16), (32, 32)}:
        raise ValueError(f"Expected 16x16 or 32x32 sprite grid, got {w}x{h}")
    img = Image.new("RGB", (w, h), bg)
    for y, row in enumerate(rows):
        if len(row) != w:
            raise ValueError(f"Row {y} width mismatch: expected {w}, got {len(row)}")
        for x, ch in enumerate(row):
            if ch != ".":
                img.putpixel((x, y), palette[ch])
    if (w, h) == (16, 16):
        return img.resize((32, 32), Image.Resampling.NEAREST)
    return img


# ---------------------------------------------------------------------------
# Procedural 32x32 sprite generators (seeded per 24h cycle)
# ---------------------------------------------------------------------------


def _render_mandelbrot(cx: float, cy: float, span: float, hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    max_iter = 48
    for py in range(32):
        y0 = cy + (py - 15.5) / 16.0 * (span * 0.5)
        for px in range(32):
            x0 = cx + (px - 15.5) / 16.0 * (span * 0.5)
            x = y = 0.0
            it = 0
            while x * x + y * y <= 4.0 and it < max_iter:
                x, y = x * x - y * y + x0, 2.0 * x * y + y0
                it += 1
            if it < max_iter:
                t = it / max_iter
                img.putpixel((px, py), _hsv_rgb(hue_offset + t * 0.85, 0.95, 0.4 + 0.6 * math.sqrt(t)))
    return img


def _render_julia(cr: float, ci: float, hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    max_iter = 40
    for py in range(32):
        for px in range(32):
            zx = (px - 15.5) / 11.0
            zy = (py - 15.5) / 11.0
            it = 0
            while zx * zx + zy * zy <= 4.0 and it < max_iter:
                zx, zy = zx * zx - zy * zy + cr, 2.0 * zx * zy + ci
                it += 1
            if it == max_iter:
                img.putpixel((px, py), _hsv_rgb(hue_offset + 0.5, 0.9, 0.95))
            elif it > 3:
                t = it / max_iter
                img.putpixel((px, py), _hsv_rgb(hue_offset + t * 0.65, 0.92, 0.25 + 0.75 * t))
    return img


def _render_sierpinski_triangle(hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    for y in range(32):
        for x in range(32):
            if (x & y) == 0:
                t = (x + y) / 62.0
                img.putpixel((x, y), _hsv_rgb(hue_offset + t * 0.55, 0.95, 0.92))
    return img


def _render_sierpinski_carpet(hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    for py in range(27):
        for px in range(27):
            x, y = px, py
            filled = True
            while x > 0 or y > 0:
                if (x % 3 == 1) and (y % 3 == 1):
                    filled = False
                    break
                x //= 3
                y //= 3
            if filled:
                t = (px + py) / 52.0
                img.putpixel((px + 2, py + 2), _hsv_rgb(hue_offset + t * 0.6, 0.9, 0.95))
    return img


def _is_prime(n: int) -> bool:
    if n < 2:
        return False
    if n == 2:
        return True
    if n % 2 == 0:
        return False
    d = 3
    while d * d <= n:
        if n % d == 0:
            return False
        d += 2
    return True


def _render_ulam_spiral(start_n: int, hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    x = y = 16
    dx, dy = 1, 0
    step_len = 1
    steps_taken = 0
    turns = 0
    for idx in range(961):
        val = start_n + idx
        if 0 <= x < 32 and 0 <= y < 32:
            if _is_prime(val):
                dist = math.hypot(x - 16, y - 16) / 22.6
                img.putpixel((x, y), _hsv_rgb(hue_offset + dist * 0.45, 0.95, 1.0))
            elif idx == 0:
                img.putpixel((x, y), (255, 255, 255))
            else:
                img.putpixel((x, y), (10, 18, 36))
        x += dx
        y += dy
        steps_taken += 1
        if steps_taken == step_len:
            steps_taken = 0
            dx, dy = -dy, dx
            turns += 1
            if turns % 2 == 0:
                step_len += 1
    return img


def _render_phyllotaxis(angle_deg: float, hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    angle_rad = math.radians(angle_deg)
    n_seeds = 140
    for n in range(1, n_seeds + 1):
        r = 14.5 * math.sqrt(n / n_seeds)
        theta = n * angle_rad
        x = int(round(15.5 + r * math.cos(theta)))
        y = int(round(15.5 + r * math.sin(theta)))
        if 0 <= x < 32 and 0 <= y < 32:
            img.putpixel((x, y), _hsv_rgb(hue_offset + (n / n_seeds) * 0.7, 0.95, 0.95))
    return img


def _render_lissajous(a: int, b: int, delta: float, hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    steps = 360
    for i in range(steps):
        t = (i / steps) * 2.0 * math.pi
        x = int(round(15.5 + 13.5 * math.sin(a * t + delta)))
        y = int(round(15.5 + 13.5 * math.sin(b * t)))
        if 0 <= x < 32 and 0 <= y < 32:
            img.putpixel((x, y), _hsv_rgb(hue_offset + i / steps, 0.95, 1.0))
    return img


def _render_polar_rose(petals: int, hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    steps = 480
    for i in range(steps):
        theta = (i / steps) * 2.0 * math.pi
        r = 14.2 * math.cos(petals * theta)
        x = int(round(15.5 + r * math.cos(theta)))
        y = int(round(15.5 + r * math.sin(theta)))
        if 0 <= x < 32 and 0 <= y < 32:
            img.putpixel((x, y), _hsv_rgb(hue_offset + abs(r) / 15.0 * 0.4 + (i / steps) * 0.3, 0.95, 1.0))
    img.putpixel((15, 15), (255, 255, 255))
    img.putpixel((16, 16), (255, 255, 255))
    return img


def _render_game_of_life(seed_val: int, hue_offset: float) -> Image.Image:
    rng = random.Random(seed_val)
    grid = [[0] * 32 for _ in range(32)]
    for y in range(4, 16):
        for x in range(4, 16):
            alive = 1 if rng.random() < 0.42 else 0
            grid[y][x] = grid[y][31 - x] = grid[31 - y][x] = grid[31 - y][31 - x] = alive
    age = [[0] * 32 for _ in range(32)]
    for _ in range(36):
        nxt = [[0] * 32 for _ in range(32)]
        for y in range(32):
            for x in range(32):
                neighbors = sum(
                    grid[(y + dy) % 32][(x + dx) % 32]
                    for dy in (-1, 0, 1)
                    for dx in (-1, 0, 1)
                    if (dx or dy)
                )
                if grid[y][x] and neighbors in (2, 3):
                    nxt[y][x] = 1
                    age[y][x] = min(10, age[y][x] + 1)
                elif not grid[y][x] and neighbors == 3:
                    nxt[y][x] = 1
                    age[y][x] = 1
                else:
                    age[y][x] = 0
        grid = nxt
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    for y in range(32):
        for x in range(32):
            if grid[y][x]:
                img.putpixel((x, y), _hsv_rgb(hue_offset + age[y][x] * 0.06, 0.95, 1.0))
    return img


def _render_pascal_mod(mod_val: int, hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    row = [1]
    for y in range(32):
        ox = max(0, 15 - y // 2)
        for idx, val in enumerate(row):
            px = ox + idx
            if 0 <= px < 32 and val != 0:
                img.putpixel((px, y), _hsv_rgb(hue_offset + (val / mod_val) * 0.7, 0.95, 0.95))
        row = [(row[i] + row[i + 1]) % mod_val if 0 <= i < len(row) - 1 else 1 for i in range(-1, len(row))]
    return img


def _render_space_planet(day_seed: int, hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    rng = random.Random(day_seed + 101)
    for _ in range(28):
        sx, sy = rng.randrange(32), rng.randrange(32)
        v = rng.randint(110, 240)
        img.putpixel((sx, sy), (v, v, min(255, v + 20)))
    # Ring behind planet + planet sphere + ring front
    base_h = hue_offset
    ring_h = (hue_offset + 0.42) % 1.0
    for py in range(32):
        for px in range(32):
            dx, dy = px - 15.5, py - 15.5
            r2 = dx * dx + dy * dy
            rx = dx * 0.866 + dy * 0.5
            ry = (-dx * 0.5 + dy * 0.866) * 3.1
            ring_d = math.hypot(rx, ry)
            in_ring = 9.8 <= ring_d <= 14.5
            if r2 <= 56.25:  # radius 7.5
                nz = math.sqrt(max(0.0, 56.25 - r2)) / 7.5
                light = max(0.22, (-dx * 0.45 - dy * 0.45 + nz * 7.5 * 0.72) / 7.5)
                band = 0.08 * math.sin(dy * 0.9)
                img.putpixel((px, py), _hsv_rgb(base_h + band, 0.88, min(1.0, 0.3 + light * 0.75)))
            if in_ring and (ry > 0 or r2 > 56.25):
                ring_v = 0.85 if abs(ring_d - 12.0) < 1.3 else 0.55
                img.putpixel((px, py), _hsv_rgb(ring_h, 0.65, ring_v))
    return img


def _render_space_galaxy(hue_offset: float, arms: int = 2) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    for py in range(32):
        for px in range(32):
            dx, dy = px - 15.5, py - 15.5
            r = math.hypot(dx, dy)
            if r > 15.5:
                continue
            theta = math.atan2(dy, dx)
            spiral = math.cos(arms * (theta - 0.55 * r))
            val = math.exp(-r / 6.0) * (0.45 + 0.55 * max(0.0, spiral))
            if r < 2.2:
                img.putpixel((px, py), (255, 245, 210))
            elif val > 0.12:
                img.putpixel((px, py), _hsv_rgb(hue_offset + r / 24.0 * 0.35, 0.85, min(1.0, val * 1.4)))
    return img


def _render_space_nebula(day_seed: int, hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    rng = random.Random(day_seed + 202)
    p1 = rng.uniform(0, 6.28)
    p2 = rng.uniform(0, 6.28)
    for py in range(32):
        for px in range(32):
            nx, ny = px / 31.0, py / 31.0
            n = (
                math.sin(nx * 5.0 + p1)
                + math.cos(ny * 4.5 + p2)
                + math.sin((nx + ny) * 6.0)
            ) / 3.0
            dist = math.hypot(nx - 0.5, ny - 0.5)
            intensity = max(0.0, (n + 0.35) * (1.1 - dist * 1.3))
            if intensity > 0.18:
                img.putpixel((px, py), _hsv_rgb(hue_offset + n * 0.28, 0.92, min(1.0, intensity * 0.95)))
    for _ in range(20):
        img.putpixel((rng.randrange(32), rng.randrange(32)), (255, 255, 255))
    return img


def _render_space_moon(day_seed: int, hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    rng = random.Random(day_seed + 303)
    for _ in range(30):
        v = rng.randint(120, 255)
        img.putpixel((rng.randrange(32), rng.randrange(32)), (v, v, 255))
    for py in range(32):
        for px in range(32):
            dx, dy = px - 15.5, py - 15.5
            if dx * dx + dy * dy <= 105:
                # Carve crescent shadow
                sx, sy = px - 19.5, py - 12.5
                if sx * sx + sy * sy > 78:
                    shade = 0.8 + 0.2 * math.sin(px * 0.7 + py * 0.5)
                    img.putpixel((px, py), _hsv_rgb(hue_offset, 0.25, min(1.0, shade)))
    return img


def _render_space_ufo(hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Tractor beam
    for y in range(18, 31):
        half = (y - 16) // 2
        for x in range(16 - half, 16 + half + 1):
            if (x + y) % 2 == 0:
                img.putpixel((x, y), _hsv_rgb(hue_offset + 0.3, 0.85, max(0.25, 1.0 - (y - 18) / 14.0)))
    # Dome + saucer hull
    draw.pieslice([10, 6, 21, 16], 180, 360, fill=(100, 235, 255))
    draw.ellipse([5, 12, 26, 19], fill=_hsv_rgb(hue_offset, 0.75, 0.95))
    for lx in (8, 12, 16, 20, 23):
        img.putpixel((lx, 15), (255, 255, 110))
    return img


def _render_space_rocket(hue_offset: float) -> Image.Image:
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    # Starfield
    for sx, sy in ((3, 4), (27, 6), (5, 20), (26, 25), (10, 12), (22, 14)):
        img.putpixel((sx, sy), (210, 225, 255))
    draw = ImageDraw.Draw(img)
    body = _hsv_rgb(hue_offset, 0.2, 0.95)
    trim = _hsv_rgb((hue_offset + 0.55) % 1.0, 0.95, 0.95)
    draw.polygon([(16, 3), (20, 10), (20, 20), (12, 20), (12, 10)], fill=body)
    draw.polygon([(16, 3), (19, 8), (13, 8)], fill=trim)
    draw.polygon([(12, 16), (8, 22), (12, 20)], fill=trim)
    draw.polygon([(20, 16), (24, 22), (20, 20)], fill=trim)
    draw.ellipse([14, 11, 17, 14], fill=(70, 210, 255))
    draw.polygon([(13, 21), (19, 21), (16, 29)], fill=(255, 165, 20))
    draw.polygon([(14, 21), (18, 21), (16, 26)], fill=(255, 240, 120))
    return img


def _render_symmetric_invader(seed_val: int, hue_offset: float) -> Image.Image:
    rng = random.Random(seed_val)
    color_main = _hsv_rgb(hue_offset, 0.95, 1.0)
    color_eye = _hsv_rgb((hue_offset + 0.5) % 1.0, 0.95, 1.0)
    grid = [["." for _ in range(16)] for _ in range(16)]
    for y in range(4, 12):
        for x in range(3, 8):
            dist_center = abs(y - 7.5) / 4.0 + abs(x - 7.5) / 5.0
            if rng.random() > 0.42 * dist_center:
                grid[y][x] = "#"
                grid[y][15 - x] = "#"
    # Eyes + antennae
    grid[3][5] = grid[3][10] = "#"
    grid[6][5] = grid[6][10] = "E"
    return _grid_to_32x32(["".join(r) for r in grid], {"#": color_main, "E": color_eye})


def _render_rpg_gem_or_shield(seed_val: int, hue_offset: float) -> Image.Image:
    rng = random.Random(seed_val)
    style = seed_val % 2
    c1 = _hsv_rgb(hue_offset, 0.95, 1.0)
    c2 = _hsv_rgb(hue_offset + 0.08, 0.65, 1.0)
    rim = (220, 230, 245) if style == 0 else (255, 215, 70)
    img = Image.new("RGB", (32, 32), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    if style == 0:
        draw.polygon([(16, 3), (26, 11), (22, 27), (10, 27), (6, 11)], fill=c1, outline=rim)
        draw.polygon([(16, 7), (21, 13), (16, 23), (11, 13)], fill=c2)
    else:
        draw.polygon([(6, 5), (26, 5), (26, 17), (16, 28), (6, 17)], fill=c1, outline=rim)
        emblem = _hsv_rgb((hue_offset + rng.uniform(0.3, 0.6)) % 1.0, 0.95, 1.0)
        draw.line([(16, 8), (16, 24)], fill=emblem, width=2)
        draw.line([(10, 14), (22, 14)], fill=emblem, width=2)
    return img


def generate_procedural_sprites(
    topic: str,
    day_seed: int,
    count: int,
) -> list[tuple[str, str, str, Image.Image]]:
    """Generate deterministic daily-seeded 32x32 sprites for procedural topics."""
    results: list[tuple[str, str, str, Image.Image]] = []
    hue_base = ((day_seed * 0.173) % 1.0)

    if topic == "math":
        specs = [
            ("mandelbrot_seahorse", "Mandelbrot Seahorse", lambda: _render_mandelbrot(-0.7436, 0.1318, 0.14, hue_base)),
            ("julia_spiral", "Julia Set Spiral", lambda: _render_julia(-0.7269, 0.1889, (hue_base + 0.15) % 1.0)),
            ("julia_rabbit", "Douady Rabbit Julia", lambda: _render_julia(-0.123, 0.745, (hue_base + 0.35) % 1.0)),
            ("sierpinski_tri", "Sierpinski Triangle", lambda: _render_sierpinski_triangle((hue_base + 0.2) % 1.0)),
            ("sierpinski_carpet", "Sierpinski Carpet", lambda: _render_sierpinski_carpet((hue_base + 0.5) % 1.0)),
            ("ulam_spiral", "Ulam Prime Spiral", lambda: _render_ulam_spiral(1 + (day_seed % 7) * 6, (hue_base + 0.65) % 1.0)),
            ("phyllotaxis", "Fibonacci Phyllotaxis", lambda: _render_phyllotaxis(137.508, (hue_base + 0.1) % 1.0)),
            ("lissajous", "Lissajous Harmonics", lambda: _render_lissajous(3 + (day_seed % 2), 4 + (day_seed % 3), (day_seed % 5) * 0.4, (hue_base + 0.8) % 1.0)),
            ("polar_rose", "Polar Rose Curve", lambda: _render_polar_rose(5 + (day_seed % 3), (hue_base + 0.45) % 1.0)),
            ("game_of_life", "Conway Game of Life", lambda: _render_game_of_life(day_seed * 97 + 13, (hue_base + 0.33) % 1.0)),
            ("pascal_mod", "Pascal Triangle Mod 3", lambda: _render_pascal_mod(3 + (day_seed % 3), (hue_base + 0.72) % 1.0)),
        ]
    elif topic == "space":
        specs = [
            ("ringed_planet", "Ringed Exoplanet", lambda: _render_space_planet(day_seed, hue_base)),
            ("spiral_galaxy", "Spiral Galaxy", lambda: _render_space_galaxy((hue_base + 0.55) % 1.0, 2 + (day_seed % 2))),
            ("cosmic_nebula", "Cosmic Nebula", lambda: _render_space_nebula(day_seed, (hue_base + 0.78) % 1.0)),
            ("crescent_moon", "Crescent Moon", lambda: _render_space_moon(day_seed, 0.14)),
            ("ufo_beam", "UFO Tractor Beam", lambda: _render_space_ufo((hue_base + 0.48) % 1.0)),
            ("launch_rocket", "Orbital Rocket", lambda: _render_space_rocket((hue_base + 0.05) % 1.0)),
        ]
    elif topic == "retro_arcade":
        specs = [
            (
                f"invader_{i}",
                f"Arcade Invader #{i + 1}",
                (lambda idx=i: _render_symmetric_invader(day_seed * 31 + idx * 17, (hue_base + idx * 0.21) % 1.0)),
            )
            for i in range(4)
        ]
    elif topic == "fantasy_rpg":
        specs = [
            (
                f"rpg_emblem_{i}",
                "Crystal Gem" if i % 2 == 0 else "Heraldic Shield",
                (lambda idx=i: _render_rpg_gem_or_shield(day_seed * 19 + idx * 23, (hue_base + idx * 0.37) % 1.0)),
            )
            for i in range(2)
        ]
    else:
        specs = []

    for slug, title, builder in specs[:count]:
        key = f"proc:{topic}:{slug}:d{day_seed}"
        results.append((key, title, f"procedural/{topic}", builder()))
    return results


# ---------------------------------------------------------------------------
# Curated 16x16 pixel-art library (exact 2x NEAREST -> razor sharp 32x32)
# ---------------------------------------------------------------------------

_CURATED_SPECS: list[tuple[str, str, str, dict[str, RGB], list[str]]] = [
    # --- MINECRAFT ---
    (
        "creeper",
        "minecraft",
        "Minecraft Creeper",
        {"g": (45, 195, 55), "l": (95, 235, 90), "d": (25, 120, 35), "b": (10, 12, 10)},
        [
            "ddddgggggggddddd",
            "dggggllggllggdgd",
            "dggggggggggggggd",
            "dglgbbbbggbbbbgd",
            "dgggbbbbggbbbbgd",
            "dgggbbbbggbbbbgd",
            "dgggggbbbbbbgggd",
            "dggggbbbbbbbbggd",
            "dglggbbbbbbbbggd",
            "dggggbbbbbbbbggd",
            "dggggbbggggbbggd",
            "dggggbbggggbbggd",
            "dggdgggggggldggd",
            "dgdggglggggggdgd",
            "ddggggggggggggdd",
            "dddddddddddddddd",
        ],
    ),
    (
        "diamond_sword",
        "minecraft",
        "Diamond Sword",
        {"d": (60, 240, 235), "l": (160, 255, 255), "w": (160, 105, 55), "t": (30, 145, 155)},
        [
            "............llld",
            "...........lllld",
            "..........llddtd",
            ".........llddtd.",
            "........llddtd..",
            ".......llddtd...",
            "......llddtd....",
            ".....llddtd.....",
            "..ttllddtd......",
            "...tdddt........",
            "..wwdt..........",
            ".wwwdt..........",
            "www..tt.........",
            "w...............",
            "................",
            "................",
        ],
    ),
    (
        "tnt_block",
        "minecraft",
        "Minecraft TNT",
        {"r": (225, 38, 32), "d": (165, 20, 20), "w": (245, 245, 245), "k": (25, 25, 28)},
        [
            "drrddrrddrrddrrd",
            "rrrrrrrrrrrrrrrr",
            "rrrrrrrrrrrrrrrr",
            "rrrrrrrrrrrrrrrr",
            "rrrrrrrrrrrrrrrr",
            "wwwwwwwwwwwwwwww",
            "wkkkwwkwwkwwkkkw",
            "wwkwwwkkwkwwwkww",
            "wwkwwwkwkkwwwkww",
            "wwkwwwkwwkwwwkww",
            "wwwwwwwwwwwwwwww",
            "rrrrrrrrrrrrrrrr",
            "rrrrrrrrrrrrrrrr",
            "rrrrrrrrrrrrrrrr",
            "drrddrrddrrddrrd",
            "drrddrrddrrddrrd",
        ],
    ),
    (
        "diamond_pickaxe",
        "minecraft",
        "Diamond Pickaxe",
        {"d": (55, 235, 235), "l": (165, 255, 255), "w": (155, 98, 45), "b": (95, 55, 20)},
        [
            "....ddddddddd...",
            "..ddllllllllld..",
            ".dlllldddd..lld.",
            ".dd.........lld.",
            "...........wwld.",
            "..........wbwdd.",
            ".........wbw..d.",
            "........wbw.....",
            ".......wbw......",
            "......wbw.......",
            ".....wbw........",
            "....wbw.........",
            "...wbw..........",
            "..wbw...........",
            ".wbw............",
            ".bb.............",
        ],
    ),
    (
        "grass_block",
        "minecraft",
        "Grass Block",
        {"g": (85, 205, 55), "l": (135, 235, 85), "b": (140, 92, 50), "d": (98, 60, 32)},
        [
            ".ggggllllgggg...",
            ".ggllggggllggg..",
            ".gggggggggggggg.",
            ".gggddggggdgggg.",
            ".ggbbggggbbgggg.",
            ".bbbbggdbbbbbbg.",
            ".bbdbbbbbdbbbbd.",
            ".dbbbbbdbbbbbbb.",
            ".bbbbdbbbbbdbbb.",
            ".bbdbbbddbbbbdb.",
            ".bbbbbbbbbbbbbb.",
            ".dbdbbbbbdbbbbd.",
            ".bbbbdbbbbbbbbd.",
            ".bbdbbbbbdbbbbb.",
            ".dddddddddddddd.",
            "................",
        ],
    ),
    # --- MINDUSTRY ---
    (
        "copper_ore",
        "mindustry",
        "Copper Item",
        {"o": (225, 135, 70), "l": (255, 190, 125), "d": (145, 70, 30)},
        [
            "................",
            "......oooo......",
            "....oolllloo....",
            "...ollllllllo...",
            "..oollloollloo..",
            "..oolloooooloo..",
            "..oollodddoloo..",
            "..odllodddolod..",
            "..odddodddoddd..",
            "...ddooooooood..",
            "....dddddddddo..",
            "......dddddd....",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "duo_turret",
        "mindustry",
        "Duo Turret",
        {"g": (145, 155, 170), "l": (205, 215, 228), "d": (75, 82, 95), "y": (255, 195, 70)},
        [
            "....ll....ll....",
            "....gl....gl....",
            "....gl....gl....",
            "....gl....gl....",
            "..ddggggggggdd..",
            ".dggggllllggggd.",
            ".dgglllyylllggd.",
            ".dgglllyylllggd.",
            ".dggggllllggggd.",
            ".dggggggggggggd.",
            ".ddggddddddggdd.",
            "..ddddggggdddd..",
            "...dddddddddd...",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "router_block",
        "mindustry",
        "Mindustry Router",
        {"g": (115, 125, 140), "l": (185, 198, 215), "d": (55, 62, 74), "a": (255, 200, 75)},
        [
            "................",
            ".ddddlllllldddd.",
            ".dggggggggggggd.",
            ".dgggggllgggggd.",
            ".lgggaallaaaggl.",
            ".lgggaallaaaggl.",
            ".lggggggggggggl.",
            ".lggllllllllggl.",
            ".lggllllllllggl.",
            ".lggggggggggggl.",
            ".lgggaallaaaggl.",
            ".dgggaallaaaggd.",
            ".dgggggllgggggd.",
            ".ddddlllllldddd.",
            "................",
            "................",
        ],
    ),
    (
        "thorium_core",
        "mindustry",
        "Thorium Crystal",
        {"p": (245, 130, 205), "l": (255, 200, 240), "d": (165, 55, 130)},
        [
            ".......pp.......",
            "......pllp......",
            ".....pllllp.....",
            "....pllllllp....",
            "....ppplpppp....",
            "..pp.pppppp.pd..",
            ".pllp.pppp.pdd..",
            ".ppppppppppddd..",
            "..ppppppppddd...",
            "...ppddddddd....",
            "....ppddddd.....",
            ".....ppddd......",
            "......pdd.......",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "surge_alloy",
        "mindustry",
        "Surge Alloy",
        {"y": (255, 225, 65), "l": (255, 250, 175), "d": (185, 130, 20)},
        [
            "................",
            "......llll......",
            ".....lyyyyl.....",
            "....lyyyyyyl....",
            "...lyyylllyyl...",
            "..lyyylllllyyd..",
            "..yyyyyyyyyyyd..",
            "..yyyyyddyyyyd..",
            "..yyyyddddyyyd..",
            "...dddddddddd...",
            "....dddddddd....",
            ".....dddddd.....",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    # --- MARIO BROS ---
    (
        "super_mushroom",
        "mario",
        "Super Mushroom",
        {"r": (235, 30, 30), "w": (250, 250, 250), "s": (255, 205, 145), "k": (25, 25, 30)},
        [
            ".....rrrrrr.....",
            "...rrrrrrrrrr...",
            "..rwwwrrrrwwwr..",
            ".rwwwwwrrwwwwwr.",
            ".rwwwwwrrwwwwwr.",
            "rrwwwrrrrrrwwwrr",
            "rrrrrrrrrrrrrrrr",
            "rrwwwrrrrrrwwwrr",
            ".rrrrrrrrrrrrrr.",
            "..ssssssssssss..",
            "..ssskssssksss..",
            "..ssskssssksss..",
            "..ssssssssssss..",
            "...ssssssssss...",
            "................",
            "................",
        ],
    ),
    (
        "question_block",
        "mario",
        "? Mystery Block",
        {"y": (250, 185, 35), "d": (175, 95, 15), "w": (255, 250, 225), "k": (60, 35, 10)},
        [
            "kkkkkkkkkkkkkkkk",
            "kyyyyyyyyyyyyyyd",
            "kykyyyyyyyyyykyd",
            "kyyywwwwwwwwwyyd",
            "kyywwkkkkkkkwwyd",
            "kyywwkkyyywwkkyd",
            "kyywwkkyyywwkkyd",
            "kyyyyyyyyywwkkyd",
            "kyyyyyywwwkkyyyd",
            "kyyyyyywwkkkyyyd",
            "kyyyyyywwkkyyyyd",
            "kyyyyyyyyyyyyyyd",
            "kyyyyyywwyyyyyyd",
            "kykyyyywkkyyykyd",
            "kddddddddddddddk",
            "kkkkkkkkkkkkkkkk",
        ],
    ),
    (
        "fire_flower",
        "mario",
        "Fire Flower",
        {"r": (245, 45, 25), "o": (255, 155, 25), "y": (255, 235, 65), "w": (255, 255, 255), "g": (50, 205, 55)},
        [
            "....rrrrrrrr....",
            "..rroooooooorr..",
            ".rooyyyyyyyyoor.",
            ".royywwyywwyyor.",
            ".royywwyywwyyor.",
            ".rooyyyyyyyyoor.",
            "..rroooooooorr..",
            "....rrrrrrrr....",
            ".......gg.......",
            "...gg..gg..gg...",
            "..gggg.gg.gggg..",
            "..gggggggggggg..",
            "...gggggggggg...",
            ".......gg.......",
            "......gggg......",
            "................",
        ],
    ),
    (
        "mario_star",
        "mario",
        "Super Starman",
        {"y": (255, 225, 40), "o": (240, 165, 20), "k": (20, 20, 25)},
        [
            ".......yy.......",
            "......yyyy......",
            ".....yyyyyy.....",
            ".yyyyyyyyyyyyyy.",
            "yyyyyyyyyyyyyyyy",
            ".yyyykyyyykyyyy.",
            "..yyykyyyykyyy..",
            "...yykyyyykyy...",
            "....yyyyyyyy....",
            "...yyyyyyyyyy...",
            "..yyyyyyyyyyyy..",
            ".yyyyy....yyyyy.",
            "yyyy........yyyy",
            "oo............oo",
            "................",
            "................",
        ],
    ),
    (
        "one_up",
        "mario",
        "1-UP Mushroom",
        {"g": (40, 205, 60), "w": (250, 250, 250), "s": (255, 210, 155), "k": (25, 25, 30)},
        [
            ".....gggggg.....",
            "...gggggggggg...",
            "..gwwwggggwwwg..",
            ".gwwwwwggwwwwwg.",
            ".gwwwwwggwwwwwg.",
            "ggwwwggggggwwwgg",
            "gggggggggggggggg",
            "ggwwwggggggwwwgg",
            ".gggggggggggggg.",
            "..ssssssssssss..",
            "..ssskssssksss..",
            "..ssskssssksss..",
            "..ssssssssssss..",
            "...ssssssssss...",
            "................",
            "................",
        ],
    ),
    # --- 3DS GAMING ---
    (
        "pokeball",
        "3ds_gaming",
        "Poke Ball",
        {"r": (235, 35, 40), "w": (245, 245, 248), "k": (35, 35, 42)},
        [
            ".....kkkkkk.....",
            "...kkrrrrrrkk...",
            "..krrrrrrrrrrk..",
            ".krrrrrrrrrrrrk.",
            ".krrrrrrrrrrrrk.",
            "krrrrrrrrrrrrrrk",
            "krrrrrkkkkrrrrrk",
            "kkkkkkwwwwkkkkkk",
            "kwwwwwkkkkwwwwwk",
            "kwwwwwwwwwwwwwwk",
            ".kwwwwwwwwwwwwk.",
            ".kwwwwwwwwwwwwk.",
            "..kwwwwwwwwwwk..",
            "...kkwwwwwwkk...",
            ".....kkkkkk.....",
            "................",
        ],
    ),
    (
        "triforce",
        "3ds_gaming",
        "Hyrule Triforce",
        {"y": (255, 220, 35), "l": (255, 245, 145), "d": (205, 145, 20)},
        [
            ".......ll.......",
            "......ylly......",
            ".....yyyyyy.....",
            "....yyyyyyyd....",
            "....yyyyyyyd....",
            "...yyyyyyyyyd...",
            "...lld....lld...",
            "..yllly..yllly..",
            "..yyyyy..yyyyy..",
            ".yyyyyd..yyyyyd.",
            ".yyyyyd..yyyyyd.",
            "yyyyydd..yyyyydd",
            "ddddddd..ddddddd",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "kirby_face",
        "3ds_gaming",
        "Kirby Pink",
        {"p": (255, 150, 195), "b": (255, 95, 150), "k": (25, 35, 110), "r": (225, 35, 70)},
        [
            "....pppppppp....",
            "..pppppppppppp..",
            ".pppppppppppppp.",
            "pppppppppppppppp",
            "pppppkkppkkppppp",
            "pppppkkppkkppppp",
            "pppppppppppppppp",
            "ppbbbppppppbbbpp",
            "ppppppprrppppppp",
            "pppppppppppppppp",
            ".pppppppppppppp.",
            "..pppppppppppp..",
            "...rrrrrrrrrr...",
            "..rrrr....rrrr..",
            "................",
            "................",
        ],
    ),
    (
        "nintendo_3ds",
        "3ds_gaming",
        "Nintendo 3DS",
        {"b": (45, 165, 245), "c": (95, 225, 255), "g": (65, 72, 85), "w": (225, 235, 245)},
        [
            "..bbbbbbbbbbbb..",
            ".bggggggggggggb.",
            ".bgccccccccccgb.",
            ".bgccccccccccgb.",
            ".bgccccccccccgb.",
            ".bggggggggggggb.",
            "..gggggggggggg..",
            ".bggggggggggggb.",
            ".bgwwccccccwwgb.",
            ".bgwwccccccwwgb.",
            ".bgggccccccccgb.",
            ".bggggggggggggb.",
            "..bbbbbbbbbbbb..",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "ac_leaf",
        "3ds_gaming",
        "Animal Crossing Leaf",
        {"g": (70, 215, 95), "l": (135, 245, 130), "d": (40, 145, 60)},
        [
            ".......ggg......",
            ".....gglllg.....",
            "....gllllllg....",
            "...gllllggllg...",
            "..gllggggggllg..",
            "..ggdggggggdgg..",
            ".ggddggggggddgg.",
            ".gggggdgggddggg.",
            ".ggggggddddgggg.",
            "..gggggddddggg..",
            "...ggggdddggg...",
            "....gggdgggg....",
            "......dgd.......",
            "......d.........",
            ".....d..........",
            "................",
        ],
    ),
    # --- CUTE ANIMALS ---
    (
        "orange_cat",
        "cute_animals",
        "Cute Kitty",
        {"o": (255, 155, 55), "l": (255, 215, 140), "p": (255, 120, 155), "k": (25, 25, 30)},
        [
            "..oo........oo..",
            ".oool......looo.",
            ".oooolllllloooo.",
            ".oooooooooooooo.",
            "oooooooooooooooo",
            "oookkooooookkooo",
            "oookkooooookkooo",
            "oooooolppolooooo",
            "ooooollllllooooo",
            "oooooooooooooooo",
            ".oolllllllllloo.",
            "..oooooooooooo..",
            "..oollooooollo..",
            "..oo........oo..",
            "................",
            "................",
        ],
    ),
    (
        "shiba_pup",
        "cute_animals",
        "Happy Puppy",
        {"o": (235, 160, 75), "w": (255, 240, 215), "k": (25, 25, 30), "p": (255, 115, 145)},
        [
            "..oo........oo..",
            ".oooo......oooo.",
            ".oooooooooooooo.",
            "oooooooooooooooo",
            "oookwooooowkoooo",
            "oookkooooookkooo",
            "ooowwwwwwwwwwooo",
            "ooowwwwkkwwwwooo",
            "ooowwwwppwwwwooo",
            ".oowwwwwwwwwwoo.",
            "..oooooooooooo..",
            "..oowwwwwwwwoo..",
            "..ooo......ooo..",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "pink_bunny",
        "cute_animals",
        "Cute Bunny",
        {"w": (245, 240, 250), "p": (255, 130, 175), "k": (30, 25, 35)},
        [
            "...ww......ww...",
            "...wpw....wpw...",
            "...wpw....wpw...",
            "...wpw....wpw...",
            "...www....www...",
            "..wwwwwwwwwwww..",
            ".wwwwwwwwwwwwww.",
            ".wwwkwwwwwwkwww.",
            ".wwwkwwwwwwkwww.",
            ".wwpwwwppwwwpww.",
            "..wwwwwwwwwwww..",
            "...wwwwwwwwww...",
            "..wwwppppppwww..",
            "..www......www..",
            "................",
            "................",
        ],
    ),
    (
        "duckling",
        "cute_animals",
        "Yellow Duckling",
        {"y": (255, 225, 45), "o": (255, 135, 25), "k": (25, 25, 30)},
        [
            ".....yyyyyy.....",
            "...yyyyyyyyyy...",
            "..yyyyyyyyyyyy..",
            ".yyykyyyyyykyyy.",
            ".yyykyyyyyykyyy.",
            ".yyyyyooooyyyyy.",
            "..yyyoooooooyy..",
            "...yyyyyyyyyy...",
            "..yyyyyyyyyyyy..",
            ".yyyyyyyyyyyyyy.",
            ".yyyyyyyyyyyyyy.",
            "..yyyyyyyyyyyy..",
            "...yyyyyyyyyy...",
            "....oo....oo....",
            "...ooo....ooo...",
            "................",
        ],
    ),
    (
        "fox_cub",
        "cute_animals",
        "Red Fox",
        {"o": (240, 105, 30), "w": (250, 245, 240), "k": (25, 25, 30)},
        [
            ".kk..........kk.",
            ".koo........ook.",
            ".kooo......oook.",
            ".kooooooooooook.",
            ".oooooooooooooo.",
            ".oookooooooooko.",
            ".wwwoooooooowww.",
            "..wwwwwwwwwwww..",
            "...wwwwkkwwww...",
            "....wwwkkwww....",
            ".....wwwwww.....",
            "....oooooooo....",
            "...ooowwwwooo...",
            "....ooo..ooo....",
            "................",
            "................",
        ],
    ),
    # --- MEMES ---
    (
        "cool_shades",
        "memes",
        "Deal With It",
        {"y": (255, 215, 40), "k": (20, 20, 25), "w": (245, 245, 250)},
        [
            ".....yyyyyy.....",
            "...yyyyyyyyyy...",
            "..yyyyyyyyyyyy..",
            ".yyyyyyyyyyyyyy.",
            "kkkkkkkkkkkkkkkk",
            "kwwkkkwkkkwwkkwk",
            "kkwkkkkykkwkkkkk",
            ".kkkkkkyykkkkkk.",
            ".yyyyyyyyyyyyyy.",
            ".yyyyyyyyyyyyyy.",
            "..yyyyykkkyyyy..",
            "...yyyyyyyyyy...",
            "....yyyyyyyy....",
            ".....yyyyyy.....",
            "................",
            "................",
        ],
    ),
    (
        "pepe_smile",
        "memes",
        "FeelsGood Frog",
        {"g": (75, 185, 65), "w": (245, 245, 245), "k": (20, 25, 20), "r": (205, 85, 75)},
        [
            "....gggggggg....",
            "..ggwwwwwwwwgg..",
            ".ggwwkkwwkkwwgg.",
            ".gggggggggggggg.",
            "gggggggggggggggg",
            "gggggggggggggggg",
            "gggrrrrrrrrrrggg",
            ".gggrrrrrrrrggg.",
            "..gggggggggggg..",
            "....gggggggg....",
            "...gggggggggg...",
            "..gggggggggggg..",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "stonks_arrow",
        "memes",
        "Stonks Up",
        {"g": (45, 235, 95), "w": (210, 255, 225), "b": (35, 55, 95)},
        [
            "...........ggggg",
            "............wggg",
            "...........wwggg",
            "..........gwg.gg",
            ".........ggg..gg",
            "........ggg.....",
            "..ggg..ggg......",
            ".gggggggg.......",
            ".gg..ggg........",
            "................",
            ".bbbbbbbbbbbbbb.",
            ".bbbbbbbbbbbbbb.",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "fine_flame",
        "memes",
        "This Is Fine",
        {"r": (245, 65, 25), "o": (255, 165, 30), "y": (255, 235, 80), "w": (240, 220, 185)},
        [
            ".......oo.......",
            "......roor......",
            "...r.roooor.r...",
            "..roroyyyyoror..",
            "..rroyyyyyyorr..",
            ".rroyyyyyyyyoor.",
            ".rooyywwwwyyoor.",
            ".rooywwwwwwyoor.",
            ".rroywwwwwwyorr.",
            "..rroywwwwyorr..",
            "..rrrrooooorrr..",
            "...rrrrrrrrrr...",
            "....wwwwwwww....",
            "................",
            "................",
            "................",
        ],
    ),
    # --- POP CULTURE ---
    (
        "gamepad",
        "pop_culture",
        "Game Controller",
        {"g": (80, 90, 110), "d": (45, 50, 62), "r": (245, 55, 65), "b": (55, 165, 255)},
        [
            "................",
            "................",
            "...dddddddddd...",
            "..dggggggggggd..",
            ".dggddggggggbbd.",
            ".dgddddgggggggd.",
            ".dggddggggdrrgd.",
            ".dggggggggggggd.",
            ".dggggggggggggd.",
            ".dgggddggddgggd.",
            ".dgggddggddgggd.",
            ".dggddddddddggd.",
            ".ddd........ddd.",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "clapperboard",
        "pop_culture",
        "Movie Clapper",
        {"w": (245, 245, 250), "d": (55, 60, 75), "b": (30, 32, 42)},
        [
            "..wwwdddwwwddd..",
            "...wwwdddwwwddd.",
            "..bbbbbbbbbbbb..",
            ".bwwwwddddwwwwb.",
            ".bbbbbbbbbbbbbb.",
            ".bddddddddddddb.",
            ".bdwwwwwwwwwwdb.",
            ".bddddddddddddb.",
            ".bdwwwwwwwwwwdb.",
            ".bddddddddddddb.",
            ".bdwwwwwwwwwwdb.",
            ".bddddddddddddb.",
            ".bbbbbbbbbbbbbb.",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "vinyl_music",
        "pop_culture",
        "Music Vinyl",
        {"k": (45, 48, 58), "g": (95, 105, 125), "c": (55, 220, 255), "m": (255, 80, 195)},
        [
            "....kkkkkkkk....",
            "..kkggggggggkk..",
            ".kggkkkkkkkkggk.",
            ".kgkkkkkkkkkkgk.",
            "kggkkcccccckkgkk",
            "kgkkccmmmmcckkgk",
            "kgkkcm....mckkgk",
            "kgkkcm....mckkgk",
            "kgkkccmmmmcckkgk",
            "kggkkcccccckkgkk",
            ".kgkkkkkkkkkkgk.",
            ".kggkkkkkkkkggk.",
            "..kkggggggggkk..",
            "....kkkkkkkk....",
            "................",
            "................",
        ],
    ),
    (
        "golden_crown",
        "pop_culture",
        "Royal Crown",
        {"y": (255, 210, 40), "l": (255, 245, 145), "r": (240, 45, 75), "b": (55, 185, 255)},
        [
            "................",
            "................",
            ".y.....ll.....y.",
            ".yy...lyyl...yy.",
            ".yyy..yyyy..yyy.",
            ".yyyyyyyyyyyyyy.",
            ".yyyybyyyyrryyy.",
            ".yyyyyyyyyyyyyy.",
            ".yryyyyyyyybyyy.",
            ".yyyyyyyyyyyyyy.",
            ".llllllllllllll.",
            ".yyyyyyyyyyyyyy.",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    # --- MATH GLYPHS ---
    (
        "pi_symbol",
        "math",
        "Pi (3.14159)",
        {"c": (55, 230, 255), "w": (195, 250, 255)},
        [
            "................",
            "................",
            "..wwwwwwwwwwww..",
            "..cccccccccccc..",
            "..ccc..cc..ccc..",
            ".......cc..cc...",
            "......ccc..cc...",
            "......cc...cc...",
            ".....ccc...cc...",
            ".....cc....cc...",
            "....ccc....cc...",
            "....cc.....ccc..",
            "...cc.......cc..",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "infinity_loop",
        "math",
        "Infinity Loop",
        {"m": (255, 85, 215), "c": (65, 235, 255), "w": (245, 245, 255)},
        [
            "................",
            "................",
            "................",
            "..cccc....mmmm..",
            ".ccwwcc..mmwwmm.",
            "cc....cmm....mmc",
            "cc.....ww.....mm",
            "cc....mcmm....mc",
            ".ccwwcc..mmwwmm.",
            "..cccc....mmmm..",
            "................",
            "................",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    # --- SPACE ---
    (
        "space_shuttle",
        "space",
        "Space Rocket",
        {"w": (235, 245, 255), "r": (240, 55, 55), "b": (75, 200, 255), "o": (255, 165, 30)},
        [
            ".......rr.......",
            "......rrrr......",
            "......wwww......",
            ".....wwwwww.....",
            ".....wwbbww.....",
            ".....wwbbww.....",
            ".....wwwwww.....",
            "....rwwwwwwr....",
            "...rrwwwwwwrr...",
            "...r..wwww..r...",
            "......oooo......",
            ".....oooooo.....",
            "......oooo......",
            ".......oo.......",
            "................",
            "................",
        ],
    ),
    (
        "saturn_icon",
        "space",
        "Ringed Saturn",
        {"y": (250, 200, 95), "o": (210, 145, 55), "c": (135, 225, 255)},
        [
            "............ccc.",
            ".....yyyy..cc...",
            "...yyyyyyycc....",
            "..yyyyyyyyy.....",
            ".yyyyyyyyyy.....",
            ".yyyyyyyyoo.....",
            ".yyyccyoooo.....",
            "cccoooooooo.....",
            "cc.oooooooo.....",
            "...ooooooo......",
            "....ooooo.......",
            "................",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    # --- FUN ---
    (
        "party_popper",
        "fun",
        "Party Celebration",
        {"y": (255, 220, 45), "m": (255, 70, 185), "c": (55, 225, 255), "g": (70, 240, 110)},
        [
            ".......m...c....",
            "....g....y....m.",
            "......c....g....",
            "...y...m..c.....",
            "......yyyy......",
            ".....yyyyyy.....",
            "....yyyyyyyy....",
            "...yyyyyyyyy....",
            "..yyyyyy........",
            "..yyyy..........",
            ".yyy............",
            ".yy.............",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "neon_rainbow",
        "fun",
        "Pixel Rainbow",
        {"r": (255, 50, 50), "o": (255, 145, 20), "y": (255, 230, 40), "g": (50, 220, 80), "b": (55, 165, 255)},
        [
            "....rrrrrrrr....",
            "..rroooooooorr..",
            ".royyyyyyyyyyor.",
            ".oyggggggggggyo.",
            "ryggbbbbbbbbggyr",
            "oygb........bgyo",
            "ygb..........bgy",
            "gb............bg",
            "................",
            "................",
            "................",
            "................",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "golden_trophy",
        "fun",
        "Champion Trophy",
        {"y": (255, 210, 40), "l": (255, 245, 150), "d": (195, 130, 20)},
        [
            "..yyyyyyyyyyyy..",
            ".yyylllllllllyy.",
            "yy..ylllllly..yy",
            "yy..yyyyyyyy..yy",
            ".yy.yyyyyyyy.yy.",
            "..yyyyyyyyyyyy..",
            "....yyyyyyyy....",
            ".....dddddd.....",
            ".......yy.......",
            ".......yy.......",
            "......yyyy......",
            "....dddddddd....",
            "...yyyyyyyyyy...",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "magic_dice",
        "fun",
        "Lucky Dice",
        {"w": (245, 245, 252), "g": (175, 185, 205), "r": (240, 45, 65), "k": (25, 30, 45)},
        [
            "..wwwwwwwwwwww..",
            ".wwwwwwwwwwwwgg.",
            ".wwwkkwwwwkkwgg.",
            ".wwwkkwwwwkkwgg.",
            ".wwwwwwwwwwwwgg.",
            ".wwwwwwrrwwwwgg.",
            ".wwwwwwrrwwwwgg.",
            ".wwwwwwwwwwwwgg.",
            ".wwwkkwwwwkkwgg.",
            ".wwwkkwwwwkkwgg.",
            ".wwwwwwwwwwwwgg.",
            "..gggggggggggg..",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    # --- RETRO ARCADE ---
    (
        "pacman",
        "retro_arcade",
        "Pac-Man & Dot",
        {"y": (255, 230, 30), "w": (255, 245, 220)},
        [
            "....yyyyyy......",
            "..yyyyyyyyyy....",
            ".yyyyyyyyyyyy...",
            ".yyyyyyyyyyyy...",
            "yyyyyyyyy.......",
            "yyyyyyy.........",
            "yyyyyy.....ww...",
            "yyyyyy.....ww...",
            "yyyyyyy.........",
            "yyyyyyyyy.......",
            ".yyyyyyyyyyyy...",
            ".yyyyyyyyyyyy...",
            "..yyyyyyyyyy....",
            "....yyyyyy......",
            "................",
            "................",
        ],
    ),
    (
        "blinky_ghost",
        "retro_arcade",
        "Arcade Ghost",
        {"r": (245, 35, 45), "w": (250, 250, 255), "b": (35, 95, 245)},
        [
            ".....rrrrrr.....",
            "...rrrrrrrrrr...",
            "..rrrrrrrrrrrr..",
            ".rrrrrrrrrrrrrr.",
            ".rrwwwrrrrwwwrr.",
            ".rrwbbwrrrwbbwr.",
            ".rrwbbwrrrwbbwr.",
            ".rrwwwrrrrwwwrr.",
            ".rrrrrrrrrrrrrr.",
            ".rrrrrrrrrrrrrr.",
            ".rrrrrrrrrrrrrr.",
            ".rrrrrrrrrrrrrr.",
            ".rrr..rrrr..rrr.",
            ".rr....rr....rr.",
            "................",
            "................",
        ],
    ),
    (
        "pixel_heart",
        "retro_arcade",
        "8-Bit Life Heart",
        {"r": (245, 35, 60), "l": (255, 130, 150), "d": (165, 15, 35)},
        [
            "................",
            "..rrrr....rrrr..",
            ".rllllr..rllllr.",
            "rllrrrrrrllllllr",
            "rlrrrrrrrrrrrrrr",
            "rrrrrrrrrrrrrrrd",
            "rrrrrrrrrrrrrrrd",
            ".rrrrrrrrrrrrrd.",
            "..rrrrrrrrrrrd..",
            "...rrrrrrrrrd...",
            "....rrrrrrrd....",
            ".....rrrrrd.....",
            "......rrrd......",
            ".......rd.......",
            "................",
            "................",
        ],
    ),
    (
        "gameboy_classic",
        "retro_arcade",
        "Retro Handheld",
        {"w": (210, 212, 200), "d": (75, 82, 95), "g": (135, 195, 65), "m": (185, 35, 95)},
        [
            "...wwwwwwwwww...",
            "...wddddddddw...",
            "...wdggggggdw...",
            "...wdggggggdw...",
            "...wdggggggdw...",
            "...wddddddddw...",
            "...wwwwwwwwww...",
            "...wwdwwwwwwm...",
            "...wdddwwwmwm...",
            "...wwdwwwwwww...",
            "...wwwwwwwwww...",
            "....wwwwwwww....",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    # --- MAKER 3D (Bambu Lab / Orange Pi theme) ---
    (
        "benchy_3d",
        "maker_3d",
        "3DBenchy Boat",
        {"o": (255, 125, 25), "l": (255, 185, 85), "b": (40, 155, 245), "k": (15, 25, 45)},
        [
            "......ooo.......",
            "......ooo.......",
            ".....ooooo......",
            ".....ookoo......",
            ".....ookoo..o...",
            "....looooooool..",
            ".oooooooooooooo.",
            ".oooooooooooooo.",
            "..oooooooooooo..",
            "...oooooooooo...",
            "bbbbbbbbbbbbbbbb",
            "..bbb..bbb..bbb.",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "hotend_nozzle",
        "maker_3d",
        "3D Printer Hotend",
        {"g": (155, 165, 180), "r": (240, 55, 35), "y": (255, 195, 40), "c": (55, 225, 255)},
        [
            ".....gggggg.....",
            "....gggggggg....",
            ".....gggggg.....",
            "....gggggggg....",
            ".....gggggg.....",
            ".....rrrrrr.....",
            ".....rrrrrr.....",
            "......yyyy......",
            "......yyyy......",
            ".......yy.......",
            ".......cc.......",
            ".......cc.......",
            "....cccccccc....",
            "...cccccccccc...",
            "................",
            "................",
        ],
    ),
    (
        "filament_spool",
        "maker_3d",
        "Filament Spool",
        {"d": (80, 90, 108), "c": (45, 220, 235), "l": (140, 250, 255), "k": (25, 28, 35)},
        [
            "....dddddddd....",
            "..ddccccccccdd..",
            ".dccccllllccccd.",
            ".dccddddddddccd.",
            "dcccddkkkkddcccd",
            "dcccddkkkkddcccd",
            "dccddkk..kkddccd",
            "dccddkk..kkddccd",
            "dcccddkkkkddcccd",
            "dcccddkkkkddcccd",
            ".dccddddddddccd.",
            ".dccccccccccccd.",
            "..ddccccccccdd..",
            "....dddddddd....",
            "................",
            "................",
        ],
    ),
    (
        "pcb_chip",
        "maker_3d",
        "Orange Pi Chip",
        {"g": (35, 165, 75), "k": (45, 48, 55), "y": (255, 200, 45), "o": (255, 125, 30)},
        [
            "....y..y..y.....",
            "..gggggggggggg..",
            ".ygkkkkkkkkkkgy.",
            "..gkkoooookkkg..",
            ".ygkkoooooookgy.",
            "..gkkoo..ookkg..",
            ".ygkkoo..ookkgy.",
            "..gkkoooooookg..",
            ".ygkkkkkkkkkkgy.",
            "..gggggggggggg..",
            "....y..y..y.....",
            "................",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "led_matrix_grid",
        "maker_3d",
        "32x32 LED Matrix",
        {"r": (255, 60, 60), "o": (255, 175, 35), "g": (60, 235, 105), "b": (55, 180, 255)},
        [
            "................",
            "..r..o..g..b..r.",
            "................",
            "..o..g..b..r..o.",
            "................",
            "..g..b..r..o..g.",
            "................",
            "..b..r..o..g..b.",
            "................",
            "..r..o..g..b..r.",
            "................",
            "..o..g..b..r..o.",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    # --- FOOD & DRINKS ---
    (
        "pizza_slice",
        "food_drinks",
        "Pepperoni Pizza",
        {"c": (225, 150, 65), "y": (255, 215, 55), "r": (225, 40, 40)},
        [
            "..cccccccccccc..",
            "..cccccccccccc..",
            "...yyyyyyyyyy...",
            "...yyrrryyyry...",
            "....yyyyyyyy....",
            "....yryyrrry....",
            ".....yyyyyy.....",
            ".....yyrrry.....",
            "......yyyy......",
            "......yryy......",
            ".......yy.......",
            ".......yy.......",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "frosted_donut",
        "food_drinks",
        "Pink Donut",
        {"d": (225, 160, 85), "p": (255, 105, 180), "w": (255, 245, 120), "c": (65, 225, 255)},
        [
            "....pppppppp....",
            "..pppwwppppcpp..",
            ".ppppppccpppppp.",
            ".ppwppppppppwpp.",
            "pppppp....pppppp",
            "pppp........pppp",
            "dddpppp..ppppddd",
            ".ddddppppppdddd.",
            ".dddddddddddddd.",
            "..dddddddddddd..",
            "....dddddddd....",
            "................",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "boba_tea",
        "food_drinks",
        "Boba Milk Tea",
        {"w": (245, 220, 180), "g": (180, 225, 245), "k": (45, 30, 25), "r": (245, 70, 120)},
        [
            ".......rr.......",
            ".......rr.......",
            "....gggggggg....",
            "...gggggggggg...",
            "....wwwwwwww....",
            "....wwwwwwww....",
            "....wwwwwwww....",
            "....wwwwwwww....",
            ".....wkwwkw.....",
            ".....kwwwwk.....",
            ".....wwkkww.....",
            ".....kwwwwk.....",
            "......kkkk......",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "coffee_mug",
        "food_drinks",
        "Hot Coffee",
        {"w": (240, 242, 248), "b": (145, 85, 40), "g": (180, 195, 215)},
        [
            ".....g....g.....",
            "....g....g......",
            ".....g....g.....",
            "..wwwwwwwwww....",
            "..wbbbbbbbbwwww.",
            "..wwwwwwwwww..w.",
            "..wwwwwwwwww..w.",
            "..wwwwwwwwwwwww.",
            "..wwwwwwwwww....",
            "..wwwwwwwwww....",
            "...wwwwwwww.....",
            "................",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    # --- FANTASY RPG ---
    (
        "health_potion",
        "fantasy_rpg",
        "Health Potion",
        {"r": (240, 35, 65), "l": (255, 130, 150), "w": (195, 235, 255), "b": (170, 110, 55)},
        [
            "......bbbb......",
            "......wwww......",
            "......wwww......",
            ".....wwwwww.....",
            "....wrrrrrrw....",
            "...wrrlrrrrrw...",
            "..wrrrlrrrrrrw..",
            "..wrrrrrrrrrrw..",
            "..wrrrrrrrrrrw..",
            "..wrrrrrrrrrrw..",
            "...wrrrrrrrrw...",
            "....wwwwwwww....",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "mana_potion",
        "fantasy_rpg",
        "Mana Potion",
        {"c": (45, 175, 255), "l": (150, 235, 255), "w": (210, 235, 255), "b": (170, 110, 55)},
        [
            "......bbbb......",
            "......wwww......",
            "......wwww......",
            ".....wwwwww.....",
            "....wccccccw....",
            "...wcclcccccw...",
            "..wccclccccccw..",
            "..wccccccccccw..",
            "..wccccccccccw..",
            "..wccccccccccw..",
            "...wccccccccw...",
            "....wwwwwwww....",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "rpg_slime",
        "fantasy_rpg",
        "Pixel Slime",
        {"b": (45, 195, 255), "l": (165, 240, 255), "w": (250, 250, 255), "k": (20, 30, 60)},
        [
            ".......bb.......",
            "......bbbb......",
            "....bbbbbbbb....",
            "...bbllbbbbbb...",
            "..bbllbbbbbbbb..",
            ".bbbbbbbbbbbbbb.",
            ".bbbbwbbbbwbbbb.",
            "bbbbbkbbbbkbbbbb",
            "bbbbbbbbbbbbbbbb",
            "bbbbbbbbbbbbbbbb",
            ".bbbbbbbbbbbbbb.",
            "..bbbbbbbbbbbb..",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "treasure_chest",
        "fantasy_rpg",
        "Loot Chest",
        {"b": (170, 100, 40), "d": (105, 58, 22), "y": (255, 215, 45), "k": (35, 25, 20)},
        [
            "..yyyyyyyyyyyy..",
            ".ybbbbbbbbbbbby.",
            ".yddddddddddddy.",
            ".yyyyyykkyyyyyy.",
            ".ybbbbyykyybbby.",
            ".ybbbbyyyyybbby.",
            ".ybbbbbbbbbbbby.",
            ".yddddddddddddy.",
            ".yyyyyyyyyyyyyy.",
            "................",
            "................",
            "................",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
    (
        "meshing_gears",
        "maker_3d",
        "Mechanical Gears",
        {"c": (55, 220, 255), "o": (255, 165, 35), "w": (230, 240, 250)},
        [
            "....cc..........",
            "..cccccc........",
            ".ccwccwcc.......",
            "cccc..cccc......",
            ".ccwccwcc.......",
            "..cccccc...oo...",
            "....cc...oooooo.",
            "........oowwwooo",
            "........oow..woo",
            "........oowwwooo",
            ".........oooooo.",
            "...........oo...",
            "................",
            "................",
            "................",
            "................",
        ],
    ),
]


def _recolor_palette(
    palette: dict[str, RGB],
    day_seed: int,
    variant_idx: int,
) -> dict[str, RGB]:
    """Subtly shift maker_3d filament colors on alternating days while keeping contrast."""
    if day_seed % 5 == 0:
        return palette
    shift = ((day_seed * 0.19 + variant_idx * 0.13) % 1.0)
    updated: dict[str, RGB] = {}
    for k, (r, g, b) in palette.items():
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        if s > 0.35 and k in ("o", "c", "b"):
            updated[k] = _hsv_rgb(h + shift, s, v)
        else:
            updated[k] = (r, g, b)
    return updated


def get_builtin_sprites(
    topic: str | None = None,
    day_seed: int = 0,
) -> list[tuple[str, str, str, str, Image.Image]]:
    """Return curated 32x32 built-in sprites across all 14 topics.

    Returns tuples of `(sprite_key, topic, title, source, image)`.
    """
    items: list[tuple[str, str, str, str, Image.Image]] = []
    # Include procedural sets for topics that naturally support them
    target_topics: Iterable[str] = (topic,) if topic else SPRITE_TOPICS
    for t in target_topics:
        if t in ("math", "space", "retro_arcade", "fantasy_rpg"):
            for key, title, source, img in generate_procedural_sprites(t, day_seed, TOPIC_QUOTAS.get(t, 8)):
                items.append((key, t, title, source, img))

    for idx, (slug, sp_topic, title, palette, grid) in enumerate(_CURATED_SPECS):
        if topic and sp_topic != topic:
            continue
        pal = _recolor_palette(palette, day_seed, idx) if sp_topic == "maker_3d" else palette
        img = _grid_to_32x32(grid, pal)
        key = f"builtin:{sp_topic}:{slug}"
        items.append((key, sp_topic, title, f"curated/{sp_topic}", img))

    return items


def render_live_preview_png(img_32x32: Image.Image, scale: int = 8) -> bytes:
    """Render a crisp pixel-perfect upscaled PNG (default 256x256) of a 32x32 matrix frame."""
    rgb = img_32x32.convert("RGB")
    if rgb.size != (32, 32):
        rgb = rgb.resize((32, 32), Image.Resampling.NEAREST)
    factor = max(1, int(scale))
    upscaled = rgb.resize((32 * factor, 32 * factor), Image.Resampling.NEAREST)
    buf = io.BytesIO()
    upscaled.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def render_placeholder_preview_png(scale: int = 8) -> bytes:
    """Render a crisp dark placeholder preview PNG before the first frame is pushed."""
    size = 32 * max(1, int(scale))
    canvas = Image.new("RGB", (size, size), (14, 16, 22))
    draw = ImageDraw.Draw(canvas)
    step = max(4, size // 32)
    # Subtle pixel grid border + center emblem
    draw.rectangle([step, step, size - 1 - step, size - 1 - step], outline=(35, 42, 56), width=2)
    mid = size // 2
    draw.rectangle([mid - step * 3, mid - step * 3, mid + step * 3, mid + step * 3], outline=(60, 180, 235), width=2)
    font = ImageFont.load_default()
    draw.text((mid - 16, mid - 5), "32x32", fill=(110, 220, 255), font=font)
    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def render_contact_sheet_png(entries: list[tuple[str, str, Image.Image]]) -> bytes:
    """Render all daily sprites into a labeled dark-mode contact sheet PNG."""
    cols = 10
    tile_px = 64
    border = 2
    cell = tile_px + 2 * border
    gap = 6
    margin = 16
    header_h = 22
    section_gap = 10
    width = margin * 2 + cols * cell + (cols - 1) * gap

    grouped: dict[str, list[tuple[str, Image.Image]]] = {t: [] for t in SPRITE_TOPICS}
    extra_groups: dict[str, list[tuple[str, Image.Image]]] = {}
    for topic, title, spr in entries:
        if topic in grouped:
            grouped[topic].append((title, spr))
        else:
            extra_groups.setdefault(topic, []).append((title, spr))

    sections: list[tuple[str, list[tuple[str, Image.Image]]]] = [
        (t, grouped[t]) for t in SPRITE_TOPICS if grouped[t]
    ] + [(t, imgs) for t, imgs in extra_groups.items() if imgs]

    if not sections:
        canvas = Image.new("RGB", (width, 128), (14, 16, 22))
        buf = io.BytesIO()
        canvas.save(buf, format="PNG", optimize=True)
        return buf.getvalue()

    total_height = margin
    for idx, (_, items) in enumerate(sections):
        rows = math.ceil(len(items) / cols)
        total_height += header_h + rows * cell + max(0, rows - 1) * gap
        if idx < len(sections) - 1:
            total_height += section_gap
    total_height += margin

    canvas = Image.new("RGB", (width, total_height), (14, 16, 22))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    y = margin
    for s_idx, (topic, items) in enumerate(sections):
        label = f"{TOPIC_LABELS.get(topic, topic).upper()} ({len(items)})"
        draw.text((margin, y + 3), label, fill=(110, 220, 255), font=font)
        draw.line([(margin, y + header_h - 4), (width - margin, y + header_h - 4)], fill=(35, 42, 56))
        grid_top = y + header_h

        for item_idx, (_, spr) in enumerate(items):
            row = item_idx // cols
            col = item_idx % cols
            x = margin + col * (cell + gap)
            ty = grid_top + row * (cell + gap)
            draw.rectangle([x, ty, x + cell - 1, ty + cell - 1], fill=(0, 0, 0), outline=(34, 40, 52))
            rgb_spr = spr.convert("RGB")
            if rgb_spr.size != (32, 32):
                rgb_spr = rgb_spr.resize((32, 32), Image.Resampling.NEAREST)
            scaled = rgb_spr.resize((tile_px, tile_px), Image.Resampling.NEAREST)
            canvas.paste(scaled, (x + border, ty + border))

        rows = math.ceil(len(items) / cols)
        y = grid_top + rows * cell + max(0, rows - 1) * gap
        if s_idx < len(sections) - 1:
            y += section_gap

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
