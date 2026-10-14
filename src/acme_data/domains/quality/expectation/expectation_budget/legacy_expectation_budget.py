"""Legacy expectation budgets: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LegacyExpectationBudgetStatus(StrEnum):
    """Where a legacy expectation budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyExpectationBudget:
    """One legacy expectation budget, with what the planners need to act on it."""

    code: str
    title: str
    feature_name: str
    approved: bool
    row_count: int
    freshness_hours: int
    grace_days: int
    bytes_scanned: int
    revision: int
    rate: float
    status: LegacyExpectationBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExpectationBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyExpectationBudgetStatus) -> bool:
        match self.status:
            case LegacyExpectationBudgetStatus.OPEN:
                return next_ == LegacyExpectationBudgetStatus.REOPENED or next_ == LegacyExpectationBudgetStatus.ARCHIVED
            case LegacyExpectationBudgetStatus.IN_REVIEW:
                return next_ == LegacyExpectationBudgetStatus.RESOLVED or next_ == LegacyExpectationBudgetStatus.REOPENED
            case LegacyExpectationBudgetStatus.RESOLVED:
                match next_:
                    case LegacyExpectationBudgetStatus.REOPENED | LegacyExpectationBudgetStatus.ARCHIVED:
                        return True
                return False
            case LegacyExpectationBudgetStatus.REOPENED:
                return next_ == LegacyExpectationBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyExpectationBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy expectation budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(float(self.grace_days) + float(self.freshness_hours), 2)

    def copy(self) -> LegacyExpectationBudget:
        return LegacyExpectationBudget(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            approved=self.approved,
            row_count=self.row_count,
            freshness_hours=self.freshness_hours,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_expectation_budget(code: str, title: str) -> LegacyExpectationBudget:
    """Starts a legacy expectation budget in status open."""
    return LegacyExpectationBudget(
        code=code,
        title=title,
        feature_name="",
        approved=False,
        row_count=0,
        freshness_hours=0,
        grace_days=0,
        bytes_scanned=0,
        revision=0,
        rate=0.0,
        status=LegacyExpectationBudgetStatus.OPEN,
    )


class LegacyExpectationBudgetRule(Protocol):
    """A rule a legacy expectation budget must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExpectationBudget) -> list[str]: ...


@dataclass
class LegacyExpectationBudgetBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LegacyExpectationBudget) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyExpectationBudgetRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LegacyExpectationBudget) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class LegacyExpectationBudgetRequiredCodeRule:
    message: str

    def check(self, item: LegacyExpectationBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExpectationBudgetRequiredTitleRule:
    message: str

    def check(self, item: LegacyExpectationBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExpectationBudgetValidator:
    """Runs every rule of a legacy expectation budget."""

    rules: list[LegacyExpectationBudgetRule]

    def validate(self, item: LegacyExpectationBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyExpectationBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExpectationBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_expectation_budget_validator() -> LegacyExpectationBudgetValidator:
    return LegacyExpectationBudgetValidator(
        rules=[LegacyExpectationBudgetBytesScannedRangeRule(min=16, max=1000), LegacyExpectationBudgetRowCountRangeRule(min=32, max=80), LegacyExpectationBudgetRequiredCodeRule(message="legacy expectation budget needs a value"), LegacyExpectationBudgetRequiredTitleRule(message="legacy expectation budget needs an entry")],
    )


class LegacyExpectationBudgetStore(Protocol):
    """Keeps legacy expectation budgets by code."""

    def find(self, code: str) -> LegacyExpectationBudget | None: ...

    def save(self, item: LegacyExpectationBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyExpectationBudget]: ...


@dataclass
class MemoryLegacyExpectationBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyExpectationBudget]
    order: list[str]

    def find(self, code: str) -> LegacyExpectationBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyExpectationBudget) -> None:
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

    def list(self) -> list[LegacyExpectationBudget]:
        out: list[LegacyExpectationBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_expectation_budget_store() -> LegacyExpectationBudgetStore:
    return MemoryLegacyExpectationBudgetStore(items={}, order=[])


@dataclass
class CachedLegacyExpectationBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyExpectationBudgetStore
    entries: dict[str, LegacyExpectationBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyExpectationBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyExpectationBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyExpectationBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyExpectationBudget]:
        return self.inner.list()


def new_cached_legacy_expectation_budget_store(
    inner: MemoryLegacyExpectationBudgetStore,
    ttl: int,
    clock: Clock,
) -> LegacyExpectationBudgetStore:
    return CachedLegacyExpectationBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyExpectationBudgetQuery:
    """Selects legacy expectation budgets. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyExpectationBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyExpectationBudget]) -> list[LegacyExpectationBudget]:
        matched: list[LegacyExpectationBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_expectation_budgets(
    store: LegacyExpectationBudgetStore,
    query: LegacyExpectationBudgetQuery,
) -> list[LegacyExpectationBudget]:
    return query.apply(store.list())


class LegacyExpectationBudgetStep(Protocol):
    """One step of the legacy expectation budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExpectationBudget, value: float) -> float: ...


@dataclass
class MinimumLegacyExpectationBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyExpectationBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyExpectationBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyExpectationBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyExpectationBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyExpectationBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLegacyExpectationBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyExpectationBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyExpectationBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyExpectationBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyExpectationBudgetEngine:
    """Runs the legacy expectation budget steps in order and keeps a trace of each."""

    steps: list[LegacyExpectationBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyExpectationBudget) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[LegacyExpectationBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_expectation_budget_engine(flags: Registry) -> LegacyExpectationBudgetEngine:
    return LegacyExpectationBudgetEngine(
        steps=[MinimumLegacyExpectationBudgetAdjuster(minimum=13.9), FlaggedLegacyExpectationBudgetAdjuster(flags=flags, flag="legacy-expectation-budget-lenient", percent=6.1), RoundingLegacyExpectationBudgetAdjuster(step=0.5), CapLegacyExpectationBudgetAdjuster(cap=31322.0), TieredLegacyExpectationBudgetAdjuster(bounds=[6058.0, 9433.0], rates=[1.09, 1.15])],
        trace=[],
        floor=4.4,
        ceiling=72801.9,
    )


def merge_legacy_expectation_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_expectation_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
