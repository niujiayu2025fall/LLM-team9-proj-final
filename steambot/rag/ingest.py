from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from rag.vector_store import (
    load_vector_store_config,
    reset_collection,
    get_collection,
    reset_vector_store_caches,
)

DEFAULT_POLICY_URLS = [
    # ---------- Refunds & Purchases ----------
    "https://store.steampowered.com/steam_refunds/",
    "https://help.steampowered.com/en/faqs/view/5FDE-BA65-ACCE-A411",  # Refund – general
    "https://help.steampowered.com/en/faqs/view/6595-2566-DB5C-A4E7",  # Refund – in-game purchases
    "https://help.steampowered.com/en/faqs/view/70E7-A494-1B3B-45C4",  # Refund – hardware
    "https://help.steampowered.com/en/faqs/view/06B0-26E6-2CF8-254C",  # Payment methods
    "https://help.steampowered.com/en/faqs/view/136D-0D2C-A5D7-E58D",  # Pending charges
    "https://help.steampowered.com/en/faqs/view/6891-E071-C9D9-0134",  # Purchase issues
    "https://help.steampowered.com/en/wizard/HelpWithPurchase",
    # ---------- Account ----------
    "https://help.steampowered.com/en/faqs/view/7EFD-3CAE-64D3-1C31",  # Steam Guard
    "https://help.steampowered.com/en/faqs/view/6D9D-9844-A6EF-6A95",  # Recover account
    "https://help.steampowered.com/en/faqs/view/1D5F-2B72-D476-22A1",  # Change email
    "https://help.steampowered.com/en/faqs/view/7EEF-3081-CF8C-6D17",  # Change password
    "https://help.steampowered.com/en/faqs/view/0EE6-E9CA-CDA7-55D2",  # Change account name
    "https://help.steampowered.com/en/faqs/view/48FF-8B5C-9741-5C97",  # Two-factor auth
    "https://help.steampowered.com/en/faqs/view/71D2-94AE-33FB-6659",  # Account security
    "https://help.steampowered.com/en/faqs/view/5816-F985-A5B4-E41E",  # Locked account
    "https://help.steampowered.com/en/faqs/view/2F07-A543-F48C-CEF5",  # Account disabled
    # ---------- Bans & Restrictions ----------
    "https://help.steampowered.com/en/faqs/view/647C-A4D2-E702-8C0E",  # VAC bans
    "https://help.steampowered.com/en/faqs/view/4F2E-AA61-8B5F-4A8B",  # Game bans
    "https://help.steampowered.com/en/faqs/view/C6DE-CA9E-A3A8-AACA",  # Trade bans
    "https://help.steampowered.com/en/faqs/view/0EFB-E82B-74EB-8F28",  # Community bans
    # ---------- Wallet & Gifting ----------
    "https://help.steampowered.com/en/faqs/view/01A4-D768-1B7C-931B",  # Steam Wallet
    "https://help.steampowered.com/en/faqs/view/4A6F-34C2-1C51-50B6",  # Add funds
    "https://help.steampowered.com/en/faqs/view/4B07-58FE-CB92-3D8E",  # Gifting
    "https://help.steampowered.com/en/faqs/view/1B25-F924-EFD8-E4B3",  # Gift restrictions
    # ---------- Family Sharing & Parental Controls ----------
    "https://help.steampowered.com/en/faqs/view/CB89-B135-449B-E9F0",  # Family Sharing
    "https://help.steampowered.com/en/faqs/view/B679-7587-49F2-E49B",  # Parental controls
    # ---------- Steam Client ----------
    "https://help.steampowered.com/en/faqs/view/3E62-7B26-A7B5-43C8",  # Download speeds
    "https://help.steampowered.com/en/faqs/view/4025-4B0A-BBBB-0C21",  # Connection issues
    "https://help.steampowered.com/en/faqs/view/7A05-10DB-BA5A-4A35",  # Game crashes
    "https://help.steampowered.com/en/faqs/view/4D49-33E8-1DC4-0F3C",  # Verify game files
    "https://help.steampowered.com/en/faqs/view/46AA-F46F-BBCA-A4AC",  # Steam overlay
    "https://help.steampowered.com/en/faqs/view/68D2-35AB-09A9-7678",  # Big Picture mode
    "https://help.steampowered.com/en/faqs/view/10C0-4D8C-5E9A-2EBF",  # Offline mode
    # ---------- Trading Cards & Inventory ----------
    "https://help.steampowered.com/en/faqs/view/49A3-7710-A1B5-4D78",  # Trading cards
    "https://help.steampowered.com/en/faqs/view/A872-A291-0316-9026",  # Trading / trade holds
    "https://help.steampowered.com/en/faqs/view/1B6A-5B73-B941-0850",  # Inventory / item issues
    # ---------- Privacy & Legal ----------
    "https://store.steampowered.com/privacy_agreement/",
    "https://store.steampowered.com/subscriber_agreement/",
    "https://store.steampowered.com/legal/",
    # ---------- Developer / Steamworks ----------
    "https://partner.steamgames.com/doc/gettingstarted",
    "https://partner.steamgames.com/doc/store/retail_activation",
    "https://partner.steamgames.com/doc/finance/taxfaq",
    # ---------- Reviews & Community ----------
    "https://help.steampowered.com/en/faqs/view/57B3-D1AB-B3A3-C7CD",  # Reviews
    "https://help.steampowered.com/en/faqs/view/2571-71C2-3BB3-AF31",  # Discussions
    "https://help.steampowered.com/en/faqs/view/CF15-52AE-E7AB-6C68",  # Profile
    "https://help.steampowered.com/en/faqs/view/45A4-EB59-6F60-A79F",  # Screenshots
    # ---------- Steam Deck & Hardware ----------
    "https://www.steamdeck.com/en/tech/deck",
    "https://help.steampowered.com/en/faqs/view/4E41-2352-C79C-1D35",  # Steam Deck FAQ
    "https://store.steampowered.com/steam_hardware_refunds",
]

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class ChunkRecord:
    id: str
    document: str
    metadata: dict[str, Any]


class _VisibleTextExtractor(HTMLParser):
    _SKIP_TAGS = {"script", "style", "noscript", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in self._SKIP_TAGS:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data.strip():
            self._parts.append(data.strip())

    def text(self) -> str:
        joined = "\n".join(self._parts)
        joined = re.sub(r"\n{3,}", "\n\n", joined)
        joined = re.sub(r"[ \t]+", " ", joined)
        return joined.strip()


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return slug or "doc"


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "1", "yes", "y", "t"}


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(str(value).strip()))
    except Exception:
        return default


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        text = str(value).strip().replace(",", "")
        text = text.replace("$", "")
        if text.lower() in {"", "nan", "none", "null"}:
            return default
        return float(text)
    except Exception:
        return default


def build_chunk_id(doc_id: str, chunk_index: int) -> str:
    if chunk_index < 1:
        raise ValueError("chunk_index must be >= 1")
    return f"{doc_id}#c{chunk_index:02d}"


def chunk_text(text: str, chunk_size: int = 900, chunk_overlap: int = 150) -> list[str]:
    cleaned = re.sub(r"\r\n?", "\n", text).strip()
    if not cleaned:
        return []

    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be smaller than chunk_size")

    chunks: list[str] = []
    start = 0
    end_of_text = len(cleaned)

    while start < end_of_text:
        end = min(start + chunk_size, end_of_text)
        split = end

        if end < end_of_text:
            back_window = cleaned[start + (chunk_size // 2): end]
            for pattern in ("\n\n", "\n", ". ", " "):
                idx = back_window.rfind(pattern)
                if idx != -1:
                    split = start + (chunk_size // 2) + idx + len(pattern)
                    break

        if split <= start:
            split = min(start + chunk_size, end_of_text)

        chunk = cleaned[start:split].strip()
        if chunk:
            chunks.append(chunk)

        if split >= end_of_text:
            break
        start = max(0, split - chunk_overlap)

    return chunks


def normalize_policy_doc(
    doc_id: str,
    source: str,
    text: str,
    title: str | None = None,
    chunk_size: int = 900,
    chunk_overlap: int = 150,
) -> list[ChunkRecord]:
    chunks = chunk_text(text, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    total = len(chunks)
    records: list[ChunkRecord] = []
    for i, chunk in enumerate(chunks, start=1):
        chunk_id = build_chunk_id(doc_id, i)
        records.append(
            ChunkRecord(
                id=chunk_id,
                document=chunk,
                metadata={
                    "doc_type": "policy",
                    "doc_id": doc_id,
                    "chunk_id": chunk_id,
                    "chunk_index": i,
                    "total_chunks": total,
                    "source": source,
                    "title": title or doc_id,
                },
            )
        )
    return records


def _normalize_column_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


def _build_game_search_text(row: dict[str, Any]) -> str:
    parts = [
        f"Game: {row.get('name', '')}",
        f"Description: {str(row.get('about_the_game', ''))[:500]}",
        f"Genres: {row.get('genres', '')}",
        f"Tags: {row.get('tags', '')}",
        f"Categories: {row.get('categories', '')}",
    ]
    return " | ".join(p for p in parts if p.split(": ", 1)[-1].strip())


def normalize_game_row(row: dict[str, Any], row_index: int = 0) -> ChunkRecord | None:
    name = str(row.get("name", "")).strip()
    if not name:
        return None

    appid_raw = str(row.get("appid", "")).strip()
    appid = appid_raw if appid_raw.isdigit() else ""
    record_id = f"game_{appid}" if appid else f"game_row_{row_index}"

    doc_text = _build_game_search_text(row).strip()
    if not doc_text:
        return None

    price = _to_float(row.get("price", 0.0), default=0.0)
    windows = _to_bool(row.get("windows", False))
    mac = _to_bool(row.get("mac", False))
    linux = _to_bool(row.get("linux", False))

    platforms = [p for p, ok in (("windows", windows), ("mac", mac), ("linux", linux)) if ok]

    metadata = {
        "doc_type": "game",
        "doc_id": record_id,
        "chunk_id": record_id,
        "appid": appid or str(row_index),
        "name": name,
        "price": price,
        "original_price": price,
        "discount_percent": _to_float(row.get("discount_percent", 0.0), default=0.0),
        "currency": str(row.get("currency", "USD")).strip() or "USD",
        "is_free": bool(price <= 0.0),
        "windows": windows,
        "mac": mac,
        "linux": linux,
        "platforms": ",".join(platforms),
        "genres": str(row.get("genres", "")).strip(),
        "categories": str(row.get("categories", "")).strip(),
        "tags": str(row.get("tags", "")).strip(),
        "metacritic_score": _to_float(row.get("metacritic_score", 0.0), default=0.0),
        "steam_rating": _to_float(row.get("user_score", 0.0), default=0.0),
        "positive": _to_int(row.get("positive", 0), default=0),
        "negative": _to_int(row.get("negative", 0), default=0),
        "languages": str(row.get("supported_languages", "")).strip(),
        "release_date": str(row.get("release_date", "")).strip(),
        "source": "steam_games_dataset",
    }
    return ChunkRecord(id=record_id, document=doc_text, metadata=metadata)


def upsert_records(collection, records: list[ChunkRecord], batch_size: int = 200) -> int:
    if not records:
        return 0
    total = 0
    for i in range(0, len(records), batch_size):
        batch = records[i:i + batch_size]
        collection.upsert(
            ids=[r.id for r in batch],
            documents=[r.document for r in batch],
            metadatas=[r.metadata for r in batch],
        )
        total += len(batch)
    return total


def _doc_id_from_url(url: str) -> str:
    parsed = urlparse(url)
    tail = Path(parsed.path.rstrip("/")).name or "index"
    suffix = hashlib.sha1(url.encode("utf-8")).hexdigest()[:6]
    return f"{_slugify(tail)}_{suffix}"


def _extract_visible_text(html: str) -> str:
    extractor = _VisibleTextExtractor()
    extractor.feed(html)
    return extractor.text()


def _scrape_url(url: str) -> str:
    response = requests.get(url, timeout=20, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    return _extract_visible_text(response.text)


def _load_policy_docs_from_dir(policy_dir: Path) -> list[dict[str, str]]:
    docs: list[dict[str, str]] = []
    for path in sorted(policy_dir.glob("*.txt")):
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            continue
        doc_id = _slugify(path.stem)
        docs.append(
            {
                "doc_id": doc_id,
                "source": str(path),
                "title": path.stem,
                "text": text,
            }
        )
    return docs


def _scrape_policy_docs(policy_dir: Path, urls: list[str]) -> list[dict[str, str]]:
    policy_dir.mkdir(parents=True, exist_ok=True)
    docs: list[dict[str, str]] = []
    for url in urls:
        doc_id = _doc_id_from_url(url)
        target = policy_dir / f"{doc_id}.txt"
        if target.exists():
            text = target.read_text(encoding="utf-8").strip()
        else:
            text = _scrape_url(url)
            target.write_text(text, encoding="utf-8")
        if not text:
            continue
        docs.append(
            {
                "doc_id": doc_id,
                "source": url,
                "title": doc_id,
                "text": text,
            }
        )
    return docs


def _load_mock_policy_records(mock_path: Path) -> list[ChunkRecord]:
    if not mock_path.exists():
        return []
    payload = json.loads(mock_path.read_text(encoding="utf-8"))
    records: list[ChunkRecord] = []
    for row in payload.get("chunks", []):
        chunk_id = row.get("chunk_id")
        if not chunk_id:
            continue
        records.append(
            ChunkRecord(
                id=chunk_id,
                document=row.get("text", ""),
                metadata={
                    "doc_type": "policy",
                    "doc_id": row.get("doc_id", "unknown"),
                    "chunk_id": chunk_id,
                    "chunk_index": _to_int(str(chunk_id).split("#c")[-1], default=1),
                    "total_chunks": _to_int(row.get("total_chunks", 0), default=0),
                    "source": row.get("source", "steam_help_center"),
                    "title": row.get("title", row.get("doc_id", "unknown")),
                },
            )
        )
    return records


def ingest_policy_docs(
    policy_dir: Path,
    chunk_size: int = 900,
    chunk_overlap: int = 150,
    scrape_if_empty: bool = False,
    fallback_mock_path: Path | None = None,
) -> tuple[list[ChunkRecord], str]:
    docs = _load_policy_docs_from_dir(policy_dir)
    source = "policy_dir"

    if not docs and scrape_if_empty:
        docs = _scrape_policy_docs(policy_dir, DEFAULT_POLICY_URLS)
        source = "scraped"

    records: list[ChunkRecord] = []
    for doc in docs:
        records.extend(
            normalize_policy_doc(
                doc_id=doc["doc_id"],
                source=doc["source"],
                title=doc["title"],
                text=doc["text"],
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
            )
        )

    if records:
        return records, source

    if fallback_mock_path:
        mock_records = _load_mock_policy_records(fallback_mock_path)
        if mock_records:
            return mock_records, "mock_kb_fallback"
    return [], "empty"


def _iter_csv_rows(csv_path: Path):
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            normalized = {_normalize_column_name(k): v for k, v in row.items()}
            yield normalized


def _load_games_cache(cache_path: Path) -> list[dict[str, Any]]:
    if not cache_path.exists():
        return []
    data = json.loads(cache_path.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    for game in data.get("games", []):
        rows.append(
            {
                "appid": game.get("appid", ""),
                "name": game.get("name", ""),
                "about_the_game": game.get("description", ""),
                "price": game.get("price", 0),
                "windows": game.get("platforms", {}).get("windows", False),
                "mac": game.get("platforms", {}).get("mac", False),
                "linux": game.get("platforms", {}).get("linux", False),
                "genres": ",".join(game.get("genres", [])),
                "categories": ",".join(game.get("categories", [])) if isinstance(game.get("categories"), list) else "",
                "tags": ",".join(game.get("tags", [])) if isinstance(game.get("tags"), list) else "",
                "metacritic_score": game.get("metacritic_score", 0),
                "user_score": game.get("steam_rating", 0),
                "positive": game.get("positive", 0),
                "negative": game.get("negative", 0),
                "supported_languages": game.get("languages", ""),
                "release_date": game.get("release_date", ""),
                "discount_percent": game.get("discount_percent", 0),
                "currency": game.get("currency", "USD"),
            }
        )
    return rows


def ingest_games_dataset(
    games_csv_path: Path,
    fallback_cache_path: Path | None = None,
    max_games: int | None = None,
) -> tuple[list[ChunkRecord], str]:
    records: list[ChunkRecord] = []
    seen_ids: set[str] = set()

    def _append_row(row: dict[str, Any], row_index: int) -> None:
        record = normalize_game_row(row, row_index=row_index)
        if not record or record.id in seen_ids:
            return
        seen_ids.add(record.id)
        records.append(record)

    source = "games_csv"
    if games_csv_path.exists():
        for i, row in enumerate(_iter_csv_rows(games_csv_path), start=1):
            _append_row(row, i)
            if max_games and len(records) >= max_games:
                break
        return records, source

    if fallback_cache_path:
        for i, row in enumerate(_load_games_cache(fallback_cache_path), start=1):
            _append_row(row, i)
            if max_games and len(records) >= max_games:
                break
        if records:
            return records, "steam_cache_fallback"
    return [], "empty"


def run_ingestion(
    reset: bool = False,
    dry_run: bool = False,
    scrape_policies: bool = False,
    max_games: int | None = None,
) -> dict[str, Any]:
    cfg = load_vector_store_config()
    steambot_root = Path(__file__).resolve().parents[1]
    data_dir = steambot_root / "data"
    policy_dir = data_dir / "policy_raw"
    games_csv_path = Path(os.getenv("STEAM_GAMES_CSV_PATH", data_dir / "steam_games.csv"))
    mock_policy_path = data_dir / "mock_kb.json"
    fallback_cache_path = data_dir / "steam_cache.json"

    if not games_csv_path.is_absolute():
        games_csv_path = (steambot_root / games_csv_path).resolve()

    policy_records, policy_source = ingest_policy_docs(
        policy_dir=policy_dir,
        scrape_if_empty=scrape_policies,
        fallback_mock_path=mock_policy_path,
    )
    game_records, game_source = ingest_games_dataset(
        games_csv_path=games_csv_path,
        fallback_cache_path=fallback_cache_path,
        max_games=max_games,
    )

    if reset and not dry_run:
        reset_vector_store_caches()
        reset_collection(cfg.policy_collection)
        reset_collection(cfg.games_collection)

    upserted_policies = 0
    upserted_games = 0
    if not dry_run:
        policy_collection = get_collection(cfg.policy_collection, create_if_missing=True)
        games_collection = get_collection(cfg.games_collection, create_if_missing=True)
        upserted_policies = upsert_records(policy_collection, policy_records, batch_size=200)
        upserted_games = upsert_records(games_collection, game_records, batch_size=500)

    stats = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "reset": reset,
        "chroma_db_path": str(cfg.db_path),
        "policy_collection": cfg.policy_collection,
        "games_collection": cfg.games_collection,
        "embedding_model": cfg.embedding_model,
        "policy_source": policy_source,
        "games_source": game_source,
        "policy_records_prepared": len(policy_records),
        "game_records_prepared": len(game_records),
        "policy_records_upserted": upserted_policies,
        "game_records_upserted": upserted_games,
    }

    data_dir.mkdir(parents=True, exist_ok=True)
    stats_path = data_dir / "ingestion_stats.json"
    stats_path.write_text(json.dumps(stats, ensure_ascii=True, indent=2), encoding="utf-8")
    stats["stats_path"] = str(stats_path)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="M1 ingestion: ChromaDB setup + data ingestion")
    parser.add_argument("--reset", action="store_true", help="Delete and recreate collections before ingest")
    parser.add_argument("--dry-run", action="store_true", help="Prepare records but do not write to ChromaDB")
    parser.add_argument(
        "--scrape-policies",
        action="store_true",
        help="Scrape default Steam help URLs when policy_raw directory is empty",
    )
    parser.add_argument("--max-games", type=int, default=None, help="Optional cap for games ingested")
    args = parser.parse_args()

    stats = run_ingestion(
        reset=args.reset,
        dry_run=args.dry_run,
        scrape_policies=args.scrape_policies,
        max_games=args.max_games,
    )
    print(json.dumps(stats, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
