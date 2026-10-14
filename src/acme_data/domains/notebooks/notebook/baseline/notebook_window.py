"""Notebook windows: the record, its validation rules, stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.exception.cell_run_threshold import (
    CellRunThreshold,
    cell_run_threshold_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class NotebookWindowStatus(StrEnum):
    """Where a notebook window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class NotebookWindow:
    """The record of a notebook window and its current status."""

    code: str
    title: str
    quantity: int
    dataset_id: str
    contact_email: str
    expires_at: int
    feature_name: str
    priority: int
    pinned: bool
    status: NotebookWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: NotebookWindowStatus) -> bool:
        match self.status:
            case NotebookWindowStatus.NEW:
                return next_ == NotebookWindowStatus.FAILED
            case NotebookWindowStatus.QUEUED:
                return next_ == NotebookWindowStatus.DONE
            case NotebookWindowStatus.RUNNING:
                return next_ == NotebookWindowStatus.DONE or next_ == NotebookWindowStatus.FAILED
            case NotebookWindowStatus.DONE:
                match next_:
                    case NotebookWindowStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'notebook window'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.priority) - float(self.quantity), 2)

    def copy(self) -> NotebookWindow:
        return NotebookWindow(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            dataset_id=self.dataset_id,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            feature_name=self.feature_name,
            priority=self.priority,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_window(code: str, title: str) -> NotebookWindow:
    """Starts a notebook window in status new."""
    return NotebookWindow(
        code=code,
        title=title,
        quantity=0,
        dataset_id="",
        contact_email="",
        expires_at=0,
        feature_name="",
        priority=0,
        pinned=False,
        status=NotebookWindowStatus.NEW,
    )


class NotebookWindowRule(Protocol):
    """A rule a notebook window must pass. Check returns its problems, or none."""

    def check(self, item: NotebookWindow) -> list[str]: ...


@dataclass
class NotebookWindowTitleLengthRule:
    max_length: int

    def check(self, item: NotebookWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookWindowCodeLengthRule:
    max_length: int

    def check(self, item: NotebookWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookWindowRequiredCodeRule:
    message: str

    def check(self, item: NotebookWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookWindowValidator:
    """Runs every rule of a notebook window."""

    rules: list[NotebookWindowRule]

    def validate(self, item: NotebookWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_window_validator() -> NotebookWindowValidator:
    return NotebookWindowValidator(
        rules=[NotebookWindowTitleLengthRule(max_length=255), NotebookWindowCodeLengthRule(max_length=32), NotebookWindowRequiredCodeRule(message="notebook window needs a value")],
    )


class NotebookWindowStore(Protocol):
    """Keeps notebook windows by code."""

    def find(self, code: str) -> NotebookWindow | None: ...

    def save(self, item: NotebookWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookWindow]: ...


@dataclass
class MemoryNotebookWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookWindow]
    order: list[str]

    def find(self, code: str) -> NotebookWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookWindow) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[NotebookWindow]:
        out: list[NotebookWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_window_store() -> NotebookWindowStore:
    return MemoryNotebookWindowStore(items={}, order=[])


@dataclass
class CachedNotebookWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookWindowStore
    entries: dict[str, NotebookWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookWindow]:
        return self.inner.list()


def new_cached_notebook_window_store(
    inner: MemoryNotebookWindowStore,
    ttl: int,
    clock: Clock,
) -> NotebookWindowStore:
    return CachedNotebookWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookWindowQuery:
    """Selects notebook windows. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookWindow]) -> list[NotebookWindow]:
        matched: list[NotebookWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_windows(store: NotebookWindowStore, query: NotebookWindowQuery) -> list[NotebookWindow]:
    return query.apply(store.list())


def notebook_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_notebook_window(score: float) -> str:
    """Names the band a notebook window score falls in."""
    if score < 50.8:
        return "elevated"
    if score < 76.0:
        return "low"
    if score < 83.9:
        return "minimal"
    return "ok"


def probe_notebook_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_cell_run_thresholds_for_window(items: list[CellRunThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_notebook_windows_from_threshold(items: list[CellRunThreshold]) -> list[NotebookWindow]:
    out: list[NotebookWindow] = []
    for item in items:
        derived = new_notebook_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_notebook_window(item: NotebookWindow) -> float:
    return cell_run_threshold_weight(3, True)
