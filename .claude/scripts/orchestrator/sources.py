"""Parse and update Source markdown files for the scraping orchestrator.

Stdlib only — no PyYAML. Uses regex-based frontmatter parsing.
"""

import os
import re
from pathlib import Path


def _parse_yaml_value(raw: str):
    """Parse a single YAML value string into a Python type.

    Handles: booleans, empty/None, inline lists, quoted strings, plain strings.
    """
    val = raw.strip()

    # Empty value
    if val == "":
        return None

    # Booleans
    if val == "true":
        return True
    if val == "false":
        return False

    # Inline list: [item1, item2] or []
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if inner == "":
            return []
        # Split on commas, respecting quoted items
        items = []
        for item in re.split(r",\s*", inner):
            item = item.strip()
            # Strip surrounding quotes
            if (item.startswith('"') and item.endswith('"')) or (
                item.startswith("'") and item.endswith("'")
            ):
                item = item[1:-1]
            items.append(item)
        return items

    # Quoted string
    if (val.startswith('"') and val.endswith('"')) or (
        val.startswith("'") and val.endswith("'")
    ):
        return val[1:-1]

    return val


def _parse_frontmatter(text: str) -> dict:
    """Extract YAML frontmatter from markdown text between --- fences."""
    m = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
    if not m:
        return {}

    fm = {}
    for line in m.group(1).splitlines():
        # Match key: value (value may be empty)
        km = re.match(r"^(\w[\w_-]*)\s*:\s*(.*)", line)
        if km:
            key = km.group(1)
            raw_val = km.group(2)
            fm[key] = _parse_yaml_value(raw_val)
    return fm


def _parse_recipe(text: str) -> dict:
    """Extract the scraping recipe from ### Scraping Recipe section."""
    m = re.search(r"### Scraping Recipe\n(.*?)(?=\n##|\n\n\n|\Z)", text, re.DOTALL)
    if not m:
        return {}

    recipe = {}
    for line in m.group(1).splitlines():
        km = re.match(r"^- (\w[\w_-]*)\s*:\s*(.*)", line)
        if km:
            recipe[km.group(1)] = km.group(2).strip()
    return recipe


def parse_source(path: str) -> dict:
    """Parse a Source markdown file into a dict.

    Returns all frontmatter fields plus:
      - recipe: dict of scraping recipe key-values
      - file_path: the original file path
      - slug: filename without .md extension
    """
    text = Path(path).read_text()
    data = _parse_frontmatter(text)
    data["recipe"] = _parse_recipe(text)
    data["file_path"] = path
    data["slug"] = Path(path).stem
    return data


def parse_article_urls(path: str) -> list:
    """Extract all URLs from the ## Articles section.

    Expects lines in `- [Title](URL)` format.
    """
    text = Path(path).read_text()
    m = re.search(r"## Articles\n(.*)", text, re.DOTALL)
    if not m:
        return []

    urls = []
    for line in m.group(1).splitlines():
        lm = re.match(r"^- \[.*?\]\((.*?)\)", line)
        if lm:
            urls.append(lm.group(1))
    return urls


def update_last_checked(path: str, date_str: str) -> None:
    """Update the last_checked field in frontmatter."""
    p = Path(path)
    text = p.read_text()
    text = re.sub(r"(?m)^(last_checked:\s*).*$", rf"\g<1>{date_str}", text)
    p.write_text(text)


def append_articles(path: str, articles: list) -> None:
    """Prepend new (title, url) entries right after the ## Articles heading.

    New entries are inserted in the order given, before any existing entries.
    """
    p = Path(path)
    text = p.read_text()

    new_lines = "\n".join(f"- [{title}]({url})" for title, url in articles)

    # Find the ## Articles heading and insert after it
    m = re.search(r"(## Articles\n)", text)
    if not m:
        # No articles section — append one
        text = text.rstrip() + "\n\n## Articles\n\n" + new_lines + "\n"
    else:
        insert_pos = m.end()
        after = text[insert_pos:]
        # Strip leading blank lines so we don't accumulate them
        after_stripped = after.lstrip("\n")
        if after_stripped.startswith("-"):
            # Existing entries — insert new before old with consistent spacing
            text = text[:insert_pos] + "\n" + new_lines + "\n" + after_stripped
        else:
            # Empty section
            text = text[:insert_pos] + "\n" + new_lines + "\n"

    p.write_text(text)


def get_active_sources(sources_dir: str) -> list:
    """Return parsed metadata for all active .md files in directory."""
    results = []
    d = Path(sources_dir)
    if not d.is_dir():
        return results
    for f in sorted(d.glob("*.md")):
        data = parse_source(str(f))
        if data.get("active") is True:
            results.append(data)
    return results
