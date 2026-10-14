"""Fallback view baselines: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.template.default_dimension_checkpoint import (
    DefaultDimensionCheckpoint,
    normalize_default_dimension_checkpoint_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackViewBaselineStatus(StrEnum):
    """Where a fallback view baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackViewBaseline:
    """A fallback view baseline. Its code is unique within a tenant."""

    code: str
    name: str
    tags: list[str]
    active: bool
    segment: str
    description: str
    model_id: str
    discount: float
    region: str
    partition: str
    visible: bool
    status: FallbackViewBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackViewBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackViewBaselineStatus) -> bool:
        match self.status:
            case FallbackViewBaselineStatus.DRAFT:
                return next_ == FallbackViewBaselineStatus.ACTIVE or next_ == FallbackViewBaselineStatus.SUSPENDED
            case FallbackViewBaselineStatus.PENDING:
                return next_ == FallbackViewBaselineStatus.SUSPENDED or next_ == FallbackViewBaselineStatus.CLOSED
            case FallbackViewBaselineStatus.ACTIVE:
                match next_:
                    case FallbackViewBaselineStatus.CLOSED:
                        return True
                return False
            case FallbackViewBaselineStatus.SUSPENDED:
                match next_:
                    case FallbackViewBaselineStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackViewBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback view baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback view baseline'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> FallbackViewBaseline:
        return FallbackViewBaseline(
            code=self.code,
            name=self.name,
            tags=self.tags,
            active=self.active,
            segment=self.segment,
            description=self.description,
            model_id=self.model_id,
            discount=self.discount,
            region=self.region,
            partition=self.partition,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_view_baseline(code: str, name: str) -> FallbackViewBaseline:
    """Starts a fallback view baseline in status draft."""
    return FallbackViewBaseline(
        code=code,
        name=name,
        tags=[],
        active=False,
        segment="",
        description="",
        model_id="",
        discount=0.0,
        region="",
        partition="",
        visible=False,
        status=FallbackViewBaselineStatus.DRAFT,
    )


class FallbackViewBaselineRule(Protocol):
    """A rule a fallback view baseline must pass. Check returns its problems, or none."""

    def check(self, item: FallbackViewBaseline) -> list[str]: ...


@dataclass
class FallbackViewBaselineAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: FallbackViewBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is blocked"]
        return []


@dataclass
class FallbackViewBaselineDescriptionLengthRule:
    max_length: int

    def check(self, item: FallbackViewBaseline) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackViewBaselineCodePrefixRule:
    prefix: str

    def check(self, item: FallbackViewBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackViewBaselineValidator:
    """Runs every rule of a fallback view baseline."""

    rules: list[FallbackViewBaselineRule]

    def validate(self, item: FallbackViewBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackViewBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackViewBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_view_baseline_validator() -> FallbackViewBaselineValidator:
    return FallbackViewBaselineValidator(
        rules=[FallbackViewBaselineAllowedDescriptionRule(allowed=["global"]), FallbackViewBaselineDescriptionLengthRule(max_length=120), FallbackViewBaselineCodePrefixRule(prefix="Q")],
    )


class FallbackViewBaselineStore(Protocol):
    """Keeps fallback view baselines by code."""

    def find(self, code: str) -> FallbackViewBaseline | None: ...

    def save(self, item: FallbackViewBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackViewBaseline]: ...


@dataclass
class MemoryFallbackViewBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackViewBaseline]
    order: list[str]

    def find(self, code: str) -> FallbackViewBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackViewBaseline) -> None:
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

    def list(self) -> list[FallbackViewBaseline]:
        out: list[FallbackViewBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_view_baseline_store() -> FallbackViewBaselineStore:
    return MemoryFallbackViewBaselineStore(items={}, order=[])


@dataclass
class CachedFallbackViewBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackViewBaselineStore
    entries: dict[str, FallbackViewBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackViewBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackViewBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackViewBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackViewBaseline]:
        return self.inner.list()


def new_cached_fallback_view_baseline_store(
    inner: MemoryFallbackViewBaselineStore,
    ttl: int,
    clock: Clock,
) -> FallbackViewBaselineStore:
    return CachedFallbackViewBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackViewBaselineQuery:
    """Selects fallback view baselines. Empty fields match all."""

    segment: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackViewBaseline) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackViewBaseline]) -> list[FallbackViewBaseline]:
        matched: list[FallbackViewBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_view_baselines(
    store: FallbackViewBaselineStore,
    query: FallbackViewBaselineQuery,
) -> list[FallbackViewBaseline]:
    return query.apply(store.list())


@dataclass
class FallbackViewBaselineReport:
    """Totals of fallback view baselines by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_fallback_view_baseline_report(
    title: str,
    items: list[FallbackViewBaseline],
    clock: Clock,
) -> FallbackViewBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackViewBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackViewBaselineCoordinator:
    """Moves fallback view baselines through their life cycle and keeps a journal of what it did."""

    store: FallbackViewBaselineStore
    validator: FallbackViewBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback view baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackViewBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback view baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackViewBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_fallback_view_baseline_coordinator(
    store: FallbackViewBaselineStore,
    clock: Clock,
) -> FallbackViewBaselineCoordinator:
    return FallbackViewBaselineCoordinator(
        store=store,
        validator=default_fallback_view_baseline_validator(),
        clock=clock,
        journal=[],
    )


def normalize_fallback_view_baseline_code(code: str) -> str:
    """Puts a fallback view baseline code in its canonical FVB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVB-"):
        return clean
    return f"FVB-{clean.replace(' ', '-')}"


def probe_fallback_view_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-view-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_view_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_fallback_view_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_dimension_checkpoints_for_baseline(
    items: list[DefaultDimensionCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_fallback_view_baselines_from_checkpoint(
    items: list[DefaultDimensionCheckpoint],
) -> list[FallbackViewBaseline]:
    out: list[FallbackViewBaseline] = []
    for item in items:
        derived = new_fallback_view_baseline(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_fallback_view_baseline(item: FallbackViewBaseline) -> str:
    return normalize_default_dimension_checkpoint_code(item.code)
