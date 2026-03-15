"""Fetch and parse XML sitemaps for the research scraping system."""

import subprocess
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from urllib.parse import urlparse

NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def fetch_sitemap(url: str, timeout: int = 30) -> str:
    """Fetch sitemap XML via curl."""
    result = subprocess.run(
        [
            "curl", "-sS",
            "--max-time", str(timeout),
            "-L",
            "-k",  # allow self-signed/mismatched certs (sitemaps from known domains only)
            "-H", "User-Agent: deuleyville-research/1.0 (+https://github.com/deuley; patrick@deuley.com)",
            url,
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"curl failed ({result.returncode}): {result.stderr.strip()}")
    return result.stdout


def is_sitemap_index(xml_text: str) -> bool:
    """Check if XML is a sitemap index (vs a regular urlset)."""
    return "<sitemapindex" in xml_text[:500]


def parse_sitemap_xml(xml_text: str) -> list[dict]:
    """Parse sitemap XML into a list of {url, lastmod} dicts.

    Handles both <urlset> (with <url> children) and
    <sitemapindex> (with <sitemap> children).
    Returns empty list on malformed XML.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    entries = []

    # Try both <url> and <sitemap> children
    for tag in ("url", "sitemap"):
        for elem in root.findall(f"{{{NS}}}{tag}"):
            loc = elem.find(f"{{{NS}}}loc")
            lastmod = elem.find(f"{{{NS}}}lastmod")
            if loc is not None and loc.text:
                entries.append({
                    "url": loc.text.strip(),
                    "lastmod": lastmod.text.strip() if lastmod is not None and lastmod.text else None,
                })

    return entries


def filter_by_prefix(entries: list[dict], url_prefix: str) -> list[dict]:
    """Keep entries whose URL path contains url_prefix."""
    result = []
    for entry in entries:
        parsed = urlparse(entry["url"])
        # Check against the full netloc+path so domain prefixes work too
        full_path = parsed.netloc + parsed.path
        if url_prefix in full_path:
            result.append(entry)
    return result


def filter_by_age(
    entries: list[dict],
    max_age_days: int,
    reference_date: str | None = None,
) -> list[dict]:
    """Keep entries newer than max_age_days. Entries with no/unparseable lastmod are always kept."""
    if reference_date:
        ref = date.fromisoformat(reference_date)
    else:
        ref = date.today()

    cutoff = ref - timedelta(days=max_age_days)
    result = []

    for entry in entries:
        lastmod = entry.get("lastmod")
        if lastmod is None:
            result.append(entry)
            continue
        try:
            entry_date = date.fromisoformat(lastmod[:10])
        except (ValueError, TypeError):
            # Unparseable — keep it
            result.append(entry)
            continue
        if entry_date >= cutoff:
            result.append(entry)

    return result
