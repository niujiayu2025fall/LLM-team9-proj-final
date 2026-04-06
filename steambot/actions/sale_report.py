"""
SaleReport — single-turn action.

Accepts a list of game names, looks them up in:
  1. data/steam_cache.json  (always available, demo-safe)
  2. Real Steam Storefront API  (optional, rate-limited ~200 req/5 min)

Returns a formatted discount table.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from actions.base import BaseAction, ActionResponse

if TYPE_CHECKING:
    from state.session_manager import Session

# Path to cached responses (relative to project root or absolute)
_CACHE_PATH = Path(__file__).parent.parent / "data" / "steam_cache.json"

# Steam Storefront API (unofficial, no key needed)
_STEAM_API_URL = "https://store.steampowered.com/api/appdetails"
_STEAM_SEARCH_URL = "https://store.steampowered.com/api/storesearch"

# Rate limiting: ~200 req / 5 min
_REQUEST_DELAY = 1.5  # seconds between API calls


def _load_cache() -> dict:
    """Return name->entry mapping from the local JSON cache."""
    if not _CACHE_PATH.exists():
        return {}
    with open(_CACHE_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return {g["name"].lower(): g for g in data.get("games", [])}


def _lookup_in_cache(name: str, cache: dict) -> Optional[dict]:
    """Case-insensitive prefix/substring match against cache keys."""
    name_lower = name.lower()
    # Exact match first
    if name_lower in cache:
        return cache[name_lower]
    # Substring match
    for key, entry in cache.items():
        if name_lower in key or key in name_lower:
            return entry
    return None


def _fetch_from_steam_api(appid: int) -> Optional[dict]:
    """
    Hit the real Steam Storefront API for a single appid.
    Falls back gracefully on any error.
    """
    try:
        import urllib.request
        url = f"{_STEAM_API_URL}?appids={appid}&cc=us&l=en"
        with urllib.request.urlopen(url, timeout=5) as resp:
            raw = json.loads(resp.read().decode())
        entry = raw.get(str(appid), {})
        if not entry.get("success"):
            return None
        d = entry["data"]
        price_data = d.get("price_overview", {})
        return {
            "appid": appid,
            "name": d.get("name", ""),
            "price": price_data.get("final", 0) / 100,
            "original_price": price_data.get("initial", 0) / 100,
            "discount_percent": price_data.get("discount_percent", 0),
            "currency": price_data.get("currency", "USD"),
            "is_free": d.get("is_free", False),
        }
    except Exception:
        return None


class SaleReport(BaseAction):
    """Single-turn: return discount info for requested game names."""

    def execute(self, params: dict, session: "Session") -> ActionResponse:
        game_names: list = params.get("game_names", [])
        if not game_names:
            # Try to extract from free-text user_input
            raw = params.get("user_input", "")
            game_names = [n.strip() for n in raw.split(",") if n.strip()]

        if not game_names:
            return ActionResponse(
                success=False,
                message="Please provide at least one game name to check for sales.",
                needs_more_input=True,
                next_prompt="Which game(s) would you like to check for discounts? (separate with commas)",
            )

        cache = _load_cache()
        results = []
        not_found = []

        for name in game_names:
            entry = _lookup_in_cache(name, cache)
            if entry:
                results.append(entry)
            else:
                not_found.append(name)

        # Optionally try live API for not-found titles (skip if USE_STEAM_API env not set)
        if not_found and os.getenv("USE_STEAM_API", "").lower() == "true":
            for name in list(not_found):
                live = self._try_live_lookup(name)
                if live:
                    results.append(live)
                    not_found.remove(name)
                time.sleep(_REQUEST_DELAY)

        if not results:
            return ActionResponse(
                success=False,
                message=(
                    f"I couldn't find sale information for: {', '.join(not_found)}. "
                    "Try checking the Steam store directly."
                ),
                data={"not_found": not_found},
            )

        table = _format_table(results)
        warnings = ""
        if not_found:
            warnings = f"\n\n*Not found in cache: {', '.join(not_found)}.*"

        return ActionResponse(
            success=True,
            message=table + warnings,
            data={
                "results": results,
                "not_found": not_found,
            },
        )

    def _try_live_lookup(self, name: str) -> Optional[dict]:
        """Best-effort: search Steam for the name, then fetch appdetails."""
        try:
            import urllib.request
            import urllib.parse
            q = urllib.parse.quote(name)
            url = f"{_STEAM_SEARCH_URL}/?term={q}&l=en&cc=US"
            with urllib.request.urlopen(url, timeout=5) as resp:
                data = json.loads(resp.read().decode())
            items = data.get("items", [])
            if not items:
                return None
            appid = items[0].get("id")
            if not appid:
                return None
            return _fetch_from_steam_api(int(appid))
        except Exception:
            return None


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _format_table(entries: list) -> str:
    if not entries:
        return "No sale data available."

    lines = ["Here are the current sale prices:\n"]
    lines.append(f"{'Game':<35} {'Price':>8} {'Original':>10} {'Discount':>10}")
    lines.append("-" * 67)

    for e in entries:
        if e.get("is_free"):
            price_str = "Free"
            orig_str = "Free"
            disc_str = "—"
        else:
            disc = e.get("discount_percent", 0)
            price = e.get("price", 0)
            orig = e.get("original_price", price)
            price_str = f"${price:.2f}"
            orig_str = f"${orig:.2f}"
            disc_str = f"-{disc}%" if disc > 0 else "No sale"

        lines.append(f"{e.get('name','?'):<35} {price_str:>8} {orig_str:>10} {disc_str:>10}")

    on_sale = [e for e in entries if e.get("discount_percent", 0) > 0 and not e.get("is_free")]
    if on_sale:
        lines.append(f"\n{len(on_sale)} of {len(entries)} games are currently on sale.")
    else:
        lines.append("\nNone of these games are currently on sale.")

    return "\n".join(lines)
