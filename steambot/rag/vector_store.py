from __future__ import annotations

import os
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import chromadb
from chromadb.config import Settings
from chromadb.utils.embedding_functions import (
    DefaultEmbeddingFunction,
    SentenceTransformerEmbeddingFunction,
)

DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_POLICY_COLLECTION = "steam_policies"
DEFAULT_GAMES_COLLECTION = "steam_games"
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class VectorStoreConfig:
    db_path: Path
    policy_collection: str
    games_collection: str
    embedding_model: str


def _steambot_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _resolve_db_path(raw_path: str) -> Path:
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        return candidate
    return (_steambot_root() / candidate).resolve()


def load_vector_store_config() -> VectorStoreConfig:
    db_path = _resolve_db_path(os.getenv("CHROMA_DB_PATH", "./chroma_db"))
    policy_collection = os.getenv("CHROMA_POLICY_COLLECTION", DEFAULT_POLICY_COLLECTION)
    games_collection = os.getenv("CHROMA_GAMES_COLLECTION", DEFAULT_GAMES_COLLECTION)
    embedding_model = os.getenv("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)
    return VectorStoreConfig(
        db_path=db_path,
        policy_collection=policy_collection,
        games_collection=games_collection,
        embedding_model=embedding_model,
    )


@lru_cache(maxsize=4)
def get_chroma_client(db_path: str | None = None):
    cfg = load_vector_store_config()
    resolved = _resolve_db_path(db_path) if db_path else cfg.db_path
    resolved.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(
        path=str(resolved),
        settings=Settings(anonymized_telemetry=False),
    )


@lru_cache(maxsize=4)
def get_embedding_function(model_name: str | None = None):
    cfg = load_vector_store_config()
    selected = model_name or cfg.embedding_model
    try:
        return SentenceTransformerEmbeddingFunction(model_name=selected)
    except Exception:
        LOGGER.warning(
            "sentence-transformers unavailable, falling back to Chroma default embedding function."
        )
        return DefaultEmbeddingFunction()


@lru_cache(maxsize=16)
def get_collection(name: str, create_if_missing: bool = True):
    client = get_chroma_client()
    embedding_fn = get_embedding_function()
    if create_if_missing:
        return client.get_or_create_collection(
            name=name,
            metadata={"hnsw:space": "cosine"},
            embedding_function=embedding_fn,
        )
    return client.get_collection(name=name, embedding_function=embedding_fn)


def reset_collection(name: str):
    client = get_chroma_client()
    try:
        client.delete_collection(name)
    except Exception:
        pass
    get_collection.cache_clear()
    return get_collection(name=name, create_if_missing=True)


def reset_vector_store_caches() -> None:
    get_collection.cache_clear()
    get_chroma_client.cache_clear()
    get_embedding_function.cache_clear()
