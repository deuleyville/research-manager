---
name: research-processor
description: >
  Process unscraped articles from source feeds. Reads Source files, identifies articles
  that don't yet have corresponding events, and feeds them through research-intake with
  pre-seeded metadata. Use when processing new articles, e.g., "process sources",
  "run processor", "intake new articles".
---

# Processor

Process unscraped articles from Source feeds through the research-intake pipeline.

## Invocation

- `/research-processor` — process all active sources
- `/research-processor <path/to/source.md>` — process a single source
- `/research-processor all` — process all active sources (explicit)

## Step-by-Step Flow

### 1. Determine targets

If a specific source file path is given, use that single file.

Otherwise, glob `research/sources/*.md` and read each file's frontmatter. Filter to only sources with `active: true`.

### 2. Build the work queue

For each source file:

#### a. Parse the Source file

Read the file and extract:
- `companies` from frontmatter — default company wiki-links
- `tags` from frontmatter — default tags
- `## Articles` section — extract all URLs from `- [Title](URL): description` entries

#### b. Check each URL against existing events

For each article URL, check if an event already exists with this source_url:
```
Grep for the URL in research/events/ frontmatter (searches recursively through YYYY/MM/DD/ subdirectories)
```

Specifically, search for `source_url: <url>` across all files in `research/events/` (recursive grep handles the subdirectory structure).

URLs with no matching event are **unprocessed** and go into the work queue.

#### c. Also check the Sources section

Some events may have the URL in their `## Sources` section rather than `source_url` frontmatter (from older intake runs or manual additions). Check for this too to avoid duplicates.

### 3. Pre-fetch article content

Before dispatching any articles to research-intake, fetch all article content in the main context. This is required because background agents cannot obtain sandbox bypass for network access.

For each unprocessed URL:
1. Fetch the article using `defuddle parse <url> --md` (primary) or `WebFetch` (fallback)
2. Store the markdown content keyed by URL
3. If the fetch fails, log the URL and error, skip it

### 4. Process the work queue

For each successfully fetched article, invoke the research-intake skill with:
- The **pre-fetched markdown content** (not the URL — the content is already fetched)
- `--companies` set to the Source file's `companies` value
- `--tags` set to the Source file's `tags` value
- `--source-url` set to the article URL

Process articles **sequentially**, not in parallel. Each article goes through the full triage -> company/event pipeline before the next one starts.

If an article fails during intake (triage returns nothing actionable, agent error), log it and continue to the next article. Do not stop the entire queue for one failure.

### 5. Report

Summarize results:
- Per source: number of articles processed, events created, companies created/updated
- Any articles that failed processing (with URL and error)
- Any sources with zero unprocessed articles ("already up to date")

## Rate Limiting

- Process articles **sequentially** — never fetch multiple articles from the same domain in parallel.
- Add a natural pause between fetches (the sequential triage/dispatch cycle provides this inherently).
- If processing many articles from a single source, consider batching (e.g., process 10 at a time across sessions rather than 50 in one run).

## Important Notes

- The processor does NOT fetch or scout for new URLs. That's the scout's job. The processor only works with URLs already in the Source file's article list.
- Dedup is based on `source_url` in event frontmatter. This is why `source_url` must always be set on events.
- Pre-seeded companies and tags from the Source file ensure that all articles from a given source always get tagged with the appropriate associations, even if the triage agent doesn't pick them up from the article text.
- Processing is sequential to give each article full context and avoid overwhelming any single source domain with rapid requests.
- All article content MUST be fetched in the main context before dispatching to agents. Background agents cannot get sandbox bypass for network access. This is a hard constraint of the Claude Code sandbox model.
