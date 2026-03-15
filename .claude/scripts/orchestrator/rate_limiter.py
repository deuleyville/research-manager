"""Adaptive rate limiter with per-domain health tracking and circuit breaker."""

import asyncio
import json
import logging
import os
import random
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone

from util import atomic_write_json

logger = logging.getLogger(__name__)

# Fields that are only meaningful within a single process (monotonic clock).
_TRANSIENT_FIELDS = {"last_request_time"}


@dataclass
class DomainState:
    last_request_time: float = 0.0  # monotonic timestamp (not persisted)
    current_delay: float = 2.0  # seconds, floor
    avg_latency: float = 0.0  # EMA of response times
    consecutive_failures: int = 0
    health_score: float = 1.0  # EMA, alpha=0.3
    circuit_state: str = "closed"  # closed|open|half_open|disabled
    consecutive_daily_failures: int = 0  # across runs
    last_failure_date: str | None = None  # ISO date
    last_success_date: str | None = None  # ISO date
    next_retry_after: str | None = None  # ISO datetime for cross-run skip


class RateLimiter:
    """Per-domain adaptive rate limiter with circuit breaker persistence."""

    def __init__(
        self,
        health_path: str,
        delay_floor: float = 2.0,
        delay_ceiling: float = 30.0,
        target_concurrency: float = 1.0,
    ):
        self.health_path = health_path
        self.delay_floor = delay_floor
        self.delay_ceiling = delay_ceiling
        self.target_concurrency = target_concurrency
        self._domains: dict[str, DomainState] = {}
        self._load()

    # ------------------------------------------------------------------
    # Public async API
    # ------------------------------------------------------------------

    async def wait_for_domain(self, domain: str) -> None:
        """Wait until it's safe to make a request to *domain*."""
        state = self._get_state(domain)
        elapsed = time.monotonic() - state.last_request_time
        jitter_factor = random.uniform(0.5, 1.5)
        required = state.current_delay * jitter_factor
        if elapsed < required:
            await asyncio.sleep(required - elapsed)
        state.last_request_time = time.monotonic()

    # ------------------------------------------------------------------
    # Recording outcomes
    # ------------------------------------------------------------------

    def record_success(self, domain: str, latency: float) -> None:
        """Adapt delay downward and improve health after a successful request."""
        state = self._get_state(domain)
        new_delay = (state.current_delay + latency / self.target_concurrency) / 2
        state.current_delay = max(self.delay_floor, min(self.delay_ceiling, new_delay))
        state.avg_latency = 0.3 * latency + 0.7 * state.avg_latency
        state.health_score = 0.3 * 1.0 + 0.7 * state.health_score
        state.consecutive_failures = 0
        state.last_success_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if state.circuit_state == "half_open":
            state.circuit_state = "closed"
        self.save()

    def record_failure(
        self, domain: str, status_code: int, retry_after: float | None = None
    ) -> None:
        """Adapt delay upward, degrade health, and manage circuit breaker."""
        state = self._get_state(domain)

        cap = 60.0 if status_code == 503 else 30.0
        state.current_delay = min(state.current_delay * 2, cap)
        state.consecutive_failures += 1
        state.health_score = 0.3 * 0.0 + 0.7 * state.health_score

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if state.last_failure_date != today:
            state.consecutive_daily_failures += 1
        state.last_failure_date = today

        # Retry-After handling
        if retry_after is not None:
            if retry_after > 120:
                logger.warning(
                    "Retry-After cap hit for %s: %ss requested, capping at 120s",
                    domain,
                    retry_after,
                )
                retry_after = 120
            next_dt = datetime.now(timezone.utc) + timedelta(seconds=retry_after)
            state.next_retry_after = next_dt.isoformat()

        # Circuit breaker: open on low health
        if state.health_score < 0.3 and state.circuit_state not in (
            "open",
            "disabled",
        ):
            state.circuit_state = "open"

        # Permanent disable: health critically low and no recent success
        if state.health_score < 0.1:
            should_disable = False
            if state.last_success_date is None:
                should_disable = True
            else:
                last_ok = datetime.strptime(state.last_success_date, "%Y-%m-%d").replace(
                    tzinfo=timezone.utc
                )
                if (datetime.now(timezone.utc) - last_ok).days > 14:
                    should_disable = True
            if should_disable:
                state.circuit_state = "disabled"

        self.save()

    # ------------------------------------------------------------------
    # Circuit breaker queries
    # ------------------------------------------------------------------

    def is_available(self, domain: str) -> bool:
        """Return whether *domain* should be attempted right now."""
        state = self._get_state(domain)

        if state.circuit_state == "disabled":
            return False

        if state.circuit_state == "open":
            skip_days = max(
                1, min(2 ** (state.consecutive_daily_failures - 2), 7)
            )
            if state.last_failure_date is None:
                return True
            last_fail = datetime.strptime(state.last_failure_date, "%Y-%m-%d").replace(
                tzinfo=timezone.utc
            )
            if (datetime.now(timezone.utc) - last_fail).days >= skip_days:
                state.circuit_state = "half_open"
                return True
            return False

        return True

    def get_backoff_delay(self, domain: str, attempt: int) -> float:
        """Full-jitter exponential backoff for retry loops."""
        return random.uniform(0, min(30, 1 * 2**attempt))

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self) -> None:
        """Persist all domain states to disk (skipping transient fields)."""
        data = {}
        for domain, state in self._domains.items():
            d = asdict(state)
            for key in _TRANSIENT_FIELDS:
                d.pop(key, None)
            data[domain] = d
        atomic_write_json(self.health_path, data)

    def _load(self) -> None:
        """Load persisted domain states from disk."""
        if not os.path.exists(self.health_path):
            return
        try:
            with open(self.health_path, "r") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return
        for domain, d in data.items():
            d["last_request_time"] = 0.0
            self._domains[domain] = DomainState(**d)

    def _get_state(self, domain: str) -> DomainState:
        """Get or create default state for a domain."""
        if domain not in self._domains:
            self._domains[domain] = DomainState()
        return self._domains[domain]
