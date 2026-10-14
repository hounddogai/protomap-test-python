"""Scheduled query cost estimates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledQueryCostEstimateStatus(StrEnum):
    """Where a scheduled query cost estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledQueryCostEstimate:
    """One scheduled query cost estimate, with what the planners need to act on it."""

    code: str
    title: str
    unit: str
    margin: float
    visible: bool
    row_count: int
    owner_id: str
    cost: float
    attributes: dict[str, str]
    status: ScheduledQueryCostEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryCostEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryCostEstimateStatus) -> bool:
        match self.status:
            case ScheduledQueryCostEstimateStatus.DRAFT:
                return next_ == ScheduledQueryCostEstimateStatus.CLOSED
            case ScheduledQueryCostEstimateStatus.PENDING:
                match next_:
                    case ScheduledQueryCostEstimateStatus.ACTIVE | ScheduledQueryCostEstimateStatus.SUSPENDED:
                        return True
                return False
            case ScheduledQueryCostEstimateStatus.ACTIVE:
                match next_:
                    case ScheduledQueryCostEstimateStatus.SUSPENDED | ScheduledQueryCostEstimateStatus.CLOSED:
                        return True
                return False
            case ScheduledQueryCostEstimateStatus.SUSPENDED:
                return next_ == ScheduledQueryCostEstimateStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledQueryCostEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query cost estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(self.cost - float(self.row_count), 2)

    def copy(self) -> ScheduledQueryCostEstimate:
        return ScheduledQueryCostEstimate(
            code=self.code,
            title=self.title,
            unit=self.unit,
            margin=self.margin,
            visible=self.visible,
            row_count=self.row_count,
            owner_id=self.owner_id,
            cost=self.cost,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_query_cost_estimate(code: str, title: str) -> ScheduledQueryCostEstimate:
    """Starts a scheduled query cost estimate in status draft."""
    return ScheduledQueryCostEstimate(
        code=code,
        title=title,
        unit="",
        margin=0.0,
        visible=False,
        row_count=0,
        owner_id="",
        cost=0.0,
        attributes={},
        status=ScheduledQueryCostEstimateStatus.DRAFT,
    )


class ScheduledQueryCostEstimateRule(Protocol):
    """A rule a scheduled query cost estimate must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQueryCostEstimate) -> list[str]: ...


@dataclass
class ScheduledQueryCostEstimateMarginRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledQueryCostEstimate) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ScheduledQueryCostEstimateRequiredOwnerIdRule:
    message: str

    def check(self, item: ScheduledQueryCostEstimate) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQueryCostEstimateRequiredTitleRule:
    message: str

    def check(self, item: ScheduledQueryCostEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQueryCostEstimateOwnerIdLengthRule:
    max_length: int

    def check(self, item: ScheduledQueryCostEstimate) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQueryCostEstimateVisibleGuardRule:
    limit: float

    def check(self, item: ScheduledQueryCostEstimate) -> list[str]:
        if item.visible and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while visible"]
        return []


@dataclass
class ScheduledQueryCostEstimateValidator:
    """Runs every rule of a scheduled query cost estimate."""

    rules: list[ScheduledQueryCostEstimateRule]

    def validate(self, item: ScheduledQueryCostEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledQueryCostEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQueryCostEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_query_cost_estimate_validator() -> ScheduledQueryCostEstimateValidator:
    return ScheduledQueryCostEstimateValidator(
        rules=[ScheduledQueryCostEstimateMarginRangeRule(min=3.3, max=3794.3), ScheduledQueryCostEstimateRequiredOwnerIdRule(message="scheduled query cost estimate needs a value"), ScheduledQueryCostEstimateRequiredTitleRule(message="scheduled query cost estimate needs an entry"), ScheduledQueryCostEstimateOwnerIdLengthRule(max_length=3600), ScheduledQueryCostEstimateVisibleGuardRule(limit=1.9)],
    )


class ScheduledQueryCostEstimateStore(Protocol):
    """Keeps scheduled query cost estimates by code."""

    def find(self, code: str) -> ScheduledQueryCostEstimate | None: ...

    def save(self, item: ScheduledQueryCostEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQueryCostEstimate]: ...


@dataclass
class MemoryScheduledQueryCostEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQueryCostEstimate]
    order: list[str]

    def find(self, code: str) -> ScheduledQueryCostEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQueryCostEstimate) -> None:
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

    def list(self) -> list[ScheduledQueryCostEstimate]:
        out: list[ScheduledQueryCostEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_query_cost_estimate_store() -> ScheduledQueryCostEstimateStore:
    return MemoryScheduledQueryCostEstimateStore(items={}, order=[])


@dataclass
class CachedScheduledQueryCostEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQueryCostEstimateStore
    entries: dict[str, ScheduledQueryCostEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQueryCostEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQueryCostEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQueryCostEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQueryCostEstimate]:
        return self.inner.list()


def new_cached_scheduled_query_cost_estimate_store(
    inner: MemoryScheduledQueryCostEstimateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQueryCostEstimateStore:
    return CachedScheduledQueryCostEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQueryCostEstimateQuery:
    """Selects scheduled query cost estimates. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQueryCostEstimate) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQueryCostEstimate]) -> list[ScheduledQueryCostEstimate]:
        matched: list[ScheduledQueryCostEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_query_cost_estimates(
    store: ScheduledQueryCostEstimateStore,
    query: ScheduledQueryCostEstimateQuery,
) -> list[ScheduledQueryCostEstimate]:
    return query.apply(store.list())


class ScheduledQueryCostEstimateModifier(Protocol):
    """One step of the scheduled query cost estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledQueryCostEstimate, value: float) -> float: ...


@dataclass
class RoundingScheduledQueryCostEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledQueryCostEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledQueryCostEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledQueryCostEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitScheduledQueryCostEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ScheduledQueryCostEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledQueryCostEstimateEngine:
    """Runs the scheduled query cost estimate steps in order and keeps a trace of each."""

    steps: list[ScheduledQueryCostEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledQueryCostEstimate) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ScheduledQueryCostEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_query_cost_estimate_engine() -> ScheduledQueryCostEstimateEngine:
    return ScheduledQueryCostEstimateEngine(
        steps=[RoundingScheduledQueryCostEstimateAdjuster(step=0.25), MinimumScheduledQueryCostEstimateAdjuster(minimum=20.9), UnitScheduledQueryCostEstimateAdjuster(factors={"central": 1.0, "online": 1.14, "west": 0.94})],
        trace=[],
        floor=3.0,
        ceiling=27347.6,
    )


@dataclass
class ScheduledQueryCostEstimateCoordinator:
    """Moves scheduled query cost estimates through their life cycle and keeps a journal of what it did."""

    store: ScheduledQueryCostEstimateStore
    validator: ScheduledQueryCostEstimateValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledQueryCostEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query cost estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledQueryCostEstimateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query cost estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledQueryCostEstimateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query cost estimate {code} not found")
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


def new_scheduled_query_cost_estimate_coordinator(
    store: ScheduledQueryCostEstimateStore,
    clock: Clock,
) -> ScheduledQueryCostEstimateCoordinator:
    return ScheduledQueryCostEstimateCoordinator(
        store=store,
        validator=default_scheduled_query_cost_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_query_cost_estimate_engine(),
    )


def merge_scheduled_query_cost_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_query_cost_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_query_cost_estimate_code(code: str) -> str:
    """Puts a scheduled query cost estimate code in its canonical SQCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQCE-"):
        return clean
    return f"SQCE-{clean.replace(' ', '-')}"


def probe_scheduled_query_cost_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-query-cost-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
