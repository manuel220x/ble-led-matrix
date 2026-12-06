"""24-hour rotating SQLite sprite database, online catalog pullers, and PNG cache."""

from __future__ import annotations

import asyncio
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import re
import sqlite3
import time
from typing import Any, Awaitable, Callable
import urllib.parse
import urllib.request

from PIL import Image

from .sprite_art import (
    SPRITE_TOPICS,
    TOPIC_QUOTAS,
    generate_procedural_sprites,
    get_builtin_sprites,
    normalize_to_32x32,
    render_contact_sheet_png,
)

SPRITE_DB_TTL_SECONDS = 86400
CATALOG_CACHE_TTL_SECONDS = 7 * 86400
MAX_HISTORY_ROWS = 1500
USER_AGENT = "iDotMatrixHA/1.0 (+https://github.com/manuel220x/ble-led-matrix)"

_CAMEL_RE = re.compile(r"([a-z0-9])([A-Z])")
_TOKEN_RE = re.compile(r"[a-z0-9]+")

_SFW_TOKEN_BLOCKLIST = frozenset(
    {
        "ass",
        "asses",
        "anal",
        "cum",
        "cock",
        "fap",
        "feet",
        "nude",
        "pee",
        "piss",
        "poop",
        "sex",
        "slut",
        "turd",
        "whore",
    }
)

_SFW_SUBSTRING_BLOCKLIST = (
    "ahegao",
    "bitch",
    "boob",
    "booba",
    "booty",
    "butt",
    "crotch",
    "dick",
    "fuck",
    "gachi",
    "gyatt",
    "hentai",
    "lewd",
    "milf",
    "nsfw",
    "oppai",
    "panties",
    "penis",
    "porn",
    "shit",
    "thicc",
    "titt",
    "twerk",
    "vagina",
    "waifu",
)

_MINDUSTRY_SKIP_SUFFIXES = (
    "-heat",
    "-cell",
    "-bottom",
    "-top",
    "-leg",
    "-foot",
    "-joint",
    "-outline",
    "-shadow",
    "-glow",
    "-rotator",
    "-liquid",
    "-mask",
    "-team",
    "-blade",
    "-barrel",
    "-end",
    "-side",
    "-edge",
    "-cap",
    "-rotor",
    "-wing",
    "-engine",
    "-wreck",
    "-lights",
    "-weave",
    "-coil",
    "-region",
    "-stack",
    "-shade",
    "-base",
    "-preview",
    "-icon",
    "-spinner",
    "-turret",
    "-warmup",
    "-back",
    "-front",
)

_MINECRAFT_SKIP_SUBSTRINGS = (
    "_leaves",
    "grass_block_top",
    "_overlay",
    "_fern",
    "tall_grass",
    "short_grass",
    "vine",
    "lily_pad",
    "sugar_cane",
    "water_",
    "lava_",
    "spawn_egg",
    "leather_",
    "debug",
    "structure_",
    "jigsaw_",
    "command_block",
    "barrier",
    "light_",
    "destroy_stage",
    "_stage_",
    "fire_0",
    "fire_1",
    "portal",
    "kelp",
    "seagrass",
    "bamboo_stalk",
    "scaffolding",
    "_plant",
    "flowering_azalea",
    "_stem",
    "pumpkin_blur",
    "spyglass_scope",
    "powder_snow_outline",
    "nausea",
    "vignette",
)

_KIRBY_SKIP_TOKENS = (
    "3ds a",
    "3ds b",
    "3ds d",
    "3ds l",
    "3ds r",
    "3ds x",
    "3ds y",
    "button",
    "control stick",
    "circle pad",
)

_FFZ_MEME_TERMS = (
    "pepe",
    "doge",
    "froge",
    "cat",
    "stonks",
    "pog",
    "kappa",
    "monka",
    "kek",
    "shiba",
    "duck",
    "raccoon",
)

_FFZ_POP_TERMS = (
    "mario",
    "zelda",
    "kirby",
    "pikachu",
    "sonic",
    "batman",
    "spiderman",
    "goku",
    "samus",
)

FetcherCallable = Callable[[str], Awaitable[bytes | None]]


@dataclass(slots=True)
class SpriteRecord:
    """Single sprite entry tracked in the 24-hour SQLite deck."""

    id: int
    sprite_key: str
    topic: str
    title: str
    source: str
    image_path: str
    cycle_id: str
    shown_count: int
    last_shown_at: float | None


def is_sfw_name(name: str, owner: str = "") -> bool:
    """Return True only if emote name and owner pass strict SFW filtering."""
    raw = f"{name} {owner}".strip()
    if not raw:
        return False
    lowered = raw.lower()
    for bad_sub in _SFW_SUBSTRING_BLOCKLIST:
        if bad_sub in lowered:
            return False
    spaced = _CAMEL_RE.sub(r"\1 \2", raw).lower()
    tokens = _TOKEN_RE.findall(spaced)
    return not any(tok in _SFW_TOKEN_BLOCKLIST for tok in tokens)


def is_valid_mindustry_sprite_name(filename: str) -> bool:
    """Return True if filename represents a standalone Mindustry block/unit/item PNG."""
    lower = filename.strip().lower()
    if not lower.endswith(".png") or lower.startswith("."):
        return False
    stem = lower[:-4]
    if not stem:
        return False
    return not any(stem.endswith(suffix) for suffix in _MINDUSTRY_SKIP_SUFFIXES)


def is_valid_minecraft_asset_name(filename: str) -> bool:
    """Return True if filename is an opaque/full-color Minecraft item or block PNG."""
    lower = filename.strip().lower()
    if not lower.endswith(".png") or lower.startswith("."):
        return False
    return not any(skip in lower for skip in _MINECRAFT_SKIP_SUBSTRINGS)


def _urllib_get_bytes(url: str, timeout: float = 10.0, max_bytes: int = 12_000_000) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                return None
            return data
    except Exception:  # noqa: BLE001
        return None


async def _fetch_bytes(
    url: str,
    *,
    session: Any = None,
    fetcher: FetcherCallable | None = None,
    timeout: float = 10.0,
    max_bytes: int = 1_500_000,
) -> bytes | None:
    if fetcher is not None:
        try:
            data = await fetcher(url)
            if data and len(data) <= max_bytes:
                return data
        except Exception:  # noqa: BLE001
            return None
        return None

    if session is not None:
        try:
            import aiohttp

            client_timeout = aiohttp.ClientTimeout(total=timeout)
            async with session.get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=client_timeout,
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.read()
                if len(data) > max_bytes:
                    return None
                return data
        except Exception:  # noqa: BLE001
            return None

    return await asyncio.to_thread(_urllib_get_bytes, url, timeout, max_bytes)


async def _fetch_json(
    url: str,
    *,
    session: Any = None,
    fetcher: FetcherCallable | None = None,
    timeout: float = 12.0,
    max_bytes: int = 12_000_000,
) -> Any:
    raw = await _fetch_bytes(
        url,
        session=session,
        fetcher=fetcher,
        timeout=timeout,
        max_bytes=max_bytes,
    )
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _clean_mediawiki_title(title: str) -> str:
    clean = re.sub(r"^File:", "", title, flags=re.IGNORECASE)
    clean = re.sub(r"\.[a-zA-Z0-9]+$", "", clean)
    clean = clean.replace("_", " ").strip()
    return clean[:48] or "Sprite"


class SpriteStore:
    """Manages a 24-hour rotating deck of normalized 32x32 sprites in SQLite."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.db_path = self.base_dir / "sprites.db"
        self.images_dir = self.base_dir / "images"
        self.catalog_path = self.base_dir / "catalog_cache.json"
        self.contact_sheet_path = self.base_dir / "contact_sheet.png"
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.images_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sprites (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sprite_key TEXT NOT NULL UNIQUE,
                    topic TEXT NOT NULL,
                    title TEXT NOT NULL,
                    source TEXT NOT NULL,
                    image_path TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    shown_count INTEGER NOT NULL DEFAULT 0,
                    last_shown_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_sprites_topic ON sprites(topic);
                CREATE INDEX IF NOT EXISTS idx_sprites_shown ON sprites(shown_count, last_shown_at);
                CREATE TABLE IF NOT EXISTS history (
                    sprite_key TEXT PRIMARY KEY,
                    last_shown_at REAL NOT NULL
                );
                """
            )
            conn.commit()

    def _get_meta(self, conn: sqlite3.Connection) -> dict[str, str]:
        rows = conn.execute("SELECT key, value FROM meta").fetchall()
        return {str(r["key"]): str(r["value"]) for r in rows}

    def is_db_stale(self, now: float | None = None) -> bool:
        """Return True if DB is empty, offline-seeded only, or older than 24 hours."""
        ts = time.time() if now is None else float(now)
        with closing(self._connect()) as conn:
            meta = self._get_meta(conn)
            count_row = conn.execute("SELECT COUNT(*) AS cnt FROM sprites").fetchone()
            count = int(count_row["cnt"]) if count_row else 0
            if count == 0:
                return True
            if meta.get("is_offline_seed") == "1":
                return True
            try:
                refreshed_at = float(meta.get("refreshed_at", "0"))
            except ValueError:
                return True
            return (ts - refreshed_at) >= SPRITE_DB_TTL_SECONDS

    def get_stats(self) -> dict[str, Any]:
        """Return current deck statistics and metadata for sensors/diagnostics."""
        with closing(self._connect()) as conn:
            meta = self._get_meta(conn)
            total_row = conn.execute("SELECT COUNT(*) AS cnt FROM sprites").fetchone()
            rem_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM sprites WHERE shown_count = 0"
            ).fetchone()
            topic_rows = conn.execute(
                "SELECT topic, COUNT(*) AS cnt FROM sprites GROUP BY topic ORDER BY topic"
            ).fetchall()
            count = int(total_row["cnt"]) if total_row else 0
            remaining = int(rem_row["cnt"]) if rem_row else 0
            refreshed_at = float(meta["refreshed_at"]) if meta.get("refreshed_at") else None
            refreshed_iso = (
                datetime.fromtimestamp(refreshed_at, tz=timezone.utc).isoformat()
                if refreshed_at
                else None
            )
            return {
                "count": count,
                "remaining": remaining,
                "refreshed_at": refreshed_at,
                "refreshed_iso": refreshed_iso,
                "cycle_id": meta.get("cycle_id"),
                "is_offline_seed": meta.get("is_offline_seed") == "1",
                "topics": {str(r["topic"]): int(r["cnt"]) for r in topic_rows},
                "last_summary": meta.get("last_summary"),
                "last_error": meta.get("last_error"),
            }

    def _prune_orphan_pngs(self, keep_paths: set[Path]) -> None:
        if not self.images_dir.is_dir():
            return
        resolved_keep = {p.resolve() for p in keep_paths}
        for existing in self.images_dir.glob("*.png"):
            try:
                if existing.resolve() not in resolved_keep:
                    existing.unlink(missing_ok=True)
            except OSError:
                pass

    def _commit_cycle_sync(
        self,
        entries: list[dict[str, Any]],
        *,
        cycle_id: str,
        refreshed_at: float,
        is_offline_seed: bool,
        seed_counter: int,
        summary: str,
        last_error: str | None = None,
    ) -> dict[str, Any]:
        """Persist pre-rendered 32x32 PNGs atomically and prune old cycle artifacts."""
        self.images_dir.mkdir(parents=True, exist_ok=True)
        keep_paths: set[Path] = set()
        rows_to_insert: list[tuple[str, str, str, str, str, str]] = []

        for idx, item in enumerate(entries):
            key = str(item["sprite_key"])
            h8 = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
            filename = f"{cycle_id}_{idx:03d}_{h8}.png"
            out_path = self.images_dir / filename
            img = item["image"]
            img.save(out_path, format="PNG", optimize=True)
            keep_paths.add(out_path)
            rows_to_insert.append(
                (
                    key,
                    str(item["topic"]),
                    str(item["title"])[:64],
                    str(item["source"])[:80],
                    str(out_path),
                    cycle_id,
                )
            )

        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM sprites")
            conn.executemany(
                """
                INSERT INTO sprites (
                    sprite_key, topic, title, source, image_path, cycle_id, shown_count, last_shown_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, NULL)
                """,
                rows_to_insert,
            )
            meta_updates = {
                "cycle_id": cycle_id,
                "refreshed_at": str(refreshed_at),
                "is_offline_seed": "1" if is_offline_seed else "0",
                "seed_counter": str(seed_counter),
                "last_summary": summary,
                "last_error": last_error or "",
            }
            conn.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                list(meta_updates.items()),
            )
            conn.execute(
                """
                DELETE FROM history
                WHERE sprite_key NOT IN (
                    SELECT sprite_key FROM history ORDER BY last_shown_at DESC LIMIT ?
                )
                """,
                (MAX_HISTORY_ROWS,),
            )
            conn.commit()

        self._prune_orphan_pngs(keep_paths)
        sheet_entries = [
            (str(e["topic"]), str(e["title"]), e["image"])
            for e in entries
            if e.get("image") is not None
        ]
        if sheet_entries:
            self._write_contact_sheet_sync(sheet_entries)
        return self.get_stats()

    def _write_contact_sheet_sync(self, entries: list[tuple[str, str, Image.Image]]) -> Path:
        """Render and atomically persist contact_sheet.png for today's sprite deck."""
        self.base_dir.mkdir(parents=True, exist_ok=True)
        png_bytes = render_contact_sheet_png(entries)
        tmp_path = self.base_dir / ".contact_sheet.tmp.png"
        tmp_path.write_bytes(png_bytes)
        tmp_path.replace(self.contact_sheet_path)
        return self.contact_sheet_path

    def ensure_contact_sheet(self) -> Path | None:
        """Return contact_sheet.png path, regenerating from current DB if missing."""
        if self.contact_sheet_path.is_file() and self.contact_sheet_path.stat().st_size > 0:
            return self.contact_sheet_path
        loaded: list[tuple[str, str, Image.Image]] = []
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT topic, title, image_path FROM sprites ORDER BY topic, id"
            ).fetchall()
        for row in rows:
            p = Path(str(row["image_path"]))
            if p.is_file():
                try:
                    with Image.open(p) as im:
                        loaded.append((str(row["topic"]), str(row["title"]), im.convert("RGB").copy()))
                except Exception:  # noqa: BLE001
                    pass
        if not loaded:
            return None
        return self._write_contact_sheet_sync(loaded)

    def get_sprite_by_key(self, sprite_key: str) -> SpriteRecord | None:
        """Fetch an exact sprite record from today's deck by sprite_key."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM sprites WHERE sprite_key = ? LIMIT 1",
                (sprite_key,),
            ).fetchone()
            if row is None:
                return None
            return SpriteRecord(
                id=int(row["id"]),
                sprite_key=str(row["sprite_key"]),
                topic=str(row["topic"]),
                title=str(row["title"]),
                source=str(row["source"]),
                image_path=str(row["image_path"]),
                cycle_id=str(row["cycle_id"]),
                shown_count=int(row["shown_count"]),
                last_shown_at=row["last_shown_at"],
            )

    def seed_offline_deck(self, now: float | None = None) -> dict[str, Any]:
        """Synchronously populate a complete 14-topic fallback deck (< 0.5s)."""
        ts = time.time() if now is None else float(now)
        with closing(self._connect()) as conn:
            meta = self._get_meta(conn)
            seed_counter = int(meta.get("seed_counter", "0")) + 1
        day_seed = int(ts // SPRITE_DB_TTL_SECONDS) + seed_counter
        cycle_id = f"off_{int(ts)}_{seed_counter}"

        builtins = get_builtin_sprites(day_seed=day_seed)
        entries = [
            {
                "sprite_key": key,
                "topic": sp_topic,
                "title": title,
                "source": source,
                "image": img,
            }
            for key, sp_topic, title, source, img in builtins
        ]
        summary = f"offline_seed:{len(entries)}_sprites"
        return self._commit_cycle_sync(
            entries,
            cycle_id=cycle_id,
            refreshed_at=ts,
            is_offline_seed=True,
            seed_counter=seed_counter,
            summary=summary,
        )

    def pick_next_sprite(
        self,
        topic: str | None = None,
        avoid_topic: str | None = None,
        now: float | None = None,
    ) -> SpriteRecord | None:
        """Select 1 sprite (zero-repeat within cycle) and record it in history."""
        ts = time.time() if now is None else float(now)
        norm_topic = None if (not topic or topic.strip().lower() == "all") else topic.strip().lower()

        with closing(self._connect()) as conn:
            row: sqlite3.Row | None = None
            if norm_topic is not None:
                row = conn.execute(
                    """
                    SELECT * FROM sprites
                    WHERE topic = ? AND shown_count = 0
                    ORDER BY RANDOM() LIMIT 1
                    """,
                    (norm_topic,),
                ).fetchone()
                if row is None:
                    row = conn.execute(
                        """
                        SELECT * FROM sprites
                        WHERE topic = ?
                        ORDER BY shown_count ASC, COALESCE(last_shown_at, 0) ASC, RANDOM()
                        LIMIT 1
                        """,
                        (norm_topic,),
                    ).fetchone()
            else:
                if avoid_topic:
                    row = conn.execute(
                        """
                        SELECT * FROM sprites
                        WHERE shown_count = 0 AND topic != ?
                        ORDER BY RANDOM() LIMIT 1
                        """,
                        (avoid_topic,),
                    ).fetchone()
                if row is None:
                    row = conn.execute(
                        """
                        SELECT * FROM sprites
                        WHERE shown_count = 0
                        ORDER BY RANDOM() LIMIT 1
                        """
                    ).fetchone()
                if row is None:
                    row = conn.execute(
                        """
                        SELECT * FROM sprites
                        ORDER BY shown_count ASC, COALESCE(last_shown_at, 0) ASC, RANDOM()
                        LIMIT 1
                        """
                    ).fetchone()

            if row is None:
                return None

            new_count = int(row["shown_count"]) + 1
            conn.execute(
                "UPDATE sprites SET shown_count = ?, last_shown_at = ? WHERE id = ?",
                (new_count, ts, int(row["id"])),
            )
            conn.execute(
                """
                INSERT INTO history (sprite_key, last_shown_at)
                VALUES (?, ?)
                ON CONFLICT(sprite_key) DO UPDATE SET last_shown_at = excluded.last_shown_at
                """,
                (str(row["sprite_key"]), ts),
            )
            conn.commit()
            return SpriteRecord(
                id=int(row["id"]),
                sprite_key=str(row["sprite_key"]),
                topic=str(row["topic"]),
                title=str(row["title"]),
                source=str(row["source"]),
                image_path=str(row["image_path"]),
                cycle_id=str(row["cycle_id"]),
                shown_count=new_count,
                last_shown_at=ts,
            )

    def _load_catalog_cache_sync(self, ts: float) -> dict[str, list[dict[str, Any]]]:
        if not self.catalog_path.is_file():
            return {}
        try:
            payload = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
        fetched_at = float(payload.get("fetched_at", 0.0))
        if (ts - fetched_at) >= CATALOG_CACHE_TTL_SECONDS:
            return {}
        catalogs = payload.get("catalogs")
        return catalogs if isinstance(catalogs, dict) else {}

    def _save_catalog_cache_sync(self, catalogs: dict[str, list[dict[str, Any]]], ts: float) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        payload = {"fetched_at": ts, "catalogs": catalogs}
        self.catalog_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    async def _build_github_directory_catalog(
        self,
        *,
        owner: str,
        repo: str,
        subdirs: list[str],
        branch: str,
        validator: Callable[[str], bool],
        source_prefix: str,
        session: Any,
        fetcher: FetcherCallable | None,
        sem: asyncio.Semaphore,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []

        async def _load_dir(sub: str) -> None:
            url = f"https://api.github.com/repos/{owner}/{repo}/contents/{sub}"
            async with sem:
                data = await _fetch_json(url, session=session, fetcher=fetcher)
            if not isinstance(data, list):
                return
            for entry in data:
                if not isinstance(entry, dict) or entry.get("type") != "file":
                    continue
                name = str(entry.get("name", ""))
                if not validator(name):
                    continue
                path = str(entry.get("path", ""))
                dl_url = str(
                    entry.get("download_url")
                    or f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path}"
                )
                stem = name[:-4].replace("_", " ").replace("-", " ").strip().title()[:48]
                results.append(
                    {
                        "key": f"{source_prefix}:{path}",
                        "title": stem or name,
                        "url": dl_url,
                        "source": source_prefix,
                        "pixel_art": True,
                        "reject_grayscale": source_prefix.startswith("minecraft"),
                    }
                )

        await asyncio.gather(*(_load_dir(sub) for sub in subdirs), return_exceptions=True)
        return results

    async def _build_mario_catalog(
        self,
        session: Any,
        fetcher: FetcherCallable | None,
        sem: asyncio.Semaphore,
    ) -> list[dict[str, Any]]:
        queries = (
            "SMB sprite OR SMW sprite OR SMB3 sprite",
            "Mario Kart icon OR NSMB sprite OR Paper Mario sprite",
            "Yoshi sprite OR Luigi sprite OR Bowser sprite OR Peach sprite",
        )
        seen_titles: set[str] = set()
        results: list[dict[str, Any]] = []

        async def _query(q: str) -> None:
            params = urllib.parse.urlencode(
                {
                    "action": "query",
                    "generator": "search",
                    "gsrnamespace": "6",
                    "gsrsearch": q,
                    "gsrlimit": "40",
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime",
                    "format": "json",
                }
            )
            async with sem:
                data = await _fetch_json(
                    f"https://www.mariowiki.com/api.php?{params}",
                    session=session,
                    fetcher=fetcher,
                )
            pages = (data or {}).get("query", {}).get("pages", {})
            if not isinstance(pages, dict):
                return
            for page in pages.values():
                title_raw = str(page.get("title", ""))
                if title_raw in seen_titles:
                    continue
                infos = page.get("imageinfo") or []
                if not infos:
                    continue
                info = infos[0]
                mime = str(info.get("mime", "")).lower()
                w = int(info.get("width") or 0)
                h = int(info.get("height") or 0)
                url = str(info.get("url") or "")
                if mime not in ("image/png", "image/gif") or not url:
                    continue
                if w < 12 or h < 12 or w > 160 or h > 160 or (max(w, h) / max(1, min(w, h)) > 2.2):
                    continue
                seen_titles.add(title_raw)
                results.append(
                    {
                        "key": f"mariowiki:{title_raw}",
                        "title": _clean_mediawiki_title(title_raw),
                        "url": url,
                        "source": "mariowiki.com",
                        "pixel_art": max(w, h) <= 64,
                        "reject_grayscale": False,
                    }
                )

        await asyncio.gather(*(_query(q) for q in queries), return_exceptions=True)
        return results

    async def _build_3ds_catalog(
        self,
        session: Any,
        fetcher: FetcherCallable | None,
        sem: asyncio.Semaphore,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        seen_urls: set[str] = set()

        async def _query_mw(base_api: str, cat: str, source_name: str, skip_kirby_ui: bool = False) -> None:
            params = urllib.parse.urlencode(
                {
                    "action": "query",
                    "generator": "categorymembers",
                    "gcmtitle": cat,
                    "gcmtype": "file",
                    "gcmlimit": "45",
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime",
                    "format": "json",
                }
            )
            async with sem:
                data = await _fetch_json(f"{base_api}?{params}", session=session, fetcher=fetcher)
            pages = (data or {}).get("query", {}).get("pages", {})
            if not isinstance(pages, dict):
                return
            for page in pages.values():
                title_raw = str(page.get("title", ""))
                lower_title = title_raw.lower()
                if skip_kirby_ui and any(tok in lower_title for tok in _KIRBY_SKIP_TOKENS):
                    continue
                infos = page.get("imageinfo") or []
                if not infos:
                    continue
                info = infos[0]
                mime = str(info.get("mime", "")).lower()
                w = int(info.get("width") or 0)
                h = int(info.get("height") or 0)
                url = str(info.get("url") or "")
                if mime not in ("image/png", "image/gif") or not url or url in seen_urls:
                    continue
                if w < 12 or h < 12 or w > 160 or h > 160 or (max(w, h) / max(1, min(w, h)) > 2.2):
                    continue
                seen_urls.add(url)
                results.append(
                    {
                        "key": f"{source_name}:{title_raw}",
                        "title": _clean_mediawiki_title(title_raw),
                        "url": url,
                        "source": source_name,
                        "pixel_art": max(w, h) <= 64,
                        "reject_grayscale": False,
                    }
                )

        await asyncio.gather(
            _query_mw(
                "https://zeldawiki.wiki/w/api.php",
                "Category:A_Link_Between_Worlds_Sprites",
                "zeldawiki.wiki",
            ),
            _query_mw(
                "https://zeldawiki.wiki/w/api.php",
                "Category:Animal_Crossing:_New_Leaf_Sprites",
                "zeldawiki.wiki",
            ),
            _query_mw(
                "https://zeldawiki.wiki/w/api.php",
                "Category:A_Link_to_the_Past_&_Four_Swords_Sprites",
                "zeldawiki.wiki",
            ),
            _query_mw(
                "https://wikirby.com/w/api.php",
                "Category:Sprites",
                "wikirby.com",
                skip_kirby_ui=True,
            ),
            return_exceptions=True,
        )

        # Supplement with diverse PokeAPI 3DS sprites (direct raw CDN/GitHub URLs, 0 API quota)
        iconic_ids = [
            1, 4, 6, 7, 9, 25, 39, 54, 94, 131, 133, 143, 149, 150, 151,
            197, 212, 248, 254, 257, 282, 302, 384, 393, 445, 448, 494,
            571, 609, 658, 668, 681, 700, 718, 722, 725, 728, 778, 802,
        ]
        # Deterministic sampling across Gen 6 (x-y) and Gen 7 box icons (1..721)
        rng = random.Random(2026)
        extra_ids = rng.sample(range(1, 722), 70)
        for pid in list(dict.fromkeys([*iconic_ids, *extra_ids])):
            if pid <= 721:
                results.append(
                    {
                        "key": f"pokeapi_xy:{pid}",
                        "title": f"3DS Pokemon #{pid}",
                        "url": f"https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/versions/generation-vi/x-y/{pid}.png",
                        "source": "PokeAPI/3DS-XY",
                        "pixel_art": False,
                        "reject_grayscale": False,
                    }
                )
            results.append(
                {
                    "key": f"pokeapi_g7icon:{pid}",
                    "title": f"3DS Sprite #{pid}",
                    "url": f"https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/versions/generation-vii/icons/{pid}.png",
                    "source": "PokeAPI/3DS-Icons",
                    "pixel_art": True,
                    "reject_grayscale": False,
                }
            )
        return results

    async def _build_openmoji_catalogs(
        self,
        session: Any,
        fetcher: FetcherCallable | None,
        sem: asyncio.Semaphore,
    ) -> dict[str, list[dict[str, Any]]]:
        buckets: dict[str, list[dict[str, Any]]] = {
            "cute_animals": [],
            "food_drinks": [],
            "fun": [],
            "space": [],
            "pop_culture": [],
            "maker_3d": [],
        }
        async with sem:
            data = await _fetch_json(
                "https://cdn.jsdelivr.net/gh/hfg-gmuend/openmoji@15.0.0/data/openmoji.json",
                session=session,
                fetcher=fetcher,
                timeout=15.0,
                max_bytes=12_000_000,
            )
        if not isinstance(data, list):
            return buckets

        skin_tones = ("-1F3FB", "-1F3FC", "-1F3FD", "-1F3FE", "-1F3FF")
        animal_subgroups = {
            "animal-mammal",
            "animal-bird",
            "animal-amphibian",
            "animal-reptile",
            "animal-marine",
            "animal-bug",
        }
        fun_subgroups = {
            "event",
            "award-medal",
            "sport",
            "game",
            "arts-crafts",
            "music",
            "musical-instrument",
        }
        space_words = (
            "rocket",
            "flying saucer",
            "ringed planet",
            "satellite",
            "telescope",
            "milky way",
            "comet",
            "crescent moon",
            "full moon",
            "shooting star",
            "glowing star",
            "astronaut",
        )
        pop_words = (
            "clapper",
            "video game",
            "joystick",
            "crown",
            "popcorn",
            "movie camera",
            "television",
            "headphones",
            "guitar",
            "microphone",
            "sunglasses",
            "alien monster",
        )
        maker_words = (
            "robot",
            "gear",
            "wrench",
            "hammer",
            "microscope",
            "battery",
            "electric plug",
            "nut and bolt",
            "toolbox",
            "magnet",
            "laptop",
            "desktop computer",
            "light bulb",
        )

        for entry in data:
            if not isinstance(entry, dict):
                continue
            hexcode = str(entry.get("hexcode", "")).upper()
            if not hexcode or any(st in hexcode for st in skin_tones):
                continue
            # Keep standard multi-codepoint emoji sequences concise (avoid complex ZWJ flags)
            group = str(entry.get("group", ""))
            sub = str(entry.get("subgroups", ""))
            if group in ("flags", "component", "extras-unicode") or entry.get("skintone"):
                continue
            annotation = str(entry.get("annotation", "")).strip()
            tags = str(entry.get("tags", "")).lower()
            text = f"{annotation.lower()} {tags}"

            target: str | None = None
            if sub in animal_subgroups:
                target = "cute_animals"
            elif group == "food-drink" and "dishware" not in sub:
                target = "food_drinks"
            elif any(w in annotation.lower() for w in space_words):
                target = "space"
            elif any(w in annotation.lower() for w in maker_words):
                target = "maker_3d"
            elif any(w in text for w in pop_words):
                target = "pop_culture"
            elif sub in fun_subgroups:
                target = "fun"

            if target is None:
                continue

            twemoji_hex = hexcode.lower()
            twemoji_alt = "-".join(p for p in twemoji_hex.split("-") if p != "fe0f")
            buckets[target].append(
                {
                    "key": f"emoji:{hexcode}",
                    "title": annotation.title()[:48] or hexcode,
                    "url": f"https://cdn.jsdelivr.net/gh/jdecked/twemoji@15.1.0/assets/72x72/{twemoji_alt}.png",
                    "fallback_url": f"https://cdn.jsdelivr.net/gh/hfg-gmuend/openmoji@15.0.0/color/72x72/{hexcode}.png",
                    "source": "Twemoji/OpenMoji",
                    "pixel_art": False,
                    "reject_grayscale": False,
                }
            )
        return buckets

    async def _build_ffz_catalog(
        self,
        terms: tuple[str, ...],
        source_label: str,
        session: Any,
        fetcher: FetcherCallable | None,
        sem: asyncio.Semaphore,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        seen_ids: set[int] = set()

        async def _query(term: str) -> None:
            q = urllib.parse.urlencode(
                {
                    "q": term,
                    "sensitive": "false",
                    "sort": "count-desc",
                    "per_page": "15",
                }
            )
            async with sem:
                data = await _fetch_json(
                    f"https://api.frankerfacez.com/v1/emotes?{q}",
                    session=session,
                    fetcher=fetcher,
                )
            emotes = (data or {}).get("emoticons") or []
            for emote in emotes:
                if not isinstance(emote, dict):
                    continue
                eid = int(emote.get("id") or 0)
                if not eid or eid in seen_ids:
                    continue
                if not emote.get("public") or emote.get("hidden") or emote.get("animated"):
                    continue
                if int(emote.get("usage_count") or 0) < 100:
                    continue
                name = str(emote.get("name", ""))
                owner_name = str((emote.get("owner") or {}).get("name", ""))
                if not is_sfw_name(name, owner_name):
                    continue
                w = int(emote.get("width") or 0)
                h = int(emote.get("height") or 0)
                if w < 12 or h < 12 or w > 256 or h > 256 or (max(w, h) / max(1, min(w, h)) > 2.2):
                    continue
                urls = emote.get("urls") or {}
                url = str(urls.get("2") or urls.get("1") or urls.get("4") or "")
                if not url:
                    continue
                seen_ids.add(eid)
                results.append(
                    {
                        "key": f"ffz:{eid}",
                        "title": name[:48],
                        "url": url,
                        "source": source_label,
                        "pixel_art": w <= 32 and h <= 32,
                        "reject_grayscale": False,
                    }
                )

        await asyncio.gather(*(_query(t) for t in terms), return_exceptions=True)
        return results

    async def _ensure_catalogs(
        self,
        *,
        session: Any,
        fetcher: FetcherCallable | None,
        ts: float,
    ) -> dict[str, list[dict[str, Any]]]:
        cached = await asyncio.to_thread(self._load_catalog_cache_sync, ts)
        required_keys = {
            "minecraft",
            "mindustry",
            "mario",
            "3ds_gaming",
            "cute_animals",
            "food_drinks",
            "fun",
            "space",
            "pop_culture_emoji",
            "maker_3d_emoji",
            "memes_ffz",
            "pop_culture_ffz",
        }
        if cached and all(isinstance(cached.get(k), list) and len(cached[k]) > 0 for k in ("minecraft", "mindustry", "mario", "cute_animals")):
            return cached

        sem = asyncio.Semaphore(8)
        mc_task = self._build_github_directory_catalog(
            owner="PrismarineJS",
            repo="minecraft-assets",
            subdirs=["data/1.20.2/items", "data/1.20.2/blocks"],
            branch="master",
            validator=is_valid_minecraft_asset_name,
            source_prefix="minecraft-assets",
            session=session,
            fetcher=fetcher,
            sem=sem,
        )
        mind_task = self._build_github_directory_catalog(
            owner="Anuken",
            repo="Mindustry",
            subdirs=[
                "core/assets-raw/sprites/blocks/turrets",
                "core/assets-raw/sprites/blocks/production",
                "core/assets-raw/sprites/blocks/power",
                "core/assets-raw/sprites/blocks/distribution",
                "core/assets-raw/sprites/units",
                "core/assets-raw/sprites/items",
            ],
            branch="master",
            validator=is_valid_mindustry_sprite_name,
            source_prefix="Mindustry",
            session=session,
            fetcher=fetcher,
            sem=sem,
        )
        mario_task = self._build_mario_catalog(session, fetcher, sem)
        g3ds_task = self._build_3ds_catalog(session, fetcher, sem)
        openmoji_task = self._build_openmoji_catalogs(session, fetcher, sem)
        ffz_meme_task = self._build_ffz_catalog(_FFZ_MEME_TERMS, "FrankerFaceZ", session, fetcher, sem)
        ffz_pop_task = self._build_ffz_catalog(_FFZ_POP_TERMS, "FrankerFaceZ", session, fetcher, sem)

        mc_res, mind_res, mario_res, g3ds_res, emoji_res, ffz_meme_res, ffz_pop_res = await asyncio.gather(
            mc_task,
            mind_task,
            mario_task,
            g3ds_task,
            openmoji_task,
            ffz_meme_task,
            ffz_pop_task,
        )

        merged: dict[str, list[dict[str, Any]]] = {
            "minecraft": mc_res or cached.get("minecraft", []),
            "mindustry": mind_res or cached.get("mindustry", []),
            "mario": mario_res or cached.get("mario", []),
            "3ds_gaming": g3ds_res or cached.get("3ds_gaming", []),
            "cute_animals": emoji_res.get("cute_animals") or cached.get("cute_animals", []),
            "food_drinks": emoji_res.get("food_drinks") or cached.get("food_drinks", []),
            "fun": emoji_res.get("fun") or cached.get("fun", []),
            "space": emoji_res.get("space") or cached.get("space", []),
            "pop_culture_emoji": emoji_res.get("pop_culture") or cached.get("pop_culture_emoji", []),
            "maker_3d_emoji": emoji_res.get("maker_3d") or cached.get("maker_3d_emoji", []),
            "memes_ffz": ffz_meme_res or cached.get("memes_ffz", []),
            "pop_culture_ffz": ffz_pop_res or cached.get("pop_culture_ffz", []),
        }
        if any(len(v) > 0 for v in merged.values()) and required_keys:
            await asyncio.to_thread(self._save_catalog_cache_sync, merged, ts)
        return merged

    async def _download_and_normalize(
        self,
        candidate: dict[str, Any],
        topic: str,
        *,
        session: Any,
        fetcher: FetcherCallable | None,
        sem: asyncio.Semaphore,
    ) -> dict[str, Any] | None:
        async with sem:
            raw = await _fetch_bytes(
                str(candidate["url"]),
                session=session,
                fetcher=fetcher,
                timeout=10.0,
            )
            if raw is None and candidate.get("fallback_url"):
                raw = await _fetch_bytes(
                    str(candidate["fallback_url"]),
                    session=session,
                    fetcher=fetcher,
                    timeout=10.0,
                )
        if not raw:
            return None

        img = await asyncio.to_thread(
            normalize_to_32x32,
            raw,
            pixel_art=bool(candidate.get("pixel_art", False)),
            reject_grayscale=bool(candidate.get("reject_grayscale", False)),
        )
        if img is None:
            return None

        return {
            "sprite_key": str(candidate["key"]),
            "topic": topic,
            "title": str(candidate["title"]),
            "source": str(candidate["source"]),
            "image": img,
        }

    async def async_refresh_db(
        self,
        *,
        session: Any = None,
        force: bool = False,
        topics: list[str] | None = None,
        fetcher: FetcherCallable | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Refresh the 24-hour sprite deck from online sources, procedural art, and fallbacks."""
        ts = time.time() if now is None else float(now)
        if not force and not self.is_db_stale(now=ts):
            return self.get_stats()

        def _read_history_and_seed() -> tuple[set[str], int]:
            with closing(self._connect()) as conn:
                meta = self._get_meta(conn)
                seed_counter = int(meta.get("seed_counter", "0")) + 1
                hist = {
                    str(r["sprite_key"])
                    for r in conn.execute("SELECT sprite_key FROM history").fetchall()
                }
                return hist, seed_counter

        recent_keys, seed_counter = await asyncio.to_thread(_read_history_and_seed)
        day_seed = int(ts // SPRITE_DB_TTL_SECONDS) + seed_counter
        cycle_id = f"c{int(ts)}_{seed_counter}"
        rng = random.Random(f"{cycle_id}:{day_seed}")

        target_topics = [
            t for t in (topics or list(SPRITE_TOPICS)) if t in TOPIC_QUOTAS
        ] or list(SPRITE_TOPICS)

        catalogs = await self._ensure_catalogs(session=session, fetcher=fetcher, ts=ts)

        def _order_candidates(raw_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
            unseen = [c for c in raw_list if c["key"] not in recent_keys]
            seen = [c for c in raw_list if c["key"] in recent_keys]
            rng.shuffle(unseen)
            rng.shuffle(seen)
            return [*unseen, *seen]

        # Build candidate pools per topic
        topic_online_candidates: dict[str, list[dict[str, Any]]] = {
            "minecraft": _order_candidates(catalogs.get("minecraft", [])),
            "mindustry": _order_candidates(catalogs.get("mindustry", [])),
            "mario": _order_candidates(catalogs.get("mario", [])),
            "3ds_gaming": _order_candidates(catalogs.get("3ds_gaming", [])),
            "cute_animals": _order_candidates(catalogs.get("cute_animals", [])),
            "memes": _order_candidates(catalogs.get("memes_ffz", [])),
            "pop_culture": _order_candidates(
                catalogs.get("pop_culture_ffz", []) + catalogs.get("pop_culture_emoji", [])
            ),
            "space": _order_candidates(catalogs.get("space", [])),
            "fun": _order_candidates(catalogs.get("fun", [])),
            "food_drinks": _order_candidates(catalogs.get("food_drinks", [])),
            "maker_3d": _order_candidates(catalogs.get("maker_3d_emoji", [])),
        }

        sem = asyncio.Semaphore(8)
        all_entries: list[dict[str, Any]] = []
        used_keys: set[str] = set()
        online_ok = 0

        async def _pull_topic_online(topic: str, quota: int) -> list[dict[str, Any]]:
            candidates = topic_online_candidates.get(topic, [])
            if not candidates or quota <= 0:
                return []
            accepted: list[dict[str, Any]] = []
            # Pull in small batches up to 3x quota so one-off aspect/alpha rejections still meet quota
            batch = candidates[: quota * 3]
            idx = 0
            while idx < len(batch) and len(accepted) < quota:
                need = quota - len(accepted)
                chunk = batch[idx : idx + max(need + 2, 4)]
                idx += len(chunk)
                fetched = await asyncio.gather(
                    *(
                        self._download_and_normalize(
                            cand,
                            topic,
                            session=session,
                            fetcher=fetcher,
                            sem=sem,
                        )
                        for cand in chunk
                    )
                )
                for item in fetched:
                    if item is not None and item["sprite_key"] not in used_keys:
                        used_keys.add(item["sprite_key"])
                        accepted.append(item)
                        if len(accepted) >= quota:
                            break
            return accepted

        # Determine how many online vs procedural sprites to gather per topic
        online_requests: list[tuple[str, int]] = []
        procedural_entries: list[dict[str, Any]] = []

        for topic in target_topics:
            quota = TOPIC_QUOTAS[topic]
            if topic == "math":
                proc = generate_procedural_sprites("math", day_seed, quota)
                for key, title, src, img in proc:
                    if key not in used_keys:
                        used_keys.add(key)
                        procedural_entries.append(
                            {"sprite_key": key, "topic": topic, "title": title, "source": src, "image": img}
                        )
            elif topic == "space":
                half_proc = max(4, quota // 2)
                proc = generate_procedural_sprites("space", day_seed, half_proc)
                for key, title, src, img in proc:
                    if key not in used_keys:
                        used_keys.add(key)
                        procedural_entries.append(
                            {"sprite_key": key, "topic": topic, "title": title, "source": src, "image": img}
                        )
                online_requests.append((topic, max(0, quota - len(proc))))
            elif topic == "retro_arcade":
                proc = generate_procedural_sprites("retro_arcade", day_seed, 4)
                for key, title, src, img in proc:
                    if key not in used_keys:
                        used_keys.add(key)
                        procedural_entries.append(
                            {"sprite_key": key, "topic": topic, "title": title, "source": src, "image": img}
                        )
            elif topic == "fantasy_rpg":
                proc = generate_procedural_sprites("fantasy_rpg", day_seed, 2)
                for key, title, src, img in proc:
                    if key not in used_keys:
                        used_keys.add(key)
                        procedural_entries.append(
                            {"sprite_key": key, "topic": topic, "title": title, "source": src, "image": img}
                        )
            elif topic == "maker_3d":
                # Keep 4 crisp curated Bambu/Orange Pi icons + up to 2 online maker icons
                online_requests.append((topic, 2))
            else:
                online_requests.append((topic, quota))

        # Run all online topic downloads concurrently under Semaphore(8)
        online_batches = await asyncio.gather(
            *(_pull_topic_online(t, q) for t, q in online_requests)
        )
        per_topic_entries: dict[str, list[dict[str, Any]]] = {t: [] for t in target_topics}
        for p_item in procedural_entries:
            per_topic_entries[p_item["topic"]].append(p_item)
        for batch in online_batches:
            for o_item in batch:
                online_ok += 1
                per_topic_entries[o_item["topic"]].append(o_item)

        # Top up any topic still under quota from the curated 16x16/32x32 built-in pack
        for topic in target_topics:
            quota = TOPIC_QUOTAS[topic]
            if len(per_topic_entries[topic]) >= quota:
                continue
            builtins = get_builtin_sprites(topic=topic, day_seed=day_seed)
            rng.shuffle(builtins)
            for key, sp_topic, title, src, img in builtins:
                if len(per_topic_entries[topic]) >= quota:
                    break
                if key not in used_keys:
                    used_keys.add(key)
                    per_topic_entries[topic].append(
                        {"sprite_key": key, "topic": sp_topic, "title": title, "source": src, "image": img}
                    )

        for topic in target_topics:
            all_entries.extend(per_topic_entries[topic])

        rng.shuffle(all_entries)
        summary = f"refreshed:{len(all_entries)}_total,{online_ok}_online"
        return await asyncio.to_thread(
            self._commit_cycle_sync,
            all_entries,
            cycle_id=cycle_id,
            refreshed_at=ts,
            is_offline_seed=False,
            seed_counter=seed_counter,
            summary=summary,
        )
