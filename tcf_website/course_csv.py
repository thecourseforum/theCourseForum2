"""Download one semester CSV from public thecourseforum/tCF-data into fetched/.

Shared by ``manage.py fetch_data`` and ``scripts/fetch_course_csv.py``.
Does not call SIS.
"""

from __future__ import annotations

import csv
import os
import re
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse, urlunparse
from urllib.request import Request, urlopen

COURSE_DATA_REPO_URL = "https://github.com/thecourseforum/tCF-data.git"
COURSE_DATA_REPO_BRANCH = "main"
ALLOWED_BRANCHES = frozenset({"main"})

REPO_ROOT = Path(__file__).resolve().parents[1]
DEST_DIR = REPO_ROOT / "fetched"

_GITHUB_REPO = re.compile(
    r"(?:github\.com[:/]|github\.com/)(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$"
)


class CourseCsvError(Exception):
    """Download or validation failure for a course-data CSV."""


def redact_repo_url(repo_url: str) -> str:
    """Strip userinfo so tokens never appear in logs."""
    parsed = urlparse(repo_url)
    if not parsed.username and not parsed.password:
        return repo_url
    host = parsed.hostname or "github.com"
    if parsed.port:
        host = f"{host}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=host))


def resolve_repo_settings() -> tuple[str, str]:
    """Return ``(repo_url, branch)`` from env or defaults."""
    repo_url = (
        os.environ.get("COURSE_DATA_REPO_URL", "").strip() or COURSE_DATA_REPO_URL
    )
    branch = (
        os.environ.get("COURSE_DATA_REPO_BRANCH", "").strip() or COURSE_DATA_REPO_BRANCH
    )
    if branch not in ALLOWED_BRANCHES:
        raise CourseCsvError(
            f"COURSE_DATA_REPO_BRANCH {branch!r} is not allowed "
            f"(allowed: {', '.join(sorted(ALLOWED_BRANCHES))})"
        )
    return repo_url, branch


def raw_download(
    repo_url: str, branch: str, git_path: str, *, user_agent: str
) -> bytes:
    """Fetch one file from a GitHub repo over HTTPS (no local .git, no git binary)."""
    parsed = urlparse(repo_url)
    token = None
    if parsed.password:
        token = parsed.password
    elif parsed.username and parsed.username != "git":
        token = parsed.username

    match = _GITHUB_REPO.search(repo_url)
    if match is None:
        raise CourseCsvError(
            "COURSE_DATA_REPO_URL must be a github.com URL "
            f"(got {redact_repo_url(repo_url)!r})"
        )
    owner, repo = match.group("owner"), match.group("repo")
    raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{git_path}"
    headers = {"User-Agent": user_agent}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(raw_url, headers=headers)
    try:
        with urlopen(request, timeout=60) as response:
            return response.read()
    except HTTPError as error:
        raise CourseCsvError(f"download failed ({error.code}): {raw_url}") from error
    except URLError as error:
        raise CourseCsvError(f"download failed: {error.reason}") from error


def download_semester_csv(semester: str, *, user_agent: str) -> tuple[Path, str, int]:
    """Download ``data/<year>_<season>.csv`` into ``DEST_DIR``.

    Returns ``(dest_path, git_path, row_count)``.
    """
    repo_url, branch = resolve_repo_settings()
    year, _, season = semester.partition("_")
    filename = f"{year}_{season.lower()}.csv"
    git_path = f"data/{filename}"
    payload = raw_download(repo_url, branch, git_path, user_agent=user_agent)

    DEST_DIR.mkdir(exist_ok=True)
    dest = DEST_DIR / filename
    # Unique per run so overlapping fetches cannot clobber each other's payload.
    fd, tmp_name = tempfile.mkstemp(prefix=f".{filename}.", suffix=".tmp", dir=DEST_DIR)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        tmp.write_bytes(payload)
        with tmp.open(encoding="utf-8", newline="") as handle:
            row_count = sum(1 for _ in csv.DictReader(handle))
        if row_count == 0:
            raise CourseCsvError(
                f"{git_path} has no usable sections "
                "(empty or header-only CSV); left existing file alone"
            )
        tmp.replace(dest)
    finally:
        if tmp.exists():
            tmp.unlink()
    return dest, git_path, row_count
