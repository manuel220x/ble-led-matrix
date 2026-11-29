"""Unit tests for the modular 32x32 Maze Generator & Solver GIF mode."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

_MAZE_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "idotmatrix"
    / "modes"
    / "maze.py"
)
_SPEC = importlib.util.spec_from_file_location("idotmatrix_maze", _MAZE_PATH)
assert _SPEC and _SPEC.loader
maze = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(maze)


class TestMazeGenerator(unittest.TestCase):
    """Validate bounded frame/color/size limits and maze solvability."""

    def test_all_pool_seeds_generate_valid_frames(self) -> None:
        for seed in range(maze.MAZE_POOL_SIZE):
            frames, durations = maze.generate_maze_frames(seed)
            self.assertGreaterEqual(len(frames), 25)
            self.assertLessEqual(len(frames), maze.MAX_MAZE_FRAMES)
            self.assertEqual(len(frames), len(durations))
            self.assertGreaterEqual(sum(durations), 15000)
            self.assertTrue(all(50 <= d <= 2000 for d in durations))
            for frame in frames:
                self.assertEqual(frame.mode, "RGB")
                self.assertEqual(frame.size, (32, 32))

            final = frames[-1]
            self.assertEqual(final.getpixel(maze.START_PX), maze.COLOR_START)
            self.assertEqual(final.getpixel(maze.GOAL_PX), maze.COLOR_GOAL)
            get_pixels = getattr(final, "get_flattened_data", final.getdata)
            solved_count = sum(1 for px in get_pixels() if px == maze.COLOR_SOLVED)
            self.assertGreaterEqual(solved_count, 25)

    def test_compile_and_cache_within_size_limit(self) -> None:
        with TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir)
            for seed in range(maze.MAZE_POOL_SIZE):
                gif_path = maze.get_or_compile_maze_gif(cache_dir, seed)
                self.assertTrue(gif_path.is_file())
                size_bytes = gif_path.stat().st_size
                self.assertGreater(size_bytes, 500)
                self.assertLessEqual(
                    size_bytes,
                    maze.MAZE_MAX_SIZE_KB * 1024,
                    f"Seed {seed} GIF exceeded {maze.MAZE_MAX_SIZE_KB} KB ({size_bytes} bytes)",
                )
                with Image.open(gif_path) as im:
                    self.assertEqual(im.size, (32, 32))
                    self.assertGreaterEqual(getattr(im, "n_frames", 1), 25)
                    self.assertLessEqual(getattr(im, "n_frames", 1), maze.MAX_MAZE_FRAMES)

            # Second call with wrapped seed reuses exact cached file
            cached_again = maze.get_or_compile_maze_gif(cache_dir, maze.MAZE_POOL_SIZE)
            self.assertEqual(cached_again, cache_dir / "maze_v2_seed_0.gif")


if __name__ == "__main__":
    unittest.main()
