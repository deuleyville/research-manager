---
name: research-scout
description: >
  Check monitored sources for new articles. Reads Source files from research/sources/,
  fetches sitemaps or index pages, discovers new article URLs, and updates article lists.
  Run against a single source or all active sources. Use when checking for new content,
  e.g., "scout sources", "check for new articles", "run scout".
---

# Scout

Check monitored sources for new articles and update their article lists.

## Invocation

- `/research-scout` — check all active sources
- `/research-scout <path/to/source.md>` — check a single source
- `/research-scout all` — check all active sources (explicit)

## Step-by-Step Flow

### 1. Determine targets

If a specific source file path is given, use that single file.

Otherwise, glob `research/sources/*.md` and read each file's frontmatter. Filter to only sources with `active: true`.

### 2. For each source

#### a. Parse the Source file

Read the file and extract:
- `url` from frontmatter — the sitemap URL or index page
- `script` from frontmatter — optional custom extraction script
- `## Articles` section — parse all URLs from the `- [Title](URL): description` entries into a known URL set
- Scraping Recipe from `## Notes` — especially `method`, `url_prefix`, and `sitemap_url`

#### b. Fetch and extract article links

**Preferred: Sitemap method** (default for all sources)

1. Fetch the sitemap: `curl -sL "<sitemap_url>" -o /private/tmp/claude-501/scout-sitemap.xml`
2. If the sitemap is a sitemap index (contains `<sitemap>` tags), fetch the relevant child sitemap(s)
3. Extract all `<loc>` URLs matching the `url_prefix` pattern
4. Derive titles from URL slugs (replace hyphens with spaces, title-case)

**Fallback: HTML method**

Only if the site has no sitemap or the recipe specifies `method: html`:
1. Fetch the index page: `curl -sL --compressed "<url>" -o /private/tmp/claude-501/scout-page.html`
2. Extract links matching the `link_selector` pattern
3. Resolve relative URLs against `base_url`

**Custom script:**

If `script` is set and the file exists, run it:
```bash
python3 <script_path> <source_url>
```
The script should output one `URL\tTitle` per line.

#### c. Filter known URLs

Compare extracted URLs against the known URL set from the Articles section.
Any URL already in the list is skipped.

#### d. Update the Source file

For each new article found:
- Prepend to the `## Articles` section in reverse-chronological order
- Use llms.txt format: `- [Title](URL)`
- Titles derived from slugs are fine — the processor fetches full content anyway

Update `last_checked: <today's date YYYY-MM-DD>` in frontmatter.

#### e. Log observations

If anything noteworthy happened during scraping, append to `## Notes` (below the Scraping Recipe):
- Minor issues: "2026-03-08: Only 5 articles found, usually 10 — possible pagination change"
- New patterns observed: "2026-03-08: Site now uses /press-release/ prefix in addition to /news/"

### 3. Failure handling

If scraping fundamentally fails for a source:
- **Zero results** when articles were previously found
- **Fetch failure** (HTTP error, DNS failure, timeout)
- **Structural mismatch** (no links match the expected pattern at all)

Then:
1. Set `active: false` in frontmatter
2. Log the failure in `## Notes` with the date and error details
3. **Do NOT attempt to modify the Scraping Recipe** — that's the onboarding skill's job
4. Report to the user that this source needs re-onboarding

If scraping succeeds but with fewer results than usual, log an observation but continue normally.

### 4. Report

Summarize results:
- Per source: number of new articles found, or "no new articles"
- Any sources deactivated due to failures
- Total new articles across all sources

## Rate Limiting

Be considerate of network traffic against source sites:
- **Sitemaps are lightweight** — one small XML fetch per source per scout run. This is the primary reason to prefer sitemaps.
- **Space requests between sources** — when scouting multiple sources, don't blast them all in parallel. Process sequentially with natural pacing.
- **Never fetch article content** — that's the processor's job. The scout only fetches sitemaps/index pages.
- **Respect robots.txt in spirit** — sitemaps are explicitly published for discovery. Don't crawl pages that aren't in the sitemap or index.

## Time Scoping

- **Automated runs**: Only add articles to the work queue that are less than **30 days old** (based on `<lastmod>` in sitemap, or position on index page). Older URLs discovered in sitemaps should still be added to the Articles list for dedup purposes but marked with a comment so the processor skips them.
- **Initial onboarding**: The onboard skill handles time scoping separately (1 year max).

## Important Rules

- **NEVER modify the `### Scraping Recipe` section.** Small observations go in Notes as dated entries. Fundamental breakage triggers deactivation.
- The Articles list is the single source of truth for what has been seen. If a URL is in the list, it's been discovered.
- Preserve the existing article list order — new articles go at the top.
- If a source has no Scraping Recipe in Notes, report it and skip (needs onboarding).
- **Prefer sitemap over HTML scraping.** Sitemaps are standardized, reliable, lightweight, and avoid JS rendering issues entirely.
- Write temp files to `/private/tmp/claude-501/` (sandbox-writable) not `$TMPDIR`.
