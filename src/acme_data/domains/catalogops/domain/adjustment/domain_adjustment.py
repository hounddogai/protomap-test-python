"""Domain adjustments: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DomainAdjustmentStatus(StrEnum):
    """Where a domain adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DomainAdjustment:
    """One domain adjustment, with what the planners need to act on it."""

    code: str
    title: str
    summary: str
    country: str
    visible: bool
    reviewer: str
    cost: float
    external_ref: str
    timezone: str
    grace_days: int
    checksum: str
    status: DomainAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DomainAdjustmentStatus) -> bool:
        match self.status:
            case DomainAdjustmentStatus.OPEN:
                return next_ == DomainAdjustmentStatus.ARCHIVED
            case DomainAdjustmentStatus.IN_REVIEW:
                match next_:
                    case DomainAdjustmentStatus.REOPENED:
                        return True
                return False
            case DomainAdjustmentStatus.RESOLVED:
                match next_:
                    case DomainAdjustmentStatus.ARCHIVED:
                        return True
                return False
            case DomainAdjustmentStatus.REOPENED:
                match next_:
                    case DomainAdjustmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(self.cost + float(self.grace_days), 2)

    def copy(self) -> DomainAdjustment:
        return DomainAdjustment(
            code=self.code,
            title=self.title,
            summary=self.summary,
            country=self.country,
            visible=self.visible,
            reviewer=self.reviewer,
            cost=self.cost,
            external_ref=self.external_ref,
            timezone=self.timezone,
            grace_days=self.grace_days,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_domain_adjustment(code: str, title: str) -> DomainAdjustment:
    """Starts a domain adjustment in status open."""
    return DomainAdjustment(
        code=code,
        title=title,
        summary="",
        country="",
        visible=False,
        reviewer="",
        cost=0.0,
        external_ref="",
        timezone="",
        grace_days=0,
        checksum="",
        status=DomainAdjustmentStatus.OPEN,
    )


class DomainAdjustmentRule(Protocol):
    """A rule a domain adjustment must pass. Check returns its problems, or none."""

    def check(self, item: DomainAdjustment) -> list[str]: ...


@dataclass
class DomainAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: DomainAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainAdjustmentVisibleGuardRule:
    limit: float

    def check(self, item: DomainAdjustment) -> list[str]:
        if item.visible and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while visible"]
        return []


@dataclass
class DomainAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: DomainAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: DomainAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainAdjustmentValidator:
    """Runs every rule of a domain adjustment."""

    rules: list[DomainAdjustmentRule]

    def validate(self, item: DomainAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_adjustment_validator() -> DomainAdjustmentValidator:
    return DomainAdjustmentValidator(
        rules=[DomainAdjustmentRequiredTitleRule(message="domain adjustment needs an entry"), DomainAdjustmentVisibleGuardRule(limit=0.9), DomainAdjustmentRequiredCodeRule(message="domain adjustment needs an entry"), DomainAdjustmentTitleLengthRule(max_length=1000)],
    )


class DomainAdjustmentStore(Protocol):
    """Keeps domain adjustments by code."""

    def find(self, code: str) -> DomainAdjustment | None: ...

    def save(self, item: DomainAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainAdjustment]: ...


@dataclass
class MemoryDomainAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainAdjustment]
    order: list[str]

    def find(self, code: str) -> DomainAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainAdjustment) -> None:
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

    def list(self) -> list[DomainAdjustment]:
        out: list[DomainAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_adjustment_store() -> DomainAdjustmentStore:
    return MemoryDomainAdjustmentStore(items={}, order=[])


@dataclass
class CachedDomainAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainAdjustmentStore
    entries: dict[str, DomainAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainAdjustment]:
        return self.inner.list()


def new_cached_domain_adjustment_store(
    inner: MemoryDomainAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> DomainAdjustmentStore:
    return CachedDomainAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainAdjustmentQuery:
    """Selects domain adjustments. Empty fields match all."""

    country: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainAdjustment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainAdjustment]) -> list[DomainAdjustment]:
        matched: list[DomainAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_adjustments(store: DomainAdjustmentStore, query: DomainAdjustmentQuery) -> list[DomainAdjustment]:
    return query.apply(store.list())


class DomainAdjustmentFactor(Protocol):
    """One step of the domain adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainAdjustment, value: float) -> float: ...


@dataclass
class PercentDomainAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDomainAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDomainAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryDomainAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DomainAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DomainAdjustmentGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: DomainAdjustment, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class MinimumDomainAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainAdjustmentEngine:
    """Runs the domain adjustment steps in order and keeps a trace of each."""

    steps: list[DomainAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DomainAdjustment) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_domain_adjustment_engine() -> DomainAdjustmentEngine:
    return DomainAdjustmentEngine(
        steps=[PercentDomainAdjustmentAdjuster(percent=23.9), CapDomainAdjustmentAdjuster(cap=37477.0), TieredDomainAdjustmentAdjuster(bounds=[2377.0, 6643.0, 7534.0, 9603.0], rates=[0.85, 0.89, 1.07, 1.19]), CountryDomainAdjustmentAdjuster(factors={"south": 0.99, "central": 1.32, "west": 0.71}), DomainAdjustmentGraceDaysOffsetAdjuster(weight=0.19), MinimumDomainAdjustmentAdjuster(minimum=29.8)],
        trace=[],
        floor=0.0,
        ceiling=64965.0,
    )


@dataclass
class DomainAdjustmentView:
    """How screens and exports show a domain adjustment."""

    code_text: str
    title: str
    summary_text: str
    country: str
    visible: str
    reviewer: str
    cost: str
    external_ref: str
    timezone_text: str
    grace_days: str
    checksum: str
    status_label: str


def to_domain_adjustment_view(item: DomainAdjustment) -> DomainAdjustmentView:
    return DomainAdjustmentView(
        code_text=truncate(item.code, 120),
        title=item.title,
        summary_text=item.summary,
        country=truncate(item.country, 64),
        visible=f"{item.visible}",
        reviewer=item.reviewer,
        cost=format(item.cost, ".2f"),
        external_ref=item.external_ref,
        timezone_text=item.timezone,
        grace_days=str(item.grace_days),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_domain_adjustment_views(items: list[DomainAdjustment]) -> list[DomainAdjustmentView]:
    views: list[DomainAdjustmentView] = []
    for item in items:
        views.append(to_domain_adjustment_view(item))
    return views


def sum_domain_adjustment_view(view: DomainAdjustmentView) -> float:
    parsed_cost = float(view.cost)
    parsed_grace_days = int(view.grace_days)
    return parsed_cost + float(parsed_grace_days)


@dataclass
class DomainAdjustmentDesk:
    """Moves domain adjustments through their life cycle and keeps a journal of what it did."""

    store: DomainAdjustmentStore
    validator: DomainAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: DomainAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainAdjustmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainAdjustmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain adjustment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_domain_adjustment_desk(store: DomainAdjustmentStore, clock: Clock) -> DomainAdjustmentDesk:
    return DomainAdjustmentDesk(
        store=store,
        validator=default_domain_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_adjustment_engine(),
    )


def domain_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def domain_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
