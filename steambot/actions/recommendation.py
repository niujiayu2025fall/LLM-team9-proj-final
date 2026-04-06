"""
Recommendation — semantic game recommendation action.

Phase 1: uses mock_search() backed by the local JSON cache + simple keyword scoring.
Phase 2 (M1 integration): swap mock_search() for real ChromaDB collection.query().

Interface contract with M1:
    Embedding model : all-MiniLM-L6-v2
    Collection name : "steam_games"
    Fields returned : name, price, platforms, genres, metacritic_score, steam_rating
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from actions.base import BaseAction, ActionResponse

if TYPE_CHECKING:
    from state.session_manager import Session

_CACHE_PATH = Path(__file__).parent.parent / "data" / "steam_cache.json"
_TOP_K = 5


# ---------------------------------------------------------------------------
# Mock search (Phase 1)
# Replace the body of mock_search() with real ChromaDB call in Phase 2.
# ---------------------------------------------------------------------------

def mock_search(query: str, liked_games: list, top_k: int = _TOP_K) -> list:
    """
    Stub semantic search over the local game cache.

    Scoring heuristic (no real embeddings):
        +2  per genre keyword found in query or liked_games' genres
        +1  per platform keyword found in query
        +0.01 * metacritic_score
        -0.5 per $10 of price (budget preference)

    Returns a list of game dicts sorted by score desc, length <= top_k.

    --- M1 INTEGRATION POINT ---
    When M1's ChromaDB store is ready, replace this entire function with:

        def chroma_search(query: str, liked_games: list, top_k: int = _TOP_K) -> list:
            from rag.vector_store import get_collection   # M1's module
            collection = get_collection("steam_games")
            results = collection.query(
                query_texts=[_build_query_text(query, liked_games)],
                n_results=top_k,
            )
            return results["metadatas"][0]   # list of dicts
    """
    if not _CACHE_PATH.exists():
        return []

    with open(_CACHE_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    games = data.get("games", [])

    # Build keyword set from query + liked game genres
    keywords = set(query.lower().split())
    platform_keywords = {"windows", "mac", "linux", "pc"}

    # Infer genre preferences from liked_games names (simple substring)
    liked_lower = [g.lower() for g in liked_games]

    scored = []
    for game in games:
        score = 0.0
        game_genres = [g.lower() for g in game.get("genres", [])]
        game_platforms = game.get("platforms", {})
        name_lower = game.get("name", "").lower()

        # Genre match
        for genre in game_genres:
            for kw in keywords:
                if kw in genre or genre in kw:
                    score += 2.0
            # Boost if the liked games mention this genre
            for liked in liked_lower:
                if any(liked in g or g in liked for g in game_genres):
                    score += 1.0
                    break

        # Platform match
        for pkw in platform_keywords:
            if pkw in keywords and game_platforms.get(pkw, False):
                score += 1.0

        # Quality bonus
        score += game.get("metacritic_score", 70) * 0.01
        score += game.get("steam_rating", 70) * 0.005

        # Price penalty (prefer cheaper / free)
        price = game.get("price", 0)
        score -= (price / 10) * 0.5

        # Skip exact matches with liked games (user already has them)
        if any(liked in name_lower or name_lower in liked for liked in liked_lower):
            continue

        scored.append((score, game))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [g for _, g in scored[:top_k]]


# ---------------------------------------------------------------------------
# Action handler
# ---------------------------------------------------------------------------

class Recommendation(BaseAction):
    """Single-turn: recommend games based on liked games + freeform query."""

    def execute(self, params: dict, session: "Session") -> ActionResponse:
        query: str = params.get("query", params.get("user_input", ""))
        liked_games: list = params.get("liked_games", [])

        if not query and not liked_games:
            return ActionResponse(
                success=False,
                message=(
                    "I'd love to recommend some games! "
                    "Could you tell me what kinds of games you enjoy, "
                    "or name a game you like?"
                ),
                needs_more_input=True,
                next_prompt="What genres or games do you enjoy?",
            )

        results = mock_search(query=query, liked_games=liked_games, top_k=_TOP_K)

        if not results:
            return ActionResponse(
                success=False,
                message=(
                    "I couldn't find matching games in my current database. "
                    "Try describing different genres or game styles."
                ),
                data={"query": query, "liked_games": liked_games},
            )

        message = _format_recommendations(results, query, liked_games)
        return ActionResponse(
            success=True,
            message=message,
            data={
                "recommendations": results,
                "query": query,
                "liked_games": liked_games,
            },
        )


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _format_recommendations(games: list, query: str, liked_games: list) -> str:
    intro_parts = []
    if liked_games:
        intro_parts.append(f"you like {', '.join(liked_games)}")
    if query:
        intro_parts.append(f'your interest in "{query}"')
    intro = f"Based on {' and '.join(intro_parts)}" if intro_parts else "Here are some recommendations"

    lines = [f"{intro}, here are my top picks:\n"]
    for i, game in enumerate(games, 1):
        name = game.get("name", "Unknown")
        price = game.get("price", 0)
        discount = game.get("discount_percent", 0)
        score = game.get("metacritic_score", "N/A")
        genres = ", ".join(game.get("genres", []))

        if game.get("is_free"):
            price_str = "Free to Play"
        elif discount > 0:
            orig = game.get("original_price", price)
            price_str = f"${price:.2f} (was ${orig:.2f}, -{discount}% off)"
        else:
            price_str = f"${price:.2f}"

        platforms = [p for p, avail in game.get("platforms", {}).items() if avail]
        platform_str = ", ".join(p.capitalize() for p in platforms)

        lines.append(
            f"{i}. **{name}**\n"
            f"   Genre: {genres}\n"
            f"   Price: {price_str}\n"
            f"   Platforms: {platform_str}\n"
            f"   Metacritic: {score}\n"
        )

    return "\n".join(lines)
