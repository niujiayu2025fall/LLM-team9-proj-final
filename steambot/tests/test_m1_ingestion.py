from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rag.chain import retrieve
from rag.ingest import build_chunk_id, normalize_game_row, normalize_policy_doc
from rag.vector_store import (
    get_collection,
    load_vector_store_config,
    reset_vector_store_caches,
)


def test_build_chunk_id_stable_format():
    assert build_chunk_id("steam_help_refunds_01", 1) == "steam_help_refunds_01#c01"
    assert build_chunk_id("steam_help_refunds_01", 12) == "steam_help_refunds_01#c12"


def test_normalize_policy_doc_contains_required_metadata():
    text = "Steam refunds are available within 14 days and under 2 hours. " * 60
    records = normalize_policy_doc(
        doc_id="steam_help_refunds_01",
        source="https://example.com/refunds",
        text=text,
        chunk_size=400,
        chunk_overlap=80,
    )
    assert len(records) > 1
    first = records[0]
    assert first.id == "steam_help_refunds_01#c01"
    assert first.metadata["doc_id"] == "steam_help_refunds_01"
    assert first.metadata["chunk_id"] == "steam_help_refunds_01#c01"
    assert first.metadata["source"] == "https://example.com/refunds"


def test_normalize_game_row_returns_expected_shape():
    row = {
        "appid": "123",
        "name": "Test Game",
        "about_the_game": "A co-op RPG adventure.",
        "price": "19.99",
        "windows": "True",
        "mac": "False",
        "linux": "1",
        "genres": "RPG,Adventure",
        "metacritic_score": "88",
        "user_score": "91",
    }
    record = normalize_game_row(row, row_index=1)
    assert record is not None
    assert record.id == "game_123"
    assert record.metadata["name"] == "Test Game"
    assert record.metadata["price"] == 19.99
    assert record.metadata["windows"] is True
    assert record.metadata["linux"] is True
    assert record.metadata["chunk_id"] == "game_123"


def test_retrieve_uses_chroma_collection_when_present(tmp_path, monkeypatch):
    db_path = tmp_path / "chroma_db"
    monkeypatch.setenv("CHROMA_DB_PATH", str(db_path))
    monkeypatch.setenv("CHROMA_POLICY_COLLECTION", "policy_test")

    reset_vector_store_caches()
    cfg = load_vector_store_config()
    collection = get_collection(cfg.policy_collection, create_if_missing=True)
    collection.upsert(
        ids=["steam_help_refunds_01#c01"],
        documents=["Steam refunds are generally available within 14 days and under 2 hours."],
        metadatas=[{"doc_id": "steam_help_refunds_01", "chunk_id": "steam_help_refunds_01#c01", "source": "test"}],
    )

    hits = retrieve("What is the Steam refund window?", top_k=1)
    assert len(hits) == 1
    assert hits[0].chunk_id == "steam_help_refunds_01#c01"
    assert hits[0].doc_id == "steam_help_refunds_01"
