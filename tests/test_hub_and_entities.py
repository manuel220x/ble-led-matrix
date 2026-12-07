"""Integration metadata, constant mappings, and config consistency tests."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
COMP_DIR = REPO_ROOT / "custom_components" / "idotmatrix"


def _load_const():
    spec = importlib.util.spec_from_file_location("idotmatrix_const", COMP_DIR / "const.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestComponentConsistency(unittest.TestCase):
    """Validate manifest, constants, service definitions, and example configs."""

    def test_manifest_valid(self) -> None:
        manifest = json.loads((COMP_DIR / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["domain"], "idotmatrix")
        self.assertTrue(manifest["config_flow"])
        self.assertIn("idotmatrix-api-client==1.1.0", manifest["requirements"])
        self.assertEqual(manifest["bluetooth"][0]["local_name"], "IDM-*")

    def test_const_mappings(self) -> None:
        const = _load_const()
        self.assertEqual(len(const.CLOCK_STYLE_MAP), 8)
        self.assertEqual(len(const.EFFECT_STYLE_MAP), 7)
        self.assertEqual(
            len(const.LIGHT_EFFECTS),
            len(const.LIGHT_EFFECT_TO_CLOCK) + len(const.LIGHT_EFFECT_TO_EFFECT),
        )
        self.assertGreaterEqual(len(const.DEFAULT_EFFECT_COLORS), 2)
        self.assertLessEqual(len(const.DEFAULT_EFFECT_COLORS), 7)
        self.assertIn("Printer Status", const.SCREEN_OPTIONS)
        self.assertIn("Room Temperature", const.SCREEN_OPTIONS)
        self.assertIn("Random Sprite", const.SCREEN_OPTIONS)
        self.assertIn("Maze Solver", const.SCREEN_OPTIONS)
        self.assertGreaterEqual(len(const.ROTATION_MODES), 8)
        self.assertEqual(set(const.ROTATION_MODES), set(const.ROTATION_MODE_SLOTS.keys()))
        self.assertIn(const.DEFAULT_ROTATION_MODE, const.ROTATION_MODE_SLOTS)
        self.assertEqual(const.DEFAULT_ROTATION_INTERVAL_MIN, 5)
        self.assertEqual(const.MIN_ROTATION_INTERVAL_MIN, 1)
        self.assertEqual(const.MAX_ROTATION_INTERVAL_MIN, 60)
        self.assertEqual(const.SPRITE_TOPIC_OPTIONS[0], "all")
        self.assertEqual(len(const.SPRITE_TOPIC_OPTIONS), 15)

    def test_services_yaml_and_translations(self) -> None:
        raw_services = (COMP_DIR / "services.yaml").read_text(encoding="utf-8")
        top_keys = set(re.findall(r"^([a-z_]+):\s*$", raw_services, flags=re.MULTILINE))
        expected_services = {
            "show_text",
            "show_image",
            "show_gif",
            "show_clock",
            "show_effect",
            "set_pixel",
            "show_printer_status",
            "show_temperature",
            "reset_device",
            "show_maze",
            "show_sprite",
            "refresh_sprite_db",
            "sleep_panel",
        }
        self.assertEqual(top_keys, expected_services)

        strings = json.loads((COMP_DIR / "strings.json").read_text(encoding="utf-8"))
        en = json.loads((COMP_DIR / "translations" / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(strings, en)

    def test_examples_have_no_hardcoded_mac(self) -> None:
        examples_dir = REPO_ROOT / "homeassistant_examples"
        for p in examples_dir.iterdir():
            content = p.read_text(encoding="utf-8")
            self.assertNotRegex(content, r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")
        automations_txt = (examples_dir / "automations.yaml").read_text(encoding="utf-8")
        self.assertIn("idotmatrix_refresh_sprite_db_daily", automations_txt)
        self.assertIn("idotmatrix_sleep_window", automations_txt)
        self.assertIn("idotmatrix.sleep_panel", automations_txt)
        self.assertIn("asleep_by_schedule", automations_txt)
        self.assertNotIn("idotmatrix_rotate_timer", automations_txt)
        self.assertNotIn("idotmatrix_render_active_screen", automations_txt)

        snippet_txt = (examples_dir / "configuration.yaml.snippet").read_text(encoding="utf-8")
        self.assertIn("- mac_address:", snippet_txt)
        self.assertIn("platform: group", snippet_txt)
        self.assertIn("light.idotmatrix_32x32", snippet_txt)
        self.assertIn("light.idotmatrix_cuarto", snippet_txt)
        self.assertIn("idotmatrix_sleep_start", snippet_txt)
        self.assertIn("idotmatrix_sleep_end", snippet_txt)
        self.assertNotIn("idotmatrix_active_screen", snippet_txt)

        lovelace_txt = (examples_dir / "lovelace_matrix.yaml").read_text(encoding="utf-8")
        self.assertIn("title: Overview", lovelace_txt)
        self.assertIn("title: Sprite Deck", lovelace_txt)
        self.assertIn("title: Schedule & System", lovelace_txt)
        self.assertIn("Off (Manual", lovelace_txt)

    def test_per_device_rotation_and_sleep_entities_defined(self) -> None:
        light_txt = (COMP_DIR / "light.py").read_text(encoding="utf-8")
        self.assertIn("RestoreEntity", light_txt)
        self.assertIn("asleep_by_schedule", light_txt)

        hub_txt = (COMP_DIR / "hub.py").read_text(encoding="utf-8")
        self.assertIn("async_enter_sleep", hub_txt)
        self.assertIn("restore_power_state", hub_txt)

        switch_txt = (COMP_DIR / "switch.py").read_text(encoding="utf-8")
        self.assertIn("IDotMatrixSleepScheduleSwitch", switch_txt)
        self.assertIn("IDotMatrixAutoRotateSwitch", switch_txt)
        self.assertIn("RestoreEntity", switch_txt)

        number_txt = (COMP_DIR / "number.py").read_text(encoding="utf-8")
        self.assertIn("IDotMatrixRotationIntervalNumber", number_txt)
        self.assertIn("RestoreNumber", number_txt)

        select_txt = (COMP_DIR / "select.py").read_text(encoding="utf-8")
        self.assertIn("IDotMatrixRotationModeSelect", select_txt)
        self.assertIn("IDotMatrixSpriteTopicSelect", select_txt)

    def test_assets_bundled(self) -> None:
        assets_dir = COMP_DIR / "assets"
        self.assertTrue((assets_dir / "test_plasma_32x32.gif").is_file())
        self.assertTrue((assets_dir / "test_ha_32x32.png").is_file())


if __name__ == "__main__":
    unittest.main()
