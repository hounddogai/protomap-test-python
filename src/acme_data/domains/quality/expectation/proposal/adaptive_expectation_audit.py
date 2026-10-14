"""Adaptive expectation audits: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveExpectationAuditStatus(StrEnum):
    """Where a adaptive expectation audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveExpectationAudit:
    """A adaptive expectation audit as the expectation team keeps it."""

    code: str
    label: str
    version: int
    description: str
    country: str
    segment: str
    attributes: dict[str, str]
    status: AdaptiveExpectationAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExpectationAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExpectationAuditStatus) -> bool:
        match self.status:
            case AdaptiveExpectationAuditStatus.PLANNED:
                return next_ == AdaptiveExpectationAuditStatus.COMPLETED
            case AdaptiveExpectationAuditStatus.SCHEDULED:
                return next_ == AdaptiveExpectationAuditStatus.IN_PROGRESS or next_ == AdaptiveExpectationAuditStatus.CANCELLED
            case AdaptiveExpectationAuditStatus.IN_PROGRESS:
                return next_ == AdaptiveExpectationAuditStatus.COMPLETED or next_ == AdaptiveExpectationAuditStatus.CANCELLED
            case AdaptiveExpectationAuditStatus.COMPLETED:
                return next_ == AdaptiveExpectationAuditStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveExpectationAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive expectation audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> AdaptiveExpectationAudit:
        return AdaptiveExpectationAudit(
            code=self.code,
            label=self.label,
            version=self.version,
            description=self.description,
            country=self.country,
            segment=self.segment,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_expectation_audit(code: str, label: str) -> AdaptiveExpectationAudit:
    """Starts a adaptive expectation audit in status planned."""
    return AdaptiveExpectationAudit(
        code=code,
        label=label,
        version=0,
        description="",
        country="",
        segment="",
        attributes={},
        status=AdaptiveExpectationAuditStatus.PLANNED,
    )


class AdaptiveExpectationAuditRule(Protocol):
    """A rule a adaptive expectation audit must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExpectationAudit) -> list[str]: ...


@dataclass
class AdaptiveExpectationAuditRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveExpectationAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExpectationAuditAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: AdaptiveExpectationAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is below minimum"]
        return []


@dataclass
class AdaptiveExpectationAuditRequiredDescriptionRule:
    message: str

    def check(self, item: AdaptiveExpectationAudit) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExpectationAuditLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveExpectationAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExpectationAuditValidator:
    """Runs every rule of a adaptive expectation audit."""

    rules: list[AdaptiveExpectationAuditRule]

    def validate(self, item: AdaptiveExpectationAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExpectationAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExpectationAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_expectation_audit_validator() -> AdaptiveExpectationAuditValidator:
    return AdaptiveExpectationAuditValidator(
        rules=[AdaptiveExpectationAuditRequiredLabelRule(message="adaptive expectation audit needs an entry"), AdaptiveExpectationAuditAllowedDescriptionRule(allowed=["fallback"]), AdaptiveExpectationAuditRequiredDescriptionRule(message="adaptive expectation audit needs a value"), AdaptiveExpectationAuditLabelLengthRule(max_length=80)],
    )


class AdaptiveExpectationAuditStore(Protocol):
    """Keeps adaptive expectation audits by code."""

    def find(self, code: str) -> AdaptiveExpectationAudit | None: ...

    def save(self, item: AdaptiveExpectationAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExpectationAudit]: ...


@dataclass
class MemoryAdaptiveExpectationAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExpectationAudit]
    order: list[str]

    def find(self, code: str) -> AdaptiveExpectationAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExpectationAudit) -> None:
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

    def list(self) -> list[AdaptiveExpectationAudit]:
        out: list[AdaptiveExpectationAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_expectation_audit_store() -> AdaptiveExpectationAuditStore:
    return MemoryAdaptiveExpectationAuditStore(items={}, order=[])


@dataclass
class CachedAdaptiveExpectationAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExpectationAuditStore
    entries: dict[str, AdaptiveExpectationAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExpectationAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExpectationAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExpectationAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExpectationAudit]:
        return self.inner.list()


def new_cached_adaptive_expectation_audit_store(
    inner: MemoryAdaptiveExpectationAuditStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExpectationAuditStore:
    return CachedAdaptiveExpectationAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExpectationAuditQuery:
    """Selects adaptive expectation audits. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExpectationAudit) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExpectationAudit]) -> list[AdaptiveExpectationAudit]:
        matched: list[AdaptiveExpectationAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_expectation_audits(
    store: AdaptiveExpectationAuditStore,
    query: AdaptiveExpectationAuditQuery,
) -> list[AdaptiveExpectationAudit]:
    return query.apply(store.list())


class AdaptiveExpectationAuditStep(Protocol):
    """One step of the adaptive expectation audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExpectationAudit, value: float) -> float: ...


@dataclass
class AdaptiveExpectationAuditVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: AdaptiveExpectationAudit, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class CountryAdaptiveExpectationAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: AdaptiveExpectationAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveExpectationAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveExpectationAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExpectationAuditEngine:
    """Runs the adaptive expectation audit steps in order and keeps a trace of each."""

    steps: list[AdaptiveExpectationAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveExpectationAudit) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[AdaptiveExpectationAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_expectation_audit_engine() -> AdaptiveExpectationAuditEngine:
    return AdaptiveExpectationAuditEngine(
        steps=[AdaptiveExpectationAuditVersionOffsetAdjuster(weight=0.98), CountryAdaptiveExpectationAuditAdjuster(factors={"south": 0.79, "north": 0.79}), PercentAdaptiveExpectationAuditAdjuster(percent=-24.8)],
        trace=[],
        floor=4.6,
        ceiling=95012.2,
    )


@dataclass
class AdaptiveExpectationAuditReport:
    """Totals of adaptive expectation audits by country."""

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


def build_adaptive_expectation_audit_report(
    title: str,
    items: list[AdaptiveExpectationAudit],
    clock: Clock,
) -> AdaptiveExpectationAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveExpectationAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_expectation_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_expectation_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44526.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44526.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_adaptive_expectation_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-expectation-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_expectation_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
