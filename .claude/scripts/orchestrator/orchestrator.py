#!/usr/bin/env python3
"""Source scraping orchestrator — scout, fetch, process, report.

Wires together the scraper_queue, sources, sitemap, fetcher, and prompt
modules into an async pipeline driven from the CLI.
"""

import argparse
import asyncio
import atexit
import json
import logging
import os
import re
import signal
import sys
import time
from datetime import date, datetime, timezone
from urllib.parse import urlparse

# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# Default: orchestrator lives at <vault>/.claude/scripts/orchestrator/
# Override with VAULT_ROOT environment variable
VAULT_ROOT = os.environ.get(
    "VAULT_ROOT",
    os.path.dirname(os.path.dirname(os.path.dirname(SCRIPT_DIR))),
)
SOURCES_DIR = os.path.join(VAULT_ROOT, "research", "sources")
PROC_DIR = os.path.join(SOURCES_DIR, "_proc")
QUEUE_PATH = os.path.join(PROC_DIR, "queue.json")
HEALTH_PATH = os.path.join(PROC_DIR, "domain-health.json")
LAST_RUN_PATH = os.path.join(PROC_DIR, "last-run.json")

# ---------------------------------------------------------------------------
# Model routing
# ---------------------------------------------------------------------------

# Approximate cost per 1M tokens (input/output blended estimate)
MODEL_COST_PER_1M = {
    "claude-haiku-4-5-20251001": 0.50,
    "claude-sonnet-4-6":         3.00,
    "claude-opus-4-6":          15.00,
}
MODEL_LABELS = {
    "claude-haiku-4-5-20251001": "haiku",
    "claude-sonnet-4-6":         "sonnet",
    "claude-opus-4-6":           "opus",
}
# Typical tokens consumed per article at each tier (input+output combined)
MODEL_AVG_TOKENS = {
    "claude-haiku-4-5-20251001":  8_000,
    "claude-sonnet-4-6":         12_000,
    "claude-opus-4-6":           18_000,
}

def select_model(content: str, model_arg: str) -> str:
    """Pick a model ID given the --model CLI arg and article content."""
    if model_arg == "haiku":
        return "claude-haiku-4-5-20251001"
    if model_arg == "sonnet":
        return "claude-sonnet-4-6"
    if model_arg == "opus":
        return "claude-opus-4-6"
    # auto: haiku for short/stub articles, sonnet for everything else
    if model_arg == "auto":
        return "claude-haiku-4-5-20251001" if len(content) < 800 else "claude-sonnet-4-6"
    raise ValueError(f"Unknown model arg: {model_arg}")

# ---------------------------------------------------------------------------
# Local module imports
# ---------------------------------------------------------------------------

from scraper_queue import Queue
from sources import (
    append_articles,
    get_active_sources,
    parse_article_urls,
    parse_source,
    update_last_checked,
)
from sitemap import (
    fetch_sitemap,
    filter_by_age,
    filter_by_prefix,
    is_sitemap_index,
    parse_sitemap_xml,
)
from fetcher import (
    async_fetch_article,
    cleanup_content,
    content_path,
    slug_from_url,
    FetchResult,
    RETRYABLE_CODES,
    PERMANENT_FAILURE_CODES,
)
from prompt import build_prompt
from rate_limiter import RateLimiter
from util import atomic_write_json

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Concurrency controls
# ---------------------------------------------------------------------------

GLOBAL_SEMAPHORE = None  # initialized in async_main
DOMAIN_SEMAPHORES: dict[str, asyncio.Semaphore] = {}

def _get_domain(url: str) -> str:
    """Extract domain from URL for rate limiting."""
    return urlparse(url).netloc


def _get_domain_semaphore(domain: str) -> asyncio.Semaphore:
    """Get or create a per-domain semaphore (concurrency=1)."""
    if domain not in DOMAIN_SEMAPHORES:
        DOMAIN_SEMAPHORES[domain] = asyncio.Semaphore(1)
    return DOMAIN_SEMAPHORES[domain]


# ---------------------------------------------------------------------------
# Shutdown coordination
# ---------------------------------------------------------------------------

shutdown_event: asyncio.Event | None = None
start_time: float = 0.0
time_budget_seconds: float = 0.0


def _check_shutdown() -> bool:
    """Return True if shutdown has been requested or time budget is exhausted."""
    if shutdown_event and shutdown_event.is_set():
        return True
    if time_budget_seconds > 0 and (time.monotonic() - start_time) >= time_budget_seconds:
        return True
    return False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _title_from_slug(slug: str) -> str:
    """Derive a readable title from a URL slug."""
    return slug.replace("-", " ").title()


async def _async_fetch_sitemap(url: str, timeout: int = 30) -> str:
    """Fetch sitemap XML via async curl. Returns XML text or raises."""
    proc = await asyncio.create_subprocess_exec(
        "curl", "-sS", "--max-time", str(timeout), "-L", "-k",
        "-H", "User-Agent: deuleyville-research/1.0 (+https://github.com/deuley; patrick@deuley.com)",
        url,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"Sitemap fetch timeout: {url}")
    if proc.returncode != 0:
        raise RuntimeError(f"curl failed ({proc.returncode}): {stderr.decode(errors='replace')[:200]}")
    return stdout.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Phase 1 — Scout (async)
# ---------------------------------------------------------------------------


async def phase_scout(
    queue: Queue,
    sources: list[dict],
    max_age_days: int,
    rate_limiter: RateLimiter,
) -> int:
    """Discover new article URLs from active sources. Returns count discovered."""
    log.info("=== Phase 1: Scout (%d sources) ===", len(sources))
    discovered = 0

    async def scout_source(idx: int, src: dict) -> int:
        """Scout a single source. Returns count of new articles found."""
        if _check_shutdown():
            return 0

        slug = src["slug"]
        recipe = src.get("recipe", {})
        sitemap_url = recipe.get("sitemap_url")
        url_prefix = recipe.get("url_prefix", "")

        if not sitemap_url:
            log.warning("[%s] No sitemap_url — skipping", slug)
            return 0

        domain = _get_domain(sitemap_url)
        if not rate_limiter.is_available(domain):
            log.info("[%s] Circuit open for %s — skipping", slug, domain)
            return 0

        log.info("[%d/%d] Scouting %s", idx + 1, len(sources), slug)

        # Fetch sitemap — acquire semaphores: domain first, then global
        domain_sem = _get_domain_semaphore(domain)
        async with domain_sem:
            async with GLOBAL_SEMAPHORE:
                await rate_limiter.wait_for_domain(domain)
                t0 = time.monotonic()
                try:
                    xml_text = await _async_fetch_sitemap(sitemap_url)
                except Exception as exc:
                    rate_limiter.record_failure(domain, 0)
                    log.error("[%s] Sitemap fetch error: %s", slug, exc)
                    return 0
                rate_limiter.record_success(domain, time.monotonic() - t0)

        # Parse (no semaphore needed for CPU work)
        if is_sitemap_index(xml_text):
            index_entries = parse_sitemap_xml(xml_text)
            child_pattern = recipe.get("sitemap_child_pattern", "post-sitemap")
            if child_pattern == "*":
                post_sitemaps = index_entries
            else:
                post_sitemaps = [e for e in index_entries if child_pattern in e["url"]]
            log.info("[%s] Sitemap index: %d matching children (pattern=%r)",
                     slug, len(post_sitemaps), child_pattern)

            child_entries: list[dict] = []
            for child in post_sitemaps[:3]:
                if _check_shutdown():
                    break
                async with domain_sem:
                    async with GLOBAL_SEMAPHORE:
                        await rate_limiter.wait_for_domain(domain)
                        t0 = time.monotonic()
                        try:
                            child_xml = await _async_fetch_sitemap(child["url"])
                            child_entries.extend(parse_sitemap_xml(child_xml))
                            rate_limiter.record_success(domain, time.monotonic() - t0)
                        except Exception as exc:
                            rate_limiter.record_failure(domain, 0)
                            log.error("[%s] Child sitemap error: %s", slug, exc)
            entries = child_entries
        else:
            entries = parse_sitemap_xml(xml_text)

        # Filter
        if url_prefix:
            entries = filter_by_prefix(entries, url_prefix)
        entries = filter_by_age(entries, max_age_days)

        min_slug = int(recipe.get("min_slug_length", 0))
        if min_slug:
            entries = [e for e in entries
                       if len(slug_from_url(e["url"])) >= min_slug]

        log.info("[%s] After filtering: %d entries", slug, len(entries))

        # Diff against known URLs
        known_urls = set(parse_article_urls(src["file_path"]))
        new_entries = [e for e in entries if e["url"] not in known_urls]

        if new_entries:
            log.info("[%s] Found %d new articles", slug, len(new_entries))
            articles = []
            for entry in new_entries:
                url = entry["url"]
                title = _title_from_slug(slug_from_url(url))
                articles.append((title, url))
                queue.add(url, slug)

            append_articles(src["file_path"], articles)
        else:
            log.info("[%s] No new articles", slug)

        update_last_checked(src["file_path"], date.today().isoformat())
        return len(new_entries)

    # Launch all scouts concurrently
    tasks = [scout_source(i, src) for i, src in enumerate(sources)]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    for i, result in enumerate(results):
        if isinstance(result, Exception):
            log.error("[%s] Scout exception: %s", sources[i]["slug"], result)
        elif isinstance(result, int):
            discovered += result

    log.info("=== Scout complete: %d new articles discovered ===", discovered)
    return discovered


# ---------------------------------------------------------------------------
# Fetch + process a single article (async)
# ---------------------------------------------------------------------------


async def async_fetch_and_process(
    item,
    sources_by_slug: dict,
    model_arg: str,
    proc_dir: str,
    vault_root: str,
    rate_limiter: RateLimiter,
) -> tuple:
    """Fetch (if needed) and process one article.

    Returns (item, item_stats | None, final_status, error | None).
    """
    domain = _get_domain(item.url)
    cpath = content_path(proc_dir, item.url)

    # --- Fetch phase (with rate limiting and retries) ---
    if not os.path.exists(cpath):
        if not rate_limiter.is_available(domain):
            return item, None, "pending", None  # defer, don't fail

        max_attempts = 3
        fetch_succeeded = False
        for attempt in range(max_attempts):
            if _check_shutdown():
                return item, None, "pending", None

            # Acquire semaphores: domain first, then global
            domain_sem = _get_domain_semaphore(domain)
            async with domain_sem:
                async with GLOBAL_SEMAPHORE:
                    await rate_limiter.wait_for_domain(domain)
                    result = await async_fetch_article(item.url, proc_dir)

            if result.path:
                rate_limiter.record_success(domain, result.latency_seconds)
                fetch_succeeded = True
                break
            elif result.status_code in RETRYABLE_CODES and attempt < max_attempts - 1:
                rate_limiter.record_failure(domain, result.status_code, result.retry_after)
                backoff = rate_limiter.get_backoff_delay(domain, attempt)
                log.info("[%s] Retryable %d, attempt %d/%d, backoff %.1fs",
                         domain, result.status_code, attempt + 1, max_attempts, backoff)
                await asyncio.sleep(backoff)
            elif result.status_code in PERMANENT_FAILURE_CODES:
                rate_limiter.record_failure(domain, result.status_code)
                return item, None, "fetch_failed", f"HTTP {result.status_code} (permanent)"
            else:
                rate_limiter.record_failure(domain, result.status_code, result.retry_after)
                if attempt == max_attempts - 1:
                    return item, None, "fetch_failed", result.error or "All fetch methods failed"

        if not fetch_succeeded:
            return item, None, "fetch_failed", "Max retries exceeded"

    # --- Process phase (serial — no semaphores, API rate limit is the bottleneck) ---
    try:
        with open(cpath, "r") as f:
            content = f.read()
    except Exception as exc:
        return item, None, "process_failed", f"Could not read content: {exc}"

    model_id = select_model(content, model_arg)
    model_label = MODEL_LABELS.get(model_id, model_id)
    src = sources_by_slug.get(item.source, {})
    prompt_text = build_prompt(
        url=item.url,
        source_name=src.get("name", item.source),
        companies=src.get("companies", []) or [],
        tags=src.get("tags", []) or [],
        content=content,
        vault_root=vault_root,
    )

    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    cmd = [
        "claude", "-p", prompt_text,
        "--model", model_id,
        "--allowedTools", "Read,Write,Edit,Glob,Grep",
        "--max-turns", "15",
        "--output-format", "json",
    ]

    result = None
    for attempt in range(1, 3):
        if _check_shutdown():
            return item, None, "pending", None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.DEVNULL,
                env=env,
                cwd=vault_root,
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=600
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                if attempt < 2:
                    await asyncio.sleep(30 * attempt)
                    continue
                return item, None, "process_failed", "Timeout (600s) after 2 attempts"

            result = type('Result', (), {
                'returncode': proc.returncode,
                'stdout': stdout.decode('utf-8', errors='replace'),
                'stderr': stderr.decode('utf-8', errors='replace'),
            })()
            break
        except Exception as exc:
            return item, None, "process_failed", str(exc)

    if result is None:
        return item, None, "process_failed", "No result"

    if result.returncode != 0:
        snippet = (result.stderr or "")[:500]
        return item, None, "process_failed", f"returncode={result.returncode}: {snippet}"

    # Success — parse usage
    cleanup_content(proc_dir, item.url)
    item_stats = {"tokens": 0, "cost_usd": 0.0, "model": model_label}
    try:
        outer = json.loads(result.stdout)
        usage = outer.get("usage", {})
        total_tokens = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
        if total_tokens:
            cost = total_tokens / 1_000_000 * MODEL_COST_PER_1M.get(model_id, 3.0)
            item_stats = {"tokens": total_tokens, "cost_usd": cost, "model": model_label}
    except (json.JSONDecodeError, AttributeError, TypeError):
        pass

    return item, item_stats, "processed", None


# ---------------------------------------------------------------------------
# Phase 2+3 — Async round-robin fetch+process
# ---------------------------------------------------------------------------


async def phase_round_robin(
    queue: Queue,
    sources_by_slug: dict,
    rate_limiter: RateLimiter,
    model_arg: str = "auto",
    limit: int = 0,
    source_slug: str | None = None,
) -> dict:
    """Process queue items with async concurrency — one per domain per round.

    Each round picks the next pending/fetched article from every active source,
    launches them all as concurrent async tasks, waits for the round to finish,
    then repeats. Per-domain semaphores ensure only one request per domain at a time.
    """
    stats = {"processed": 0, "failed": 0, "tokens": 0, "cost_usd": 0.0, "by_model": {}}
    total_done = 0
    round_num = 0

    while not _check_shutdown():
        # Build batch: one actionable item per source
        seen_sources: set[str] = set()
        batch = []
        for item in queue.items:
            if item.status in ("pending", "fetched") and item.source not in seen_sources:
                if source_slug and item.source != source_slug:
                    continue
                # Skip items from unavailable domains
                domain = _get_domain(item.url)
                if not rate_limiter.is_available(domain):
                    log.info("Skipping %s — circuit open for %s", item.url[:60], domain)
                    continue
                seen_sources.add(item.source)
                batch.append(item)

        if not batch:
            break

        if limit:
            remaining = limit - total_done
            if remaining <= 0:
                break
            batch = batch[:remaining]

        round_num += 1
        log.info("=== Round %d: %d articles from %d sources ===",
                 round_num, len(batch), len(batch))

        # Mark in-progress for crash recovery
        for item in batch:
            queue.transition(item.url, "fetching")

        # Launch all items as async tasks
        tasks = [
            async_fetch_and_process(
                item, sources_by_slug, model_arg, PROC_DIR, VAULT_ROOT, rate_limiter,
            )
            for item in batch
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        round_processed = 0
        round_failed = 0

        for i, result in enumerate(results):
            orig_item = batch[i]
            if isinstance(result, Exception):
                log.error("Task exception for %s: %s", orig_item.url, result)
                queue.transition(orig_item.url, "process_failed", error=str(result))
                stats["failed"] += 1
                round_failed += 1
                total_done += 1
                continue

            item, item_stats, status, error = result
            queue.transition(item.url, status, error=error)
            log.info("  [%-14s] %-25s %s",
                     status, item.source, item.url[:70])

            if status == "processed":
                stats["processed"] += 1
                round_processed += 1
                if item_stats and item_stats["tokens"]:
                    stats["tokens"] += item_stats["tokens"]
                    stats["cost_usd"] += item_stats["cost_usd"]
                    label = item_stats["model"]
                    m = stats["by_model"].setdefault(
                        label, {"tokens": 0, "cost": 0.0, "count": 0}
                    )
                    m["tokens"] += item_stats["tokens"]
                    m["cost"] += item_stats["cost_usd"]
                    m["count"] += 1
            elif status in ("fetch_failed", "process_failed"):
                stats["failed"] += 1
                round_failed += 1
            # status == "pending" means deferred (shutdown or circuit open)

            total_done += 1

        log.info("Round %d complete: %d processed, %d failed (total done: %d)",
                 round_num, round_processed, round_failed, total_done)

    log.info("=== Round-robin complete: %d processed, %d failed ===",
             stats["processed"], stats["failed"])
    return stats


# ---------------------------------------------------------------------------
# Phase 4 — Report
# ---------------------------------------------------------------------------


def phase_report(
    queue: Queue,
    stats: dict | None = None,
    rate_limiter: RateLimiter | None = None,
    exit_reason: str = "completed",
    duration_seconds: float = 0.0,
    discovered: int = 0,
    source_slug: str | None = None,
) -> None:
    """Print a summary and write structured report to last-run.json."""
    log.info("=== Phase 4: Report ===")

    # Scope to source if specified
    scoped_items = queue.items
    if source_slug:
        scoped_items = [i for i in queue.items if i.source == source_slug]

    counts: dict[str, int] = {}
    for item in scoped_items:
        counts[item.status] = counts.get(item.status, 0) + 1

    if source_slug:
        log.info("Source: %s", source_slug)
    for status, count in sorted(counts.items()):
        log.info("  %-16s %d", status, count)

    # Usage stats
    if stats and stats.get("processed"):
        log.info("--- Usage ---")
        log.info("  Articles processed: %d  failed: %d",
                 stats["processed"], stats["failed"])
        if stats.get("tokens"):
            log.info("  Total tokens: %s  Est. cost: $%.4f",
                     f"{stats['tokens']:,}", stats["cost_usd"])
        if stats.get("by_model"):
            for label, m in stats["by_model"].items():
                log.info("  %-8s  %d articles  %s tokens  $%.4f",
                         label, m["count"], f"{m['tokens']:,}", m["cost"])

    # List failures — scoped to source if specified
    failures = [i for i in scoped_items if i.status in ("fetch_failed", "process_failed")]
    if failures:
        log.info("Failures:")
        for item in failures:
            log.info("  [%s] %s — %s", item.status, item.url, item.error or "(no error)")

    # Structured report — always includes full scope info
    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "duration_seconds": round(duration_seconds, 1),
        "source_filter": source_slug,
        "sources_checked": len(set(i.source for i in scoped_items)),
        "articles_discovered": discovered,
        "articles_fetched": stats.get("processed", 0) + stats.get("failed", 0) if stats else 0,
        "articles_processed": stats.get("processed", 0) if stats else 0,
        "failures": [
            {
                "url": i.url,
                "source": i.source,
                "error": i.error or "",
                "retry_count": getattr(i, "retry_count", 0),
            }
            for i in failures
        ],
        "circuits_opened": [],
        "circuits_disabled": [],
        "items_deferred": counts.get("pending", 0),
        "items_abandoned": counts.get("abandoned", 0),
        "exit_reason": exit_reason,
    }

    # Add circuit breaker info
    if rate_limiter:
        for domain, state in rate_limiter._domains.items():
            if state.circuit_state == "open":
                report["circuits_opened"].append(domain)
            elif state.circuit_state == "disabled":
                report["circuits_disabled"].append(domain)

    atomic_write_json(LAST_RUN_PATH, report)
    log.info("Structured report written to %s", LAST_RUN_PATH)


# ---------------------------------------------------------------------------
# Requeue (unchanged from sync — no network I/O)
# ---------------------------------------------------------------------------


def phase_requeue(
    queue: Queue,
    sources: list[dict],
    vault_root: str,
    limit_per_source: int = 0,
) -> int:
    """Re-add to the queue source articles that don't yet have an event file."""
    events_dir = os.path.join(vault_root, "research", "events")

    processed_urls: set[str] = set()
    for dirpath, _dirs, files in os.walk(events_dir):
        for fname in files:
            if not fname.endswith(".md"):
                continue
            try:
                text = open(os.path.join(dirpath, fname)).read()
                m = re.search(r"^source_url:\s*(.+)$", text, re.MULTILINE)
                if m:
                    processed_urls.add(m.group(1).strip())
            except Exception:
                pass

    log.info("=== Requeue: %d existing event source_urls ===", len(processed_urls))

    queued_urls = {item.url for item in queue.items}

    total_queued = 0
    for src in sources:
        article_urls = parse_article_urls(src["file_path"])
        unprocessed = [
            u for u in article_urls
            if u not in processed_urls and u not in queued_urls
        ]
        if limit_per_source:
            unprocessed = unprocessed[:limit_per_source]

        for url in unprocessed:
            queue.add(url, src["slug"])
            queued_urls.add(url)
            total_queued += 1

        if unprocessed:
            log.info("  %-35s +%d queued  (%d total in source)",
                     src["slug"], len(unprocessed), len(article_urls))
        else:
            log.info("  %-35s  all processed or already queued (%d)",
                     src["slug"], len(article_urls))

    log.info("Requeue complete: %d items added to queue", total_queued)
    return total_queued


def phase_dry_run(queue: Queue, model_arg: str) -> None:
    """Estimate cost without fetching or processing."""
    fetched = queue.get_by_status("fetched")
    pending = queue.get_by_status("pending")
    total = len(fetched) + len(pending)
    log.info("=== Dry Run Estimate ===")
    log.info("  Already fetched:  %d", len(fetched))
    log.info("  Pending (unseen): %d", len(pending))
    log.info("  Total articles:   %d", total)

    total_tokens = 0
    total_cost = 0.0
    by_model: dict[str, dict] = {}

    def _account(model_id: str) -> None:
        nonlocal total_tokens, total_cost
        label = MODEL_LABELS.get(model_id, model_id)
        avg_tokens = MODEL_AVG_TOKENS[model_id]
        cost = avg_tokens / 1_000_000 * MODEL_COST_PER_1M[model_id]
        total_tokens += avg_tokens
        total_cost += cost
        by_model.setdefault(label, {"count": 0, "tokens": 0, "cost": 0.0})
        by_model[label]["count"] += 1
        by_model[label]["tokens"] += avg_tokens
        by_model[label]["cost"] += cost

    for item in fetched:
        cpath = content_path(PROC_DIR, item.url)
        content_sample = ""
        if os.path.exists(cpath):
            with open(cpath) as f:
                content_sample = f.read()
        model_id = select_model(content_sample or "x" * 1000, model_arg)
        _account(model_id)

    if pending:
        if model_arg == "auto":
            estimate_model = "claude-sonnet-4-6"
            note = " (sonnet assumed for unfetched; use --model to override)"
        else:
            estimate_model = select_model("x" * 1000, model_arg)
            note = ""
        for _ in pending:
            _account(estimate_model)
        if note:
            log.info(note)

    if not by_model:
        log.info("  Nothing to process.")
        return

    for label, m in sorted(by_model.items()):
        log.info("  %-8s  %d articles  ~%s tokens  ~$%.2f",
                 label, m["count"], f"{m['tokens']:,}", m["cost"])
    log.info("  TOTAL    %d articles  ~%s tokens  ~$%.2f",
             total, f"{total_tokens:,}", total_cost)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Source scraping orchestrator: scout -> fetch -> process -> report",
    )
    parser.add_argument(
        "--scout-only", action="store_true",
        help="Only discover new articles (skip fetch/process)",
    )
    parser.add_argument(
        "--process-only", action="store_true",
        help="Only process already-fetched articles",
    )
    parser.add_argument(
        "--retry-failed", action="store_true",
        help="Reset failed items to pending and exit",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="With --retry-failed: also reset abandoned items",
    )
    parser.add_argument(
        "--prune", action="store_true",
        help="Remove terminal items from the queue and exit",
    )
    parser.add_argument(
        "--source",
        help="Only process a single source (by slug, e.g. acme-newsroom)",
    )
    parser.add_argument(
        "--max-age", type=int, default=30,
        help="Maximum article age in days (default: 30)",
    )
    parser.add_argument(
        "--limit", type=int, default=0,
        help="Max articles to process this run (0 = unlimited)",
    )
    parser.add_argument(
        "--model", default="auto",
        choices=["auto", "haiku", "sonnet", "opus"],
        help="Model tier (default: auto)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Estimate cost of pending work without processing anything",
    )
    parser.add_argument(
        "--requeue", action="store_true",
        help="Re-add source articles that don't have event files yet, then fetch+process",
    )
    parser.add_argument(
        "--limit-per-source", type=int, default=0,
        help="With --requeue: max articles to queue per source (0 = unlimited)",
    )
    parser.add_argument(
        "--time-budget", type=int, default=90,
        help="Maximum run time in minutes (default: 90, 0 = unlimited)",
    )
    return parser


async def async_main() -> None:
    global GLOBAL_SEMAPHORE, shutdown_event, start_time, time_budget_seconds

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )

    parser = build_parser()
    args = parser.parse_args()

    # Initialize concurrency controls
    GLOBAL_SEMAPHORE = asyncio.Semaphore(10)
    shutdown_event = asyncio.Event()
    start_time = time.monotonic()
    time_budget_seconds = args.time_budget * 60 if args.time_budget > 0 else 0

    # Signal handlers
    loop = asyncio.get_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: shutdown_event.set())

    # Startup
    os.makedirs(PROC_DIR, exist_ok=True)
    queue = Queue(QUEUE_PATH)
    queue.reset_interrupted()
    rate_limiter = RateLimiter(HEALTH_PATH)

    # Ensure state is saved on exit
    atexit.register(rate_limiter.save)

    exit_reason = "completed"
    discovered = 0

    # Early-exit commands
    if args.retry_failed:
        queue.retry_failed(force=args.force)
        log.info("Reset failed items to pending%s.",
                 " (including abandoned)" if args.force else "")
        return

    if args.prune:
        before = len(queue.items)
        queue.prune()
        log.info("Pruned %d terminal items.", before - len(queue.items))
        return

    # Load sources
    all_sources = get_active_sources(SOURCES_DIR)
    if args.source:
        all_sources = [s for s in all_sources if s["slug"] == args.source]
        if not all_sources:
            log.error("No active source found with slug: %s", args.source)
            sys.exit(1)

    sources_by_slug = {s["slug"]: s for s in all_sources}
    source_slug = args.source or None

    # Phase dispatch
    stats = None
    if args.requeue and args.dry_run:
        phase_requeue(queue, all_sources, VAULT_ROOT, args.limit_per_source)
        phase_dry_run(queue, args.model)
    elif args.requeue:
        phase_requeue(queue, all_sources, VAULT_ROOT, args.limit_per_source)
        stats = await phase_round_robin(queue, sources_by_slug, rate_limiter,
                                        args.model, args.limit, source_slug)
    elif args.dry_run:
        if not args.process_only:
            discovered = await phase_scout(queue, all_sources, args.max_age, rate_limiter)
        phase_dry_run(queue, args.model)
    elif args.process_only:
        stats = await phase_round_robin(queue, sources_by_slug, rate_limiter,
                                        args.model, args.limit, source_slug)
    elif args.scout_only:
        discovered = await phase_scout(queue, all_sources, args.max_age, rate_limiter)
    else:
        discovered = await phase_scout(queue, all_sources, args.max_age, rate_limiter)
        stats = await phase_round_robin(queue, sources_by_slug, rate_limiter,
                                        args.model, args.limit, source_slug)

    # Determine exit reason
    if shutdown_event.is_set():
        exit_reason = "interrupted"
    elif time_budget_seconds > 0 and (time.monotonic() - start_time) >= time_budget_seconds:
        exit_reason = "time_budget"

    duration = time.monotonic() - start_time
    phase_report(queue, stats, rate_limiter, exit_reason, duration, discovered, source_slug)

    # Exit code
    if stats and stats.get("failed"):
        sys.exit(1)
    if exit_reason == "interrupted":
        sys.exit(2)


def main() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
