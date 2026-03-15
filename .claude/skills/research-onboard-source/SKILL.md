---
name: research-onboard-source
description: >
  Onboard a new source for the research scraping system. Takes a blog, newsroom,
  or PR index page URL, analyzes its structure, creates a Source file with scraping
  recipe, and pre-populates the article list. Use when adding a new website to monitor
  for research content, e.g., "add this newsroom", "monitor this blog", "onboard source".
---

# Onboard Source

Set up a new Source for the research scraping system. Analyzes a website's structure,
builds a scraping recipe, and creates a Source file pre-populated with existing articles.

## Invocation

`/research-onboard-source <url>` — where URL is a blog index, newsroom page, or PR feed

## Fallback Chain

Work through these methods **in order**, stopping as soon as one yields 3+ real article URLs. Never skip ahead — each step is cheaper and more reliable than the next.

```
1. Sitemap          → lightweight, no JS, structured dates
2. HTML (curl)      → works for server-rendered pages
3. Jina Reader      → JS-rendered pages that block curl
4. Web search       → last resort when URL structure is unknown (max 2 searches)
5. Give up cleanly  → document why in Notes, mark active: false
```

---

## Step-by-Step Flow

### Step 1 — Sitemap (preferred)

```bash
curl -sL "<domain>/sitemap.xml" -o /private/tmp/claude-501/source-sitemap.xml
```

Parse the result:
- If it's a **sitemap index**, look for a child matching `post-sitemap`, `news-sitemap`, `blog-sitemap`, or `press-sitemap` in the URL. Fetch that child.
- Extract all URLs and filter to those matching the article path pattern (e.g. `/news/`, `/blog/`, `/press-releases/`).
- If 3+ URLs found → **use this method**, proceed to Step 4 (Test).
- If 0 results but sitemap exists → the `url_prefix` filter may be too strict. Try relaxing it or try a different child sitemap. If still 0 → fall through to Step 2.
- If no sitemap at all (404/empty) → fall through to Step 2.

Also try common sitemap variations if `sitemap.xml` fails:
```bash
curl -sL "<domain>/sitemap_index.xml"
curl -sL "<domain>/news-sitemap.xml"
curl -sL "<domain>/post-sitemap.xml"
```

### Step 2 — HTML via curl

```bash
curl -sL --compressed "<url>" -o /private/tmp/claude-501/source-page.html
```

Read the HTML and identify:
- All `<a href>` links that look like article URLs (match the path pattern of the newsroom/blog)
- Title: from link text, adjacent `<h2>`/`<h3>`, or `title` attribute
- Base URL for resolving relative links

If 3+ article URLs found → **use this method**, proceed to Step 4 (Test).
If the HTML is empty, a login wall, or contains no article links → fall through to Step 3.

### Step 3 — Jina Reader (JS-rendered fallback)

Use the WebFetch tool with the Jina Reader URL:
```
https://r.jina.ai/<original-url>
```

Jina renders the page and returns clean markdown. Extract article URLs from the markdown links.

If 3+ article URLs found → **use `method: jina`**, proceed to Step 4 (Test).
If still nothing → fall through to Step 4 (Web Search).

### Step 4 — Web Search (last resort, max 2 searches)

**Only reach here if Steps 1–3 all failed.** Use the WebSearch tool.

**Search 1**: `"<Company Name>" newsroom OR "press releases" OR blog site:<domain>`
**Search 2** (only if Search 1 fails): `"<Company Name>" quantum news announcements 2024 OR 2025`

From search results, identify a candidate URL for their news/blog/press section. Go back to Step 1 with the new URL.

**Hard stop**: If both searches fail to surface a working news URL, do **not** search further. Proceed to Step 5.

### Step 5 — Test the extraction

For sitemap: verify 3 article URLs resolve:
```bash
curl -sI "<article_url>" | head -1
```

For HTML/Jina: extract 5–10 URLs, verify at least 3 return HTTP 200.

If fewer than 3 resolve → try the next fallback method. If all methods exhausted → Step 6.

### Step 6 — Ask the user (new sources only)

For **new** sources, present extracted articles and confirm:
- **Name**: suggested default based on domain
- **Companies**: which company wiki-links to associate
- **Tags**: industry tags (e.g. `industry/quantum-computing`)
- **Schedule**: `daily` or `weekly`

For **re-onboarding** existing sources, skip this step — use the existing frontmatter values.

### Step 7 — Write the Source file

Write to `research/sources/<slug>.md`:

```
---
type: Source
name: <name>
url: <source URL>
schedule: daily
active: true
last_updated: <YYYY-MM-DD>
last_checked: <YYYY-MM-DD>
script:
companies: ["[[Company]]"]
tags: [industry/quantum-computing]
---
## Notes

### Scraping Recipe
- method: <sitemap|html|jina>
- sitemap_url: <full sitemap URL>
- url_prefix: <URL path prefix, e.g. /news/>
- base_url: <base URL for resolving relative links>

## Articles

- [Article Title](https://full-url)
...
```

If **no method worked**, still write the file but set `active: false` and document exactly what was tried and why it failed in `## Notes`. This preserves the attempt and makes it easy to retry later.

### Step 8 — Pre-populate article list

**Time scoping**: Last **1 year** only. Older articles are excluded — they predate the system and won't be processed.

- Sitemap: filter by `<lastmod>` if available; otherwise include all (sitemaps are usually recent)
- HTML/Jina: include all found (typically only shows recent content anyway)
- Cap at **50 articles** per source to avoid flooding the queue on first intake

---

## Important Notes

- **Work through the fallback chain — don't skip steps.** A working Jina source is far better than a broken sitemap recipe.
- **Max 2 web searches total.** If they don't surface a clear URL, give up cleanly. Infinite search loops are worse than an honest failure.
- **active: false is a valid outcome.** Some sites are paywalled, require login, or just don't have public article feeds. Document this clearly.
- Pre-populating the article list is critical — without it, the first scout run floods the processor.
- The `## Notes` section is a living document. Document every quirk, failed attempt, and workaround.
- Write temp files to `/private/tmp/claude-501/` (sandbox-writable) not `$TMPDIR`.
