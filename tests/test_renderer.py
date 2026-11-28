"""Unit tests for the pure-Pillow 32x32 iDotMatrix dashboard renderers."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

_RENDERER_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "idotmatrix"
    / "renderer.py"
)
_SPEC = importlib.util.spec_from_file_location("idotmatrix_renderer", _RENDERER_PATH)
assert _SPEC and _SPEC.loader
renderer = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(renderer)


class TestMatrixRenderers(unittest.TestCase):
    """Validate 32x32 RGB output, legibility metrics, and edge cases."""

    def _assert_valid_32x32_image(self, img) -> None:
        self.assertEqual(img.mode, "RGB")
        self.assertEqual(img.size, (32, 32))
        get_pixels = getattr(img, "get_flattened_data", img.getdata)
        non_black = sum(1 for px in get_pixels() if px != (0, 0, 0))
        self.assertGreater(non_black, 25, "Rendered image should draw visible pixels")

    def test_printer_active_states(self) -> None:
        for state in ("running", "prepare", "slicing", "pause"):
            for pct in (0, 1, 42, 99, 100):
                img = renderer.render_printer_screen(state, pct, online=True)
                self._assert_valid_32x32_image(img)

    def test_printer_non_printing_states(self) -> None:
        for state, online in (
            ("idle", True),
            ("finish", True),
            ("failed", True),
            ("init", True),
            ("unknown", True),
            ("offline", True),
            ("idle", False),
            (None, True),
        ):
            img = renderer.render_printer_screen(state, 0, online=online)
            self._assert_valid_32x32_image(img)

    def test_printer_progress_bar_fills_proportionally(self) -> None:
        low = renderer.render_printer_screen("running", 10, online=True)
        high = renderer.render_printer_screen("running", 90, online=True)
        low_bar = sum(1 for x in range(3, 29) if low.getpixel((x, 25)) != (12, 14, 20))
        high_bar = sum(1 for x in range(3, 29) if high.getpixel((x, 25)) != (12, 14, 20))
        self.assertGreater(high_bar, low_bar)

    def test_temperature_bands_and_unavailable(self) -> None:
        for val in (-5.2, 12.3, 17.5, 22.4, 27.8, 31.5, 100.0, None, "unavailable", "unknown", ""):
            img = renderer.render_temperature_screen(val, unit="C")
            self._assert_valid_32x32_image(img)

        img_f = renderer.render_temperature_screen(72.5, unit="F")
        self._assert_valid_32x32_image(img_f)

    def test_temperature_color_zones(self) -> None:
        cold = renderer.render_temperature_screen(15.0, unit="C")
        warm = renderer.render_temperature_screen(31.0, unit="C")
        # Bulb center pixel (15, 11) should reflect cool cyan vs hot red
        cold_px = cold.getpixel((15, 11))
        warm_px = warm.getpixel((15, 11))
        self.assertGreater(cold_px[2], cold_px[0])
        self.assertGreater(warm_px[0], warm_px[2])

    def test_dual_temperature_conditions_and_values(self) -> None:
        conditions = (
            "sunny",
            "clear-night",
            "partlycloudy",
            "cloudy",
            "rainy",
            "pouring",
            "lightning-rainy",
            "snowy",
            "fog",
            None,
        )
        for cond in conditions:
            img = renderer.render_temperature_screen(
                17.5,
                unit="C",
                outdoor_temperature=16.5,
                outdoor_condition=cond,
                show_outdoor=True,
            )
            self._assert_valid_32x32_image(img)
            top_lit = sum(1 for y in range(2, 12) for x in range(32) if img.getpixel((x, y)) != (0, 0, 0))
            div_lit = sum(1 for x in range(32) if img.getpixel((x, 15)) != (0, 0, 0))
            bot_lit = sum(1 for y in range(19, 29) for x in range(32) if img.getpixel((x, y)) != (0, 0, 0))
            self.assertGreater(top_lit, 20)
            self.assertGreater(div_lit, 10)
            self.assertGreater(bot_lit, 20)

        for in_val, out_val in ((-12.5, 102.4), (None, "unavailable"), ("unknown", 22.1)):
            img = renderer.render_temperature_screen(
                in_val,
                unit="C",
                outdoor_temperature=out_val,
                outdoor_condition="partlycloudy",
                show_outdoor=True,
            )
            self._assert_valid_32x32_image(img)

    def test_dual_temperature_independent_color_zones(self) -> None:
        img = renderer.render_temperature_screen(
            30.5,
            unit="C",
            outdoor_temperature=12.0,
            outdoor_condition="cloudy",
            show_outdoor=True,
        )
        # Top row right-aligned indoor digits should be red-dominant; bottom outdoor digits blue/cyan-dominant
        top_pixels = [img.getpixel((x, y)) for y in range(4, 11) for x in range(12, 31) if img.getpixel((x, y)) != (0, 0, 0)]
        bot_pixels = [img.getpixel((x, y)) for y in range(21, 28) for x in range(12, 31) if img.getpixel((x, y)) != (0, 0, 0)]
        self.assertTrue(top_pixels and bot_pixels)
        self.assertGreater(top_pixels[0][0], top_pixels[0][2])
        self.assertGreater(bot_pixels[0][2], bot_pixels[0][0])

    def test_presets(self) -> None:
        for preset in ("ha", "heart", "testcard"):
            img = renderer.render_preset_image(preset)
            self._assert_valid_32x32_image(img)

    def test_text_width_measurements(self) -> None:
        self.assertLessEqual(renderer.measure_pixel_text("17.5°C"), 32)
        self.assertLessEqual(renderer.measure_pixel_text("100%"), 32)
        self.assertLessEqual(renderer.measure_pixel_text("IDLE"), 32)
        self.assertLessEqual(renderer.measure_pixel_text("DONE"), 32)
        self.assertLessEqual(renderer.measure_pixel_text("FAIL"), 32)


if __name__ == "__main__":
    unittest.main()
