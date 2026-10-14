"""Fallback certification segments: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.domain_baseline.legacy_domain_baseline import legacy_domain_baseline_bucket
from acme_data.domains.catalogops.domain.domain_baseline.tiered_domain_exception import TieredDomainException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackCertificationSegmentStatus(StrEnum):
    """Where a fallback certification segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackCertificationSegment:
    """The record of a fallback certification segment and its current status."""

    code: str
    title: str
    revision: int
    column: str
    row_count: int
    reviewer: str
    priority: int
    status: FallbackCertificationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCertificationSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackCertificationSegmentStatus) -> bool:
        match self.status:
            case FallbackCertificationSegmentStatus.PROPOSED:
                match next_:
                    case FallbackCertificationSegmentStatus.REJECTED | FallbackCertificationSegmentStatus.WITHDRAWN:
                        return True
                return False
            case FallbackCertificationSegmentStatus.APPROVED:
                return next_ == FallbackCertificationSegmentStatus.WITHDRAWN
            case FallbackCertificationSegmentStatus.REJECTED:
                match next_:
                    case FallbackCertificationSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackCertificationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback certification segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'fallback certification segment'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.revision) - float(self.priority), 2)

    def copy(self) -> FallbackCertificationSegment:
        return FallbackCertificationSegment(
            code=self.code,
            title=self.title,
            revision=self.revision,
            column=self.column,
            row_count=self.row_count,
            reviewer=self.reviewer,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_certification_segment(code: str, title: str) -> FallbackCertificationSegment:
    """Starts a fallback certification segment in status proposed."""
    return FallbackCertificationSegment(
        code=code,
        title=title,
        revision=0,
        column="",
        row_count=0,
        reviewer="",
        priority=0,
        status=FallbackCertificationSegmentStatus.PROPOSED,
    )


class FallbackCertificationSegmentRule(Protocol):
    """A rule a fallback certification segment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCertificationSegment) -> list[str]: ...


@dataclass
class FallbackCertificationSegmentCodeLengthRule:
    max_length: int

    def check(self, item: FallbackCertificationSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCertificationSegmentAllowedColumnRule:
    allowed: list[str]

    def check(self, item: FallbackCertificationSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is expired"]
        return []


@dataclass
class FallbackCertificationSegmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCertificationSegment) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class FallbackCertificationSegmentCodePrefixRule:
    prefix: str

    def check(self, item: FallbackCertificationSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackCertificationSegmentColumnLengthRule:
    max_length: int

    def check(self, item: FallbackCertificationSegment) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCertificationSegmentValidator:
    """Runs every rule of a fallback certification segment."""

    rules: list[FallbackCertificationSegmentRule]

    def validate(self, item: FallbackCertificationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackCertificationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCertificationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_certification_segment_validator() -> FallbackCertificationSegmentValidator:
    return FallbackCertificationSegmentValidator(
        rules=[FallbackCertificationSegmentCodeLengthRule(max_length=16), FallbackCertificationSegmentAllowedColumnRule(allowed=["pending", "batched"]), FallbackCertificationSegmentRevisionRangeRule(min=255, max=1000), FallbackCertificationSegmentCodePrefixRule(prefix="REF"), FallbackCertificationSegmentColumnLengthRule(max_length=3600)],
    )


class FallbackCertificationSegmentStore(Protocol):
    """Keeps fallback certification segments by code."""

    def find(self, code: str) -> FallbackCertificationSegment | None: ...

    def save(self, item: FallbackCertificationSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCertificationSegment]: ...


@dataclass
class MemoryFallbackCertificationSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCertificationSegment]
    order: list[str]

    def find(self, code: str) -> FallbackCertificationSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCertificationSegment) -> None:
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

    def list(self) -> list[FallbackCertificationSegment]:
        out: list[FallbackCertificationSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_certification_segment_store() -> FallbackCertificationSegmentStore:
    return MemoryFallbackCertificationSegmentStore(items={}, order=[])


@dataclass
class CachedFallbackCertificationSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCertificationSegmentStore
    entries: dict[str, FallbackCertificationSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCertificationSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCertificationSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCertificationSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCertificationSegment]:
        return self.inner.list()


def new_cached_fallback_certification_segment_store(
    inner: MemoryFallbackCertificationSegmentStore,
    ttl: int,
    clock: Clock,
) -> FallbackCertificationSegmentStore:
    return CachedFallbackCertificationSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCertificationSegmentQuery:
    """Selects fallback certification segments. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCertificationSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCertificationSegment]) -> list[FallbackCertificationSegment]:
        matched: list[FallbackCertificationSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_certification_segments(
    store: FallbackCertificationSegmentStore,
    query: FallbackCertificationSegmentQuery,
) -> list[FallbackCertificationSegment]:
    return query.apply(store.list())


class FallbackCertificationSegmentAdjuster(Protocol):
    """One step of the fallback certification segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCertificationSegment, value: float) -> float: ...


@dataclass
class RoundingFallbackCertificationSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackCertificationSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapFallbackCertificationSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackCertificationSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredFallbackCertificationSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackCertificationSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackCertificationSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackCertificationSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackCertificationSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackCertificationSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackCertificationSegmentEngine:
    """Runs the fallback certification segment steps in order and keeps a trace of each."""

    steps: list[FallbackCertificationSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackCertificationSegment) -> float:
        current = item.effective_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackCertificationSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_certification_segment_engine(flags: Registry) -> FallbackCertificationSegmentEngine:
    return FallbackCertificationSegmentEngine(
        steps=[RoundingFallbackCertificationSegmentAdjuster(step=0.5), CapFallbackCertificationSegmentAdjuster(cap=26419.0), TieredFallbackCertificationSegmentAdjuster(bounds=[1069.0, 6204.0, 8557.0], rates=[0.97, 1.14, 1.12]), FlaggedFallbackCertificationSegmentAdjuster(flags=flags, flag="fallback-certification-segment-tiered", percent=-2.9), MinimumFallbackCertificationSegmentAdjuster(minimum=34.8)],
        trace=[],
        floor=1.7,
        ceiling=72429.2,
    )


@dataclass
class FallbackCertificationSegmentReport:
    """Totals of fallback certification segments by title."""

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


def build_fallback_certification_segment_report(
    title: str,
    items: list[FallbackCertificationSegment],
    clock: Clock,
) -> FallbackCertificationSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackCertificationSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackCertificationSegmentService:
    """Moves fallback certification segments through their life cycle and keeps a journal of what it did."""

    store: FallbackCertificationSegmentStore
    validator: FallbackCertificationSegmentValidator
    clock: Clock
    journal: list[str]
    engine: FallbackCertificationSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback certification segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCertificationSegmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback certification segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCertificationSegmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback certification segment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_fallback_certification_segment_service(
    store: FallbackCertificationSegmentStore,
    clock: Clock,
    flags: Registry,
) -> FallbackCertificationSegmentService:
    return FallbackCertificationSegmentService(
        store=store,
        validator=default_fallback_certification_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_certification_segment_engine(flags),
    )


def fallback_certification_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_fallback_certification_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_domain_exceptions_for_segment(items: list[TieredDomainException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_fallback_certification_segments_from_exception(
    items: list[TieredDomainException],
) -> list[FallbackCertificationSegment]:
    out: list[FallbackCertificationSegment] = []
    for item in items:
        derived = new_fallback_certification_segment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_fallback_certification_segment(item: FallbackCertificationSegment) -> str:
    return legacy_domain_baseline_bucket(item.effective_volume())
