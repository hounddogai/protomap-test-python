"""Dead letter variances: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.manifests.consumer_lag_manifest import ConsumerLagManifest
from acme_data.domains.streaming.consumer_lag.manifests.consumer_lag_plan import classify_consumer_lag_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DeadLetterVarianceStatus(StrEnum):
    """Where a dead letter variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterVariance:
    """A dead letter variance as the dead letter team keeps it."""

    code: str
    name: str
    null_ratio: float
    row_count: int
    revision: int
    status: DeadLetterVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterVarianceStatus) -> bool:
        match self.status:
            case DeadLetterVarianceStatus.PLANNED:
                match next_:
                    case DeadLetterVarianceStatus.COMPLETED:
                        return True
                return False
            case DeadLetterVarianceStatus.SCHEDULED:
                return next_ == DeadLetterVarianceStatus.COMPLETED
            case DeadLetterVarianceStatus.IN_PROGRESS:
                match next_:
                    case DeadLetterVarianceStatus.COMPLETED | DeadLetterVarianceStatus.CANCELLED:
                        return True
                return False
            case DeadLetterVarianceStatus.COMPLETED:
                return next_ == DeadLetterVarianceStatus.CANCELLED
        return False

    def move_to(self, next_: DeadLetterVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'dead letter variance'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.revision) * self.null_ratio, 2)

    def copy(self) -> DeadLetterVariance:
        return DeadLetterVariance(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            row_count=self.row_count,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dead_letter_variance(code: str, name: str) -> DeadLetterVariance:
    """Starts a dead letter variance in status planned."""
    return DeadLetterVariance(
        code=code,
        name=name,
        null_ratio=0.0,
        row_count=0,
        revision=0,
        status=DeadLetterVarianceStatus.PLANNED,
    )


class DeadLetterVarianceRule(Protocol):
    """A rule a dead letter variance must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterVariance) -> list[str]: ...


@dataclass
class DeadLetterVarianceCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterVarianceRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterVarianceNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterVariance) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterVarianceCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterVarianceNameLengthRule:
    max_length: int

    def check(self, item: DeadLetterVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterVarianceValidator:
    """Runs every rule of a dead letter variance."""

    rules: list[DeadLetterVarianceRule]

    def validate(self, item: DeadLetterVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_variance_validator() -> DeadLetterVarianceValidator:
    return DeadLetterVarianceValidator(
        rules=[DeadLetterVarianceCodeLengthRule(max_length=255), DeadLetterVarianceRequiredCodeRule(message="dead letter variance needs an entry"), DeadLetterVarianceNullRatioRangeRule(min=6.5, max=465.9), DeadLetterVarianceCodePrefixRule(prefix="Q"), DeadLetterVarianceNameLengthRule(max_length=64)],
    )


class DeadLetterVarianceStore(Protocol):
    """Keeps dead letter variances by code."""

    def find(self, code: str) -> DeadLetterVariance | None: ...

    def save(self, item: DeadLetterVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterVariance]: ...


@dataclass
class MemoryDeadLetterVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterVariance]
    order: list[str]

    def find(self, code: str) -> DeadLetterVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterVariance) -> None:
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

    def list(self) -> list[DeadLetterVariance]:
        out: list[DeadLetterVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_variance_store() -> DeadLetterVarianceStore:
    return MemoryDeadLetterVarianceStore(items={}, order=[])


@dataclass
class CachedDeadLetterVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterVarianceStore
    entries: dict[str, DeadLetterVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterVariance]:
        return self.inner.list()


def new_cached_dead_letter_variance_store(
    inner: MemoryDeadLetterVarianceStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterVarianceStore:
    return CachedDeadLetterVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterVarianceQuery:
    """Selects dead letter variances. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterVariance]) -> list[DeadLetterVariance]:
        matched: list[DeadLetterVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_variances(
    store: DeadLetterVarianceStore,
    query: DeadLetterVarianceQuery,
) -> list[DeadLetterVariance]:
    return query.apply(store.list())


class DeadLetterVarianceStep(Protocol):
    """One step of the dead letter variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterVariance, value: float) -> float: ...


@dataclass
class DeadLetterVarianceNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: DeadLetterVariance, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumDeadLetterVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDeadLetterVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDeadLetterVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameDeadLetterVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeadLetterVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DeadLetterVarianceEngine:
    """Runs the dead letter variance steps in order and keeps a trace of each."""

    steps: list[DeadLetterVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeadLetterVariance) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dead_letter_variance_engine(flags: Registry) -> DeadLetterVarianceEngine:
    return DeadLetterVarianceEngine(
        steps=[DeadLetterVarianceNullRatioOffsetAdjuster(weight=0.82), MinimumDeadLetterVarianceAdjuster(minimum=14.6), TieredDeadLetterVarianceAdjuster(bounds=[1117.0, 4839.0], rates=[0.97, 1.16]), FlaggedDeadLetterVarianceAdjuster(flags=flags, flag="dead-letter-variance-global", percent=-2.5), NameDeadLetterVarianceAdjuster(factors={"online": 0.98})],
        trace=[],
        floor=4.1,
        ceiling=43140.5,
    )


@dataclass
class DeadLetterVarianceDesk:
    """Moves dead letter variances through their life cycle and keeps a journal of what it did."""

    store: DeadLetterVarianceStore
    validator: DeadLetterVarianceValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterVarianceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterVarianceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter variance {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_dead_letter_variance_desk(
    store: DeadLetterVarianceStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterVarianceDesk:
    return DeadLetterVarianceDesk(
        store=store,
        validator=default_dead_letter_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_variance_engine(flags),
    )


def dead_letter_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50746.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50746.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dead_letter_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_dead_letter_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def dead_letter_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_consumer_lag_manifests_for_variance(items: list[ConsumerLagManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_dead_letter_variances_from_manifest(items: list[ConsumerLagManifest]) -> list[DeadLetterVariance]:
    out: list[DeadLetterVariance] = []
    for item in items:
        derived = new_dead_letter_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_dead_letter_variance(item: DeadLetterVariance) -> str:
    return classify_consumer_lag_plan(item.adjusted_total())
