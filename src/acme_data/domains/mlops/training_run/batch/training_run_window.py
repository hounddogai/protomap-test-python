"""Training run windows: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.agreement.training_run_agreement import TrainingRunAgreement
from acme_data.domains.mlops.training_run.agreement.training_run_entry import training_run_entry_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TrainingRunWindowStatus(StrEnum):
    """Where a training run window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TrainingRunWindow:
    """A training run window as the training run team keeps it."""

    code: str
    name: str
    window_days: int
    notes: str
    pinned: bool
    revision: int
    status: TrainingRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunWindowStatus) -> bool:
        match self.status:
            case TrainingRunWindowStatus.OPEN:
                return next_ == TrainingRunWindowStatus.IN_REVIEW
            case TrainingRunWindowStatus.IN_REVIEW:
                return next_ == TrainingRunWindowStatus.RESOLVED
            case TrainingRunWindowStatus.RESOLVED:
                match next_:
                    case TrainingRunWindowStatus.REOPENED:
                        return True
                return False
            case TrainingRunWindowStatus.REOPENED:
                return next_ == TrainingRunWindowStatus.ARCHIVED
        return False

    def move_to(self, next_: TrainingRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(float(self.window_days) + float(self.revision), 2)

    def copy(self) -> TrainingRunWindow:
        return TrainingRunWindow(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            notes=self.notes,
            pinned=self.pinned,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_window(code: str, name: str) -> TrainingRunWindow:
    """Starts a training run window in status open."""
    return TrainingRunWindow(
        code=code,
        name=name,
        window_days=0,
        notes="",
        pinned=False,
        revision=0,
        status=TrainingRunWindowStatus.OPEN,
    )


class TrainingRunWindowStore(Protocol):
    """Keeps training run windows by code."""

    def find(self, code: str) -> TrainingRunWindow | None: ...

    def save(self, item: TrainingRunWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunWindow]: ...


@dataclass
class MemoryTrainingRunWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunWindow]
    order: list[str]

    def find(self, code: str) -> TrainingRunWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunWindow) -> None:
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

    def list(self) -> list[TrainingRunWindow]:
        out: list[TrainingRunWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_window_store() -> TrainingRunWindowStore:
    return MemoryTrainingRunWindowStore(items={}, order=[])


@dataclass
class CachedTrainingRunWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunWindowStore
    entries: dict[str, TrainingRunWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunWindow]:
        return self.inner.list()


def new_cached_training_run_window_store(
    inner: MemoryTrainingRunWindowStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunWindowStore:
    return CachedTrainingRunWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunWindowQuery:
    """Selects training run windows. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunWindow]) -> list[TrainingRunWindow]:
        matched: list[TrainingRunWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_windows(
    store: TrainingRunWindowStore,
    query: TrainingRunWindowQuery,
) -> list[TrainingRunWindow]:
    return query.apply(store.list())


@dataclass
class TrainingRunWindowView:
    """How screens and exports show a training run window."""

    code: str
    name: str
    window_days_text: str
    notes: str
    pinned: str
    revision_text: str
    status_label: str


def to_training_run_window_view(item: TrainingRunWindow) -> TrainingRunWindowView:
    return TrainingRunWindowView(
        code=item.code,
        name=item.name,
        window_days_text=str(item.window_days),
        notes=item.notes,
        pinned=f"{item.pinned}",
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_window_views(items: list[TrainingRunWindow]) -> list[TrainingRunWindowView]:
    views: list[TrainingRunWindowView] = []
    for item in items:
        views.append(to_training_run_window_view(item))
    return views


def sum_training_run_window_view(view: TrainingRunWindowView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_revision = int(view.revision_text)
    return float(parsed_window_days) + float(parsed_revision)


def training_run_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def training_run_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_training_run_window(score: float) -> str:
    """Names the band a training run window score falls in."""
    if score < 8.4:
        return "minimal"
    if score < 71.1:
        return "ok"
    if score < 91.4:
        return "high"
    return "elevated"


def probe_training_run_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_training_run_agreements_for_window(items: list[TrainingRunAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_training_run_windows_from_agreement(items: list[TrainingRunAgreement]) -> list[TrainingRunWindow]:
    out: list[TrainingRunWindow] = []
    for item in items:
        derived = new_training_run_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_training_run_window(item: TrainingRunWindow) -> float:
    return training_run_entry_weight(3, True)
