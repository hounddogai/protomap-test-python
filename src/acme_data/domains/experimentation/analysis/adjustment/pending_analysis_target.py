"""Pending analysis targets: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.targets.pending_variant_adjustment import (
    normalize_pending_variant_adjustment_code,
)
from acme_data.domains.experimentation.variant.targets.variant_rollup import VariantRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingAnalysisTargetStatus(StrEnum):
    """Where a pending analysis target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingAnalysisTarget:
    """The record of a pending analysis target and its current status."""

    code: str
    title: str
    description: str
    discount: float
    attributes: dict[str, str]
    window_days: int
    row_count: int
    starts_at: int
    schema_version: int
    minimum: float
    status: PendingAnalysisTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAnalysisTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingAnalysisTargetStatus) -> bool:
        match self.status:
            case PendingAnalysisTargetStatus.CREATED:
                match next_:
                    case PendingAnalysisTargetStatus.VALIDATED | PendingAnalysisTargetStatus.RETIRED:
                        return True
                return False
            case PendingAnalysisTargetStatus.VALIDATED:
                return next_ == PendingAnalysisTargetStatus.PUBLISHED
            case PendingAnalysisTargetStatus.PUBLISHED:
                match next_:
                    case PendingAnalysisTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAnalysisTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending analysis target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(float(self.window_days) - float(self.row_count), 2)

    def copy(self) -> PendingAnalysisTarget:
        return PendingAnalysisTarget(
            code=self.code,
            title=self.title,
            description=self.description,
            discount=self.discount,
            attributes=self.attributes,
            window_days=self.window_days,
            row_count=self.row_count,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_analysis_target(code: str, title: str) -> PendingAnalysisTarget:
    """Starts a pending analysis target in status created."""
    return PendingAnalysisTarget(
        code=code,
        title=title,
        description="",
        discount=0.0,
        attributes={},
        window_days=0,
        row_count=0,
        starts_at=0,
        schema_version=0,
        minimum=0.0,
        status=PendingAnalysisTargetStatus.CREATED,
    )


class PendingAnalysisTargetRule(Protocol):
    """A rule a pending analysis target must pass. Check returns its problems, or none."""

    def check(self, item: PendingAnalysisTarget) -> list[str]: ...


@dataclass
class PendingAnalysisTargetWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingAnalysisTarget) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingAnalysisTargetCodePrefixRule:
    prefix: str

    def check(self, item: PendingAnalysisTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingAnalysisTargetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PendingAnalysisTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class PendingAnalysisTargetRequiredDescriptionRule:
    message: str

    def check(self, item: PendingAnalysisTarget) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAnalysisTargetValidator:
    """Runs every rule of a pending analysis target."""

    rules: list[PendingAnalysisTargetRule]

    def validate(self, item: PendingAnalysisTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingAnalysisTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAnalysisTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_analysis_target_validator() -> PendingAnalysisTargetValidator:
    return PendingAnalysisTargetValidator(
        rules=[PendingAnalysisTargetWindowDaysRangeRule(min=16, max=120), PendingAnalysisTargetCodePrefixRule(prefix="Q"), PendingAnalysisTargetAllowedTitleRule(allowed=["regional", "weighted"]), PendingAnalysisTargetRequiredDescriptionRule(message="pending analysis target needs a value")],
    )


class PendingAnalysisTargetStore(Protocol):
    """Keeps pending analysis targets by code."""

    def find(self, code: str) -> PendingAnalysisTarget | None: ...

    def save(self, item: PendingAnalysisTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAnalysisTarget]: ...


@dataclass
class MemoryPendingAnalysisTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAnalysisTarget]
    order: list[str]

    def find(self, code: str) -> PendingAnalysisTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAnalysisTarget) -> None:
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

    def list(self) -> list[PendingAnalysisTarget]:
        out: list[PendingAnalysisTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_analysis_target_store() -> PendingAnalysisTargetStore:
    return MemoryPendingAnalysisTargetStore(items={}, order=[])


@dataclass
class CachedPendingAnalysisTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAnalysisTargetStore
    entries: dict[str, PendingAnalysisTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAnalysisTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAnalysisTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAnalysisTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAnalysisTarget]:
        return self.inner.list()


def new_cached_pending_analysis_target_store(
    inner: MemoryPendingAnalysisTargetStore,
    ttl: int,
    clock: Clock,
) -> PendingAnalysisTargetStore:
    return CachedPendingAnalysisTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAnalysisTargetQuery:
    """Selects pending analysis targets. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAnalysisTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAnalysisTarget]) -> list[PendingAnalysisTarget]:
        matched: list[PendingAnalysisTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_analysis_targets(
    store: PendingAnalysisTargetStore,
    query: PendingAnalysisTargetQuery,
) -> list[PendingAnalysisTarget]:
    return query.apply(store.list())


@dataclass
class PendingAnalysisTargetReport:
    """Totals of pending analysis targets by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_pending_analysis_target_report(
    title: str,
    items: list[PendingAnalysisTarget],
    clock: Clock,
) -> PendingAnalysisTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingAnalysisTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingAnalysisTargetDesk:
    """Moves pending analysis targets through their life cycle and keeps a journal of what it did."""

    store: PendingAnalysisTargetStore
    validator: PendingAnalysisTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending analysis target {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingAnalysisTargetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending analysis target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingAnalysisTargetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_pending_analysis_target_desk(store: PendingAnalysisTargetStore, clock: Clock) -> PendingAnalysisTargetDesk:
    return PendingAnalysisTargetDesk(
        store=store,
        validator=default_pending_analysis_target_validator(),
        clock=clock,
        journal=[],
    )


def pending_analysis_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def pending_analysis_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def pending_analysis_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_analysis_target(score: float) -> str:
    """Names the band a pending analysis target score falls in."""
    if score < 18.4:
        return "minimal"
    if score < 40.7:
        return "high"
    if score < 50.3:
        return "elevated"
    if score < 83.8:
        return "watch"
    return "low"


def summarize_variant_rollups_for_target(items: list[VariantRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_pending_analysis_targets_from_rollup(items: list[VariantRollup]) -> list[PendingAnalysisTarget]:
    out: list[PendingAnalysisTarget] = []
    for item in items:
        derived = new_pending_analysis_target(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_pending_analysis_target(item: PendingAnalysisTarget) -> str:
    return normalize_pending_variant_adjustment_code(item.code)
