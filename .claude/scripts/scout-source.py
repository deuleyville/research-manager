#!/usr/bin/env python3
"""Scout a single source: fetch sitemap, extract articles, update source file.

Usage:
    python3 scout-source.py <source-file.md>
    python3 scout-source.py <source-file.md> --dry-run   # show what would be added
"""

import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from urllib.parse import urlparse

VAULT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def parse_frontmatter(text):
    """Extract frontmatter dict from markdown text."""
    m = re.match(r'^---\n(.*?)\n---', text, re.DOTALL)
    if not m:
        return {}
    fm = {}
    for line in m.group(1).splitlines():
        if ':' in line:
            key, _, val = line.partition(':')
            fm[key.strip()] = val.strip()
    return fm


def parse_recipe(text):
    """Extract scraping recipe from ## Notes > ### Scraping Recipe."""
    recipe = {}
    in_recipe = False
    for line in text.splitlines():
        if '### Scraping Recipe' in line:
            in_recipe = True
            continue
        if in_recipe:
            if line.startswith('###') or line.startswith('## '):
                break
            m = re.match(r'^- (\w+(?:_\w+)*):\s*(.*)', line)
            if m:
                recipe[m.group(1)] = m.group(2).strip()
    return recipe


def parse_existing_urls(text):
    """Extract all URLs from the ## Articles section."""
    urls = set()
    in_articles = False
    for line in text.splitlines():
        if line.strip() == '## Articles':
            in_articles = True
            continue
        if in_articles and line.startswith('## '):
            break
        if in_articles:
            m = re.search(r'\]\((https?://[^)]+)\)', line)
            if m:
                urls.add(m.group(1))
    return urls


def fetch_sitemap(url):
    """Fetch sitemap XML content."""
    result = subprocess.run(
        ['curl', '-sL', '-A', 'research-bot/1.0 (vault indexer)', url],
        capture_output=True, text=True, timeout=30
    )
    return result.stdout


def is_sitemap_index(xml_text):
    """Check if XML is a sitemap index."""
    return '<sitemapindex' in xml_text[:500]


def parse_sitemap_entries(xml_text):
    """Parse sitemap XML and return list of {url, lastmod} dicts."""
    entries = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return entries

    # Handle both urlset and sitemapindex
    for tag in ['url', 'sitemap']:
        for elem in root.findall(f'{{{SITEMAP_NS}}}{tag}'):
            loc = elem.find(f'{{{SITEMAP_NS}}}loc')
            lastmod = elem.find(f'{{{SITEMAP_NS}}}lastmod')
            if loc is not None and loc.text:
                entry = {'url': loc.text.strip()}
                if lastmod is not None and lastmod.text:
                    entry['lastmod'] = lastmod.text.strip()
                entries.append(entry)
    return entries


def title_from_slug(url):
    """Derive readable title from URL slug."""
    path = urlparse(url).path.rstrip('/')
    slug = path.split('/')[-1] if '/' in path else path
    return slug.replace('-', ' ').title()


def filter_by_prefix(entries, prefix):
    """Filter entries whose URL path starts with prefix."""
    filtered = []
    for e in entries:
        parsed = urlparse(e['url'])
        if parsed.path.startswith(prefix):
            # Skip index pages (exact prefix match or prefix + trailing slash only)
            path = parsed.path.rstrip('/')
            prefix_clean = prefix.rstrip('/')
            if path != prefix_clean:
                filtered.append(e)
    return filtered


def append_articles_to_source(source_path, articles, source_text):
    """Update the source file with new articles prepended after ## Articles."""
    lines = source_text.splitlines(True)
    insert_idx = None
    for i, line in enumerate(lines):
        if line.strip() == '## Articles':
            insert_idx = i + 1
            break

    if insert_idx is None:
        print("ERROR: No ## Articles section found")
        return

    # Build article lines
    article_lines = []
    for title, url in articles:
        article_lines.append(f"- [{title}]({url})\n")

    # Insert after ## Articles heading (skip blank line if present)
    if insert_idx < len(lines) and lines[insert_idx].strip() == '':
        insert_idx += 1

    new_lines = lines[:insert_idx] + article_lines + lines[insert_idx:]

    # Update last_checked in frontmatter
    new_text = ''.join(new_lines)
    today = date.today().isoformat()
    new_text = re.sub(r'last_checked:.*', f'last_checked: {today}', new_text)

    with open(source_path, 'w') as f:
        f.write(new_text)


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 scout-source.py <source-file.md> [--dry-run]")
        sys.exit(1)

    source_path = sys.argv[1]
    if not os.path.isabs(source_path):
        source_path = os.path.join(VAULT_ROOT, source_path)

    dry_run = '--dry-run' in sys.argv

    with open(source_path, 'r') as f:
        source_text = f.read()

    fm = parse_frontmatter(source_text)
    recipe = parse_recipe(source_text)
    existing_urls = parse_existing_urls(source_text)

    name = fm.get('name', os.path.basename(source_path))
    sitemap_url = recipe.get('sitemap_url')
    url_prefix = recipe.get('url_prefix', '')
    method = recipe.get('method', 'sitemap')

    if not sitemap_url:
        print(f"ERROR: No sitemap_url in recipe for {name}")
        sys.exit(1)

    print(f"Scouting: {name}")
    print(f"  Sitemap: {sitemap_url}")
    print(f"  URL prefix: {url_prefix}")
    print(f"  Known articles: {len(existing_urls)}")

    # Fetch sitemap
    xml_text = fetch_sitemap(sitemap_url)
    if not xml_text or len(xml_text) < 50:
        print(f"ERROR: Failed to fetch sitemap for {name}")
        sys.exit(1)

    # Handle sitemap index
    if is_sitemap_index(xml_text):
        print("  Sitemap index detected, fetching children...")
        index_entries = parse_sitemap_entries(xml_text)
        # Filter to post-sitemaps if present, otherwise take all
        post_sitemaps = [e for e in index_entries if 'post-sitemap' in e['url']]
        children = post_sitemaps[:3] if post_sitemaps else index_entries[:5]
        all_entries = []
        for child in children:
            print(f"    Fetching child: {child['url']}")
            child_xml = fetch_sitemap(child['url'])
            if child_xml:
                all_entries.extend(parse_sitemap_entries(child_xml))
        entries = all_entries
    else:
        entries = parse_sitemap_entries(xml_text)

    print(f"  Total sitemap entries: {len(entries)}")

    # Filter by prefix
    if url_prefix:
        entries = filter_by_prefix(entries, url_prefix)
        print(f"  After prefix filter: {len(entries)}")

    # Diff against known URLs
    new_entries = [e for e in entries if e['url'] not in existing_urls]
    print(f"  New articles: {len(new_entries)}")

    if not new_entries:
        print("  No new articles found.")
        # Still update last_checked
        if not dry_run:
            today = date.today().isoformat()
            updated = re.sub(r'last_checked:.*', f'last_checked: {today}', source_text)
            with open(source_path, 'w') as f:
                f.write(updated)
        return

    # Build article list
    articles = []
    for entry in new_entries:
        title = title_from_slug(entry['url'])
        articles.append((title, entry['url']))

    if dry_run:
        print("\n  Would add:")
        for title, url in articles[:10]:
            print(f"    - [{title}]({url})")
        if len(articles) > 10:
            print(f"    ... and {len(articles) - 10} more")
    else:
        append_articles_to_source(source_path, articles, source_text)
        print(f"  Updated {source_path}")


if __name__ == "__main__":
    main()
