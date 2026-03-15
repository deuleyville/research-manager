---
name: research-intake
description: >
  Ingest research content into the Obsidian vault. Accepts a URL or markdown file path,
  triages the content to identify companies and events, and creates/updates structured
  entries. Use when the user shares a URL to research, points at a markdown file for
  intake, or says "ingest", "research", "add this company", "log this article", etc.
---

# Research Intake

Process a URL or markdown file into structured research entries (Companies and Events)
in the Obsidian vault.

## Invocation

- `/research-intake <url>` — fetch and process a URL
- `/research-intake <path/to/file.md>` — process an existing markdown file

### Optional parameters (used by the processor, not typically by humans)

- `--companies "[[Co1]]","[[Co2]]"` — pre-seeded company associations
- `--tags tag1,tag2` — pre-seeded tags to include on events
- `--source-url <url>` — canonical source URL for event frontmatter (defaults to the input URL)

## Step-by-Step Flow

### 1. Acquire the content

**If the input is a URL:**

Try each tier in order, advancing only when the previous tier fails (errors, binary/garbled output, empty result, or < 200 characters of content):

1. **Tier 1: defuddle** (clean markdown extraction)
   ```bash
   defuddle parse <url> --md
   ```

2. **Tier 2: Jina Reader API** (handles JS-rendered pages, anti-bot)
   ```bash
   curl -s "https://r.jina.ai/<url>"
   ```
   Returns clean markdown. Free tier: 10M tokens, 100 RPM.

3. **Tier 3: WebFetch** — If defuddle and Jina both fail, use the WebFetch tool:
   ```
   WebFetch(url, "Extract the full article text as markdown. Include: headline, date, all company and organization names mentioned, key facts and details. Return complete content, not a summary.")
   ```

4. **Last resort:** Report the error and suggest the user save the page as markdown manually.

**Failure detection between tiers:** content length < 200 characters, non-UTF8/binary bytes in output, HTTP errors, or empty result.

Store the URL as the source reference regardless of which method succeeds.

**If the input is a markdown file path:**

Read the file using the Read tool. Store the file path as the source reference.

### 2. Run triage

Invoke the triage agent (`.claude/agents/triage-agent.md`) using the Agent tool with:
- `content`: the markdown text from step 1
- `source`: the URL or file path
- `pre_seeded_companies`: from `--companies` flag if provided
- `pre_seeded_tags`: from `--tags` flag if provided

The triage agent returns a JSON object with two sections:

- `all_companies`: every company mentioned in the content, with name, slug, and status (new/existing). This is the comprehensive list used for wiki-linking.
- `dispatches`: payloads for subagent work (company creates/updates, event creates/updates). Only companies with substantial detail get dispatches — passing mentions become dangling wiki-links.

### 3. Dispatch subagents

For each payload in the `dispatches` array:

**If `entity_type` is `company`:**

Invoke the company agent (`.claude/agents/company-agent.md`) using the Agent tool with:
- `action`: from the payload
- `target_file`: from the payload
- `content_snippet`: from the payload
- `source`: the original URL or file path

**If `entity_type` is `event`:**

Invoke the event agent (`.claude/agents/event-agent.md`) using the Agent tool with:
- `action`: from the payload
- `target_file`: from the payload
- `content_snippet`: from the payload
- `companies`: the full `all_companies` list from triage (names and slugs). The event agent will wiki-link ALL of them, whether or not they have profiles. Dangling links are intentional — they build the connection graph.
- `source`: the original URL or file path
- `source_url`: the `--source-url` value if provided, otherwise the input URL

Dispatch independent subagents in parallel where possible.

### 4. Report results

After all subagents complete, summarize what was created/updated:

- List each file created or updated, with its path
- Note whether each was a new entry or an update
- Flag any issues (e.g., triage found no actionable content, a subagent failed)

## Important Notes

- The `type` field in frontmatter (`Company` or `Event`) powers Obsidian database views — always set it.
- Use `[[wiki-links]]` for all cross-references between entries.
- Use inline `[]` format for `companies` and `tags` in frontmatter.
- Templates are in `_meta/templates/` — use `Company Template.md` for companies and `Event Template.md` for events.
- Company files go in `research/companies/`, event files in `research/events/YYYY/MM/DD/`.
- Events must have `source_url` set in frontmatter — this is the canonical dedup key.
