"""Weighted retention summaries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedRetentionSummaryStatus(StrEnum):
    """Where a weighted retention summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedRetentionSummary:
    """One weighted retention summary, with what the planners need to act on it."""

    code: str
    name: str
    threshold: float
    rate: float
    amount: float
    column: str
    margin: float
    null_ratio: float
    limit: int
    status: WeightedRetentionSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedRetentionSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedRetentionSummaryStatus) -> bool:
        match self.status:
            case WeightedRetentionSummaryStatus.DRAFT:
                match next_:
                    case WeightedRetentionSummaryStatus.ACTIVE | WeightedRetentionSummaryStatus.CLOSED:
                        return True
                return False
            case WeightedRetentionSummaryStatus.PENDING:
                return next_ == WeightedRetentionSummaryStatus.SUSPENDED or next_ == WeightedRetentionSummaryStatus.CLOSED
            case WeightedRetentionSummaryStatus.ACTIVE:
                return next_ == WeightedRetentionSummaryStatus.SUSPENDED or next_ == WeightedRetentionSummaryStatus.CLOSED
            case WeightedRetentionSummaryStatus.SUSPENDED:
                return next_ == WeightedRetentionSummaryStatus.CLOSED
        return False

    def move_to(self, next_: WeightedRetentionSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted retention summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(self.margin * self.rate, 2)

    def copy(self) -> WeightedRetentionSummary:
        return WeightedRetentionSummary(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            rate=self.rate,
            amount=self.amount,
            column=self.column,
            margin=self.margin,
            null_ratio=self.null_ratio,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_retention_summary(code: str, name: str) -> WeightedRetentionSummary:
    """Starts a weighted retention summary in status draft."""
    return WeightedRetentionSummary(
        code=code,
        name=name,
        threshold=0.0,
        rate=0.0,
        amount=0.0,
        column="",
        margin=0.0,
        null_ratio=0.0,
        limit=0,
        status=WeightedRetentionSummaryStatus.DRAFT,
    )


class WeightedRetentionSummaryRule(Protocol):
    """A rule a weighted retention summary must pass. Check returns its problems, or none."""

    def check(self, item: WeightedRetentionSummary) -> list[str]: ...


@dataclass
class WeightedRetentionSummaryCodePrefixRule:
    prefix: str

    def check(self, item: WeightedRetentionSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedRetentionSummaryNameLengthRule:
    max_length: int

    def check(self, item: WeightedRetentionSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRetentionSummaryCodeLengthRule:
    max_length: int

    def check(self, item: WeightedRetentionSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRetentionSummaryAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedRetentionSummary) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class WeightedRetentionSummaryRequiredNameRule:
    message: str

    def check(self, item: WeightedRetentionSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRetentionSummaryRequiredColumnRule:
    message: str

    def check(self, item: WeightedRetentionSummary) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRetentionSummaryValidator:
    """Runs every rule of a weighted retention summary."""

    rules: list[WeightedRetentionSummaryRule]

    def validate(self, item: WeightedRetentionSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedRetentionSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedRetentionSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_retention_summary_validator() -> WeightedRetentionSummaryValidator:
    return WeightedRetentionSummaryValidator(
        rules=[WeightedRetentionSummaryCodePrefixRule(prefix="REF"), WeightedRetentionSummaryNameLengthRule(max_length=86400), WeightedRetentionSummaryCodeLengthRule(max_length=80), WeightedRetentionSummaryAmountRangeRule(min=3.9, max=3614.8), WeightedRetentionSummaryRequiredNameRule(message="weighted retention summary needs a value"), WeightedRetentionSummaryRequiredColumnRule(message="weighted retention summary needs a value")],
    )


class WeightedRetentionSummaryStore(Protocol):
    """Keeps weighted retention summaries by code."""

    def find(self, code: str) -> WeightedRetentionSummary | None: ...

    def save(self, item: WeightedRetentionSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedRetentionSummary]: ...


@dataclass
class MemoryWeightedRetentionSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedRetentionSummary]
    order: list[str]

    def find(self, code: str) -> WeightedRetentionSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedRetentionSummary) -> None:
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

    def list(self) -> list[WeightedRetentionSummary]:
        out: list[WeightedRetentionSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_retention_summary_store() -> WeightedRetentionSummaryStore:
    return MemoryWeightedRetentionSummaryStore(items={}, order=[])


@dataclass
class CachedWeightedRetentionSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedRetentionSummaryStore
    entries: dict[str, WeightedRetentionSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedRetentionSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedRetentionSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedRetentionSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedRetentionSummary]:
        return self.inner.list()


def new_cached_weighted_retention_summary_store(
    inner: MemoryWeightedRetentionSummaryStore,
    ttl: int,
    clock: Clock,
) -> WeightedRetentionSummaryStore:
    return CachedWeightedRetentionSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedRetentionSummaryQuery:
    """Selects weighted retention summaries. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedRetentionSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedRetentionSummary]) -> list[WeightedRetentionSummary]:
        matched: list[WeightedRetentionSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_retention_summaries(
    store: WeightedRetentionSummaryStore,
    query: WeightedRetentionSummaryQuery,
) -> list[WeightedRetentionSummary]:
    return query.apply(store.list())


class WeightedRetentionSummaryFactor(Protocol):
    """One step of the weighted retention summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedRetentionSummary, value: float) -> float: ...


@dataclass
class PercentWeightedRetentionSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedRetentionSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedRetentionSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedRetentionSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedRetentionSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedRetentionSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameWeightedRetentionSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: WeightedRetentionSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedRetentionSummaryEngine:
    """Runs the weighted retention summary steps in order and keeps a trace of each."""

    steps: list[WeightedRetentionSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedRetentionSummary) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[WeightedRetentionSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_retention_summary_engine() -> WeightedRetentionSummaryEngine:
    return WeightedRetentionSummaryEngine(
        steps=[PercentWeightedRetentionSummaryAdjuster(percent=-11.3), MinimumWeightedRetentionSummaryAdjuster(minimum=5.0), TieredWeightedRetentionSummaryAdjuster(bounds=[3820.0, 4747.0, 8116.0, 8526.0], rates=[1.01, 0.83, 0.91, 0.89]), NameWeightedRetentionSummaryAdjuster(factors={"retail": 1.23, "central": 1.05, "south": 0.75})],
        trace=[],
        floor=2.6,
        ceiling=58517.5,
    )


@dataclass
class WeightedRetentionSummaryService:
    """Moves weighted retention summaries through their life cycle and keeps a journal of what it did."""

    store: WeightedRetentionSummaryStore
    validator: WeightedRetentionSummaryValidator
    clock: Clock
    journal: list[str]
    engine: WeightedRetentionSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted retention summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedRetentionSummaryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted retention summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedRetentionSummaryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted retention summary {code} not found")
        result = self.engine.run(item)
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


def new_weighted_retention_summary_service(
    store: WeightedRetentionSummaryStore,
    clock: Clock,
) -> WeightedRetentionSummaryService:
    return WeightedRetentionSummaryService(
        store=store,
        validator=default_weighted_retention_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_retention_summary_engine(),
    )


def weighted_retention_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_weighted_retention_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-retention-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_weighted_retention_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
