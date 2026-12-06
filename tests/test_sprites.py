"""Unit tests for the 24-hour rotating Random Sprite / Icon Puller mode."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import types
import unittest

from PIL import Image

MODES_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "idotmatrix" / "modes"

if "idotmatrix_modes" not in sys.modules:
    pkg = types.ModuleType("idotmatrix_modes")
    pkg.__path__ = [str(MODES_DIR)]
    sys.modules["idotmatrix_modes"] = pkg

_ART_SPEC = importlib.util.spec_from_file_location("idotmatrix_modes.sprite_art", MODES_DIR / "sprite_art.py")
assert _ART_SPEC and _ART_SPEC.loader
sprite_art = importlib.util.module_from_spec(_ART_SPEC)
sys.modules["idotmatrix_modes.sprite_art"] = sprite_art
_ART_SPEC.loader.exec_module(sprite_art)

_DB_SPEC = importlib.util.spec_from_file_location("idotmatrix_modes.sprite_db", MODES_DIR / "sprite_db.py")
assert _DB_SPEC and _DB_SPEC.loader
sprite_db = importlib.util.module_from_spec(_DB_SPEC)
sys.modules["idotmatrix_modes.sprite_db"] = sprite_db
_DB_SPEC.loader.exec_module(sprite_db)


def _make_png_bytes(size: tuple[int, int], color: tuple[int, int, int, int], margin: int = 0) -> bytes:
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    for y in range(margin, size[1] - margin):
        for x in range(margin, size[0] - margin):
            img.putpixel((x, y), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_gif_bytes() -> bytes:
    f0 = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    for y in range(4, 28):
        for x in range(4, 28):
            f0.putpixel((x, y), (30, 220, 255, 255))
    f1 = Image.new("RGBA", (32, 32), (255, 0, 0, 255))
    buf = io.BytesIO()
    f0.save(buf, format="GIF", save_all=True, append_images=[f1], duration=[100, 100], loop=0)
    return buf.getvalue()


class TestSpriteArtAndFilters(unittest.TestCase):
    """Validate 32x32 normalization, procedural art, curated fallback, and SFW/filename filters."""

    def test_all_14_topics_present_and_builtin_renders(self) -> None:
        self.assertEqual(len(sprite_art.SPRITE_TOPICS), 14)
        self.assertEqual(sum(sprite_art.TOPIC_QUOTAS.values()), 120)
        for topic in sprite_art.SPRITE_TOPICS:
            builtins = sprite_art.get_builtin_sprites(topic=topic, day_seed=42)
            self.assertGreaterEqual(len(builtins), 4, f"Too few built-in sprites for {topic}")
            for _, sp_topic, title, _, img in builtins:
                self.assertEqual(sp_topic, topic)
                self.assertTrue(title)
                self.assertEqual(img.mode, "RGB")
                self.assertEqual(img.size, (32, 32))
                get_px = getattr(img, "get_flattened_data", img.getdata)
                lit = sum(1 for px in get_px() if max(px) >= 24)
                self.assertGreaterEqual(lit, 25)

    def test_procedural_varies_by_day_seed(self) -> None:
        day_a = sprite_art.generate_procedural_sprites("math", day_seed=100, count=5)
        day_b = sprite_art.generate_procedural_sprites("math", day_seed=101, count=5)
        self.assertEqual(len(day_a), 5)
        self.assertNotEqual([k for k, *_ in day_a], [k for k, *_ in day_b])
        self.assertNotEqual(day_a[0][3].tobytes(), day_b[0][3].tobytes())

    def test_normalize_to_32x32_edge_cases(self) -> None:
        # 16x16 with transparent padding auto-crops and upscales crisp NEAREST
        padded = _make_png_bytes((20, 20), (40, 230, 110, 255), margin=2)
        out = sprite_art.normalize_to_32x32(padded, pixel_art=True)
        self.assertIsNotNone(out)
        assert out is not None
        self.assertEqual(out.size, (32, 32))
        self.assertEqual(out.mode, "RGB")

        # Animated GIF selects frame 0 cleanly (cyan square, not frame 1 red)
        gif_out = sprite_art.normalize_to_32x32(_make_gif_bytes(), pixel_art=True)
        self.assertIsNotNone(gif_out)
        assert gif_out is not None
        r, g, b = gif_out.getpixel((16, 16))
        self.assertGreater(b, 200)
        self.assertLess(r, 80)

        # Wide sprite-sheet strip rejected
        wide = _make_png_bytes((128, 16), (255, 100, 100, 255))
        self.assertIsNone(sprite_art.normalize_to_32x32(wide, pixel_art=True))

        # Tiny and blank rejected
        self.assertIsNone(sprite_art.normalize_to_32x32(_make_png_bytes((4, 4), (255, 255, 255, 255))))
        self.assertIsNone(sprite_art.normalize_to_32x32(_make_png_bytes((32, 32), (0, 0, 0, 0))))

        # Untinted grayscale overlay rejected when reject_grayscale=True
        gray = _make_png_bytes((16, 16), (130, 130, 130, 255))
        self.assertIsNone(sprite_art.normalize_to_32x32(gray, pixel_art=True, reject_grayscale=True))
        self.assertIsNotNone(sprite_art.normalize_to_32x32(gray, pixel_art=True, reject_grayscale=False))

    def test_sfw_and_asset_filename_filters(self) -> None:
        self.assertTrue(sprite_db.is_sfw_name("PepeHands", "igoresque"))
        self.assertTrue(sprite_db.is_sfw_name("CoolGlasses", "RetroArtist"))
        self.assertFalse(sprite_db.is_sfw_name("ZeldaButt", "FFZButts"))
        self.assertFalse(sprite_db.is_sfw_name("nsfwDoge", "user"))

        self.assertTrue(sprite_db.is_valid_mindustry_sprite_name("arc.png"))
        self.assertTrue(sprite_db.is_valid_mindustry_sprite_name("alpha.png"))
        self.assertFalse(sprite_db.is_valid_mindustry_sprite_name("arc-heat.png"))
        self.assertFalse(sprite_db.is_valid_mindustry_sprite_name("thorium-reactor-top.png"))
        self.assertFalse(sprite_db.is_valid_mindustry_sprite_name("notes.txt"))

        self.assertTrue(sprite_db.is_valid_minecraft_asset_name("diamond_sword.png"))
        self.assertFalse(sprite_db.is_valid_minecraft_asset_name("oak_leaves.png"))
        self.assertFalse(sprite_db.is_valid_minecraft_asset_name("grass_block_top.png"))
        self.assertFalse(sprite_db.is_valid_minecraft_asset_name("leather_boots_overlay.png"))


class TestSpriteStoreDB(unittest.TestCase):
    """End-to-end 24-hour SQLite rotation, zero-repeat picking, and pruning tests."""

    def test_refresh_ttl_pick_zero_repeat_and_prune(self) -> None:
        sample_png = _make_png_bytes((16, 16), (40, 200, 255, 255), margin=1)

        async def _mock_fetcher(url: str) -> bytes | None:
            if "api.github.com/repos/PrismarineJS/minecraft-assets" in url:
                return json.dumps(
                    [
                        {
                            "type": "file",
                            "name": f"mc_item_{i}.png",
                            "path": f"data/1.20.2/items/mc_item_{i}.png",
                            "download_url": f"https://img.test/mc_{i}.png",
                        }
                        for i in range(15)
                    ]
                    + [
                        {
                            "type": "file",
                            "name": "oak_leaves.png",
                            "path": "data/1.20.2/blocks/oak_leaves.png",
                            "download_url": "https://img.test/leaves.png",
                        }
                    ]
                ).encode()
            if "api.github.com/repos/Anuken/Mindustry" in url:
                return json.dumps(
                    [
                        {
                            "type": "file",
                            "name": f"turret_{i}.png",
                            "path": f"core/assets-raw/sprites/turret_{i}.png",
                            "download_url": f"https://img.test/mind_{i}.png",
                        }
                        for i in range(6)
                    ]
                    + [
                        {
                            "type": "file",
                            "name": "turret_0-heat.png",
                            "path": "core/assets-raw/sprites/turret_0-heat.png",
                            "download_url": "https://img.test/heat.png",
                        }
                    ]
                ).encode()
            if "mariowiki.com" in url:
                pages = {
                    str(i): {
                        "title": f"File:SMB Sprite {i}.png",
                        "imageinfo": [{"url": f"https://img.test/mario_{i}.png", "width": 16, "height": 16, "mime": "image/png"}],
                    }
                    for i in range(12)
                }
                return json.dumps({"query": {"pages": pages}}).encode()
            if "zeldawiki.wiki" in url or "wikirby.com" in url:
                pages = {
                    str(i): {
                        "title": f"File:3DS Sprite {i}.png",
                        "imageinfo": [{"url": f"https://img.test/3ds_{i}.png", "width": 32, "height": 32, "mime": "image/png"}],
                    }
                    for i in range(8)
                }
                return json.dumps({"query": {"pages": pages}}).encode()
            if "openmoji.json" in url:
                entries = (
                    [
                        {"hexcode": f"1F40{i}", "group": "animals-nature", "subgroups": "animal-mammal", "annotation": f"Animal {i}", "tags": "cute"}
                        for i in range(12)
                    ]
                    + [
                        {"hexcode": f"1F35{i}", "group": "food-drink", "subgroups": "food-prepared", "annotation": f"Snack {i}", "tags": "food"}
                        for i in range(10)
                    ]
                    + [
                        {"hexcode": f"1F38{i}", "group": "activities", "subgroups": "event", "annotation": f"Party {i}", "tags": "fun"}
                        for i in range(10)
                    ]
                    + [
                        {"hexcode": f"1F68{i}", "group": "travel-places", "subgroups": "transport-air", "annotation": f"Rocket {i}", "tags": "space"}
                        for i in range(6)
                    ]
                    + [
                        {"hexcode": f"1F91{i}", "group": "smileys-emotion", "subgroups": "face-costume", "annotation": f"Robot {i}", "tags": "maker"}
                        for i in range(4)
                    ]
                )
                return json.dumps(entries).encode()
            if "api.frankerfacez.com" in url:
                is_pop = any(t in url for t in ("mario", "zelda", "kirby", "pikachu", "sonic", "batman", "spiderman", "goku", "samus"))
                id_base = 300 if is_pop else 100
                prefix = "PopEmote" if is_pop else "GoodMeme"
                return json.dumps(
                    {
                        "emoticons": [
                            {
                                "id": id_base + i,
                                "name": f"{prefix}{i}",
                                "width": 32,
                                "height": 32,
                                "public": True,
                                "hidden": False,
                                "animated": False,
                                "usage_count": 500,
                                "owner": {"name": "artist"},
                                "urls": {"2": f"https://img.test/ffz_{id_base + i}.png"},
                            }
                            for i in range(10)
                        ]
                        + [
                            {
                                "id": 999,
                                "name": "ZeldaButt",
                                "width": 28,
                                "height": 28,
                                "public": True,
                                "hidden": False,
                                "animated": False,
                                "usage_count": 900,
                                "owner": {"name": "FFZButts"},
                                "urls": {"2": "https://img.test/blocked.png"},
                            }
                        ]
                    }
                ).encode()
            if url.startswith("https://img.test/") or "PokeAPI" in url or "twemoji" in url or "openmoji" in url:
                return sample_png
            return None

        with TemporaryDirectory() as tmpdir:
            store = sprite_db.SpriteStore(Path(tmpdir))
            t0 = 1_700_000_000.0

            # Seed offline first
            off_stats = store.seed_offline_deck(now=t0)
            self.assertGreater(off_stats["count"], 50)
            self.assertTrue(off_stats["is_offline_seed"])
            self.assertTrue(store.is_db_stale(now=t0))

            # Plant orphan PNG to verify pruning
            orphan = store.images_dir / "old_orphan.png"
            orphan.write_bytes(b"stale")

            stats = asyncio.run(store.async_refresh_db(fetcher=_mock_fetcher, force=True, now=t0))
            self.assertEqual(stats["count"], 120)
            self.assertEqual(stats["remaining"], 120)
            self.assertFalse(stats["is_offline_seed"])
            self.assertFalse(orphan.exists(), "Orphan PNG should be pruned on cycle commit")
            self.assertTrue(store.contact_sheet_path.is_file())
            self.assertGreater(store.contact_sheet_path.stat().st_size, 1000)

            # Deleting contact_sheet.png triggers transparent rebuild via ensure_contact_sheet()
            store.contact_sheet_path.unlink()
            rebuilt = store.ensure_contact_sheet()
            self.assertIsNotNone(rebuilt)
            self.assertTrue(store.contact_sheet_path.is_file())
            with Image.open(store.contact_sheet_path) as sheet_im:
                self.assertEqual(sheet_im.width, 766)
                self.assertGreater(sheet_im.height, 200)

            self.assertFalse(store.is_db_stale(now=t0 + 3600))
            self.assertTrue(store.is_db_stale(now=t0 + sprite_db.SPRITE_DB_TTL_SECONDS))

            # Verify SFW blocked emote never entered DB
            with store._connect() as conn:
                blocked = conn.execute("SELECT * FROM sprites WHERE title LIKE '%Butt%' OR sprite_key='ffz:999'").fetchall()
                self.assertEqual(len(blocked), 0)

            # Pick all 120 sprites without a single repeat
            picked_keys: list[str] = []
            prev_topic: str | None = None
            for _ in range(120):
                rec = store.pick_next_sprite(avoid_topic=prev_topic, now=t0 + 10)
                self.assertIsNotNone(rec)
                assert rec is not None
                self.assertTrue(Path(rec.image_path).is_file())
                picked_keys.append(rec.sprite_key)
                prev_topic = rec.topic
            self.assertEqual(len(set(picked_keys)), 120)
            self.assertEqual(store.get_stats()["remaining"], 0)

            # Topic filter strictly returns requested topic
            math_pick = store.pick_next_sprite(topic="math", now=t0 + 20)
            self.assertIsNotNone(math_pick)
            assert math_pick is not None
            self.assertEqual(math_pick.topic, "math")

            # Refresh next day updates cycle and keeps history
            stats2 = asyncio.run(
                store.async_refresh_db(fetcher=_mock_fetcher, force=True, now=t0 + 90000)
            )
            self.assertEqual(stats2["count"], 120)
            self.assertNotEqual(stats2["cycle_id"], stats["cycle_id"])

    def test_live_preview_and_contact_sheet_png(self) -> None:
        builtins = sprite_art.get_builtin_sprites(day_seed=7)
        sample_img = builtins[0][4]
        live_bytes = sprite_art.render_live_preview_png(sample_img)
        with Image.open(io.BytesIO(live_bytes)) as im:
            self.assertEqual(im.format, "PNG")
            self.assertEqual(im.size, (256, 256))
            self.assertEqual(im.mode, "RGB")

        ph_bytes = sprite_art.render_placeholder_preview_png()
        with Image.open(io.BytesIO(ph_bytes)) as ph:
            self.assertEqual(ph.size, (256, 256))

        sheet_entries = [(topic, title, img) for _, topic, title, _, img in builtins]
        sheet_bytes = sprite_art.render_contact_sheet_png(sheet_entries)
        with Image.open(io.BytesIO(sheet_bytes)) as sh:
            self.assertEqual(sh.format, "PNG")
            self.assertEqual(sh.width, 766)
            self.assertGreater(sh.height, 200)
            get_px = getattr(sh, "get_flattened_data", sh.getdata)
            self.assertGreater(sum(1 for px in get_px() if max(px) > 60), 500)


if __name__ == "__main__":
    unittest.main()
