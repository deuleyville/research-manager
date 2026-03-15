#!/usr/bin/env python3
"""Batch-import sources and company stubs from companies.csv.

Generates:
- research/sources/<slug>.md for each company with a news_url
- research/companies/<slug>.md stub for each company

Skips: IonQ (that's us), example-company, companies with no news_url (for sources).
Deduplicates OQC / Oxford Quantum Circuits (same domain).
"""

import csv
import os
import re
from datetime import date
from urllib.parse import urlparse

VAULT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SOURCES_DIR = os.path.join(VAULT_ROOT, "research", "sources")
COMPANIES_DIR = os.path.join(VAULT_ROOT, "research", "companies")
CSV_PATH = os.path.join(VAULT_ROOT, "companies.csv")
TODAY = date.today().isoformat()

# Companies to skip (us, placeholder)
SKIP = {"IonQ Inc", "example-company"}

# Dedup: OQC and Oxford Quantum Circuits share the same domain
# Keep Oxford Quantum Circuits (more complete entry with ir_url), skip OQC
DEDUP_SKIP = {"OQC"}


def slugify(name: str) -> str:
    """Convert company name to kebab-case slug."""
    # Handle parenthetical aliases
    name = re.sub(r'\s*\(.*?\)', '', name)
    slug = name.lower().strip()
    slug = re.sub(r'[^a-z0-9\s-]', '', slug)
    slug = re.sub(r'\s+', '-', slug)
    slug = re.sub(r'-+', '-', slug)
    return slug.strip('-')


def extract_url_prefix(news_url: str) -> str:
    """Derive the URL path prefix from a news/blog URL."""
    parsed = urlparse(news_url)
    path = parsed.path.rstrip('/')
    if path:
        return path + '/'
    return '/'


def extract_domain(url: str) -> str:
    """Get the base domain URL (scheme + netloc)."""
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def generate_source_file(name: str, slug: str, company_url: str,
                         news_url: str, ir_url: str = "") -> str:
    """Generate a Source markdown file."""
    domain = extract_domain(news_url)
    sitemap_url = f"{domain}/sitemap.xml"
    url_prefix = extract_url_prefix(news_url)

    notes_extra = ""
    if ir_url:
        notes_extra = f"\n\n### Investor Relations\n- URL: {ir_url}"

    return f"""---
type: Source
name: {name}
url: {news_url}
schedule: daily
active: true
last_updated: {TODAY}
last_checked:
script:
companies: ["[[{name}]]"]
tags: [industry/quantum-computing]
---
## Notes

### Scraping Recipe
- method: sitemap
- sitemap_url: {sitemap_url}
- url_prefix: {url_prefix}
- base_url: {domain}
{notes_extra}
## Articles

"""


def generate_company_stub(name: str, website: str) -> str:
    """Generate a Company stub markdown file."""
    return f"""---
type: Company
name: {name}
founded:
hq:
website: {website}
funding_status:
parent_company:
tags: [industry/quantum-computing]
date_added: {TODAY}
---
## Overview

%% What does this company do? What are their key products or services? %%

## Key Facts

%% Notable details: funding rounds, major customers, competitive position, recent developments %%


---
## News & Events
![[Events.base#Company Events]]


---

## Sources

"""


def main():
    os.makedirs(SOURCES_DIR, exist_ok=True)
    os.makedirs(COMPANIES_DIR, exist_ok=True)

    sources_created = 0
    companies_created = 0
    skipped = []

    with open(CSV_PATH, newline='') as f:
        reader = csv.DictReader(f)
        for row in reader:
            name = row['file name'].strip()
            company_url = row['url'].strip()
            news_url = row['news_url'].strip()
            ir_url = row.get('ir_url', '').strip()

            if name in SKIP or name in DEDUP_SKIP:
                skipped.append(f"{name} (skip list)")
                continue

            slug = slugify(name)

            # Always create company stub if it doesn't exist
            company_path = os.path.join(COMPANIES_DIR, f"{slug}.md")
            if not os.path.exists(company_path):
                with open(company_path, 'w') as cf:
                    cf.write(generate_company_stub(name, company_url))
                companies_created += 1

            # Create source file only if news_url exists
            if not news_url:
                skipped.append(f"{name} (no news_url)")
                continue

            source_path = os.path.join(SOURCES_DIR, f"{slug}.md")
            if os.path.exists(source_path):
                skipped.append(f"{name} (source already exists)")
                continue

            with open(source_path, 'w') as sf:
                sf.write(generate_source_file(name, slug, company_url,
                                              news_url, ir_url))
            sources_created += 1

    print(f"\nResults:")
    print(f"  Sources created: {sources_created}")
    print(f"  Company stubs created: {companies_created}")
    print(f"  Skipped: {len(skipped)}")
    for s in skipped:
        print(f"    - {s}")


if __name__ == "__main__":
    main()
