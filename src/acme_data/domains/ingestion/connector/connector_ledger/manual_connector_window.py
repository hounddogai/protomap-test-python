"""Manual connector windows: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualConnectorWindowStatus(StrEnum):
    """Where a manual connector window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualConnectorWindow:
    """A manual connector window as the connector team keeps it."""

    code: str
    title: str
    active: bool
    starts_at: int
    tags: list[str]
    batch_size: int
    visible: bool
    partition: str
    category: str
    version: int
    drift: float
    status: ManualConnectorWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConnectorWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualConnectorWindowStatus) -> bool:
        match self.status:
            case ManualConnectorWindowStatus.PROPOSED:
                match next_:
                    case ManualConnectorWindowStatus.REJECTED | ManualConnectorWindowStatus.WITHDRAWN:
                        return True
                return False
            case ManualConnectorWindowStatus.APPROVED:
                return next_ == ManualConnectorWindowStatus.REJECTED
            case ManualConnectorWindowStatus.REJECTED:
                match next_:
                    case ManualConnectorWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConnectorWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual connector window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.starts_at) - self.drift, 2)

    def copy(self) -> ManualConnectorWindow:
        return ManualConnectorWindow(
            code=self.code,
            title=self.title,
            active=self.active,
            starts_at=self.starts_at,
            tags=self.tags,
            batch_size=self.batch_size,
            visible=self.visible,
            partition=self.partition,
            category=self.category,
            version=self.version,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_connector_window(code: str, title: str) -> ManualConnectorWindow:
    """Starts a manual connector window in status proposed."""
    return ManualConnectorWindow(
        code=code,
        title=title,
        active=False,
        starts_at=0,
        tags=[],
        batch_size=0,
        visible=False,
        partition="",
        category="",
        version=0,
        drift=0.0,
        status=ManualConnectorWindowStatus.PROPOSED,
    )


class ManualConnectorWindowRule(Protocol):
    """A rule a manual connector window must pass. Check returns its problems, or none."""

    def check(self, item: ManualConnectorWindow) -> list[str]: ...


@dataclass
class ManualConnectorWindowBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ManualConnectorWindow) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConnectorWindowTitleLengthRule:
    max_length: int

    def check(self, item: ManualConnectorWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConnectorWindowAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: ManualConnectorWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is out of range"]
        return []


@dataclass
class ManualConnectorWindowStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualConnectorWindow) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ManualConnectorWindowRequiredPartitionRule:
    message: str

    def check(self, item: ManualConnectorWindow) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConnectorWindowValidator:
    """Runs every rule of a manual connector window."""

    rules: list[ManualConnectorWindowRule]

    def validate(self, item: ManualConnectorWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConnectorWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConnectorWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_connector_window_validator() -> ManualConnectorWindowValidator:
    return ManualConnectorWindowValidator(
        rules=[ManualConnectorWindowBatchSizeRangeRule(min=255, max=3600), ManualConnectorWindowTitleLengthRule(max_length=1000), ManualConnectorWindowAllowedPartitionRule(allowed=["manual", "global"]), ManualConnectorWindowStartsAtRangeRule(min=255, max=255), ManualConnectorWindowRequiredPartitionRule(message="manual connector window needs this field")],
    )


class ManualConnectorWindowStore(Protocol):
    """Keeps manual connector windows by code."""

    def find(self, code: str) -> ManualConnectorWindow | None: ...

    def save(self, item: ManualConnectorWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConnectorWindow]: ...


@dataclass
class MemoryManualConnectorWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConnectorWindow]
    order: list[str]

    def find(self, code: str) -> ManualConnectorWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConnectorWindow) -> None:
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

    def list(self) -> list[ManualConnectorWindow]:
        out: list[ManualConnectorWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_connector_window_store() -> ManualConnectorWindowStore:
    return MemoryManualConnectorWindowStore(items={}, order=[])


@dataclass
class CachedManualConnectorWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConnectorWindowStore
    entries: dict[str, ManualConnectorWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConnectorWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConnectorWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConnectorWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConnectorWindow]:
        return self.inner.list()


def new_cached_manual_connector_window_store(
    inner: MemoryManualConnectorWindowStore,
    ttl: int,
    clock: Clock,
) -> ManualConnectorWindowStore:
    return CachedManualConnectorWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConnectorWindowQuery:
    """Selects manual connector windows. Empty fields match all."""

    category: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConnectorWindow) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConnectorWindow]) -> list[ManualConnectorWindow]:
        matched: list[ManualConnectorWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_connector_windows(
    store: ManualConnectorWindowStore,
    query: ManualConnectorWindowQuery,
) -> list[ManualConnectorWindow]:
    return query.apply(store.list())


@dataclass
class ManualConnectorWindowView:
    """How screens and exports show a manual connector window."""

    code_text: str
    title: str
    active: str
    starts_at: str
    batch_size: str
    visible: str
    partition: str
    category_text: str
    version: str
    drift_text: str
    status_label: str


def to_manual_connector_window_view(item: ManualConnectorWindow) -> ManualConnectorWindowView:
    return ManualConnectorWindowView(
        code_text=item.code,
        title=item.title,
        active=f"{item.active}",
        starts_at=str(item.starts_at),
        batch_size=str(item.batch_size),
        visible=f"{item.visible}",
        partition=truncate(item.partition, 120),
        category_text=item.category,
        version=str(item.version),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_connector_window_views(items: list[ManualConnectorWindow]) -> list[ManualConnectorWindowView]:
    views: list[ManualConnectorWindowView] = []
    for item in items:
        views.append(to_manual_connector_window_view(item))
    return views


def sum_manual_connector_window_view(view: ManualConnectorWindowView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_batch_size = int(view.batch_size)
    parsed_version = int(view.version)
    return float(parsed_starts_at) + float(parsed_batch_size) + float(parsed_version)


@dataclass
class ManualConnectorWindowManager:
    """Moves manual connector windows through their life cycle and keeps a journal of what it did."""

    store: ManualConnectorWindowStore
    validator: ManualConnectorWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual connector window {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualConnectorWindowStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual connector window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualConnectorWindowStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_connector_window_manager(
    store: ManualConnectorWindowStore,
    clock: Clock,
) -> ManualConnectorWindowManager:
    return ManualConnectorWindowManager(
        store=store,
        validator=default_manual_connector_window_validator(),
        clock=clock,
        journal=[],
    )


def classify_manual_connector_window(score: float) -> str:
    """Names the band a manual connector window score falls in."""
    if score < 58.7:
        return "critical"
    if score < 87.5:
        return "high"
    return "low"


def normalize_manual_connector_window_code(code: str) -> str:
    """Puts a manual connector window code in its canonical MCW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCW-"):
        return clean
    return f"MCW-{clean.replace(' ', '-')}"


def manual_connector_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def manual_connector_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
