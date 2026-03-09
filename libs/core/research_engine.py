from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import unescape
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from . import models


class ProviderUnavailableError(RuntimeError):
    pass


class SearchProvider(Protocol):
    def query_web(self, query: str) -> list[dict[str, str]]:
        """Return results shaped as: title,url,snippet,domain."""


@dataclass
class ResearchOutcome:
    status: str
    query: str
    summary_md: str
    citations: list[dict[str, str]]
    reused: bool = False
    report_id: int | None = None
    setup_message: str | None = None


class SerpApiSearchProvider:
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def query_web(self, query: str) -> list[dict[str, str]]:
        response = httpx.get(
            "https://serpapi.com/search.json",
            params={
                "engine": "google",
                "q": query,
                "api_key": self.api_key,
                "num": 10,
            },
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json() if response.content else {}
        items = payload.get("organic_results") or []
        results: list[dict[str, str]] = []
        for item in items:
            url = str(item.get("link") or "").strip()
            if not url:
                continue
            results.append(
                {
                    "title": str(item.get("title") or url),
                    "url": url,
                    "snippet": str(item.get("snippet") or "").strip(),
                    "domain": _domain(url),
                }
            )
        return results


def resolve_provider() -> SearchProvider:
    provider_name = os.getenv("RESEARCH_PROVIDER", "serpapi").strip().lower()
    if provider_name == "serpapi":
        key = os.getenv("SERPAPI_API_KEY", "").strip()
        if not key:
            raise ProviderUnavailableError(
                "Research provider not configured. Set RESEARCH_PROVIDER=serpapi and SERPAPI_API_KEY."
            )
        return SerpApiSearchProvider(key)
    raise ProviderUnavailableError(f"Research provider '{provider_name}' is unknown.")


UNCERTAINTY_KEYWORDS = {
    "latest",
    "current",
    "price",
    "news",
    "ceo",
    "law",
    "gesetz",
    "preis",
    "aktuell",
    "neueste",
    "today",
    "heute",
}


def should_trigger_research(query: str, intent_confidence: float | None = None, has_evidence: bool = False) -> bool:
    normalized = _normalize(query)
    if intent_confidence is not None and intent_confidence < 0.65:
        return True
    if any(term in normalized for term in UNCERTAINTY_KEYWORDS):
        return True
    if not has_evidence and any(token in normalized for token in ("wer ist", "what is", "who is", "wann", "when")):
        return True
    return False


def run_research_and_store(
    session: Session,
    user_id: int,
    task_id: int,
    query: str,
    provider: SearchProvider | None = None,
) -> ResearchOutcome:
    reusable = find_reusable_research(session, query)
    if reusable:
        return reusable

    if provider is None:
        try:
            provider = resolve_provider()
        except ProviderUnavailableError as exc:
            return ResearchOutcome(
                status="research_unavailable",
                query=query,
                summary_md="Research unavailable.",
                citations=[],
                setup_message=str(exc),
            )

    raw_results = provider.query_web(query)
    ranked = rank_sources(raw_results)
    selected = ranked[:5]
    citations: list[dict[str, str]] = []
    facts: list[str] = []

    for idx, item in enumerate(selected, start=1):
        url = str(item.get("url") or "").strip()
        title = str(item.get("title") or url)
        if not url:
            continue
        page_text = _fetch_page_text(url)
        passage = _extract_relevant_passage(query, page_text, fallback=str(item.get("snippet") or ""))
        if passage:
            facts.append(f"- {passage} [{idx}]")
        citations.append(
            {
                "index": idx,
                "url": url,
                "title": title,
                "domain": str(item.get("domain") or _domain(url)),
                "retrieved_at": datetime.utcnow().isoformat() + "Z",
            }
        )

    if not citations:
        return ResearchOutcome(
            status="research_unavailable",
            query=query,
            summary_md="No sources could be retrieved.",
            citations=[],
            setup_message="No reachable sources from provider results.",
        )

    summary_md = _build_summary(query, facts, citations)

    report = models.ResearchReport(
        task_id=task_id,
        query=query[:255],
        sources_json=citations,
        summary_md=summary_md,
    )
    session.add(report)
    session.flush()

    memory = models.MemoryItem(
        user_id=user_id,
        type=models.MemoryType.SEMANTIC,
        content=f"Research query: {query}\n\n{summary_md}",
        source="research_engine",
        confidence=0.72,
        tags=["research", "citations", "web"],
    )
    session.add(memory)

    return ResearchOutcome(
        status="ok",
        query=query,
        summary_md=summary_md,
        citations=citations,
        reused=False,
        report_id=report.id,
    )


def find_reusable_research(session: Session, query: str, max_age_hours: int = 48) -> ResearchOutcome | None:
    cutoff = datetime.utcnow() - timedelta(hours=max_age_hours)
    rows = (
        session.query(models.ResearchReport)
        .filter(models.ResearchReport.created_at >= cutoff)
        .order_by(models.ResearchReport.created_at.desc())
        .limit(30)
        .all()
    )
    query_tokens = _tokenize(query)
    best: models.ResearchReport | None = None
    best_score = 0.0
    for row in rows:
        score = _token_overlap(query_tokens, _tokenize(row.query or ""))
        if score > best_score:
            best_score = score
            best = row
    if not best or best_score < 0.5:
        return None
    citations = best.sources_json if isinstance(best.sources_json, list) else []
    return ResearchOutcome(
        status="ok",
        query=query,
        summary_md=best.summary_md,
        citations=citations,
        reused=True,
        report_id=best.id,
    )


def rank_sources(results: list[dict[str, str]]) -> list[dict[str, str]]:
    scored: list[tuple[float, dict[str, str]]] = []
    for row in results:
        url = str(row.get("url") or "").strip()
        if not url:
            continue
        domain = str(row.get("domain") or _domain(url))
        score = _domain_trust_score(domain)
        enriched = dict(row)
        enriched["domain"] = domain
        enriched["trust_score"] = f"{score:.3f}"
        scored.append((score, enriched))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored]


def _domain_trust_score(domain: str) -> float:
    d = (domain or "").lower()
    if not d:
        return 0.1
    trusted_env = [x.strip().lower() for x in os.getenv("RESEARCH_TRUSTED_DOMAINS", "").split(",") if x.strip()]
    if any(d == item or d.endswith(f".{item}") for item in trusted_env):
        return 1.0
    if d.endswith(".gov") or d.endswith(".edu"):
        return 0.98
    if any(token in d for token in ("wikipedia.org", "who.int", "europa.eu", "openai.com", "microsoft.com")):
        return 0.9
    if any(token in d for token in ("docs.", "developer.", "support.")):
        return 0.85
    if any(token in d for token in ("reddit.com", "quora.com", "medium.com", "pinterest.")):
        return 0.35
    if any(token in d for token in ("clickbait", "rumor", "unknown")):
        return 0.2
    return 0.6


def _fetch_page_text(url: str) -> str:
    try:
        response = httpx.get(
            url,
            timeout=12,
            follow_redirects=True,
            headers={"User-Agent": "JarvisResearchBot/1.0"},
        )
        response.raise_for_status()
    except Exception:
        return ""
    text = response.text[:180_000]
    text = re.sub(r"<script[\\s\\S]*?</script>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<style[\\s\\S]*?</style>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _extract_relevant_passage(query: str, text: str, fallback: str = "") -> str:
    if not text:
        return fallback[:220]
    tokens = _tokenize(query)
    if not tokens:
        return text[:220]
    candidates = re.split(r"(?<=[.!?])\s+", text)
    best = ""
    best_score = 0
    for sentence in candidates[:200]:
        sentence_tokens = set(_tokenize(sentence))
        overlap = len(set(tokens) & sentence_tokens)
        if overlap > best_score:
            best_score = overlap
            best = sentence
    chosen = best if best_score > 0 else fallback or text[:220]
    return chosen.strip()[:260]


def _build_summary(query: str, facts: list[str], citations: list[dict[str, str]]) -> str:
    lines = [f"# Summary", f"Research for: {query}", "", "# Findings"]
    if facts:
        lines.extend(facts[:5])
    else:
        lines.append("- No direct fact extracted; check citations.")
    lines.append("")
    lines.append("# Citations")
    for idx, citation in enumerate(citations, start=1):
        lines.append(f"[{idx}] {citation.get('title')} - {citation.get('url')}")
    return "\n".join(lines)


def _normalize(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def _tokenize(text: str) -> list[str]:
    raw = re.findall(r"[a-zA-Z0-9_]{3,}", (text or "").lower())
    stop = {"the", "and", "for", "with", "das", "und", "der", "die", "ist", "what", "who"}
    return [token for token in raw if token not in stop]


def _token_overlap(a: list[str], b: list[str]) -> float:
    if not a or not b:
        return 0.0
    sa = set(a)
    sb = set(b)
    inter = len(sa & sb)
    denom = max(1, len(sa | sb))
    return inter / denom


def _domain(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""
