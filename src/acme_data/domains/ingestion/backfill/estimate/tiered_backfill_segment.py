"""Tiered backfill segments: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.exception.regional_backfill_estimate import (
    RegionalBackfillEstimate,
    normalize_regional_backfill_estimate_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredBackfillSegmentStatus(StrEnum):
    """Where a tiered backfill segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredBackfillSegment:
    """A tiered backfill segment as the backfill team keeps it."""

    code: str
    name: str
    currency: str
    label: str
    revision: int
    minimum: float
    region: str
    row_count: int
    job_id: str
    status: TieredBackfillSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBackfillSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredBackfillSegmentStatus) -> bool:
        match self.status:
            case TieredBackfillSegmentStatus.REQUESTED:
                return next_ == TieredBackfillSegmentStatus.GRANTED or next_ == TieredBackfillSegmentStatus.EXPIRED
            case TieredBackfillSegmentStatus.GRANTED:
                return next_ == TieredBackfillSegmentStatus.EXPIRED
            case TieredBackfillSegmentStatus.REVOKED:
                match next_:
                    case TieredBackfillSegmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredBackfillSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered backfill segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'tiered backfill segment'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.revision) + self.minimum, 2)

    def copy(self) -> TieredBackfillSegment:
        return TieredBackfillSegment(
            code=self.code,
            name=self.name,
            currency=self.currency,
            label=self.label,
            revision=self.revision,
            minimum=self.minimum,
            region=self.region,
            row_count=self.row_count,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_backfill_segment(code: str, name: str) -> TieredBackfillSegment:
    """Starts a tiered backfill segment in status requested."""
    return TieredBackfillSegment(
        code=code,
        name=name,
        currency="",
        label="",
        revision=0,
        minimum=0.0,
        region="",
        row_count=0,
        job_id="",
        status=TieredBackfillSegmentStatus.REQUESTED,
    )


class TieredBackfillSegmentRule(Protocol):
    """A rule a tiered backfill segment must pass. Check returns its problems, or none."""

    def check(self, item: TieredBackfillSegment) -> list[str]: ...


@dataclass
class TieredBackfillSegmentRequiredLabelRule:
    message: str

    def check(self, item: TieredBackfillSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBackfillSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredBackfillSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class TieredBackfillSegmentRequiredCurrencyRule:
    message: str

    def check(self, item: TieredBackfillSegment) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBackfillSegmentValidator:
    """Runs every rule of a tiered backfill segment."""

    rules: list[TieredBackfillSegmentRule]

    def validate(self, item: TieredBackfillSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredBackfillSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredBackfillSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_backfill_segment_validator() -> TieredBackfillSegmentValidator:
    return TieredBackfillSegmentValidator(
        rules=[TieredBackfillSegmentRequiredLabelRule(message="tiered backfill segment needs a value"), TieredBackfillSegmentAllowedCodeRule(allowed=["lenient", "legacy", "rolling"]), TieredBackfillSegmentRequiredCurrencyRule(message="tiered backfill segment needs a value")],
    )


class TieredBackfillSegmentStore(Protocol):
    """Keeps tiered backfill segments by code."""

    def find(self, code: str) -> TieredBackfillSegment | None: ...

    def save(self, item: TieredBackfillSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredBackfillSegment]: ...


@dataclass
class MemoryTieredBackfillSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredBackfillSegment]
    order: list[str]

    def find(self, code: str) -> TieredBackfillSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredBackfillSegment) -> None:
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

    def list(self) -> list[TieredBackfillSegment]:
        out: list[TieredBackfillSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_backfill_segment_store() -> TieredBackfillSegmentStore:
    return MemoryTieredBackfillSegmentStore(items={}, order=[])


@dataclass
class CachedTieredBackfillSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredBackfillSegmentStore
    entries: dict[str, TieredBackfillSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredBackfillSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredBackfillSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredBackfillSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredBackfillSegment]:
        return self.inner.list()


def new_cached_tiered_backfill_segment_store(
    inner: MemoryTieredBackfillSegmentStore,
    ttl: int,
    clock: Clock,
) -> TieredBackfillSegmentStore:
    return CachedTieredBackfillSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredBackfillSegmentQuery:
    """Selects tiered backfill segments. Empty fields match all."""

    region: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredBackfillSegment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredBackfillSegment]) -> list[TieredBackfillSegment]:
        matched: list[TieredBackfillSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_backfill_segments(
    store: TieredBackfillSegmentStore,
    query: TieredBackfillSegmentQuery,
) -> list[TieredBackfillSegment]:
    return query.apply(store.list())


@dataclass
class TieredBackfillSegmentView:
    """How screens and exports show a tiered backfill segment."""

    code_text: str
    name: str
    currency: str
    label: str
    revision_text: str
    minimum_text: str
    region: str
    row_count: str
    job_id_text: str
    status_label: str


def to_tiered_backfill_segment_view(item: TieredBackfillSegment) -> TieredBackfillSegmentView:
    return TieredBackfillSegmentView(
        code_text=item.code,
        name=item.name,
        currency=item.currency,
        label=item.label,
        revision_text=str(item.revision),
        minimum_text=format(item.minimum, ".2f"),
        region=item.region,
        row_count=str(item.row_count),
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_backfill_segment_views(items: list[TieredBackfillSegment]) -> list[TieredBackfillSegmentView]:
    views: list[TieredBackfillSegmentView] = []
    for item in items:
        views.append(to_tiered_backfill_segment_view(item))
    return views


def sum_tiered_backfill_segment_view(view: TieredBackfillSegmentView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_minimum = float(view.minimum_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_revision) + parsed_minimum + float(parsed_row_count)


@dataclass
class TieredBackfillSegmentReport:
    """Totals of tiered backfill segments by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_tiered_backfill_segment_report(
    title: str,
    items: list[TieredBackfillSegment],
    clock: Clock,
) -> TieredBackfillSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return TieredBackfillSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredBackfillSegmentService:
    """Moves tiered backfill segments through their life cycle and keeps a journal of what it did."""

    store: TieredBackfillSegmentStore
    validator: TieredBackfillSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered backfill segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredBackfillSegmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered backfill segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredBackfillSegmentStatus.EXPIRED)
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


def new_tiered_backfill_segment_service(
    store: TieredBackfillSegmentStore,
    clock: Clock,
) -> TieredBackfillSegmentService:
    return TieredBackfillSegmentService(
        store=store,
        validator=default_tiered_backfill_segment_validator(),
        clock=clock,
        journal=[],
    )


def tiered_backfill_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_backfill_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89937.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89937.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_backfill_segment(score: float) -> str:
    """Names the band a tiered backfill segment score falls in."""
    if score < 6.4:
        return "watch"
    if score < 21.6:
        return "critical"
    if score < 54.1:
        return "ok"
    if score < 64.4:
        return "low"
    return "medium"


def tiered_backfill_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_regional_backfill_estimates_for_segment(items: list[RegionalBackfillEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_tiered_backfill_segments_from_estimate(
    items: list[RegionalBackfillEstimate],
) -> list[TieredBackfillSegment]:
    out: list[TieredBackfillSegment] = []
    for item in items:
        derived = new_tiered_backfill_segment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_tiered_backfill_segment(item: TieredBackfillSegment) -> str:
    return normalize_regional_backfill_estimate_code(item.code)
