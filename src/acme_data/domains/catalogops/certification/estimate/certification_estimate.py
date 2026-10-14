"""Certification estimates: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationEstimateStatus(StrEnum):
    """Where a certification estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CertificationEstimate:
    """The record of a certification estimate and its current status."""

    code: str
    title: str
    name: str
    quantity: int
    country: str
    margin: float
    tags: list[str]
    status: CertificationEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CertificationEstimateStatus) -> bool:
        match self.status:
            case CertificationEstimateStatus.PLANNED:
                match next_:
                    case CertificationEstimateStatus.COMPLETED:
                        return True
                return False
            case CertificationEstimateStatus.SCHEDULED:
                return next_ == CertificationEstimateStatus.IN_PROGRESS
            case CertificationEstimateStatus.IN_PROGRESS:
                match next_:
                    case CertificationEstimateStatus.CANCELLED:
                        return True
                return False
            case CertificationEstimateStatus.COMPLETED:
                return next_ == CertificationEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: CertificationEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(self.margin - float(self.quantity), 2)

    def copy(self) -> CertificationEstimate:
        return CertificationEstimate(
            code=self.code,
            title=self.title,
            name=self.name,
            quantity=self.quantity,
            country=self.country,
            margin=self.margin,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_certification_estimate(code: str, title: str) -> CertificationEstimate:
    """Starts a certification estimate in status planned."""
    return CertificationEstimate(
        code=code,
        title=title,
        name="",
        quantity=0,
        country="",
        margin=0.0,
        tags=[],
        status=CertificationEstimateStatus.PLANNED,
    )


class CertificationEstimateRule(Protocol):
    """A rule a certification estimate must pass. Check returns its problems, or none."""

    def check(self, item: CertificationEstimate) -> list[str]: ...


@dataclass
class CertificationEstimateRequiredNameRule:
    message: str

    def check(self, item: CertificationEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationEstimateCodePrefixRule:
    prefix: str

    def check(self, item: CertificationEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationEstimateCodeLengthRule:
    max_length: int

    def check(self, item: CertificationEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationEstimateCountryLengthRule:
    max_length: int

    def check(self, item: CertificationEstimate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationEstimateTitleLengthRule:
    max_length: int

    def check(self, item: CertificationEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationEstimateValidator:
    """Runs every rule of a certification estimate."""

    rules: list[CertificationEstimateRule]

    def validate(self, item: CertificationEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_estimate_validator() -> CertificationEstimateValidator:
    return CertificationEstimateValidator(
        rules=[CertificationEstimateRequiredNameRule(message="certification estimate needs this field"), CertificationEstimateCodePrefixRule(prefix="X"), CertificationEstimateCodeLengthRule(max_length=1000), CertificationEstimateCountryLengthRule(max_length=16), CertificationEstimateTitleLengthRule(max_length=3600)],
    )


class CertificationEstimateStore(Protocol):
    """Keeps certification estimates by code."""

    def find(self, code: str) -> CertificationEstimate | None: ...

    def save(self, item: CertificationEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationEstimate]: ...


@dataclass
class MemoryCertificationEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationEstimate]
    order: list[str]

    def find(self, code: str) -> CertificationEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationEstimate) -> None:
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

    def list(self) -> list[CertificationEstimate]:
        out: list[CertificationEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_estimate_store() -> CertificationEstimateStore:
    return MemoryCertificationEstimateStore(items={}, order=[])


@dataclass
class CachedCertificationEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationEstimateStore
    entries: dict[str, CertificationEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationEstimate]:
        return self.inner.list()


def new_cached_certification_estimate_store(
    inner: MemoryCertificationEstimateStore,
    ttl: int,
    clock: Clock,
) -> CertificationEstimateStore:
    return CachedCertificationEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationEstimateQuery:
    """Selects certification estimates. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationEstimate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationEstimate]) -> list[CertificationEstimate]:
        matched: list[CertificationEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_estimates(
    store: CertificationEstimateStore,
    query: CertificationEstimateQuery,
) -> list[CertificationEstimate]:
    return query.apply(store.list())


class CertificationEstimateAdjuster(Protocol):
    """One step of the certification estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationEstimate, value: float) -> float: ...


@dataclass
class FlaggedCertificationEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryCertificationEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CertificationEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCertificationEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCertificationEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCertificationEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CertificationEstimateEngine:
    """Runs the certification estimate steps in order and keeps a trace of each."""

    steps: list[CertificationEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CertificationEstimate) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[CertificationEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_certification_estimate_engine(flags: Registry) -> CertificationEstimateEngine:
    return CertificationEstimateEngine(
        steps=[FlaggedCertificationEstimateAdjuster(flags=flags, flag="certification-estimate-fallback", percent=7.6), CountryCertificationEstimateAdjuster(factors={"east": 0.89}), CapCertificationEstimateAdjuster(cap=44567.0), PercentCertificationEstimateAdjuster(percent=12.5), MinimumCertificationEstimateAdjuster(minimum=25.4)],
        trace=[],
        floor=4.0,
        ceiling=76463.1,
    )


@dataclass
class CertificationEstimateReport:
    """Totals of certification estimates by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_certification_estimate_report(
    title: str,
    items: list[CertificationEstimate],
    clock: Clock,
) -> CertificationEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CertificationEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_certification_estimate(score: float) -> str:
    """Names the band a certification estimate score falls in."""
    if score < 49.7:
        return "minimal"
    if score < 64.7:
        return "critical"
    if score < 92.2:
        return "medium"
    return "ok"


def certification_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44344.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44344.0:
            break
        spent += amount
        accepted += 1
    return accepted


def certification_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def certification_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
