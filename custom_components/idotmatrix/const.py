"""Constants for the iDotMatrix 32x32 LED Matrix integration."""

from __future__ import annotations

DOMAIN = "idotmatrix"

CONF_MAC = "mac_address"
CONF_NAME = "name"

DEFAULT_NAME = "iDotMatrix 32x32"
IDLE_DISCONNECT_SECONDS = 45.0

DEFAULT_PRINTER_STATUS_ENTITY = "sensor.estancia_bambu_printer_print_status"
DEFAULT_PRINTER_PROGRESS_ENTITY = "sensor.estancia_bambu_printer_print_progress"
DEFAULT_PRINTER_ONLINE_ENTITY = "binary_sensor.estancia_bambu_printer_online"
DEFAULT_TEMPERATURE_ENTITY = "sensor.plant_temperature"
DEFAULT_OUTDOOR_WEATHER_ENTITY = "weather.home"

CLOCK_STYLE_MAP: dict[str, int] = {
    "RGB Swipe Outline": 0,
    "Christmas Tree": 1,
    "Checkers": 2,
    "Color": 3,
    "Hourglass": 4,
    "Alarm Clock": 5,
    "Outlines": 6,
    "RGB Corners": 7,
}

EFFECT_STYLE_MAP: dict[str, int] = {
    "Horizontal Rainbow": 0,
    "Colored Pixels on Black": 1,
    "White Pixels on Color": 2,
    "Vertical Rainbow": 3,
    "Diagonal Right Rainbow": 4,
    "Diagonal Left Stripes": 5,
    "Random Colored Pixels": 6,
}

LIGHT_EFFECT_TO_CLOCK: dict[str, int] = {
    f"Clock: {label}": style_id for label, style_id in CLOCK_STYLE_MAP.items()
}
LIGHT_EFFECT_TO_EFFECT: dict[str, int] = {
    f"Effect: {label}": style_id for label, style_id in EFFECT_STYLE_MAP.items()
}
LIGHT_EFFECTS: list[str] = [*LIGHT_EFFECT_TO_CLOCK.keys(), *LIGHT_EFFECT_TO_EFFECT.keys()]

DEFAULT_EFFECT_COLORS: list[tuple[int, int, int]] = [
    (255, 0, 0),
    (255, 165, 0),
    (0, 255, 128),
    (0, 128, 255),
    (180, 0, 255),
]

TEXT_MODES: dict[str, int] = {
    "replace": 0,
    "marquee": 1,
    "reverse": 2,
    "up": 3,
    "down": 4,
    "blink": 5,
    "fade": 6,
    "tetris": 7,
    "fill": 8,
}

TEXT_COLOR_MODES: dict[str, int] = {
    "white": 0,
    "rgb": 1,
    "rainbow_1": 2,
    "rainbow_2": 3,
    "rainbow_3": 4,
    "rainbow_4": 5,
}

SCREEN_OPTIONS: list[str] = [
    "Printer Status",
    "Room Temperature",
    "Random Sprite",
    "Maze Solver",
    "Clock",
    "Home Assistant",
]

NAMED_COLORS: dict[str, tuple[int, int, int]] = {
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

SPRITE_TOPIC_OPTIONS: list[str] = [
    "all",
    "minecraft",
    "mindustry",
    "mario",
    "cute_animals",
    "memes",
    "3ds_gaming",
    "pop_culture",
    "math",
    "space",
    "fun",
    "retro_arcade",
    "maker_3d",
    "food_drinks",
    "fantasy_rpg",
]

ROTATION_MODE_SLOTS: dict[str, tuple[str, ...]] = {
    "All (Printer + Temp + Sprite)": ("printer", "temperature", "sprite"),
    "All (Printer + Temp + Maze)": ("printer", "temperature", "maze"),
    "Telemetry Only (Printer + Temp)": ("printer", "temperature"),
    "Sprites Only": ("sprite",),
    "Pinned: Printer Status": ("printer",),
    "Pinned: Room Temperature": ("temperature",),
    "Pinned: Maze Solver": ("maze",),
    "Pinned: Clock": ("clock",),
}
ROTATION_MODES: list[str] = list(ROTATION_MODE_SLOTS.keys())

DEFAULT_ROTATION_MODE = "All (Printer + Temp + Sprite)"
DEFAULT_ROTATION_INTERVAL_MIN = 5
MIN_ROTATION_INTERVAL_MIN = 1
MAX_ROTATION_INTERVAL_MIN = 60
