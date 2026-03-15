"""Fetch article content from URLs and save to a processing directory.

Tries defuddle first (clean markdown), falls back to curl (raw HTML).
Content files are transient — used between fetch and process phases.
"""

import asyncio
import os
import subprocess
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse


# ---------------------------------------------------------------------------
# Structured result for async fetcher
# ---------------------------------------------------------------------------

@dataclass
class FetchResult:
    path: str | None = None
    status_code: int = 0
    headers: dict[str, str] = field(default_factory=dict)
    latency_seconds: float = 0.0
    error: str | None = None
    retry_after: float | None = None  # parsed Retry-After in seconds


# ---------------------------------------------------------------------------
# Status-code classification
# ---------------------------------------------------------------------------

RETRYABLE_CODES = {408, 429, 500, 502, 503, 504, 522, 524}
PERMANENT_FAILURE_CODES = {403, 404, 410}


# ---------------------------------------------------------------------------
# Retry-After header parsing
# ---------------------------------------------------------------------------

def parse_retry_after(value: str | None) -> float | None:
    """Parse a Retry-After header value.

    Accepts either integer seconds ("120") or an HTTP-date
    ("Wed, 21 Oct 2015 07:28:00 GMT"). Returns float seconds or None.
    """
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None

    # Try integer seconds first
    try:
        return float(int(value))
    except ValueError:
        pass

    # Try HTTP-date
    try:
        dt = parsedate_to_datetime(value)
        delay = dt.timestamp() - time.time()
        return max(delay, 0.0)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Async fetcher
# ---------------------------------------------------------------------------

UA_STRING = "deuleyville-research/1.0 (+https://github.com/deuley; patrick@deuley.com)"


async def async_fetch_article(
    url: str, proc_dir: str, timeout: int = 60
) -> FetchResult:
    """Fetch article content asynchronously. Returns a FetchResult."""
    os.makedirs(proc_dir, exist_ok=True)
    out_path = content_path(proc_dir, url)

    # --- Tier 1: defuddle ---------------------------------------------------
    t0 = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(
            "defuddle", "parse", url, "--md",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            # Fall through to curl tier
            raise
        latency = time.monotonic() - t0

        if proc.returncode == 0 and len(stdout.strip()) > 100:
            with open(out_path, "wb") as f:
                f.write(stdout)
            return FetchResult(
                path=out_path,
                status_code=200,
                latency_seconds=latency,
            )
    except (asyncio.TimeoutError, FileNotFoundError):
        pass

    # --- Tier 2: curl -------------------------------------------------------
    t0 = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(
            "curl", "-sS", "--max-time", str(timeout), "-L",
            "-H", f"User-Agent: {UA_STRING}",
            "-D", "/dev/stderr",
            "-w", "\n%{http_code}\n%{time_total}",
            url,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return FetchResult(
                status_code=0,
                latency_seconds=time.monotonic() - t0,
                error="timeout",
            )

        stdout_text = stdout.decode("utf-8", errors="replace")
        stderr_text = stderr.decode("utf-8", errors="replace")

        # Parse status code and timing from -w output (last two lines)
        lines = stdout_text.rstrip("\n").rsplit("\n", 2)
        if len(lines) >= 3:
            body = lines[0]
            http_code_str = lines[1].strip()
            time_total_str = lines[2].strip()
        elif len(lines) == 2:
            body = ""
            http_code_str = lines[0].strip()
            time_total_str = lines[1].strip()
        else:
            body = stdout_text
            http_code_str = "0"
            time_total_str = "0"

        try:
            status_code = int(http_code_str)
        except ValueError:
            status_code = 0
        try:
            latency = float(time_total_str)
        except ValueError:
            latency = time.monotonic() - t0

        # Parse response headers from stderr for Retry-After
        resp_headers: dict[str, str] = {}
        retry_after: float | None = None
        for line in stderr_text.splitlines():
            if ":" in line:
                key, _, val = line.partition(":")
                key = key.strip()
                val = val.strip()
                if key:
                    resp_headers[key.lower()] = val
        if "retry-after" in resp_headers:
            retry_after = parse_retry_after(resp_headers["retry-after"])

        # Check for success
        if proc.returncode == 0 and 200 <= status_code < 400 and len(body.strip()) > 100:
            with open(out_path, "w") as f:
                f.write(body)
            return FetchResult(
                path=out_path,
                status_code=status_code,
                headers=resp_headers,
                latency_seconds=latency,
                retry_after=retry_after,
            )

        # Non-success
        return FetchResult(
            status_code=status_code,
            headers=resp_headers,
            latency_seconds=latency,
            error=f"curl failed: HTTP {status_code}",
            retry_after=retry_after,
        )

    except FileNotFoundError:
        return FetchResult(
            status_code=0,
            latency_seconds=time.monotonic() - t0,
            error="curl not found",
        )


# ---------------------------------------------------------------------------
# Sync helpers (backward-compatible — replaced in Phase 2)
# ---------------------------------------------------------------------------

def slug_from_url(url: str) -> str:
    """Extract last path segment from URL, stripping trailing slash."""
    path = urlparse(url).path.rstrip("/")
    return path.rsplit("/", 1)[-1]


def content_path(proc_dir: str, url: str) -> str:
    """Return {proc_dir}/{slug}.md where slug comes from slug_from_url."""
    return os.path.join(proc_dir, f"{slug_from_url(url)}.md")


def fetch_article(url: str, proc_dir: str, timeout: int = 60) -> str | None:
    """Fetch article content, write to proc_dir, return file path or None."""
    os.makedirs(proc_dir, exist_ok=True)

    # Tier 1: defuddle
    try:
        result = subprocess.run(
            ["defuddle", "parse", url, "--md"],
            capture_output=True, text=True, timeout=timeout,
        )
        if result.returncode == 0 and len(result.stdout.strip()) > 100:
            out = content_path(proc_dir, url)
            with open(out, "w") as f:
                f.write(result.stdout)
            return out
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass

    # Tier 2: curl
    try:
        result = subprocess.run(
            [
                "curl", "-sS", "--max-time", str(timeout), "-L",
                "-H", f"User-Agent: {UA_STRING}",
                url,
            ],
            capture_output=True, text=True,
        )
        if result.returncode == 0 and len(result.stdout.strip()) > 100:
            out = content_path(proc_dir, url)
            with open(out, "w") as f:
                f.write(result.stdout)
            return out
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass

    return None


def cleanup_content(proc_dir: str, url: str) -> None:
    """Delete the content file for this URL if it exists."""
    path = content_path(proc_dir, url)
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
