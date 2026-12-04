"""Read-only tool for fetching recent commits and diffs from GitHub."""

import re
from typing import Any

import httpx

from app.core.config import get_settings
from app.tools.sanitizer import wrap_untrusted_data

_GITHUB_REPO_RE = re.compile(r"github\.com[:/](?P<owner>[^/]+)/(?P<repo>[^/.]+)")


def _extract_owner_repo(repo_url: str) -> tuple[str, str] | None:
    match = _GITHUB_REPO_RE.search(repo_url)
    if not match:
        return None
    return match.group("owner"), match.group("repo")


def get_recent_commits(
    repo_url: str,
    limit: int = 5,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch recent commits (with wrapped untrusted messages) from GitHub."""
    parsed = _extract_owner_repo(repo_url)
    if not parsed:
        return {"repo_url": repo_url, "error": "Unsupported GitHub repo URL", "commits": []}

    owner, repo = parsed
    safe_limit = max(1, min(limit, 10))
    settings = get_settings()
    headers = {"Accept": "application/vnd.github+json"}
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"

    url = f"https://api.github.com/repos/{owner}/{repo}/commits"
    try:
        if http_client is not None:
            resp = http_client.get(url, params={"per_page": safe_limit}, headers=headers, timeout=10.0)
        else:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(url, params={"per_page": safe_limit}, headers=headers)
        resp.raise_for_status()
        raw_commits = resp.json()
    except httpx.HTTPError as exc:
        return {"repo_url": repo_url, "error": f"GitHub API failed: {exc}", "commits": []}

    commits: list[dict[str, str]] = []
    for item in raw_commits[:safe_limit]:
        commit_info = item.get("commit", {})
        author_info = commit_info.get("author", {})
        commits.append(
            {
                "sha": item.get("sha", "")[:8],
                "author": author_info.get("name", "unknown"),
                "date": author_info.get("date", ""),
                "message": wrap_untrusted_data(
                    "git_commit_message",
                    commit_info.get("message", ""),
                    max_chars=500,
                ),
            }
        )

    return {"repo_url": repo_url, "count": len(commits), "commits": commits}
