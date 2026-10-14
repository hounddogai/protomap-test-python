"""Certification summaries: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class CertificationSummaryStatus(StrEnum):
    """Where a certification summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CertificationSummary:
    """The record of a certification summary and its current status."""

    code: str
    name: str
    row_count: int
    unit: str
    partition: str
    segment: str
    budget: float
    score: float
    weight: float
    label: str
    description: str
    status: CertificationSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CertificationSummaryStatus) -> bool:
        match self.status:
            case CertificationSummaryStatus.PLANNED:
                return next_ == CertificationSummaryStatus.SCHEDULED or next_ == CertificationSummaryStatus.IN_PROGRESS
            case CertificationSummaryStatus.SCHEDULED:
                return next_ == CertificationSummaryStatus.COMPLETED
            case CertificationSummaryStatus.IN_PROGRESS:
                match next_:
                    case CertificationSummaryStatus.CANCELLED:
                        return True
                return False
            case CertificationSummaryStatus.COMPLETED:
                match next_:
                    case CertificationSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'certification summary'} {self.code}"

    def effective_value(self) -> float:
        return round(self.budget - self.weight, 2)

    def copy(self) -> CertificationSummary:
        return CertificationSummary(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            unit=self.unit,
            partition=self.partition,
            segment=self.segment,
            budget=self.budget,
            score=self.score,
            weight=self.weight,
            label=self.label,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_certification_summary(code: str, name: str) -> CertificationSummary:
    """Starts a certification summary in status planned."""
    return CertificationSummary(
        code=code,
        name=name,
        row_count=0,
        unit="",
        partition="",
        segment="",
        budget=0.0,
        score=0.0,
        weight=0.0,
        label="",
        description="",
        status=CertificationSummaryStatus.PLANNED,
    )


class CertificationSummaryRule(Protocol):
    """A rule a certification summary must pass. Check returns its problems, or none."""

    def check(self, item: CertificationSummary) -> list[str]: ...


@dataclass
class CertificationSummaryRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CertificationSummary) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class CertificationSummaryRequiredUnitRule:
    message: str

    def check(self, item: CertificationSummary) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationSummaryWeightRangeRule:
    min: float
    max: float

    def check(self, item: CertificationSummary) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationSummaryNameLengthRule:
    max_length: int

    def check(self, item: CertificationSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationSummaryBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CertificationSummary) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationSummaryValidator:
    """Runs every rule of a certification summary."""

    rules: list[CertificationSummaryRule]

    def validate(self, item: CertificationSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_summary_validator() -> CertificationSummaryValidator:
    return CertificationSummaryValidator(
        rules=[CertificationSummaryRowCountRangeRule(min=16, max=3600), CertificationSummaryRequiredUnitRule(message="certification summary needs this field"), CertificationSummaryWeightRangeRule(min=8.0, max=3873.1), CertificationSummaryNameLengthRule(max_length=80), CertificationSummaryBudgetRangeRule(min=6.1, max=4861.7)],
    )


class CertificationSummaryStore(Protocol):
    """Keeps certification summaries by code."""

    def find(self, code: str) -> CertificationSummary | None: ...

    def save(self, item: CertificationSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationSummary]: ...


@dataclass
class MemoryCertificationSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationSummary]
    order: list[str]

    def find(self, code: str) -> CertificationSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationSummary) -> None:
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

    def list(self) -> list[CertificationSummary]:
        out: list[CertificationSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_summary_store() -> CertificationSummaryStore:
    return MemoryCertificationSummaryStore(items={}, order=[])


@dataclass
class CachedCertificationSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationSummaryStore
    entries: dict[str, CertificationSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationSummary]:
        return self.inner.list()


def new_cached_certification_summary_store(
    inner: MemoryCertificationSummaryStore,
    ttl: int,
    clock: Clock,
) -> CertificationSummaryStore:
    return CachedCertificationSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationSummaryQuery:
    """Selects certification summaries. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationSummary) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationSummary]) -> list[CertificationSummary]:
        matched: list[CertificationSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_summaries(
    store: CertificationSummaryStore,
    query: CertificationSummaryQuery,
) -> list[CertificationSummary]:
    return query.apply(store.list())


def classify_certification_summary(score: float) -> str:
    """Names the band a certification summary score falls in."""
    if score < 16.5:
        return "low"
    if score < 70.5:
        return "minimal"
    return "critical"


def certification_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_certification_summary_code(code: str) -> str:
    """Puts a certification summary code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"
