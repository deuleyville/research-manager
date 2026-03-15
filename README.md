# Research Manager

A competitive intelligence and market research workspace. Articles are automatically scraped from monitored company blogs and newsrooms, triaged by Claude, and stored as structured **Company** and **Event** entries in an [Obsidian](https://obsidian.md) vault.

## Using as an Obsidian Vault

Open this repository as a Vault in Obsidian. The knowledge graph lives in `research/`:

- **`research/companies/`** — Company profiles, linked across events
- **`research/events/YYYY/MM/DD/`** — Individual events (funding, launches, partnerships, etc.)
- **`research/sources/`** — Monitored websites and their scraping configs

Wiki-links (`[[Company Name]]`) connect everything. Dangling links are intentional — they anchor the graph before a full profile is written.

## Automated Pipeline

The orchestrator runs the full pipeline unattended: discover new articles → fetch content → triage with Claude → write structured entries.

```bash
# Full pipeline (scout → fetch → process → report)
python3 .claude/scripts/orchestrator/orchestrator.py

# Discover new articles only, no processing
python3 .claude/scripts/orchestrator/orchestrator.py --scout-only

# Single source
python3 .claude/scripts/orchestrator/orchestrator.py --source <slug>
```

Schedule with cron:

```bash
# Daily at 8am — edit run-daily.sh first to set your vault path
crontab -e
0 8 * * * /path/to/research-manager/.claude/scripts/orchestrator/run-daily.sh
```

## Interactive Workflow (Claude Code CLI)

For manual control, use these slash commands inside [Claude Code](https://claude.ai/code):

| Command | What it does |
|---|---|
| `/research-onboard-source <url>` | Add a new blog or newsroom to monitor |
| `/research-scout` | Check all active sources for new articles |
| `/research-processor` | Process queued articles through the intake pipeline |
| `/research-intake <url>` | Ingest a single URL directly |

## Adding a New Source

1. Find the company's blog, newsroom, or press release index page
2. Run `/research-onboard-source <url>` in Claude Code
3. Claude analyzes the sitemap, creates a Source config, and pre-populates the article list
4. Run `/research-scout` to verify discovery works
5. Run `/research-processor` to process any discovered articles

## Requirements

- [Obsidian](https://obsidian.md) for browsing the vault
- [Claude Code](https://claude.ai/code) for interactive commands
- Python 3 for the orchestrator scripts
- An Anthropic API key (set as `ANTHROPIC_API_KEY`)
