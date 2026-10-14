"""Partition plan agreements: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PartitionPlanAgreementStatus(StrEnum):
    """Where a partition plan agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PartitionPlanAgreement:
    """One partition plan agreement, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    ceiling: float
    created_at: int
    status: PartitionPlanAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanAgreementStatus) -> bool:
        match self.status:
            case PartitionPlanAgreementStatus.OPEN:
                return next_ == PartitionPlanAgreementStatus.RESOLVED or next_ == PartitionPlanAgreementStatus.REOPENED
            case PartitionPlanAgreementStatus.IN_REVIEW:
                match next_:
                    case PartitionPlanAgreementStatus.RESOLVED:
                        return True
                return False
            case PartitionPlanAgreementStatus.RESOLVED:
                return next_ == PartitionPlanAgreementStatus.REOPENED or next_ == PartitionPlanAgreementStatus.ARCHIVED
            case PartitionPlanAgreementStatus.REOPENED:
                match next_:
                    case PartitionPlanAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.ceiling - float(self.created_at), 2)

    def copy(self) -> PartitionPlanAgreement:
        return PartitionPlanAgreement(
            code=self.code,
            title=self.title,
            cost=self.cost,
            ceiling=self.ceiling,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_agreement(code: str, title: str) -> PartitionPlanAgreement:
    """Starts a partition plan agreement in status open."""
    return PartitionPlanAgreement(
        code=code,
        title=title,
        cost=0.0,
        ceiling=0.0,
        created_at=0,
        status=PartitionPlanAgreementStatus.OPEN,
    )


class PartitionPlanAgreementRule(Protocol):
    """A rule a partition plan agreement must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanAgreement) -> list[str]: ...


@dataclass
class PartitionPlanAgreementCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanAgreement) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanAgreementRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanAgreementCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanAgreement) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanAgreementTitleLengthRule:
    max_length: int

    def check(self, item: PartitionPlanAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanAgreementValidator:
    """Runs every rule of a partition plan agreement."""

    rules: list[PartitionPlanAgreementRule]

    def validate(self, item: PartitionPlanAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_agreement_validator() -> PartitionPlanAgreementValidator:
    return PartitionPlanAgreementValidator(
        rules=[PartitionPlanAgreementCreatedAtRangeRule(min=32, max=86400), PartitionPlanAgreementRequiredCodeRule(message="partition plan agreement needs a value"), PartitionPlanAgreementCeilingRangeRule(min=6.9, max=4082.2), PartitionPlanAgreementTitleLengthRule(max_length=120)],
    )


class PartitionPlanAgreementStore(Protocol):
    """Keeps partition plan agreements by code."""

    def find(self, code: str) -> PartitionPlanAgreement | None: ...

    def save(self, item: PartitionPlanAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanAgreement]: ...


@dataclass
class MemoryPartitionPlanAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanAgreement]
    order: list[str]

    def find(self, code: str) -> PartitionPlanAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanAgreement) -> None:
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

    def list(self) -> list[PartitionPlanAgreement]:
        out: list[PartitionPlanAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_agreement_store() -> PartitionPlanAgreementStore:
    return MemoryPartitionPlanAgreementStore(items={}, order=[])


@dataclass
class CachedPartitionPlanAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanAgreementStore
    entries: dict[str, PartitionPlanAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanAgreement]:
        return self.inner.list()


def new_cached_partition_plan_agreement_store(
    inner: MemoryPartitionPlanAgreementStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanAgreementStore:
    return CachedPartitionPlanAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanAgreementQuery:
    """Selects partition plan agreements. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanAgreement]) -> list[PartitionPlanAgreement]:
        matched: list[PartitionPlanAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_agreements(
    store: PartitionPlanAgreementStore,
    query: PartitionPlanAgreementQuery,
) -> list[PartitionPlanAgreement]:
    return query.apply(store.list())


class PartitionPlanAgreementStep(Protocol):
    """One step of the partition plan agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanAgreement, value: float) -> float: ...


@dataclass
class PercentPartitionPlanAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPartitionPlanAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPartitionPlanAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PartitionPlanAgreementCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: PartitionPlanAgreement, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class FlaggedPartitionPlanAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanAgreementEngine:
    """Runs the partition plan agreement steps in order and keeps a trace of each."""

    steps: list[PartitionPlanAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PartitionPlanAgreement) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[PartitionPlanAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_partition_plan_agreement_engine(flags: Registry) -> PartitionPlanAgreementEngine:
    return PartitionPlanAgreementEngine(
        steps=[PercentPartitionPlanAgreementAdjuster(percent=-2.1), TieredPartitionPlanAgreementAdjuster(bounds=[1040.0, 3280.0, 6391.0], rates=[0.8, 0.84, 0.99]), MinimumPartitionPlanAgreementAdjuster(minimum=17.2), PartitionPlanAgreementCeilingOffsetAdjuster(weight=0.69), FlaggedPartitionPlanAgreementAdjuster(flags=flags, flag="partition-plan-agreement-lenient", percent=-5.0)],
        trace=[],
        floor=0.4,
        ceiling=94804.2,
    )


@dataclass
class PartitionPlanAgreementReport:
    """Totals of partition plan agreements by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_partition_plan_agreement_report(
    title: str,
    items: list[PartitionPlanAgreement],
    clock: Clock,
) -> PartitionPlanAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return PartitionPlanAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PartitionPlanAgreementService:
    """Moves partition plan agreements through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanAgreementStore
    validator: PartitionPlanAgreementValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan agreement {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_partition_plan_agreement_service(
    store: PartitionPlanAgreementStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanAgreementService:
    return PartitionPlanAgreementService(
        store=store,
        validator=default_partition_plan_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_agreement_engine(flags),
    )


def probe_partition_plan_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def partition_plan_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71086.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71086.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_partition_plan_agreement(score: float) -> str:
    """Names the band a partition plan agreement score falls in."""
    if score < 31.9:
        return "minimal"
    if score < 38.3:
        return "high"
    return "elevated"
