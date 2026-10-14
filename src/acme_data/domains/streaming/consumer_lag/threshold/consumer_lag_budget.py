"""Consumer lag budgets: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.draft.partition_plan_group import partition_plan_group_weight
from acme_data.domains.streaming.partition_plan.draft.rolling_partition_plan_draft import RollingPartitionPlanDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ConsumerLagBudgetStatus(StrEnum):
    """Where a consumer lag budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsumerLagBudget:
    """A consumer lag budget as the consumer lag team keeps it."""

    code: str
    title: str
    segment: str
    source: str
    tags: list[str]
    revision: int
    status: ConsumerLagBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagBudgetStatus) -> bool:
        match self.status:
            case ConsumerLagBudgetStatus.PROPOSED:
                return next_ == ConsumerLagBudgetStatus.APPROVED or next_ == ConsumerLagBudgetStatus.WITHDRAWN
            case ConsumerLagBudgetStatus.APPROVED:
                match next_:
                    case ConsumerLagBudgetStatus.WITHDRAWN:
                        return True
                return False
            case ConsumerLagBudgetStatus.REJECTED:
                match next_:
                    case ConsumerLagBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> ConsumerLagBudget:
        return ConsumerLagBudget(
            code=self.code,
            title=self.title,
            segment=self.segment,
            source=self.source,
            tags=self.tags,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_consumer_lag_budget(code: str, title: str) -> ConsumerLagBudget:
    """Starts a consumer lag budget in status proposed."""
    return ConsumerLagBudget(
        code=code,
        title=title,
        segment="",
        source="",
        tags=[],
        revision=0,
        status=ConsumerLagBudgetStatus.PROPOSED,
    )


class ConsumerLagBudgetRule(Protocol):
    """A rule a consumer lag budget must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagBudget) -> list[str]: ...


@dataclass
class ConsumerLagBudgetRequiredTitleRule:
    message: str

    def check(self, item: ConsumerLagBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagBudgetTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagBudgetCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagBudgetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ConsumerLagBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class ConsumerLagBudgetRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagBudgetValidator:
    """Runs every rule of a consumer lag budget."""

    rules: list[ConsumerLagBudgetRule]

    def validate(self, item: ConsumerLagBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_budget_validator() -> ConsumerLagBudgetValidator:
    return ConsumerLagBudgetValidator(
        rules=[ConsumerLagBudgetRequiredTitleRule(message="consumer lag budget needs this field"), ConsumerLagBudgetTitleLengthRule(max_length=120), ConsumerLagBudgetCodePrefixRule(prefix="REF"), ConsumerLagBudgetAllowedTitleRule(allowed=["weighted"]), ConsumerLagBudgetRequiredCodeRule(message="consumer lag budget needs a value")],
    )


class ConsumerLagBudgetStore(Protocol):
    """Keeps consumer lag budgets by code."""

    def find(self, code: str) -> ConsumerLagBudget | None: ...

    def save(self, item: ConsumerLagBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagBudget]: ...


@dataclass
class MemoryConsumerLagBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagBudget]
    order: list[str]

    def find(self, code: str) -> ConsumerLagBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagBudget) -> None:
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

    def list(self) -> list[ConsumerLagBudget]:
        out: list[ConsumerLagBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_budget_store() -> ConsumerLagBudgetStore:
    return MemoryConsumerLagBudgetStore(items={}, order=[])


@dataclass
class CachedConsumerLagBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagBudgetStore
    entries: dict[str, ConsumerLagBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagBudget]:
        return self.inner.list()


def new_cached_consumer_lag_budget_store(
    inner: MemoryConsumerLagBudgetStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagBudgetStore:
    return CachedConsumerLagBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagBudgetQuery:
    """Selects consumer lag budgets. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagBudget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagBudget]) -> list[ConsumerLagBudget]:
        matched: list[ConsumerLagBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_budgets(
    store: ConsumerLagBudgetStore,
    query: ConsumerLagBudgetQuery,
) -> list[ConsumerLagBudget]:
    return query.apply(store.list())


class ConsumerLagBudgetAdjuster(Protocol):
    """One step of the consumer lag budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagBudget, value: float) -> float: ...


@dataclass
class TieredConsumerLagBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedConsumerLagBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConsumerLagBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentConsumerLagBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagBudgetRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ConsumerLagBudget, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class SegmentConsumerLagBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ConsumerLagBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsumerLagBudgetEngine:
    """Runs the consumer lag budget steps in order and keeps a trace of each."""

    steps: list[ConsumerLagBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsumerLagBudget) -> float:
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

    def evaluate_all(self, items: list[ConsumerLagBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consumer_lag_budget_engine(flags: Registry) -> ConsumerLagBudgetEngine:
    return ConsumerLagBudgetEngine(
        steps=[TieredConsumerLagBudgetAdjuster(bounds=[1038.0, 1477.0, 1592.0, 2598.0], rates=[1.05, 0.81, 0.99, 1.13]), FlaggedConsumerLagBudgetAdjuster(flags=flags, flag="consumer-lag-budget-fallback", percent=-3.6), MinimumConsumerLagBudgetAdjuster(minimum=26.9), PercentConsumerLagBudgetAdjuster(percent=17.9), ConsumerLagBudgetRevisionOffsetAdjuster(weight=0.15), SegmentConsumerLagBudgetAdjuster(factors={"central": 1.06, "south": 1.36, "online": 0.87})],
        trace=[],
        floor=4.9,
        ceiling=45862.5,
    )


def normalize_consumer_lag_budget_code(code: str) -> str:
    """Puts a consumer lag budget code in its canonical CLB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLB-"):
        return clean
    return f"CLB-{clean.replace(' ', '-')}"


def consumer_lag_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_consumer_lag_budget(score: float) -> str:
    """Names the band a consumer lag budget score falls in."""
    if score < 44.6:
        return "low"
    if score < 56.4:
        return "minimal"
    if score < 59.5:
        return "ok"
    return "high"


def consumer_lag_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_rolling_partition_plan_drafts_for_budget(items: list[RollingPartitionPlanDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_consumer_lag_budgets_from_draft(items: list[RollingPartitionPlanDraft]) -> list[ConsumerLagBudget]:
    out: list[ConsumerLagBudget] = []
    for item in items:
        derived = new_consumer_lag_budget(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_consumer_lag_budget(item: ConsumerLagBudget) -> float:
    return partition_plan_group_weight(8, True)
