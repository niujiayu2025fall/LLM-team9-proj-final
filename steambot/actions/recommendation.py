"""
Recommendation — semantic game recommendation action.

Phase 2: uses ChromaDB semantic search (all-MiniLM-L6-v2 embeddings) for
         candidate retrieval, then uses the LLM to generate a personalised
         recommendation narrative with reasons for each pick.

Fallback chain:
    1. ChromaDB semantic search  (real embeddings — best quality)
    2. mock_search()             (keyword scoring — no ChromaDB required)

Interface contract with M1:
    Embedding model : all-MiniLM-L6-v2
    Collection name : "steam_games"
    Fields returned : name, price, platforms, genres, metacritic_score, steam_rating
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from actions.base import BaseAction, ActionResponse

if TYPE_CHECKING:
    from state.session_manager import Session

_CACHE_PATH = Path(__file__).parent.parent / "data" / "steam_cache.json"
_TOP_K = 5

# How many candidates to fetch from ChromaDB before LLM re-ranks / narrates
_CHROMA_FETCH_K = 10


# ---------------------------------------------------------------------------
# Query builder — combine liked games + freeform query into a rich search string
# ---------------------------------------------------------------------------

def _build_query_text(query: str, liked_games: list) -> str:
    """
    Construct a rich semantic query string so the embedding model has
    more context to work with than just the raw user message.

    Example output:
        "games similar to Dark Souls Elden Ring, challenging action RPG
         with deep lore, difficult combat, atmospheric world"
    """
    parts = []
    if liked_games:
        parts.append(f"games similar to {', '.join(liked_games)}")
    if query:
        parts.append(query)
    # Add genre inference keywords from liked game names
    genre_hints = _infer_genre_hints(liked_games, query)
    if genre_hints:
        parts.append(genre_hints)
    return ", ".join(parts) if parts else "popular highly rated games"


def _infer_genre_hints(liked_games: list, query: str) -> str:
    """
    Map well-known game titles and query keywords to genre/style descriptors
    so the embedding search gets more signal.
    """
    combined = " ".join(liked_games + [query]).lower()
    hints = []

    genre_map = {
        "souls dark elden bloodborne sekiro nioh": "challenging action RPG difficult combat stamina",
        "minecraft terraria": "sandbox building survival crafting",
        "fortnite apex valorant overwatch": "battle royale competitive shooter multiplayer",
        "witcher skyrim dragon age": "open world RPG story rich narrative",
        "civilization total war": "strategy turn-based empire building",
        "dota league counter-strike cs2": "competitive multiplayer esports",
        "stardew harvest moon": "farming simulation relaxing cozy",
        "hollow knight celeste dead cells": "platformer indie action precision",
        "portal puzzle": "puzzle logic brain teaser",
        "gta red dead": "open world sandbox crime action adventure",
        "horror amnesia resident": "horror survival scary atmospheric",
        "racing dirt formula": "racing driving simulation",
    }

    for keywords, hint in genre_map.items():
        if any(kw in combined for kw in keywords.split()):
            hints.append(hint)

    return " ".join(hints[:2])  # max 2 hint groups


# ---------------------------------------------------------------------------
# ChromaDB semantic search (Phase 2 — primary search method)
# ---------------------------------------------------------------------------

def chroma_search(query: str, liked_games: list, top_k: int = _TOP_K) -> list:
    """
    Semantic search over the steam_games ChromaDB collection.
    Returns a list of metadata dicts, one per game.
    Falls back to empty list on any error so mock_search() can take over.
    """
    try:
        from rag.vector_store import get_collection
        collection = get_collection("steam_games")
        if collection.count() == 0:
            return []

        rich_query = _build_query_text(query, liked_games)

        # Fetch more candidates than needed so we can filter liked games
        results = collection.query(
            query_texts=[rich_query],
            n_results=min(_CHROMA_FETCH_K, collection.count()),
        )

        metadatas = results.get("metadatas", [[]])[0]
        documents = results.get("documents", [[]])[0]
        distances = results.get("distances", [[]])[0]

        # Merge document text back into metadata for LLM context
        liked_lower = [g.lower() for g in liked_games]
        filtered = []
        for meta, doc, dist in zip(metadatas, documents, distances):
            name_lower = meta.get("name", "").lower()
            # Exclude games the user already likes
            if any(liked in name_lower or name_lower in liked for liked in liked_lower):
                continue
            meta = dict(meta)
            meta["_doc_text"] = doc
            meta["_similarity"] = round(1.0 - float(dist), 4)
            # Normalise field types from ChromaDB (stored as strings/floats)
            meta["genres"] = [g.strip() for g in str(meta.get("genres", "")).split(",") if g.strip()]
            meta["platforms"] = {
                "windows": bool(meta.get("windows", False)),
                "mac": bool(meta.get("mac", False)),
                "linux": bool(meta.get("linux", False)),
            }
            meta["is_free"] = bool(meta.get("is_free", False))
            meta["price"] = float(meta.get("price", 0))
            meta["original_price"] = float(meta.get("original_price", meta["price"]))
            meta["discount_percent"] = float(meta.get("discount_percent", 0))
            meta["metacritic_score"] = float(meta.get("metacritic_score", 70))
            meta["steam_rating"] = float(meta.get("steam_rating", 70))
            filtered.append(meta)
            if len(filtered) >= top_k:
                break

        return filtered

    except Exception:
        return []


# ---------------------------------------------------------------------------
# Mock search (Phase 1 fallback — keyword scoring, no embeddings required)
# ---------------------------------------------------------------------------

def mock_search(query: str, liked_games: list, top_k: int = _TOP_K) -> list:
    """
    Keyword-scored fallback search over the local JSON cache.
    Used when ChromaDB is unavailable.
    """
    if not _CACHE_PATH.exists():
        return []

    with open(_CACHE_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    games = data.get("games", [])

    keywords = set(query.lower().split())
    platform_keywords = {"windows", "mac", "linux", "pc"}
    liked_lower = [g.lower() for g in liked_games]

    # Look up the actual genres of liked games from the cache
    liked_genres: set = set()
    for liked in liked_lower:
        for g in games:
            name = g.get("name", "").lower()
            if name == liked or liked in name:
                for genre in g.get("genres", []):
                    liked_genres.add(genre.lower())
                break

    scored = []
    for game in games:
        score = 0.0
        game_genres = [g.lower() for g in game.get("genres", [])]
        game_platforms = game.get("platforms", {})
        name_lower = game.get("name", "").lower()

        # Genre match against query keywords
        for genre in game_genres:
            for kw in keywords:
                if kw in genre or genre in kw:
                    score += 2.0

        # Genre match against liked games' genres (strong boost)
        for genre in game_genres:
            if genre in liked_genres:
                score += 3.0

        for pkw in platform_keywords:
            if pkw in keywords and game_platforms.get(pkw, False):
                score += 1.0

        # Smaller quality weight so genre matching dominates
        score += game.get("metacritic_score", 70) * 0.005
        score += game.get("steam_rating", 70) * 0.002
        price = game.get("price", 0)
        score -= (price / 10) * 0.5

        if any(liked in name_lower or name_lower in liked for liked in liked_lower):
            continue

        scored.append((score, game))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[:top_k]
    if not top:
        return []
    max_score = top[0][0] if top[0][0] > 0 else 1.0
    results = []
    for raw_score, g in top:
        g = dict(g)
        g["_similarity"] = round(max(0.0, min(1.0, raw_score / max_score)), 4)
        results.append(g)
    return results


# ---------------------------------------------------------------------------
# LLM narrative generation
# ---------------------------------------------------------------------------

_REC_PROMPT = """You are a knowledgeable Steam game recommender. A user wants game recommendations.

User's liked games: {liked_games}
User's request: {query}

Here are {n} candidate games retrieved from the Steam database:

{candidates}

Write a personalised recommendation response. For each game:
- Explain in 1-2 sentences WHY it matches what the user wants (connect it to their liked games or request)
- Keep it conversational and enthusiastic
- Mention the most relevant genre/gameplay element

Format: numbered list, game name in bold, then your reasoning on the next line.
Be concise — max 2 sentences per game. Do not repeat the price or platform info (shown separately).
"""


def _generate_llm_narrative(
    games: list,
    query: str,
    liked_games: list,
    llm_client,
) -> Optional[str]:
    """
    Ask the LLM to write personalised reasons for each recommended game.
    Returns the narrative string, or None if LLM is unavailable.
    """
    if llm_client is None:
        return None

    try:
        candidate_lines = []
        for i, g in enumerate(games, 1):
            name = g.get("name", "?")
            genres = ", ".join(g.get("genres", [])) if isinstance(g.get("genres"), list) else g.get("genres", "")
            tags = g.get("tags", "") or g.get("_doc_text", "")[:120]
            score = g.get("metacritic_score", "N/A")
            candidate_lines.append(
                f"{i}. {name} | Genres: {genres} | Metacritic: {score} | {tags}"
            )

        prompt = _REC_PROMPT.format(
            liked_games=", ".join(liked_games) if liked_games else "none specified",
            query=query or "general recommendations",
            n=len(games),
            candidates="\n".join(candidate_lines),
        )
        raw = llm_client.chat(prompt)
        return raw.strip() if raw else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Action handler
# ---------------------------------------------------------------------------

class Recommendation(BaseAction):
    """
    Single-turn: recommend games using ChromaDB semantic search + LLM narration.
    Falls back to keyword scoring if ChromaDB is unavailable.
    """

    def execute(self, params: dict, session: "Session") -> ActionResponse:
        query: str = params.get("query", params.get("user_input", ""))
        liked_games: list = params.get("liked_games", [])
        llm_client = params.get("_llm_client")  # injected by ConversationManager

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

        # --- Candidate retrieval: ChromaDB first, keyword fallback ---
        results = chroma_search(query=query, liked_games=liked_games, top_k=_TOP_K)
        search_method = "semantic"

        if not results:
            results = mock_search(query=query, liked_games=liked_games, top_k=_TOP_K)
            search_method = "keyword"

        if not results:
            return ActionResponse(
                success=False,
                message=(
                    "I couldn't find matching games in my current database. "
                    "Try describing different genres or game styles."
                ),
                data={"query": query, "liked_games": liked_games},
            )

        # --- LLM narrative (if available) ---
        narrative = _generate_llm_narrative(results, query, liked_games, llm_client)

        if narrative:
            message = _format_with_narrative(results, narrative, query, liked_games)
        else:
            message = _format_recommendations(results, query, liked_games)

        return ActionResponse(
            success=True,
            message=message,
            data={
                "recommendations": results,
                "query": query,
                "liked_games": liked_games,
                "search_method": search_method,
            },
        )


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _format_with_narrative(
    games: list, narrative: str, query: str, liked_games: list
) -> str:
    """
    Merge LLM narrative with structured game data (price, platform, score).
    """
    intro_parts = []
    if liked_games:
        intro_parts.append(f"you enjoy **{', '.join(liked_games)}**")
    if query and query not in " ".join(liked_games):
        intro_parts.append(f'your request for "*{query}*"')

    intro = (
        f"Based on {' and '.join(intro_parts)}, here are my picks:"
        if intro_parts
        else "Here are my personalised picks:"
    )

    # Build a price/platform summary line per game
    game_details = {}
    for g in games:
        name = g.get("name", "?")
        price = g.get("price", 0)
        disc = g.get("discount_percent", 0)
        mc = g.get("metacritic_score", "N/A")
        if g.get("is_free"):
            price_str = "Free to Play"
        elif disc > 0:
            orig = g.get("original_price", price)
            price_str = f"${price:.2f} (was ${orig:.2f}, -{int(disc)}% off)"
        else:
            price_str = f"${price:.2f}"
        platforms_raw = g.get("platforms", {})
        if isinstance(platforms_raw, dict):
            plats = [p.capitalize() for p, avail in platforms_raw.items() if avail]
        else:
            plats = [p.strip().capitalize() for p in str(platforms_raw).split(",") if p.strip()]
        game_details[name.lower()] = f"  💰 {price_str} · 🖥 {', '.join(plats)} · ⭐ Metacritic: {mc}"

    # Append detail lines after each game block in the narrative
    lines = [intro, ""]
    for line in narrative.split("\n"):
        lines.append(line)
        # After a bold game name line, inject the detail line
        for name, details in game_details.items():
            if f"**{name.title()}" in line.lower() or name.split()[0] in line.lower():
                lines.append(details)
                break

    return "\n".join(lines)


def _format_recommendations(games: list, query: str, liked_games: list) -> str:
    """Plain fallback formatter (no LLM narrative)."""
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
        genres_raw = game.get("genres", [])
        genres = ", ".join(genres_raw) if isinstance(genres_raw, list) else str(genres_raw)

        if game.get("is_free"):
            price_str = "Free to Play"
        elif discount > 0:
            orig = game.get("original_price", price)
            price_str = f"${price:.2f} (was ${orig:.2f}, -{int(discount)}% off)"
        else:
            price_str = f"${price:.2f}"

        platforms_raw = game.get("platforms", {})
        if isinstance(platforms_raw, dict):
            platforms = [p for p, avail in platforms_raw.items() if avail]
        else:
            platforms = [p.strip() for p in str(platforms_raw).split(",") if p.strip()]
        platform_str = ", ".join(p.capitalize() for p in platforms)

        lines.append(
            f"{i}. **{name}**\n"
            f"   Genre: {genres}\n"
            f"   Price: {price_str}\n"
            f"   Platforms: {platform_str}\n"
            f"   Metacritic: {score}\n"
        )

    return "\n".join(lines)
