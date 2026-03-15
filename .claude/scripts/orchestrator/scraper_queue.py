"""Durable JSON queue for tracking article processing state."""

import asyncio
import json
import os
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from util import atomic_write_json


VALID_STATUSES = {
    "pending",
    "fetching",
    "fetched",
    "processing",
    "processed",
    "fetch_failed",
    "process_failed",
    "abandoned",
}

TERMINAL_STATUSES = {"processed", "fetch_failed", "process_failed", "abandoned"}


@dataclass
class QueueItem:
    url: str
    source: str
    status: str = "pending"
    added: str = ""
    error: str | None = None
    retry_count: int = 0

    def __post_init__(self):
        if not self.added:
            self.added = datetime.now(timezone.utc).isoformat()


class Queue:
    """Durable JSON queue backed by a file on disk."""

    def __init__(self, path: str):
        self.path = path
        self.items: list[QueueItem] = []
        self._lock = threading.Lock()
        self._async_lock = asyncio.Lock()
        self._load()

    def _load(self):
        if os.path.exists(self.path):
            with open(self.path, "r") as f:
                data = json.load(f)
            self.items = [QueueItem(**item) for item in data]

    def _save(self):
        """Write queue to disk. Caller must hold self._lock."""
        atomic_write_json(self.path, [asdict(item) for item in self.items])

    def add(self, url: str, source: str):
        """Append item, skip if URL already exists, save immediately."""
        with self._lock:
            if any(item.url == url for item in self.items):
                return
            self.items.append(QueueItem(url=url, source=source))
            self._save()

    def transition(self, url: str, status: str, error: str | None = None):
        """Update item status and optional error, save immediately."""
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid status: {status}")
        with self._lock:
            for item in self.items:
                if item.url == url:
                    item.status = status
                    item.error = error
                    if status.endswith("_failed"):
                        item.retry_count += 1
                    elif status == "processed":
                        item.retry_count = 0
                    self._save()
                    return
        raise KeyError(f"URL not found in queue: {url}")

    async def async_add(self, url: str, source: str):
        """Async version of add(). Acquires async lock for atomic writes."""
        async with self._async_lock:
            if any(item.url == url for item in self.items):
                return
            self.items.append(QueueItem(url=url, source=source))
            self._save()

    async def async_transition(self, url: str, status: str, error: str | None = None):
        """Async version of transition(). Acquires async lock for atomic writes."""
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid status: {status}")
        async with self._async_lock:
            for item in self.items:
                if item.url == url:
                    item.status = status
                    item.error = error
                    if status.endswith("_failed"):
                        item.retry_count += 1
                    elif status == "processed":
                        item.retry_count = 0
                    self._save()
                    return
        raise KeyError(f"URL not found in queue: {url}")

    def get_by_status(self, status: str) -> list[QueueItem]:
        """Return list of items matching status."""
        return [item for item in self.items if item.status == status]

    def reset_interrupted(self):
        """Reset items in 'fetching'/'processing' to 'pending' (crash recovery)."""
        for item in self.items:
            if item.status in ("fetching", "processing"):
                item.status = "pending"
        self._save()

    def retry_failed(self, force: bool = False):
        """Reset '*_failed' items to 'pending', clear error.

        Items with retry_count >= 3 are transitioned to 'abandoned' instead.
        If force=True, also reset 'abandoned' items back to 'pending'.
        """
        for item in self.items:
            if force and item.status == "abandoned":
                item.status = "pending"
                item.error = None
                item.retry_count = 0
            elif item.status in ("fetch_failed", "process_failed"):
                if item.retry_count >= 3:
                    item.status = "abandoned"
                else:
                    item.status = "pending"
                    item.error = None
        self._save()

    def prune(self):
        """Remove items in terminal states."""
        self.items = [item for item in self.items if item.status not in TERMINAL_STATUSES]
        self._save()
