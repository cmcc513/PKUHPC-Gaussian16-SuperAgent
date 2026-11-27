"""Tavily / Brave web search and Crossref metadata verification."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..domain.errors import ProviderError
from .base import ProviderTest, _status_error


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""
    source: str = ""
    published: str = ""
    score: float | None = None
    fetched_at: str = field(default_factory=lambda: dt.datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "source": self.source,
            "published": self.published,
            "score": self.score,
            "fetched_at": self.fetched_at,
        }


@dataclass
class CrossrefRecord:
    title: str = ""
    doi: str = ""
    authors: list[str] = field(default_factory=list)
    container: str = ""
    year: str = ""
    url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "doi": self.doi,
            "authors": self.authors,
            "container": self.container,
            "year": self.year,
            "url": self.url,
        }


async def tavily_search(api_key: str, query: str, max_results: int = 5, timeout_s: float = 30.0) -> list[SearchResult]:
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            response = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": api_key,
                    "query": query,
                    "max_results": max_results,
                    "search_depth": "basic",
                    "include_answer": False,
                },
            )
    except httpx.HTTPError as exc:
        raise ProviderError("tavily", "无法连接搜索服务", str(exc), retryable=True) from exc
    if response.status_code >= 400:
        raise _status_error("tavily", response)
    data = response.json()
    return [
        SearchResult(
            title=item.get("title", ""),
            url=item.get("url", ""),
            snippet=item.get("content", ""),
            source="tavily",
            score=item.get("score"),
        )
        for item in data.get("results", [])
    ][:max_results]


async def deepseek_search(
    api_key: str,
    query: str,
    max_results: int = 5,
    timeout_s: float = 30.0,
    *,
    need_content: bool = True,
    base_url: str = "https://api.deepseek.com",
    client: httpx.AsyncClient | None = None,
) -> list[SearchResult]:
    """DeepSeek official Search API (POST /v1/tools/search)."""
    payload = {
        "query": query[:128],
        "count": max(1, min(50, int(max_results))),
        "need_content": need_content,
    }
    own_client = client is None
    client = client or httpx.AsyncClient(timeout=timeout_s)
    try:
        response = await client.post(
            f"{base_url.rstrip('/')}/v1/tools/search",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        )
    except httpx.HTTPError as exc:
        raise ProviderError("deepseek", "无法连接 DeepSeek 搜索服务", str(exc), retryable=True) from exc
    finally:
        if own_client:
            await client.aclose()
    if response.status_code >= 400:
        raise _status_error("deepseek", response)
    results: list[SearchResult] = []
    for item in response.json().get("results", [])[: payload["count"]]:
        snippet = item.get("snippet") or item.get("summary") or item.get("content") or ""
        results.append(
            SearchResult(
                title=item.get("title", ""),
                url=item.get("url", ""),
                snippet=snippet,
                source="deepseek",
                published=item.get("date", "") or "",
                score=item.get("rerank_score"),
            )
        )
    return results


async def brave_search(api_key: str, query: str, max_results: int = 5, timeout_s: float = 30.0) -> list[SearchResult]:
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            response = await client.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": query, "count": max_results},
                headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise ProviderError("brave", "无法连接搜索服务", str(exc), retryable=True) from exc
    if response.status_code >= 400:
        raise _status_error("brave", response)
    data = response.json()
    results = []
    for item in data.get("web", {}).get("results", [])[:max_results]:
        results.append(
            SearchResult(
                title=item.get("title", ""),
                url=item.get("url", ""),
                snippet=item.get("description", ""),
                source="brave",
                published=item.get("age", "") or "",
            )
        )
    return results


async def crossref_lookup(query: str, rows: int = 2, timeout_s: float = 20.0) -> list[CrossrefRecord]:
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            response = await client.get(
                "https://api.crossref.org/works",
                params={"query.bibliographic": query, "rows": rows, "select": "title,DOI,author,container-title,issued,URL"},
                headers={"User-Agent": "PKUHPC-Gaussian16-SuperAgent/0.1 (mailto:noreply@example.org)"},
            )
    except httpx.HTTPError as exc:
        raise ProviderError("crossref", "无法连接 Crossref", str(exc), retryable=True) from exc
    if response.status_code >= 400:
        raise _status_error("crossref", response)
    items = response.json().get("message", {}).get("items", [])
    records: list[CrossrefRecord] = []
    for item in items:
        title = (item.get("title") or [""])[0]
        authors = []
        for author in item.get("author", []) or []:
            given = author.get("given", "")
            family = author.get("family", "")
            authors.append(f"{given} {family}".strip())
        issued = item.get("issued", {}).get("date-parts", [[None]])
        year = str(issued[0][0]) if issued and issued[0] and issued[0][0] else ""
        records.append(
            CrossrefRecord(
                title=title,
                doi=item.get("DOI", ""),
                authors=authors,
                container=(item.get("container-title") or [""])[0],
                year=year,
                url=item.get("URL", ""),
            )
        )
    return records


class SearchService:
    def __init__(
        self,
        provider: str,
        api_key: str,
        max_results: int = 5,
        timeout_s: float = 30.0,
        base_url: str = "",
    ):
        self.provider = provider
        self.api_key = api_key
        self.max_results = max_results
        self.timeout_s = timeout_s
        self.base_url = base_url

    async def search(self, query: str, max_results: int | None = None) -> list[SearchResult]:
        count = max_results or self.max_results
        if self.provider == "tavily":
            return await tavily_search(self.api_key, query, count, self.timeout_s)
        if self.provider == "brave":
            return await brave_search(self.api_key, query, count, self.timeout_s)
        if self.provider == "deepseek":
            return await deepseek_search(
                self.api_key,
                query,
                count,
                self.timeout_s,
                base_url=self.base_url or "https://api.deepseek.com",
            )
        raise ProviderError(self.provider, "不支持的搜索服务")

    async def test(self) -> ProviderTest:
        try:
            results = await self.search("Gaussian 16 frequency calculation", 2)
        except ProviderError as exc:
            return ProviderTest(ok=False, message=exc.message, detail=exc.detail)
        if not results:
            return ProviderTest(ok=False, message="搜索没有返回结果")
        return ProviderTest(
            ok=True,
            message=f"搜索测试通过（{len(results)} 条结果）",
            detail="；".join(r.title for r in results),
        )
