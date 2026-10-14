"""Pending measure overrides: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class PendingMeasureOverrideStatus(StrEnum):
    """Where a pending measure override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingMeasureOverride:
    """One pending measure override, with what the planners need to act on it."""

    code: str
    label: str
    watermark: int
    archived: bool
    dataset_id: str
    region: str
    priority: int
    threshold: float
    floor_value: float
    title: str
    status: PendingMeasureOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMeasureOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingMeasureOverrideStatus) -> bool:
        match self.status:
            case PendingMeasureOverrideStatus.DRAFT:
                return next_ == PendingMeasureOverrideStatus.PENDING
            case PendingMeasureOverrideStatus.PENDING:
                match next_:
                    case PendingMeasureOverrideStatus.ACTIVE | PendingMeasureOverrideStatus.CLOSED:
                        return True
                return False
            case PendingMeasureOverrideStatus.ACTIVE:
                match next_:
                    case PendingMeasureOverrideStatus.SUSPENDED | PendingMeasureOverrideStatus.CLOSED:
                        return True
                return False
            case PendingMeasureOverrideStatus.SUSPENDED:
                return next_ == PendingMeasureOverrideStatus.CLOSED
        return False

    def move_to(self, next_: PendingMeasureOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending measure override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending measure override'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.watermark) * self.threshold, 2)

    def copy(self) -> PendingMeasureOverride:
        return PendingMeasureOverride(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            archived=self.archived,
            dataset_id=self.dataset_id,
            region=self.region,
            priority=self.priority,
            threshold=self.threshold,
            floor_value=self.floor_value,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_measure_override(code: str, label: str) -> PendingMeasureOverride:
    """Starts a pending measure override in status draft."""
    return PendingMeasureOverride(
        code=code,
        label=label,
        watermark=0,
        archived=False,
        dataset_id="",
        region="",
        priority=0,
        threshold=0.0,
        floor_value=0.0,
        title="",
        status=PendingMeasureOverrideStatus.DRAFT,
    )


class PendingMeasureOverrideRule(Protocol):
    """A rule a pending measure override must pass. Check returns its problems, or none."""

    def check(self, item: PendingMeasureOverride) -> list[str]: ...


@dataclass
class PendingMeasureOverrideThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PendingMeasureOverride) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class PendingMeasureOverridePriorityRangeRule:
    min: int
    max: int

    def check(self, item: PendingMeasureOverride) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingMeasureOverrideAllowedRegionRule:
    allowed: list[str]

    def check(self, item: PendingMeasureOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is unknown"]
        return []


@dataclass
class PendingMeasureOverrideRequiredRegionRule:
    message: str

    def check(self, item: PendingMeasureOverride) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingMeasureOverrideValidator:
    """Runs every rule of a pending measure override."""

    rules: list[PendingMeasureOverrideRule]

    def validate(self, item: PendingMeasureOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingMeasureOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingMeasureOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_measure_override_validator() -> PendingMeasureOverrideValidator:
    return PendingMeasureOverrideValidator(
        rules=[PendingMeasureOverrideThresholdRangeRule(min=3.5, max=2117.6), PendingMeasureOverridePriorityRangeRule(min=16, max=1000), PendingMeasureOverrideAllowedRegionRule(allowed=[]), PendingMeasureOverrideRequiredRegionRule(message="pending measure override needs a value")],
    )


class PendingMeasureOverrideStore(Protocol):
    """Keeps pending measure overrides by code."""

    def find(self, code: str) -> PendingMeasureOverride | None: ...

    def save(self, item: PendingMeasureOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingMeasureOverride]: ...


@dataclass
class MemoryPendingMeasureOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingMeasureOverride]
    order: list[str]

    def find(self, code: str) -> PendingMeasureOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingMeasureOverride) -> None:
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

    def list(self) -> list[PendingMeasureOverride]:
        out: list[PendingMeasureOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_measure_override_store() -> PendingMeasureOverrideStore:
    return MemoryPendingMeasureOverrideStore(items={}, order=[])


@dataclass
class CachedPendingMeasureOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingMeasureOverrideStore
    entries: dict[str, PendingMeasureOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingMeasureOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingMeasureOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingMeasureOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingMeasureOverride]:
        return self.inner.list()


def new_cached_pending_measure_override_store(
    inner: MemoryPendingMeasureOverrideStore,
    ttl: int,
    clock: Clock,
) -> PendingMeasureOverrideStore:
    return CachedPendingMeasureOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingMeasureOverrideQuery:
    """Selects pending measure overrides. Empty fields match all."""

    region: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingMeasureOverride) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingMeasureOverride]) -> list[PendingMeasureOverride]:
        matched: list[PendingMeasureOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_measure_overrides(
    store: PendingMeasureOverrideStore,
    query: PendingMeasureOverrideQuery,
) -> list[PendingMeasureOverride]:
    return query.apply(store.list())


@dataclass
class PendingMeasureOverrideView:
    """How screens and exports show a pending measure override."""

    code: str
    label: str
    watermark: str
    archived_text: str
    dataset_id: str
    region: str
    priority: str
    threshold_text: str
    floor_value_text: str
    title_text: str
    status_label: str


def to_pending_measure_override_view(item: PendingMeasureOverride) -> PendingMeasureOverrideView:
    return PendingMeasureOverrideView(
        code=item.code,
        label=truncate(item.label, 64),
        watermark=str(item.watermark),
        archived_text=f"{item.archived}",
        dataset_id=item.dataset_id,
        region=item.region,
        priority=str(item.priority),
        threshold_text=format(item.threshold, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        title_text=truncate(item.title, 120),
        status_label=f"{item.status}".upper(),
    )


def to_pending_measure_override_views(items: list[PendingMeasureOverride]) -> list[PendingMeasureOverrideView]:
    views: list[PendingMeasureOverrideView] = []
    for item in items:
        views.append(to_pending_measure_override_view(item))
    return views


def sum_pending_measure_override_view(view: PendingMeasureOverrideView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_priority = int(view.priority)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_watermark) + float(parsed_priority) + parsed_threshold


@dataclass
class PendingMeasureOverrideService:
    """Moves pending measure overrides through their life cycle and keeps a journal of what it did."""

    store: PendingMeasureOverrideStore
    validator: PendingMeasureOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending measure override {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingMeasureOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending measure override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingMeasureOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_measure_override_service(
    store: PendingMeasureOverrideStore,
    clock: Clock,
) -> PendingMeasureOverrideService:
    return PendingMeasureOverrideService(
        store=store,
        validator=default_pending_measure_override_validator(),
        clock=clock,
        journal=[],
    )


def classify_pending_measure_override(score: float) -> str:
    """Names the band a pending measure override score falls in."""
    if score < 43.1:
        return "medium"
    if score < 70.6:
        return "elevated"
    return "high"


def normalize_pending_measure_override_code(code: str) -> str:
    """Puts a pending measure override code in its canonical PMO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMO-"):
        return clean
    return f"PMO-{clean.replace(' ', '-')}"
