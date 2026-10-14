"""Lenient retention adjustments: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.manifests.retention_threshold import (
    RetentionThreshold,
    normalize_retention_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class LenientRetentionAdjustmentStatus(StrEnum):
    """Where a lenient retention adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientRetentionAdjustment:
    """One lenient retention adjustment, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    margin: float
    ratio: float
    floor_value: float
    batch_size: int
    minimum: float
    source: str
    row_count: int
    title: str
    status: LenientRetentionAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRetentionAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientRetentionAdjustmentStatus) -> bool:
        match self.status:
            case LenientRetentionAdjustmentStatus.REQUESTED:
                match next_:
                    case LenientRetentionAdjustmentStatus.REVOKED | LenientRetentionAdjustmentStatus.EXPIRED:
                        return True
                return False
            case LenientRetentionAdjustmentStatus.GRANTED:
                return next_ == LenientRetentionAdjustmentStatus.EXPIRED
            case LenientRetentionAdjustmentStatus.REVOKED:
                match next_:
                    case LenientRetentionAdjustmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRetentionAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient retention adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient retention adjustment'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.minimum - self.margin, 2)

    def copy(self) -> LenientRetentionAdjustment:
        return LenientRetentionAdjustment(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            margin=self.margin,
            ratio=self.ratio,
            floor_value=self.floor_value,
            batch_size=self.batch_size,
            minimum=self.minimum,
            source=self.source,
            row_count=self.row_count,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_retention_adjustment(code: str, label: str) -> LenientRetentionAdjustment:
    """Starts a lenient retention adjustment in status requested."""
    return LenientRetentionAdjustment(
        code=code,
        label=label,
        reviewer="",
        margin=0.0,
        ratio=0.0,
        floor_value=0.0,
        batch_size=0,
        minimum=0.0,
        source="",
        row_count=0,
        title="",
        status=LenientRetentionAdjustmentStatus.REQUESTED,
    )


class LenientRetentionAdjustmentRule(Protocol):
    """A rule a lenient retention adjustment must pass. Check returns its problems, or none."""

    def check(self, item: LenientRetentionAdjustment) -> list[str]: ...


@dataclass
class LenientRetentionAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: LenientRetentionAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRetentionAdjustmentRequiredReviewerRule:
    message: str

    def check(self, item: LenientRetentionAdjustment) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRetentionAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: LenientRetentionAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRetentionAdjustmentValidator:
    """Runs every rule of a lenient retention adjustment."""

    rules: list[LenientRetentionAdjustmentRule]

    def validate(self, item: LenientRetentionAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientRetentionAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRetentionAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_retention_adjustment_validator() -> LenientRetentionAdjustmentValidator:
    return LenientRetentionAdjustmentValidator(
        rules=[LenientRetentionAdjustmentCodeLengthRule(max_length=32), LenientRetentionAdjustmentRequiredReviewerRule(message="lenient retention adjustment needs this field"), LenientRetentionAdjustmentRequiredCodeRule(message="lenient retention adjustment needs this field")],
    )


class LenientRetentionAdjustmentStore(Protocol):
    """Keeps lenient retention adjustments by code."""

    def find(self, code: str) -> LenientRetentionAdjustment | None: ...

    def save(self, item: LenientRetentionAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRetentionAdjustment]: ...


@dataclass
class MemoryLenientRetentionAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRetentionAdjustment]
    order: list[str]

    def find(self, code: str) -> LenientRetentionAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRetentionAdjustment) -> None:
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

    def list(self) -> list[LenientRetentionAdjustment]:
        out: list[LenientRetentionAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_retention_adjustment_store() -> LenientRetentionAdjustmentStore:
    return MemoryLenientRetentionAdjustmentStore(items={}, order=[])


@dataclass
class CachedLenientRetentionAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRetentionAdjustmentStore
    entries: dict[str, LenientRetentionAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRetentionAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRetentionAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRetentionAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRetentionAdjustment]:
        return self.inner.list()


def new_cached_lenient_retention_adjustment_store(
    inner: MemoryLenientRetentionAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> LenientRetentionAdjustmentStore:
    return CachedLenientRetentionAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRetentionAdjustmentQuery:
    """Selects lenient retention adjustments. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRetentionAdjustment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRetentionAdjustment]) -> list[LenientRetentionAdjustment]:
        matched: list[LenientRetentionAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_retention_adjustments(
    store: LenientRetentionAdjustmentStore,
    query: LenientRetentionAdjustmentQuery,
) -> list[LenientRetentionAdjustment]:
    return query.apply(store.list())


@dataclass
class LenientRetentionAdjustmentView:
    """How screens and exports show a lenient retention adjustment."""

    code_text: str
    label: str
    reviewer: str
    margin: str
    ratio_text: str
    floor_value: str
    batch_size: str
    minimum: str
    source_text: str
    row_count: str
    title_text: str
    status_label: str


def to_lenient_retention_adjustment_view(item: LenientRetentionAdjustment) -> LenientRetentionAdjustmentView:
    return LenientRetentionAdjustmentView(
        code_text=item.code,
        label=item.label,
        reviewer=item.reviewer,
        margin=format(item.margin, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        batch_size=str(item.batch_size),
        minimum=format(item.minimum, ".2f"),
        source_text=item.source,
        row_count=str(item.row_count),
        title_text=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_retention_adjustment_views(
    items: list[LenientRetentionAdjustment],
) -> list[LenientRetentionAdjustmentView]:
    views: list[LenientRetentionAdjustmentView] = []
    for item in items:
        views.append(to_lenient_retention_adjustment_view(item))
    return views


def sum_lenient_retention_adjustment_view(view: LenientRetentionAdjustmentView) -> float:
    parsed_margin = float(view.margin)
    parsed_ratio = float(view.ratio_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_margin + parsed_ratio + parsed_floor_value


@dataclass
class LenientRetentionAdjustmentDesk:
    """Moves lenient retention adjustments through their life cycle and keeps a journal of what it did."""

    store: LenientRetentionAdjustmentStore
    validator: LenientRetentionAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient retention adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientRetentionAdjustmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient retention adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientRetentionAdjustmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_lenient_retention_adjustment_desk(
    store: LenientRetentionAdjustmentStore,
    clock: Clock,
) -> LenientRetentionAdjustmentDesk:
    return LenientRetentionAdjustmentDesk(
        store=store,
        validator=default_lenient_retention_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def classify_lenient_retention_adjustment(score: float) -> str:
    """Names the band a lenient retention adjustment score falls in."""
    if score < 22.1:
        return "ok"
    if score < 26.5:
        return "elevated"
    if score < 69.9:
        return "watch"
    if score < 96.9:
        return "high"
    return "minimal"


def lenient_retention_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5786.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5786.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_retention_thresholds_for_adjustment(items: list[RetentionThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_retention_adjustments_from_threshold(
    items: list[RetentionThreshold],
) -> list[LenientRetentionAdjustment]:
    out: list[LenientRetentionAdjustment] = []
    for item in items:
        derived = new_lenient_retention_adjustment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_lenient_retention_adjustment(item: LenientRetentionAdjustment) -> str:
    return normalize_retention_threshold_code(item.code)
