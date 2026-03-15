"""Builds the self-contained prompt sent to `claude -p` for each article."""

from datetime import date

PROMPT_TEMPLATE = """\
You are a research intake agent processing an article into structured Obsidian vault entries.

## Article Metadata

- **URL**: {url}
- **Source**: {source_name}
- **Default companies**: {company_links}
- **Default tags**: {tag_list}
- **Today's date**: {today}
- **Vault root**: {vault_root}

## Article Content

{content}

## Instructions

### Step 0: Skip Check

If this article is non-news content (podcast episode, job posting, product tutorial, event agenda without news), output ONLY the following JSON on the final line and stop:

{{"companies_created": [], "companies_updated": [], "event_file": null, "skipped": true, "reason": "<why this was skipped>"}}

### Step 1: Dedup Check

Search for an existing event with this source URL:

Use Grep to search for `source_url: {url}` in `{vault_root}/research/events/`.

If a match is found, output ONLY the following JSON on the final line and stop:

{{"companies_created": [], "companies_updated": [], "event_file": null, "skipped": true, "reason": "Duplicate: event already exists for this source_url"}}

### Step 2: Identify Companies

Extract every company mentioned in the article. Include the default companies listed above (if any).

For each company, derive a slug: lowercase kebab-case (e.g., "IonQ" -> "ionq", "Alice & Bob" -> "alice-bob").

### Step 3: Company Handling

For each company identified:

1. Check if `{vault_root}/research/companies/{{slug}}.md` exists using Glob.
2. If it does NOT exist, create a stub file at `{vault_root}/research/companies/{{slug}}.md` with this exact format:

```
---
type: Company
name: <Company Name>
founded:
hq:
website:
funding_status:
parent_company:
tags:
date_added: {today}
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

- [{source_name}]({url})
```

3. If the file DOES exist, only update it if the article contains substantial new information about that company (e.g., funding round, acquisition, new product). Add the source URL to the Sources section. Do NOT overwrite existing content.

### Step 4: Create Event Entry

Determine the date the event occurred from the article content. If unclear, use {today}.

Create the event file at `{vault_root}/research/events/YYYY/MM/DD/slug.md` where the date directories match the event date and the slug is a short kebab-case summary of the event (no date prefix in the filename).

Use this exact format:

```
---
type: Event
title: <Descriptive title of the event>
date_occurred: <YYYY-MM-DD>
source_url: {url}
companies:
{company_field_placeholder}
tags:
{tag_field_placeholder}
date_added: {today}
---
## Summary

<Brief 2-3 sentence summary of the event>

## Details

<Key facts, figures, and context from the article>

## Sources

- [{source_name}]({url})
```

The `companies` field MUST include ALL companies mentioned in the article as wiki-links, plus any default companies from the source. Format each as `  - "[[Company Name]]"` on its own line.

The `tags` field must include at least one `event/xxx` tag (e.g., event/partnership, event/funding, event/product-launch, event/acquisition, event/milestone) plus relevant `industry/xxx` tags.

### Step 5: Output

On the FINAL line of your response, output exactly one JSON object (no markdown fencing) with these fields:

{{"companies_created": ["slug1", "slug2"], "companies_updated": ["slug3"], "event_file": "research/events/YYYY/MM/DD/slug.md", "skipped": false}}

This JSON line is machine-parsed. It must be valid JSON on a single line with no trailing text.\
"""


def build_prompt(
    url: str,
    source_name: str,
    companies: list[str],
    tags: list[str],
    content: str,
    vault_root: str,
) -> str:
    """Build the self-contained prompt for claude -p article processing.

    Args:
        url: The article URL.
        source_name: Name of the source (e.g., "TechCrunch").
        companies: Default companies associated with the source.
        tags: Default tags to apply.
        content: Full article text.
        vault_root: Absolute path to the Obsidian vault.

    Returns:
        The complete prompt string.
    """
    if companies:
        # Companies from source files are already wiki-links like "[[Acme]]"
        company_links = ", ".join(companies)
    else:
        company_links = "(none)"

    tag_list = ", ".join(tags) if tags else "(none)"

    # Build the YAML list entries for the companies field placeholder
    if companies:
        # Companies are already wiki-links like "[[Acme]]" — quote them for YAML
        company_field_placeholder = "\n".join(
            f'  - "{c}"' for c in companies
        )
        company_field_placeholder += "\n  # Plus any additional companies found in the article"
    else:
        company_field_placeholder = "  # Add all companies mentioned in the article as wiki-links"

    # Build the YAML list entries for the tags field placeholder
    if tags:
        tag_field_placeholder = "\n".join(f"  - {t}" for t in tags)
        tag_field_placeholder += "\n  # Plus at least one event/xxx tag"
    else:
        tag_field_placeholder = "  # Add at least one event/xxx tag and relevant industry/xxx tags"

    today = date.today().isoformat()

    return PROMPT_TEMPLATE.format(
        url=url,
        source_name=source_name,
        company_links=company_links,
        tag_list=tag_list,
        content=content,
        vault_root=vault_root,
        today=today,
        company_field_placeholder=company_field_placeholder,
        tag_field_placeholder=tag_field_placeholder,
    )
