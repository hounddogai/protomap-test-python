"""Fallback notebook segments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackNotebookSegmentStatus(StrEnum):
    """Where a fallback notebook segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackNotebookSegment:
    """A fallback notebook segment as the notebook team keeps it."""

    code: str
    name: str
    contact_email: str
    limit: int
    notes: str
    region: str
    title: str
    bytes_scanned: int
    segment: str
    capacity: int
    grace_days: int
    status: FallbackNotebookSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackNotebookSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackNotebookSegmentStatus) -> bool:
        match self.status:
            case FallbackNotebookSegmentStatus.PROPOSED:
                match next_:
                    case FallbackNotebookSegmentStatus.APPROVED | FallbackNotebookSegmentStatus.WITHDRAWN:
                        return True
                return False
            case FallbackNotebookSegmentStatus.APPROVED:
                match next_:
                    case FallbackNotebookSegmentStatus.REJECTED | FallbackNotebookSegmentStatus.WITHDRAWN:
                        return True
                return False
            case FallbackNotebookSegmentStatus.REJECTED:
                match next_:
                    case FallbackNotebookSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackNotebookSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback notebook segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(float(self.grace_days) - float(self.capacity), 2)

    def copy(self) -> FallbackNotebookSegment:
        return FallbackNotebookSegment(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            limit=self.limit,
            notes=self.notes,
            region=self.region,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            segment=self.segment,
            capacity=self.capacity,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_notebook_segment(code: str, name: str) -> FallbackNotebookSegment:
    """Starts a fallback notebook segment in status proposed."""
    return FallbackNotebookSegment(
        code=code,
        name=name,
        contact_email="",
        limit=0,
        notes="",
        region="",
        title="",
        bytes_scanned=0,
        segment="",
        capacity=0,
        grace_days=0,
        status=FallbackNotebookSegmentStatus.PROPOSED,
    )


class FallbackNotebookSegmentRule(Protocol):
    """A rule a fallback notebook segment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackNotebookSegment) -> list[str]: ...


@dataclass
class FallbackNotebookSegmentLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackNotebookSegment) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackNotebookSegmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: FallbackNotebookSegment) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class FallbackNotebookSegmentRequiredNameRule:
    message: str

    def check(self, item: FallbackNotebookSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackNotebookSegmentGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackNotebookSegment) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class FallbackNotebookSegmentNotesLengthRule:
    max_length: int

    def check(self, item: FallbackNotebookSegment) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackNotebookSegmentCodeLengthRule:
    max_length: int

    def check(self, item: FallbackNotebookSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackNotebookSegmentValidator:
    """Runs every rule of a fallback notebook segment."""

    rules: list[FallbackNotebookSegmentRule]

    def validate(self, item: FallbackNotebookSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackNotebookSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackNotebookSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_notebook_segment_validator() -> FallbackNotebookSegmentValidator:
    return FallbackNotebookSegmentValidator(
        rules=[FallbackNotebookSegmentLimitRangeRule(min=120, max=3600), FallbackNotebookSegmentBytesScannedRangeRule(min=255, max=255), FallbackNotebookSegmentRequiredNameRule(message="fallback notebook segment needs a value"), FallbackNotebookSegmentGraceDaysRangeRule(min=3600, max=86400), FallbackNotebookSegmentNotesLengthRule(max_length=32), FallbackNotebookSegmentCodeLengthRule(max_length=1000)],
    )


class FallbackNotebookSegmentStore(Protocol):
    """Keeps fallback notebook segments by code."""

    def find(self, code: str) -> FallbackNotebookSegment | None: ...

    def save(self, item: FallbackNotebookSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackNotebookSegment]: ...


@dataclass
class MemoryFallbackNotebookSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackNotebookSegment]
    order: list[str]

    def find(self, code: str) -> FallbackNotebookSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackNotebookSegment) -> None:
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

    def list(self) -> list[FallbackNotebookSegment]:
        out: list[FallbackNotebookSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_notebook_segment_store() -> FallbackNotebookSegmentStore:
    return MemoryFallbackNotebookSegmentStore(items={}, order=[])


@dataclass
class CachedFallbackNotebookSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackNotebookSegmentStore
    entries: dict[str, FallbackNotebookSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackNotebookSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackNotebookSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackNotebookSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackNotebookSegment]:
        return self.inner.list()


def new_cached_fallback_notebook_segment_store(
    inner: MemoryFallbackNotebookSegmentStore,
    ttl: int,
    clock: Clock,
) -> FallbackNotebookSegmentStore:
    return CachedFallbackNotebookSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackNotebookSegmentQuery:
    """Selects fallback notebook segments. Empty fields match all."""

    region: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackNotebookSegment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackNotebookSegment]) -> list[FallbackNotebookSegment]:
        matched: list[FallbackNotebookSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_notebook_segments(
    store: FallbackNotebookSegmentStore,
    query: FallbackNotebookSegmentQuery,
) -> list[FallbackNotebookSegment]:
    return query.apply(store.list())


class FallbackNotebookSegmentAdjuster(Protocol):
    """One step of the fallback notebook segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackNotebookSegment, value: float) -> float: ...


@dataclass
class TieredFallbackNotebookSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackNotebookSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFallbackNotebookSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackNotebookSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionFallbackNotebookSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: FallbackNotebookSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackNotebookSegmentEngine:
    """Runs the fallback notebook segment steps in order and keeps a trace of each."""

    steps: list[FallbackNotebookSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackNotebookSegment) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[FallbackNotebookSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_notebook_segment_engine() -> FallbackNotebookSegmentEngine:
    return FallbackNotebookSegmentEngine(
        steps=[TieredFallbackNotebookSegmentAdjuster(bounds=[5574.0, 5579.0, 6177.0], rates=[0.96, 1.17, 0.96]), RoundingFallbackNotebookSegmentAdjuster(step=0.5), RegionFallbackNotebookSegmentAdjuster(factors={"north": 1.31, "online": 1.02})],
        trace=[],
        floor=0.6,
        ceiling=11739.6,
    )


@dataclass
class FallbackNotebookSegmentView:
    """How screens and exports show a fallback notebook segment."""

    code_text: str
    name: str
    contact_email_text: str
    limit: str
    notes: str
    region: str
    title: str
    bytes_scanned: str
    segment: str
    capacity: str
    grace_days_text: str
    status_label: str


def to_fallback_notebook_segment_view(item: FallbackNotebookSegment) -> FallbackNotebookSegmentView:
    return FallbackNotebookSegmentView(
        code_text=item.code,
        name=item.name,
        contact_email_text=truncate(item.contact_email, 40),
        limit=str(item.limit),
        notes=item.notes,
        region=item.region,
        title=item.title,
        bytes_scanned=str(item.bytes_scanned),
        segment=item.segment,
        capacity=str(item.capacity),
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_notebook_segment_views(items: list[FallbackNotebookSegment]) -> list[FallbackNotebookSegmentView]:
    views: list[FallbackNotebookSegmentView] = []
    for item in items:
        views.append(to_fallback_notebook_segment_view(item))
    return views


def sum_fallback_notebook_segment_view(view: FallbackNotebookSegmentView) -> float:
    parsed_limit = int(view.limit)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_capacity = int(view.capacity)
    return float(parsed_limit) + float(parsed_bytes_scanned) + float(parsed_capacity)


def merge_fallback_notebook_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_fallback_notebook_segment_code(code: str) -> str:
    """Puts a fallback notebook segment code in its canonical FNS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FNS-"):
        return clean
    return f"FNS-{clean.replace(' ', '-')}"
