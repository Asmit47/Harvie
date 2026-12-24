from datetime import datetime, timezone
import logging
import math
import re

from harvie.core.budget import clip, count

from langchain_core.tools import tool
from langsmith import traceable

from harvie.core.config import settings


logger = logging.getLogger(__name__)


class MemoryUnavailable(RuntimeError):
    """A failed search must not be presented as evidence of absence."""


def select_memories(items, query: str, threshold: float, limit: int) -> list[dict]:
    historical = bool(re.search(r"\b(previously|used to|history|historical|before|originally|old version)\b", query, re.I))
    versions = {}
    for item in items:
        content = (getattr(item, "memory", None) or getattr(item, "chunk", None) or "").strip()
        score = getattr(item, "similarity", None)
        if not content or not isinstance(score, (int, float)) or not math.isfinite(score):
            continue
        meta = getattr(item, "metadata", None) or {}
        if meta.get("deleted") or meta.get("forgotten") or meta.get("expired"):
            continue
        expiry = meta.get("expires_at")
        if expiry:
            try:
                if datetime.fromisoformat(str(expiry)).astimezone(timezone.utc) <= datetime.now(timezone.utc):
                    continue
            except ValueError:
                continue
        old = getattr(item, "is_latest", True) is False or meta.get("superseded") is True
        if old and not historical:
            continue
        updated = getattr(item, "updated_at", None) or getattr(getattr(item, "system", None), "updated_at", "")
        key = getattr(item, "id", None) or content.casefold()
        root = getattr(item, "root_memory_id", None) or meta.get("fact_key") or key
        inferred = bool(getattr(item, "is_inference", False))
        rank = (not inferred, getattr(item, "version", 0) or 0, str(updated), score)
        group = key if historical else root
        if group not in versions or rank > versions[group][0]:
            versions[group] = (rank, {"id": key, "content": content, "similarity": score,
                                      "updated_at": updated, "historical": old, "inferred": inferred})
    seen = set()
    results = []
    budget = 900
    for _, item in sorted(versions.values(), key=lambda pair: pair[1]["similarity"], reverse=True):
        normalized = " ".join(item["content"].casefold().split()).rstrip(".")
        if item["similarity"] < threshold or normalized in seen:
            continue
        seen.add(normalized)
        label = "[historical] " if item["historical"] else "[inferred] " if item["inferred"] else ""
        item["content"] = clip(label + item["content"], min(300, budget))
        budget -= count(item["content"])
        results.append(item)
        if len(results) >= limit or budget < 32:
            break
    return results


class KnowledgeBase:
    """Thin wrapper around Supermemory for the deep knowledge tier."""

    def __init__(self):
        self.client = None
        if not settings.SUPERMEMORY_API_KEY:
            return
        try:
            from supermemory import Supermemory

            self.client = Supermemory(api_key=settings.SUPERMEMORY_API_KEY, max_retries=0, timeout=5)
            logger.debug("Tier 3 (Supermemory): enabled")
        except Exception as exc:
            logger.warning("Tier 3 (Supermemory): disabled - %s", exc)

    @property
    def enabled(self) -> bool:
        return self.client is not None

    @traceable
    def search(
        self,
        query: str,
        *,
        search_mode: str = "hybrid",
        limit: int = 5,
        rerank: bool = False,
        threshold: float | None = None,
    ) -> list[dict]:
        """Semantic search with configurable mode, limit, reranking, and threshold."""
        if not self.enabled:
            return []
        if search_mode not in {"memories", "documents", "hybrid"}:
            raise ValueError("search_mode must be 'memories', 'documents', or 'hybrid'")
        uid = settings.HARVIE_USER_ID
        if not uid:
            raise MemoryUnavailable("No memory identity")
        cutoff = settings.KNOWLEDGE_THRESHOLD if threshold is None else threshold
        limit = max(1, min(10, limit))
        options = dict(search_mode=search_mode, limit=min(20, limit * 2), threshold=cutoff, rerank=rerank)
        try:
            if hasattr(self.client.search, "memories"):
                response = self.client.search.memories(q=query, container_tag=uid, timeout=4, **options)
            else:
                if search_mode == "documents":
                    options["search_mode"] = "chunks"
                options["rerank"] = "order" if rerank else "none"
                response = self.client.search(namespace=uid, query=query, timeout=4, **options)
            return select_memories(response.results or [], query, cutoff, limit)
        except Exception as exc:
            logger.warning("Supermemory lookup failed (%s)", type(exc).__name__)
            raise MemoryUnavailable("Saved memory is unavailable") from None

    @traceable
    def add(
        self,
        content: str,
        *,
        mode: str = "instant",
        metadata: dict | None = None,
    ) -> bool:
        """Write a knowledge entry and report whether it was accepted."""
        if mode not in {"instant", "dynamic"}:
            raise ValueError("mode must be 'instant' or 'dynamic'")

        if not self.enabled:
            return False
        uid = settings.HARVIE_USER_ID
        if not uid:
            return False
        try:
            scope = {"container_tag": uid} if hasattr(self.client.search, "memories") else {"namespace": uid}
            self.client.add(content=content, dreaming=mode, metadata=metadata or {}, timeout=8, **scope)
            return True
        except Exception as exc:
            logger.warning("Supermemory write failed (%s)", type(exc).__name__)
            return False


knowledge_base = KnowledgeBase()


@tool
def search_knowledge(query: str) -> str:
    """Search the long-term Harvie knowledge base for relevant remembered facts."""
    query = (query or "").strip()
    if not query:
        return "No query provided."
    try:
        results = knowledge_base.search(query, limit=settings.SUPERMEMORY_CONTEXT_LIMIT)
    except MemoryUnavailable:
        return "Saved memory is unavailable. Do not infer that no match exists."
    if not results:
        if not knowledge_base.enabled:
            return "Knowledge base is disabled because SUPERMEMORY_API_KEY is not set."
        return "No matching knowledge found."
    lines = ["Relevant long-term knowledge:"]
    for result in results:
        similarity = result.get("similarity")
        if similarity is not None:
            lines.append(f"- [{similarity}] {result['content']}")
        else:
            lines.append(f"- {result['content']}")
    return "\n".join(lines)


@tool
def save_knowledge(content: str) -> str:
    """Save an important long-term fact, decision, preference, or lesson."""
    content = (content or "").strip()
    if not content:
        return "No content provided to save."
    if not knowledge_base.enabled:
        return "Knowledge base is disabled because SUPERMEMORY_API_KEY is not set; nothing was saved."
    success = knowledge_base.add(
        content=content,
        mode="instant",
        metadata={
            "source": "harvie",
            "type": "durable_knowledge",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )
    preview = content if len(content) <= 240 else content[:237] + "..."
    if success:
        return f"Saved to long-term knowledge: {preview}"
    return "Failed to save to long-term knowledge."
