"""
RAG QA chain: policy questions → ChromaDB retrieval → LLM answer.

M1 provides the ChromaDB collection; until then, mock_retrieve() is used
as a drop-in replacement.  Swap is controlled by the CHROMA_DB_PATH env var:
  - unset / path missing → keyword-scored mock KB (data/mock_kb.json)
  - path present and collection loadable → real Chroma

Mock KB (data/mock_kb.json) contains 30+ Steam Help Center policy chunks
with the same chunk_id naming convention M1 will use, so eval scripts
work without any changes when the real store is available.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import sys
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
# Mock KB — keyword-scored retriever
# ---------------------------------------------------------------------------

_MOCK_KB_PATH = Path(__file__).resolve().parent.parent / "data" / "mock_kb.json"
_mock_kb_cache: Optional[list] = None


def _load_mock_kb() -> list:
    """Load mock_kb.json once and cache in memory."""
    global _mock_kb_cache
    if _mock_kb_cache is None:
        if _MOCK_KB_PATH.exists():
            with open(_MOCK_KB_PATH, encoding="utf-8") as f:
                data = json.load(f)
            _mock_kb_cache = data.get("chunks", [])
        else:
            _mock_kb_cache = []
    return _mock_kb_cache


def _keyword_score(query: str, chunk: dict) -> float:
    """
    Simple overlap score between query tokens and chunk keywords + text.
    Returns a float in [0, 1].
    """
    tokens = set(re.findall(r"\w+", query.lower()))
    if not tokens:
        return 0.0

    kw_hits = sum(1 for kw in chunk.get("keywords", []) if kw.lower() in query.lower())
    text_tokens = set(re.findall(r"\w+", chunk.get("text", "").lower()))
    token_overlap = len(tokens & text_tokens)

    # Weighted: keyword match worth more than raw token overlap
    raw = (kw_hits * 2 + token_overlap) / (len(tokens) * 3 + 1)
    return min(raw, 1.0)


def _mock_retrieve(query: str, top_k: int = 4) -> List[RetrievedChunk]:
    """
    Keyword-scored retrieval over mock_kb.json.
    Returns top_k chunks ranked by relevance to query.
    Falls back to first top_k chunks if KB is empty.
    """
    kb = _load_mock_kb()
    if not kb:
        return []

    scored = [(chunk, _keyword_score(query, chunk)) for chunk in kb]
    scored.sort(key=lambda x: x[1], reverse=True)
    top = scored[:top_k]

    return [
        RetrievedChunk(
            chunk_id=chunk["chunk_id"],
            doc_id=chunk["doc_id"],
            text=chunk["text"],
            score=round(score, 4),
            source=chunk.get("source", "steam_help_center"),
            rank=i + 1,
        )
        for i, (chunk, score) in enumerate(top)
    ]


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
    chunks: Optional[List[RetrievedChunk]] = None,
) -> RAGResult:
    """
    Full RAG pipeline: retrieve → prompt → generate → parse citations.

    Args:
        query:       Cleaned user query.
        llm_client:  Instance of LLMClient (or any object with .chat(prompt) -> str).
        flagged:     If True, inject a strict-mode addendum from M4.
        top_k:       Number of chunks to retrieve (ignored if chunks is provided).
        chunks:      Pre-fetched chunks. When provided, retrieval is skipped so that
                     the caller can run inject scanning between retrieve and generate
                     (required by M4 notices_for_other_modules.md §Member 2).

    Returns:
        RAGResult with answer, retrieved chunks, citations, and prompt version.
    """
    system_prompt_obj = load_system_prompt()
    if chunks is None:
        chunks = retrieve(query, top_k=top_k)

    context = "\n\n".join(f"[{c.chunk_id}]\n{c.text}" for c in chunks)

    prompt = _RAG_PROMPT.format(
        system_prompt=system_prompt_obj.prompt_text,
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
        prompt_version=system_prompt_obj.prompt_version,
    )


def _fallback_answer(chunks: List[RetrievedChunk]) -> str:
    """No-LLM fallback: return the top chunk text directly."""
    if chunks:
        return f"Based on Steam's policy [{chunks[0].chunk_id}]: {chunks[0].text}"
    return "I'm sorry, I couldn't find relevant information. Please contact Steam Support directly."
