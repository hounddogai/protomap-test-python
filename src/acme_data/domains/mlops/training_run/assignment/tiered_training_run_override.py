"""Tiered training run overrides: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredTrainingRunOverrideStatus(StrEnum):
    """Where a tiered training run override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredTrainingRunOverride:
    """The record of a tiered training run override and its current status."""

    code: str
    label: str
    threshold: float
    attributes: dict[str, str]
    created_at: int
    status: TieredTrainingRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTrainingRunOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredTrainingRunOverrideStatus) -> bool:
        match self.status:
            case TieredTrainingRunOverrideStatus.OPEN:
                match next_:
                    case TieredTrainingRunOverrideStatus.REOPENED:
                        return True
                return False
            case TieredTrainingRunOverrideStatus.IN_REVIEW:
                match next_:
                    case TieredTrainingRunOverrideStatus.RESOLVED | TieredTrainingRunOverrideStatus.ARCHIVED:
                        return True
                return False
            case TieredTrainingRunOverrideStatus.RESOLVED:
                match next_:
                    case TieredTrainingRunOverrideStatus.REOPENED | TieredTrainingRunOverrideStatus.ARCHIVED:
                        return True
                return False
            case TieredTrainingRunOverrideStatus.REOPENED:
                match next_:
                    case TieredTrainingRunOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredTrainingRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered training run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.created_at) * self.threshold, 2)

    def copy(self) -> TieredTrainingRunOverride:
        return TieredTrainingRunOverride(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            attributes=self.attributes,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_training_run_override(code: str, label: str) -> TieredTrainingRunOverride:
    """Starts a tiered training run override in status open."""
    return TieredTrainingRunOverride(
        code=code,
        label=label,
        threshold=0.0,
        attributes={},
        created_at=0,
        status=TieredTrainingRunOverrideStatus.OPEN,
    )


class TieredTrainingRunOverrideRule(Protocol):
    """A rule a tiered training run override must pass. Check returns its problems, or none."""

    def check(self, item: TieredTrainingRunOverride) -> list[str]: ...


@dataclass
class TieredTrainingRunOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredTrainingRunOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class TieredTrainingRunOverrideCodeLengthRule:
    max_length: int

    def check(self, item: TieredTrainingRunOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTrainingRunOverrideThresholdRangeRule:
    min: float
    max: float

    def check(self, item: TieredTrainingRunOverride) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class TieredTrainingRunOverrideRequiredCodeRule:
    message: str

    def check(self, item: TieredTrainingRunOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredTrainingRunOverrideValidator:
    """Runs every rule of a tiered training run override."""

    rules: list[TieredTrainingRunOverrideRule]

    def validate(self, item: TieredTrainingRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredTrainingRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredTrainingRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_training_run_override_validator() -> TieredTrainingRunOverrideValidator:
    return TieredTrainingRunOverrideValidator(
        rules=[TieredTrainingRunOverrideAllowedCodeRule(allowed=["global"]), TieredTrainingRunOverrideCodeLengthRule(max_length=32), TieredTrainingRunOverrideThresholdRangeRule(min=4.2, max=3752.2), TieredTrainingRunOverrideRequiredCodeRule(message="tiered training run override needs a value")],
    )


class TieredTrainingRunOverrideStore(Protocol):
    """Keeps tiered training run overrides by code."""

    def find(self, code: str) -> TieredTrainingRunOverride | None: ...

    def save(self, item: TieredTrainingRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredTrainingRunOverride]: ...


@dataclass
class MemoryTieredTrainingRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredTrainingRunOverride]
    order: list[str]

    def find(self, code: str) -> TieredTrainingRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredTrainingRunOverride) -> None:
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

    def list(self) -> list[TieredTrainingRunOverride]:
        out: list[TieredTrainingRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_training_run_override_store() -> TieredTrainingRunOverrideStore:
    return MemoryTieredTrainingRunOverrideStore(items={}, order=[])


@dataclass
class CachedTieredTrainingRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredTrainingRunOverrideStore
    entries: dict[str, TieredTrainingRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredTrainingRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredTrainingRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredTrainingRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredTrainingRunOverride]:
        return self.inner.list()


def new_cached_tiered_training_run_override_store(
    inner: MemoryTieredTrainingRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> TieredTrainingRunOverrideStore:
    return CachedTieredTrainingRunOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredTrainingRunOverrideQuery:
    """Selects tiered training run overrides. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredTrainingRunOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredTrainingRunOverride]) -> list[TieredTrainingRunOverride]:
        matched: list[TieredTrainingRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_training_run_overrides(
    store: TieredTrainingRunOverrideStore,
    query: TieredTrainingRunOverrideQuery,
) -> list[TieredTrainingRunOverride]:
    return query.apply(store.list())


@dataclass
class TieredTrainingRunOverrideReport:
    """Totals of tiered training run overrides by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_tiered_training_run_override_report(
    title: str,
    items: list[TieredTrainingRunOverride],
    clock: Clock,
) -> TieredTrainingRunOverrideReport:
    groups: dict[str, list[TieredTrainingRunOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredTrainingRunOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return TieredTrainingRunOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredTrainingRunOverrideCoordinator:
    """Moves tiered training run overrides through their life cycle and keeps a journal of what it did."""

    store: TieredTrainingRunOverrideStore
    validator: TieredTrainingRunOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered training run override {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredTrainingRunOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered training run override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredTrainingRunOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_training_run_override_coordinator(
    store: TieredTrainingRunOverrideStore,
    clock: Clock,
) -> TieredTrainingRunOverrideCoordinator:
    return TieredTrainingRunOverrideCoordinator(
        store=store,
        validator=default_tiered_training_run_override_validator(),
        clock=clock,
        journal=[],
    )


def tiered_training_run_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_tiered_training_run_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_training_run_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_tiered_training_run_override(score: float) -> str:
    """Names the band a tiered training run override score falls in."""
    if score < 9.3:
        return "critical"
    if score < 22.1:
        return "minimal"
    return "ok"
