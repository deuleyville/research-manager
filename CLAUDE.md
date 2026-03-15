# Research Manager Vault

This is a standalone Obsidian knowledge vault and Claude Code workspace for competitive intelligence and market research. It monitors company blogs and newsrooms, triages articles, and creates structured Company and Event entries with wiki-link cross-references.

## Vault Structure

```
research-manager/
├── research/
│   ├── companies/     ← Company profiles (stubs encouraged)
│   ├── events/        ← Event entries organized by date (YYYY/MM/DD/slug.md)
│   └── sources/       ← Monitored website configs with scraping recipes
│       └── _proc/     ← Transient orchestrator working dir (gitignored)
└── _meta/
    └── templates/     ← Obsidian templates for Company, Event, Source
```

## Entity Types

### Company (`research/companies/<slug>.md`)
Organization profiles. **Stubs are encouraged** — a file with just a name still anchors the wiki-link graph. Fields: `name`, `type: Company`, `website`, `description`, `tags`, `founded`, `hq`. Detailed profiles add `products`, `partnerships`, `funding`, `notes`.

### Event (`research/events/YYYY/MM/DD/<slug>.md`)
Single occurrences: funding rounds, partnerships, product launches, acquisitions, research milestones, leadership changes. The date is in the **directory path**, not the filename. `source_url` in frontmatter is the canonical dedup key — never create two events with the same `source_url`.

Frontmatter fields: `type: Event`, `title`, `date`, `source_url`, `companies` (list of `"[[Company]]"` wikilinks), `tags`.

### Source (`research/sources/<slug>.md`)
A monitored website with a scraping recipe (sitemap URL, URL filter pattern, age filter) and a running list of discovered article URLs with their processing state.

Frontmatter fields: `type: Source`, `name`, `slug`, `url`, `sitemap_url`, `url_filter`, `status` (`active`/`paused`), `last_scouted`.

## Interactive Workflow

```
/research-onboard-source <url>   Add a new site to monitor
/research-scout                  Check all active sources for new articles
/research-processor              Process unscraped articles through intake pipeline
/research-intake <url>           Process a single URL directly
```

## Automated Workflow

```bash
# Full pipeline (scout → fetch → process → report)
python3 .claude/scripts/orchestrator/orchestrator.py

# Discover only (no processing)
python3 .claude/scripts/orchestrator/orchestrator.py --scout-only

# Single source
python3 .claude/scripts/orchestrator/orchestrator.py --source <slug>
```

The orchestrator runs unattended. Results are written to `research/sources/_proc/last-run.json`. Schedule with cron using `.claude/scripts/orchestrator/run-daily.sh`.

## Design Principles

- **Sitemaps over HTML scraping** — standardized, lightweight, bypasses JS rendering
- **Stubs over gaps** — every mentioned company gets at least a stub profile
- **Never guess** — blank fields are always better than inferred values
- **Rate limit everything** — 5–10s between sitemaps, 20–40s between article fetches
- **Dangling wiki-links are intentional** — they pre-connect the knowledge graph before profiles are filled in
- **`source_url` is sacred** — it's the dedup key for events; never omit it

## Tag Taxonomy

**Event classification:**
`event/funding`, `event/acquisition`, `event/product-launch`, `event/partnership`, `event/earnings`, `event/leadership-change`, `event/expansion`, `event/research-milestone`

**Industry tags:**
`industry/quantum-computing`, `industry/hpc`, `industry/cloud`, `industry/pharma`, `industry/finance`, `industry/defense`, `industry/ai`

**Technology tags:**
`tech/trapped-ion`, `tech/superconducting`, `tech/photonic`, `tech/neutral-atom`, `tech/annealing`, `tech/error-correction`

## Search and Navigation

- **Company profiles** → `research/companies/` — alphabetical slugs
- **Recent events** → `research/events/YYYY/MM/` — browse by date
- **Active sources** → `research/sources/` — grep `status: active`
- **Last orchestrator run** → `research/sources/_proc/last-run.json`
- **Queue state** → `research/sources/_proc/queue.json`

## Onboarding a New Source

1. Find the company's blog, newsroom, or press release index page
2. Run `/research-onboard-source <url>`
3. The skill analyzes the sitemap, creates a Source file with a scraping recipe, and pre-populates the article list
4. Run `/research-scout` to verify discovery works
5. Run `/research-processor` to process any discovered articles

## Tools

- Always use the `defuddle` skill instead of `webfetch` to minimize token usage; fall back to `webfetch` when content won't load.
- When referencing external web sources, link to the external source as an inline citation.

## Content Rules

- Do not create arbitrary markdown files — follow the Company/Event/Source entity patterns
- Preserve YAML frontmatter — it powers Obsidian database views
- Use `[[wiki-links]]` for internal cross-references between companies and events
- Links in frontmatter use the `"[[Name]]"` format for proper Obsidian parsing
- `research/sources/_proc/` is transient — never commit files from it
