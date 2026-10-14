"""Scheduled analysis policies: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledAnalysisPolicyStatus(StrEnum):
    """Where a scheduled analysis policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledAnalysisPolicy:
    """A scheduled analysis policy as the analysis team keeps it."""

    code: str
    name: str
    watermark: int
    budget: float
    category: str
    freshness_hours: int
    maximum: float
    source: str
    status: ScheduledAnalysisPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAnalysisPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAnalysisPolicyStatus) -> bool:
        match self.status:
            case ScheduledAnalysisPolicyStatus.REQUESTED:
                return next_ == ScheduledAnalysisPolicyStatus.EXPIRED
            case ScheduledAnalysisPolicyStatus.GRANTED:
                return next_ == ScheduledAnalysisPolicyStatus.EXPIRED
            case ScheduledAnalysisPolicyStatus.REVOKED:
                return next_ == ScheduledAnalysisPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledAnalysisPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled analysis policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_value(self) -> float:
        return round(self.budget * self.maximum, 2)

    def copy(self) -> ScheduledAnalysisPolicy:
        return ScheduledAnalysisPolicy(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            budget=self.budget,
            category=self.category,
            freshness_hours=self.freshness_hours,
            maximum=self.maximum,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_analysis_policy(code: str, name: str) -> ScheduledAnalysisPolicy:
    """Starts a scheduled analysis policy in status requested."""
    return ScheduledAnalysisPolicy(
        code=code,
        name=name,
        watermark=0,
        budget=0.0,
        category="",
        freshness_hours=0,
        maximum=0.0,
        source="",
        status=ScheduledAnalysisPolicyStatus.REQUESTED,
    )


class ScheduledAnalysisPolicyRule(Protocol):
    """A rule a scheduled analysis policy must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAnalysisPolicy) -> list[str]: ...


@dataclass
class ScheduledAnalysisPolicyAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: ScheduledAnalysisPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is out of range"]
        return []


@dataclass
class ScheduledAnalysisPolicyFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledAnalysisPolicy) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledAnalysisPolicyRequiredCategoryRule:
    message: str

    def check(self, item: ScheduledAnalysisPolicy) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAnalysisPolicyCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledAnalysisPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAnalysisPolicyNameLengthRule:
    max_length: int

    def check(self, item: ScheduledAnalysisPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAnalysisPolicyRequiredNameRule:
    message: str

    def check(self, item: ScheduledAnalysisPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAnalysisPolicyValidator:
    """Runs every rule of a scheduled analysis policy."""

    rules: list[ScheduledAnalysisPolicyRule]

    def validate(self, item: ScheduledAnalysisPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledAnalysisPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAnalysisPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_analysis_policy_validator() -> ScheduledAnalysisPolicyValidator:
    return ScheduledAnalysisPolicyValidator(
        rules=[ScheduledAnalysisPolicyAllowedCategoryRule(allowed=["fallback"]), ScheduledAnalysisPolicyFreshnessHoursRangeRule(min=120, max=1000), ScheduledAnalysisPolicyRequiredCategoryRule(message="scheduled analysis policy needs an entry"), ScheduledAnalysisPolicyCodeLengthRule(max_length=32), ScheduledAnalysisPolicyNameLengthRule(max_length=3600), ScheduledAnalysisPolicyRequiredNameRule(message="scheduled analysis policy needs an entry")],
    )


class ScheduledAnalysisPolicyStore(Protocol):
    """Keeps scheduled analysis policies by code."""

    def find(self, code: str) -> ScheduledAnalysisPolicy | None: ...

    def save(self, item: ScheduledAnalysisPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledAnalysisPolicy]: ...


@dataclass
class MemoryScheduledAnalysisPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledAnalysisPolicy]
    order: list[str]

    def find(self, code: str) -> ScheduledAnalysisPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledAnalysisPolicy) -> None:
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

    def list(self) -> list[ScheduledAnalysisPolicy]:
        out: list[ScheduledAnalysisPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_analysis_policy_store() -> ScheduledAnalysisPolicyStore:
    return MemoryScheduledAnalysisPolicyStore(items={}, order=[])


@dataclass
class CachedScheduledAnalysisPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledAnalysisPolicyStore
    entries: dict[str, ScheduledAnalysisPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledAnalysisPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledAnalysisPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledAnalysisPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledAnalysisPolicy]:
        return self.inner.list()


def new_cached_scheduled_analysis_policy_store(
    inner: MemoryScheduledAnalysisPolicyStore,
    ttl: int,
    clock: Clock,
) -> ScheduledAnalysisPolicyStore:
    return CachedScheduledAnalysisPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledAnalysisPolicyQuery:
    """Selects scheduled analysis policies. Empty fields match all."""

    category: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledAnalysisPolicy) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledAnalysisPolicy]) -> list[ScheduledAnalysisPolicy]:
        matched: list[ScheduledAnalysisPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_analysis_policies(
    store: ScheduledAnalysisPolicyStore,
    query: ScheduledAnalysisPolicyQuery,
) -> list[ScheduledAnalysisPolicy]:
    return query.apply(store.list())


class ScheduledAnalysisPolicyStep(Protocol):
    """One step of the scheduled analysis policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledAnalysisPolicy, value: float) -> float: ...


@dataclass
class MinimumScheduledAnalysisPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledAnalysisPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledAnalysisPolicyFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: ScheduledAnalysisPolicy, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentScheduledAnalysisPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledAnalysisPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledAnalysisPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledAnalysisPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledAnalysisPolicyEngine:
    """Runs the scheduled analysis policy steps in order and keeps a trace of each."""

    steps: list[ScheduledAnalysisPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledAnalysisPolicy) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledAnalysisPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_analysis_policy_engine() -> ScheduledAnalysisPolicyEngine:
    return ScheduledAnalysisPolicyEngine(
        steps=[MinimumScheduledAnalysisPolicyAdjuster(minimum=11.9), ScheduledAnalysisPolicyFreshnessHoursOffsetAdjuster(weight=1.63), PercentScheduledAnalysisPolicyAdjuster(percent=-22.2), RoundingScheduledAnalysisPolicyAdjuster(step=5.0)],
        trace=[],
        floor=0.4,
        ceiling=55203.3,
    )


@dataclass
class ScheduledAnalysisPolicyManager:
    """Moves scheduled analysis policies through their life cycle and keeps a journal of what it did."""

    store: ScheduledAnalysisPolicyStore
    validator: ScheduledAnalysisPolicyValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledAnalysisPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled analysis policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledAnalysisPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled analysis policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledAnalysisPolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled analysis policy {code} not found")
        result = self.engine.price(item)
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


def new_scheduled_analysis_policy_manager(
    store: ScheduledAnalysisPolicyStore,
    clock: Clock,
) -> ScheduledAnalysisPolicyManager:
    return ScheduledAnalysisPolicyManager(
        store=store,
        validator=default_scheduled_analysis_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_analysis_policy_engine(),
    )


def classify_scheduled_analysis_policy(score: float) -> str:
    """Names the band a scheduled analysis policy score falls in."""
    if score < 12.7:
        return "ok"
    if score < 35.9:
        return "medium"
    if score < 62.2:
        return "critical"
    return "low"


def scheduled_analysis_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
