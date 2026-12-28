"""Cached public GitHub repository context fetcher for portfolio chatbot."""

import asyncio
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from config.logging_config import get_logger
from config.settings import settings

logger = get_logger(__name__)

GITHUB_CACHE_TTL_SECONDS = 6 * 60 * 60  # 6 hours
GITHUB_RATE_LIMIT_BACKOFF_SECONDS = 5 * 60  # 5 minutes
GITHUB_CACHE_MAX_ENTRIES = 128
MAX_README_CHARS = 1500
MAX_README_REPOS = 6
MAX_REPOS_INCLUDED = 25
GITHUB_HTTP_TIMEOUT_SECONDS = 5.0

_GITHUB_LOGIN_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_WHITESPACE_COLLAPSE = re.compile(r"\n{3,}")


@dataclass
class _CacheEntry:
    repos: list[dict[str, Any]]
    expires_at: float


def extract_github_login(github_value: str | None) -> str | None:
    """Derive a validated GitHub username from a profile URL or handle."""
    if not github_value:
        return None
    raw = github_value.strip()
    if not raw:
        return None

    if raw.startswith("@"):
        candidate = raw[1:].strip().split("/", 1)[0]
    elif "://" in raw or "/" in raw or "." in raw:
        normalized = raw if "://" in raw else f"https://{raw}"
        parsed = urlparse(normalized)
        host = (parsed.hostname or "").lower()
        if host not in {"github.com", "www.github.com"}:
            return None
        segments = [seg for seg in parsed.path.split("/") if seg]
        if not segments:
            return None
        candidate = segments[0]
    else:
        candidate = raw

    candidate = candidate.strip()
    if not _GITHUB_LOGIN_PATTERN.match(candidate):
        return None
    return candidate.lower()


def _trim_readme(text: str) -> str:
    cleaned = _WHITESPACE_COLLAPSE.sub("\n\n", text.replace("\r\n", "\n")).strip()
    if len(cleaned) <= MAX_README_CHARS:
        return cleaned
    return cleaned[: MAX_README_CHARS - 3].rstrip() + "..."


class GitHubRepoContextService:
    """Fetches and caches non-fork public GitHub repositories with trimmed READMEs."""

    _cache: dict[str, _CacheEntry] = {}

    def __init__(self) -> None:
        self.logger = get_logger(self.__class__.__name__)

    @classmethod
    def clear_cache(cls) -> None:
        cls._cache.clear()

    def _get_cached(self, login: str) -> list[dict[str, Any]] | None:
        entry = self._cache.get(login)
        if entry is None:
            return None
        if time.monotonic() >= entry.expires_at:
            self._cache.pop(login, None)
            return None
        return entry.repos

    def _set_cached(
        self, login: str, repos: list[dict[str, Any]], ttl_seconds: float
    ) -> None:
        if len(self._cache) >= GITHUB_CACHE_MAX_ENTRIES and login not in self._cache:
            oldest_key = min(self._cache, key=lambda k: self._cache[k].expires_at)
            self._cache.pop(oldest_key, None)
        self._cache[login] = _CacheEntry(
            repos=repos,
            expires_at=time.monotonic() + ttl_seconds,
        )

    def _build_headers(
        self, accept: str = "application/vnd.github+json"
    ) -> dict[str, str]:
        headers = {
            "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "yarba-portfolio-chat",
        }
        token_secret = settings.integrations.github_token
        if token_secret and token_secret.get_secret_value():
            headers["Authorization"] = f"Bearer {token_secret.get_secret_value()}"
        return headers

    async def get_repo_digest(self, github_value: str | None) -> list[dict[str, Any]]:
        """Return cached public non-fork repo summaries + trimmed README excerpts."""
        login = extract_github_login(github_value)
        if not login:
            return []

        cached = self._get_cached(login)
        if cached is not None:
            return cached

        try:
            repos = await self._fetch_repos_with_readmes(login)
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            self.logger.warning(
                "GitHub repo context fetch failed for %s (HTTP %s); degrading to portfolio-only context",
                login,
                status_code,
            )
            if status_code in {403, 429}:
                self._set_cached(login, [], GITHUB_RATE_LIMIT_BACKOFF_SECONDS)
            return []
        except (httpx.HTTPError, ValueError) as exc:
            self.logger.warning(
                "GitHub repo context fetch error for %s (%s); degrading to portfolio-only context",
                login,
                type(exc).__name__,
            )
            return []

        self._set_cached(login, repos, GITHUB_CACHE_TTL_SECONDS)
        return repos

    async def _fetch_repos_with_readmes(self, login: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(
            timeout=GITHUB_HTTP_TIMEOUT_SECONDS,
            follow_redirects=False,
        ) as client:
            resp = await client.get(
                f"https://api.github.com/users/{login}/repos",
                params={"per_page": 100, "sort": "pushed"},
                headers=self._build_headers(),
            )
            resp.raise_for_status()
            raw_repos = resp.json()
            if not isinstance(raw_repos, list):
                return []

            filtered: list[dict[str, Any]] = []
            for item in raw_repos:
                if not isinstance(item, dict):
                    continue
                if item.get("fork") or item.get("archived") or item.get("private"):
                    continue
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                filtered.append(
                    {
                        "name": name,
                        "description": item.get("description") or "",
                        "topics": list(item.get("topics") or [])[:10],
                        "language": item.get("language"),
                        "stargazers_count": int(item.get("stargazers_count") or 0),
                        "pushed_at": item.get("pushed_at"),
                        "html_url": item.get("html_url"),
                    }
                )
                if len(filtered) >= MAX_REPOS_INCLUDED:
                    break

            if not filtered:
                return []

            # Pick top recent + starred repos for README excerpts
            recent_names = [r["name"] for r in filtered[:4]]
            starred_names = [
                r["name"]
                for r in sorted(
                    filtered,
                    key=lambda r: r["stargazers_count"],
                    reverse=True,
                )
                if r["name"] not in recent_names
            ]
            readme_targets = (recent_names + starred_names)[:MAX_README_REPOS]

            sem = asyncio.Semaphore(4)

            async def _fetch_one_readme(repo_name: str) -> tuple[str, str | None]:
                async with sem:
                    try:
                        readme_resp = await client.get(
                            f"https://api.github.com/repos/{login}/{repo_name}/readme",
                            headers=self._build_headers(
                                accept="application/vnd.github.raw+json"
                            ),
                        )
                        if readme_resp.status_code == 200 and readme_resp.text:
                            return repo_name, _trim_readme(readme_resp.text)
                    except httpx.HTTPError:
                        return repo_name, None
                    return repo_name, None

            readme_results = await asyncio.gather(
                *(_fetch_one_readme(name) for name in readme_targets)
            )
            readmes_by_name = {
                name: excerpt for name, excerpt in readme_results if excerpt
            }

            for repo in filtered:
                excerpt = readmes_by_name.get(repo["name"])
                if excerpt:
                    repo["readme_excerpt"] = excerpt

            return filtered

    async def get_repos_for_import(
        self,
        github_value: str,
        *,
        repo_names: list[str] | None = None,
        max_repos: int = 6,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Return (login, selected_repos) with README excerpts for portfolio import.

        Raises ValueError when github_value is not a valid GitHub username or github.com URL.
        """
        login = extract_github_login(github_value)
        if not login:
            raise ValueError("Invalid GitHub username or profile URL.")

        clamped_max = max(1, min(int(max_repos), 15))
        all_repos = await self.get_repo_digest(login)
        if not all_repos:
            return login, []

        if repo_names:
            wanted = {
                name.strip().lower() for name in repo_names if name and name.strip()
            }
            selected = [
                dict(repo)
                for repo in all_repos
                if str(repo.get("name") or "").strip().lower() in wanted
            ]
        else:
            selected = [dict(repo) for repo in all_repos]

        selected = selected[:clamped_max]
        if not selected:
            return login, []

        # Fetch README excerpts for any selected repo that wasn't covered by the top-6 digest cache
        missing_readme = [
            repo["name"] for repo in selected if not repo.get("readme_excerpt")
        ]
        if missing_readme:
            try:
                async with httpx.AsyncClient(
                    timeout=GITHUB_HTTP_TIMEOUT_SECONDS,
                    follow_redirects=False,
                ) as client:
                    sem = asyncio.Semaphore(4)

                    async def _fetch_missing(name: str) -> tuple[str, str | None]:
                        async with sem:
                            try:
                                resp = await client.get(
                                    f"https://api.github.com/repos/{login}/{name}/readme",
                                    headers=self._build_headers(
                                        accept="application/vnd.github.raw+json"
                                    ),
                                )
                                if resp.status_code == 200 and resp.text:
                                    return name, _trim_readme(resp.text)
                            except httpx.HTTPError:
                                return name, None
                            return name, None

                    results = await asyncio.gather(
                        *(_fetch_missing(name) for name in missing_readme)
                    )
                    by_name = {name: excerpt for name, excerpt in results if excerpt}
                    for repo in selected:
                        if not repo.get("readme_excerpt") and repo["name"] in by_name:
                            repo["readme_excerpt"] = by_name[repo["name"]]
            except httpx.HTTPError as exc:
                self.logger.warning(
                    "Supplementary GitHub README fetch failed for %s (%s)",
                    login,
                    type(exc).__name__,
                )

        # Ensure every html_url is a valid github.com URL via urlparse hostname check
        for repo in selected:
            raw_url = repo.get("html_url")
            if isinstance(raw_url, str) and raw_url.strip():
                parsed = urlparse(raw_url.strip())
                host = (parsed.hostname or "").lower()
                if parsed.scheme != "https" or host not in {
                    "github.com",
                    "www.github.com",
                }:
                    repo["html_url"] = f"https://github.com/{login}/{repo['name']}"
            else:
                repo["html_url"] = f"https://github.com/{login}/{repo['name']}"

        return login, selected
