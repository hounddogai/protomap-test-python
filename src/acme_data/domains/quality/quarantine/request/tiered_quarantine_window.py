"""Tiered quarantine windows: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TieredQuarantineWindowStatus(StrEnum):
    """Where a tiered quarantine window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredQuarantineWindow:
    """One tiered quarantine window, with what the planners need to act on it."""

    code: str
    label: str
    minimum: float
    discount: float
    batch_size: int
    tags: list[str]
    limit: int
    attributes: dict[str, str]
    region: str
    status: TieredQuarantineWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQuarantineWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredQuarantineWindowStatus) -> bool:
        match self.status:
            case TieredQuarantineWindowStatus.OPEN:
                return next_ == TieredQuarantineWindowStatus.RESOLVED
            case TieredQuarantineWindowStatus.IN_REVIEW:
                return next_ == TieredQuarantineWindowStatus.RESOLVED or next_ == TieredQuarantineWindowStatus.REOPENED
            case TieredQuarantineWindowStatus.RESOLVED:
                match next_:
                    case TieredQuarantineWindowStatus.REOPENED | TieredQuarantineWindowStatus.ARCHIVED:
                        return True
                return False
            case TieredQuarantineWindowStatus.REOPENED:
                return next_ == TieredQuarantineWindowStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredQuarantineWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered quarantine window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.batch_size) * self.minimum, 2)

    def copy(self) -> TieredQuarantineWindow:
        return TieredQuarantineWindow(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            discount=self.discount,
            batch_size=self.batch_size,
            tags=self.tags,
            limit=self.limit,
            attributes=self.attributes,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_quarantine_window(code: str, label: str) -> TieredQuarantineWindow:
    """Starts a tiered quarantine window in status open."""
    return TieredQuarantineWindow(
        code=code,
        label=label,
        minimum=0.0,
        discount=0.0,
        batch_size=0,
        tags=[],
        limit=0,
        attributes={},
        region="",
        status=TieredQuarantineWindowStatus.OPEN,
    )


class TieredQuarantineWindowRule(Protocol):
    """A rule a tiered quarantine window must pass. Check returns its problems, or none."""

    def check(self, item: TieredQuarantineWindow) -> list[str]: ...


@dataclass
class TieredQuarantineWindowLimitRangeRule:
    min: int
    max: int

    def check(self, item: TieredQuarantineWindow) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class TieredQuarantineWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TieredQuarantineWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class TieredQuarantineWindowBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: TieredQuarantineWindow) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class TieredQuarantineWindowLabelLengthRule:
    max_length: int

    def check(self, item: TieredQuarantineWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQuarantineWindowRequiredRegionRule:
    message: str

    def check(self, item: TieredQuarantineWindow) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQuarantineWindowValidator:
    """Runs every rule of a tiered quarantine window."""

    rules: list[TieredQuarantineWindowRule]

    def validate(self, item: TieredQuarantineWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredQuarantineWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQuarantineWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_quarantine_window_validator() -> TieredQuarantineWindowValidator:
    return TieredQuarantineWindowValidator(
        rules=[TieredQuarantineWindowLimitRangeRule(min=64, max=80), TieredQuarantineWindowAllowedLabelRule(allowed=["strict", "pending"]), TieredQuarantineWindowBatchSizeRangeRule(min=80, max=1000), TieredQuarantineWindowLabelLengthRule(max_length=3600), TieredQuarantineWindowRequiredRegionRule(message="tiered quarantine window needs a value")],
    )


class TieredQuarantineWindowStore(Protocol):
    """Keeps tiered quarantine windows by code."""

    def find(self, code: str) -> TieredQuarantineWindow | None: ...

    def save(self, item: TieredQuarantineWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQuarantineWindow]: ...


@dataclass
class MemoryTieredQuarantineWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQuarantineWindow]
    order: list[str]

    def find(self, code: str) -> TieredQuarantineWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQuarantineWindow) -> None:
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

    def list(self) -> list[TieredQuarantineWindow]:
        out: list[TieredQuarantineWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_quarantine_window_store() -> TieredQuarantineWindowStore:
    return MemoryTieredQuarantineWindowStore(items={}, order=[])


@dataclass
class CachedTieredQuarantineWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQuarantineWindowStore
    entries: dict[str, TieredQuarantineWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQuarantineWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQuarantineWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQuarantineWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQuarantineWindow]:
        return self.inner.list()


def new_cached_tiered_quarantine_window_store(
    inner: MemoryTieredQuarantineWindowStore,
    ttl: int,
    clock: Clock,
) -> TieredQuarantineWindowStore:
    return CachedTieredQuarantineWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQuarantineWindowQuery:
    """Selects tiered quarantine windows. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQuarantineWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQuarantineWindow]) -> list[TieredQuarantineWindow]:
        matched: list[TieredQuarantineWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_quarantine_windows(
    store: TieredQuarantineWindowStore,
    query: TieredQuarantineWindowQuery,
) -> list[TieredQuarantineWindow]:
    return query.apply(store.list())


@dataclass
class TieredQuarantineWindowView:
    """How screens and exports show a tiered quarantine window."""

    code: str
    label: str
    minimum: str
    discount: str
    batch_size: str
    limit: str
    region_text: str
    status_label: str


def to_tiered_quarantine_window_view(item: TieredQuarantineWindow) -> TieredQuarantineWindowView:
    return TieredQuarantineWindowView(
        code=item.code,
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        discount=format(item.discount, ".2f"),
        batch_size=str(item.batch_size),
        limit=str(item.limit),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_quarantine_window_views(items: list[TieredQuarantineWindow]) -> list[TieredQuarantineWindowView]:
    views: list[TieredQuarantineWindowView] = []
    for item in items:
        views.append(to_tiered_quarantine_window_view(item))
    return views


def sum_tiered_quarantine_window_view(view: TieredQuarantineWindowView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_discount = float(view.discount)
    parsed_batch_size = int(view.batch_size)
    return parsed_minimum + parsed_discount + float(parsed_batch_size)


@dataclass
class TieredQuarantineWindowWorkflow:
    """Moves tiered quarantine windows through their life cycle and keeps a journal of what it did."""

    store: TieredQuarantineWindowStore
    validator: TieredQuarantineWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered quarantine window {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredQuarantineWindowStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered quarantine window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredQuarantineWindowStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_tiered_quarantine_window_workflow(
    store: TieredQuarantineWindowStore,
    clock: Clock,
) -> TieredQuarantineWindowWorkflow:
    return TieredQuarantineWindowWorkflow(
        store=store,
        validator=default_tiered_quarantine_window_validator(),
        clock=clock,
        journal=[],
    )


def tiered_quarantine_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_tiered_quarantine_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_quarantine_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
