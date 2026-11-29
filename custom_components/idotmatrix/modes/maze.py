"""Pre-compiled 32x32 Maze Generator & Solver animated GIF mode."""

from __future__ import annotations

from collections import deque
import os
from pathlib import Path
import random
from typing import Iterable

from PIL import Image

MAZE_POOL_SIZE = 6
MAX_MAZE_FRAMES = 96
MAZE_COLORS = 16
MAZE_MAX_SIZE_KB = 28

CARVE_FRAME_MS = 180
HOLD_COMPLETE_MS = 900
EXPLORE_FRAME_MS = 220
SOLVE_FRAME_MS = 190
HOLD_SOLVED_MS = 1400

GRID_CELLS = 15
START_CELL = (0, 0)
GOAL_CELL = (GRID_CELLS - 1, GRID_CELLS - 1)
START_PX = (1, 1)
GOAL_PX = (1 + 2 * GOAL_CELL[0], 1 + 2 * GOAL_CELL[1])

COLOR_BG = (0, 0, 0)
COLOR_WALL = (30, 42, 74)
COLOR_CARVER = (0, 229, 255)
COLOR_START = (0, 230, 118)
COLOR_GOAL = (255, 64, 129)
COLOR_EXPLORED = (52, 24, 98)
COLOR_FRONTIER = (130, 70, 220)
COLOR_SOLVED = (0, 235, 115)
COLOR_TRAIL = (255, 214, 0)
COLOR_HEAD = (255, 255, 255)

_PALETTE_COLORS = [
    COLOR_BG,
    COLOR_WALL,
    COLOR_CARVER,
    COLOR_START,
    COLOR_GOAL,
    COLOR_EXPLORED,
    COLOR_FRONTIER,
    COLOR_SOLVED,
    COLOR_TRAIL,
    COLOR_HEAD,
]


def _cell_to_px(cell: tuple[int, int]) -> tuple[int, int]:
    return (1 + 2 * cell[0], 1 + 2 * cell[1])


def _sample_indices(total: int, max_samples: int) -> list[int]:
    """Return sorted indices in [0, total - 1] always including total - 1."""
    if total <= 0:
        return []
    if total <= max_samples:
        return list(range(total))
    indices = {round(i * (total - 1) / (max_samples - 1)) for i in range(max_samples)}
    indices.add(total - 1)
    return sorted(indices)


def _base_maze_image(passages: Iterable[tuple[int, int]]) -> Image.Image:
    """Create a 32x32 RGB maze canvas with walls on 0..30 and open passages."""
    img = Image.new("RGB", (32, 32), COLOR_BG)
    for y in range(31):
        for x in range(31):
            img.putpixel((x, y), COLOR_WALL)
    for px, py in passages:
        img.putpixel((px, py), COLOR_BG)
    return img


def _carve_maze(seed: int) -> tuple[list[tuple[tuple[int, int], tuple[int, int] | None]], dict[tuple[int, int], list[tuple[int, int]]]]:
    """Generate a 15x15 perfect maze via randomized DFS backtracker."""
    rng = random.Random(seed)
    visited = {START_CELL}
    stack = [START_CELL]
    adj: dict[tuple[int, int], list[tuple[int, int]]] = {START_CELL: []}
    steps: list[tuple[tuple[int, int], tuple[int, int] | None]] = [(START_CELL, None)]

    while stack:
        cx, cy = stack[-1]
        neighbors: list[tuple[int, int]] = []
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < GRID_CELLS and 0 <= ny < GRID_CELLS and (nx, ny) not in visited:
                neighbors.append((nx, ny))

        if neighbors:
            nxt = rng.choice(neighbors)
            visited.add(nxt)
            adj.setdefault((cx, cy), []).append(nxt)
            adj.setdefault(nxt, []).append((cx, cy))
            wall_px = (1 + cx + nxt[0], 1 + cy + nxt[1])
            steps.append((nxt, wall_px))
            stack.append(nxt)
        else:
            stack.pop()
            if stack:
                steps.append((stack[-1], None))

    return steps, adj


def _solve_bfs(
    adj: dict[tuple[int, int], list[tuple[int, int]]],
) -> tuple[list[tuple[set[tuple[int, int]], set[tuple[int, int]]]], list[tuple[int, int]]]:
    """Run BFS from START_CELL to GOAL_CELL returning wave snapshots and pixel shortest path."""
    queue: deque[tuple[int, int]] = deque([START_CELL])
    parent: dict[tuple[int, int], tuple[int, int] | None] = {START_CELL: None}
    explored_px: set[tuple[int, int]] = {START_PX}
    waves: list[tuple[set[tuple[int, int]], set[tuple[int, int]]]] = []

    found = False
    while queue and not found:
        frontier_px: set[tuple[int, int]] = set()
        for _ in range(len(queue)):
            cur = queue.popleft()
            if cur == GOAL_CELL:
                found = True
                break
            for nxt in adj.get(cur, []):
                if nxt not in parent:
                    parent[nxt] = cur
                    wall = (1 + cur[0] + nxt[0], 1 + cur[1] + nxt[1])
                    nxt_px = _cell_to_px(nxt)
                    frontier_px.add(wall)
                    frontier_px.add(nxt_px)
                    queue.append(nxt)
        if frontier_px:
            waves.append((set(explored_px), frontier_px))
            explored_px.update(frontier_px)

    cell_path: list[tuple[int, int]] = []
    cur_cell: tuple[int, int] | None = GOAL_CELL
    while cur_cell is not None:
        cell_path.append(cur_cell)
        cur_cell = parent.get(cur_cell)
    cell_path.reverse()

    pixel_path: list[tuple[int, int]] = []
    for idx, cell in enumerate(cell_path):
        px = _cell_to_px(cell)
        if idx > 0:
            prev = cell_path[idx - 1]
            pixel_path.append((1 + prev[0] + cell[0], 1 + prev[1] + cell[1]))
        pixel_path.append(px)

    return waves, pixel_path


def generate_maze_frames(seed: int) -> tuple[list[Image.Image], list[int]]:
    """Render maze carving, BFS exploration, and shortest-path solver frames."""
    pool_seed = int(seed) % MAZE_POOL_SIZE
    carve_steps, adj = _carve_maze(pool_seed)

    # Precompute cumulative carved passage sets for each step
    carved_history: list[tuple[set[tuple[int, int]], tuple[int, int]]] = []
    open_passages: set[tuple[int, int]] = set()
    for cell, wall in carve_steps:
        cpx = _cell_to_px(cell)
        open_passages.add(cpx)
        if wall is not None:
            open_passages.add(wall)
        carved_history.append((set(open_passages), cpx))

    frames: list[Image.Image] = []
    durations: list[int] = []

    # 1. Carving phase (~26 frames)
    for idx in _sample_indices(len(carved_history), 26):
        passages, head_px = carved_history[idx]
        frame = _base_maze_image(passages)
        frame.putpixel(START_PX, COLOR_START)
        frame.putpixel(head_px, COLOR_CARVER)
        frames.append(frame)
        durations.append(CARVE_FRAME_MS)

    final_passages = carved_history[-1][0]

    # 2. Pause briefly on completed maze with Start & Goal
    complete_frame = _base_maze_image(final_passages)
    complete_frame.putpixel(START_PX, COLOR_START)
    complete_frame.putpixel(GOAL_PX, COLOR_GOAL)
    frames.append(complete_frame)
    durations.append(HOLD_COMPLETE_MS)

    # 3. BFS exploration waves (~18 frames)
    waves, pixel_path = _solve_bfs(adj)
    for idx in _sample_indices(len(waves), 18):
        explored_px, frontier_px = waves[idx]
        frame = _base_maze_image(final_passages)
        for p in explored_px:
            frame.putpixel(p, COLOR_EXPLORED)
        for p in frontier_px:
            frame.putpixel(p, COLOR_FRONTIER)
        frame.putpixel(START_PX, COLOR_START)
        frame.putpixel(GOAL_PX, COLOR_GOAL)
        frames.append(frame)
        durations.append(EXPLORE_FRAME_MS)

    # 4. Pathfinding solver dot + glowing trail (~38 frames)
    solve_indices = _sample_indices(len(pixel_path), 38)
    for idx in solve_indices:
        frame = _base_maze_image(final_passages)
        for p in pixel_path[: idx + 1]:
            frame.putpixel(p, COLOR_SOLVED)
        if idx > 0:
            frame.putpixel(pixel_path[idx - 1], COLOR_TRAIL)
        frame.putpixel(START_PX, COLOR_START)
        frame.putpixel(GOAL_PX, COLOR_GOAL)
        frame.putpixel(pixel_path[idx], COLOR_HEAD)
        frames.append(frame)
        durations.append(SOLVE_FRAME_MS)

    # 5. Final solved hold frames (2 * 1400ms = 2.8s without hitting 1-byte delay cap)
    solved_frame = _base_maze_image(final_passages)
    for p in pixel_path:
        solved_frame.putpixel(p, COLOR_SOLVED)
    solved_frame.putpixel(START_PX, COLOR_START)
    solved_frame.putpixel(GOAL_PX, COLOR_GOAL)
    for _ in range(2):
        frames.append(solved_frame)
        durations.append(HOLD_SOLVED_MS)

    if len(frames) > MAX_MAZE_FRAMES:
        raise ValueError(f"Maze frame count {len(frames)} exceeds MAX_MAZE_FRAMES ({MAX_MAZE_FRAMES})")

    return frames, durations


def _quantize_uniform_palette(frames: list[Image.Image]) -> list[Image.Image]:
    """Quantize RGB frames to one fixed 16-entry palette matching iDotMatrix expectations."""
    palette_data: list[int] = []
    for r, g, b in _PALETTE_COLORS:
        palette_data.extend((r, g, b))
    while len(palette_data) < MAZE_COLORS * 3:
        palette_data.extend((0, 0, 0))
    palette_data = palette_data[: MAZE_COLORS * 3]
    full_palette = palette_data + [0] * (256 * 3 - len(palette_data))

    ref = Image.new("P", (1, 1))
    ref.putpalette(full_palette)

    out: list[Image.Image] = []
    for frame in frames:
        q = frame.convert("RGB").quantize(palette=ref, dither=Image.Dither.NONE)
        q.putpalette(palette_data)
        out.append(q)
    return out


def compile_maze_gif(output_path: Path, seed: int) -> Path:
    """Compile and atomically save a bounded 32x32 Maze Generator & Solver GIF."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    frames, durations = generate_maze_frames(seed)
    pal_frames = _quantize_uniform_palette(frames)

    tmp_path = output_path.with_suffix(".tmp.gif")
    pal_frames[0].save(
        tmp_path,
        format="GIF",
        save_all=True,
        optimize=False,
        append_images=pal_frames[1:],
        loop=0,
        duration=durations,
        disposal=2,
    )
    os.replace(tmp_path, output_path)
    return output_path


def get_or_compile_maze_gif(cache_dir: Path, seed: int) -> Path:
    """Return a cached maze GIF for seed in [0, MAZE_POOL_SIZE), compiling if missing."""
    pool_seed = int(seed) % MAZE_POOL_SIZE
    target = cache_dir / f"maze_v2_seed_{pool_seed}.gif"
    if target.is_file() and target.stat().st_size > 0:
        return target
    return compile_maze_gif(target, pool_seed)
