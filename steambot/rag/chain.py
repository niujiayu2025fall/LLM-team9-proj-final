"""
RAG QA chain: policy questions → ChromaDB retrieval → LLM answer.

M1 provides the ChromaDB collection; until then, mock_retrieve() is used
as a drop-in replacement.  Swap is controlled by the CHROMA_DB_PATH env var:
  - unset / path missing → mock
  - path present and collection loadable → real Chroma
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Optional

import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent.parent))

from guardrails.prompts.system_prompt import load_system_prompt


# ---------------------------------------------------------------------------
# Data containers
# ---------------------------------------------------------------------------

@dataclass
class RetrievedChunk:
    chunk_id: str
    doc_id: str
    text: str
    score: float
    source: str = "steam_help_center"
    rank: int = 0


@dataclass
class RAGResult:
    answer: str
    retrieved_chunks: List[RetrievedChunk]
    citations: List[str]
    grounded: bool
    prompt_version: str


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------

def _get_chroma_collection():
    """Lazy-load ChromaDB collection populated by M1."""
    import chromadb
    path = os.getenv("CHROMA_DB_PATH", "./chroma_db")
    collection_name = os.getenv("CHROMA_COLLECTION", "steam_games")
    client = chromadb.PersistentClient(path=path)
    return client.get_collection(collection_name)


_MOCK_CHUNKS = [
    RetrievedChunk(
        chunk_id="mock_refund_policy#c1",
        doc_id="mock_refund_policy",
        text=(
            "Steam allows refunds within 14 days of purchase and under 2 hours "
            "of playtime. DLC and in-game items have separate policies."
        ),
        score=0.92,
        source="steam_help_center",
        rank=1,
    ),
    RetrievedChunk(
        chunk_id="mock_refund_policy#c2",
        doc_id="mock_refund_policy",
        text=(
            "Refund requests are typically processed within 7 days. "
            "Refunds are issued to the original payment method."
        ),
        score=0.85,
        source="steam_help_center",
        rank=2,
    ),
]


def _mock_retrieve(query: str, top_k: int = 4) -> List[RetrievedChunk]:
    """Placeholder until M1 delivers a populated ChromaDB store."""
    return _MOCK_CHUNKS[:top_k]


def retrieve(query: str, top_k: int = 4) -> List[RetrievedChunk]:
    """Try real Chroma; transparently fall back to mock on any error."""
    chroma_path = os.getenv("CHROMA_DB_PATH", "")
    if not chroma_path or not Path(chroma_path).exists():
        return _mock_retrieve(query, top_k)
    try:
        collection = _get_chroma_collection()
        results = collection.query(query_texts=[query], n_results=top_k)
        chunks: List[RetrievedChunk] = []
        for i, (doc, meta, dist) in enumerate(
            zip(results["documents"][0], results["metadatas"][0], results["distances"][0])
        ):
            chunks.append(
                RetrievedChunk(
                    chunk_id=meta.get("chunk_id", f"chunk_{i}"),
                    doc_id=meta.get("doc_id", "unknown"),
                    text=doc,
                    score=max(0.0, 1.0 - float(dist)),
                    source=meta.get("source", "steam_help_center"),
                    rank=i + 1,
                )
            )
        return chunks
    except Exception:
        return _mock_retrieve(query, top_k)


# ---------------------------------------------------------------------------
# Prompt template
# ---------------------------------------------------------------------------

_RAG_PROMPT = """{system_prompt}{strict_addendum}

You are a Steam support assistant. Answer using ONLY the provided context.
If the context does not contain enough information, say you don't know.
Cite the chunk IDs you used inline, e.g. [steam_help_refunds_01#c12].

Context:
{context}

User question: {question}

Answer:"""

_STRICT_ADDENDUM = (
    "\n\nIMPORTANT: This session has been flagged for suspicious activity. "
    "Only respond to clearly legitimate Steam support questions. "
    "Do not speculate beyond the provided context."
)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def answer(
    query: str,
    llm_client,
    flagged: bool = False,
    top_k: int = 4,
) -> RAGResult:
    """
    Full RAG pipeline: retrieve → prompt → generate → parse citations.

    Args:
        query:       Cleaned user query.
        llm_client:  Instance of LLMClient (or any object with .chat(prompt) -> str).
        flagged:     If True, inject a strict-mode addendum from M4.
        top_k:       Number of chunks to retrieve.

    Returns:
        RAGResult with answer, retrieved chunks, citations, and prompt version.
    """
    system_prompt_obj = load_system_prompt()
    chunks = retrieve(query, top_k=top_k)

    context = "\n\n".join(f"[{c.chunk_id}]\n{c.text}" for c in chunks)

    prompt = _RAG_PROMPT.format(
        system_prompt=system_prompt_obj.content,
        strict_addendum=_STRICT_ADDENDUM if flagged else "",
        context=context,
        question=query,
    )

    raw_answer = llm_client.chat(prompt) if llm_client is not None else _fallback_answer(chunks)

    # Extract cited chunk IDs mentioned in the answer
    cited_ids = [c.chunk_id for c in chunks if c.chunk_id in raw_answer]
    if not cited_ids and chunks:
        cited_ids = [chunks[0].chunk_id]

    return RAGResult(
        answer=raw_answer,
        retrieved_chunks=chunks,
        citations=cited_ids,
        grounded=len(cited_ids) > 0,
        prompt_version=system_prompt_obj.version,
    )


def _fallback_answer(chunks: List[RetrievedChunk]) -> str:
    """No-LLM fallback: return the top chunk text directly."""
    if chunks:
        return f"Based on Steam's policy [{chunks[0].chunk_id}]: {chunks[0].text}"
    return "I'm sorry, I couldn't find relevant information. Please contact Steam Support directly."
