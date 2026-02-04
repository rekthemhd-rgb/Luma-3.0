from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable
from urllib.parse import urlparse

import httpx


@dataclass
class Source:
    url: str
    title: str
    snippet: str
    reliability_score: float


class WebFetcher:
    def search(self, query: str, recency_days: int | None = None, domains: list[str] | None = None) -> list[Source]:
        params = {"q": query}
        response = httpx.get("https://duckduckgo.com/html/", params=params, timeout=10)
        response.raise_for_status()
        return _parse_search_results(response.text, domains)

    def open(self, url: str) -> str:
        response = httpx.get(url, timeout=10)
        response.raise_for_status()
        return response.text


def _parse_search_results(html: str, domains: list[str] | None) -> list[Source]:
    results = []
    for match in re.finditer(r"<a[^>]+class=\"result__a\"[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>", html):
        url = match.group(1)
        title = re.sub(r"<[^>]+>", "", match.group(2))
        if domains and not any(domain in url for domain in domains):
            continue
        results.append(Source(url=url, title=title, snippet="", reliability_score=_score_source(url)))
    return results[:5]


def _score_source(url: str) -> float:
    host = urlparse(url).netloc
    if host.endswith(".gov") or host.endswith(".edu"):
        return 0.9
    if "google.com" in host or "microsoft.com" in host:
        return 0.8
    if host.endswith(".org"):
        return 0.7
    return 0.5


def summarize(query: str, sources: list[Source], documents: list[str]) -> str:
    bullets = []
    for idx, source in enumerate(sources):
        bullets.append(f"- Source {idx + 1}: {source.title} ({source.url})")
    citations = "\n".join(bullets)
    summary = f"# Summary\nResearch brief for: {query}.\n\n# Sources\n{citations}\n"
    summary += "\n# Findings\n"
    for idx, doc in enumerate(documents):
        snippet = doc.strip().split("\n")[0][:140]
        summary += f"- Claim based on source {idx + 1} [^{idx + 1}]: {snippet}\n"
    summary += "\n# Citations\n"
    for idx, source in enumerate(sources):
        summary += f"[^{idx + 1}]: {source.url}\n"
    return summary


def run_research(query: str, fetcher: WebFetcher, domains: list[str] | None = None) -> tuple[list[Source], str]:
    sources = fetcher.search(query, domains=domains)
    documents = [fetcher.open(source.url) for source in sources]
    summary_md = summarize(query, sources, documents)
    return sources, summary_md
