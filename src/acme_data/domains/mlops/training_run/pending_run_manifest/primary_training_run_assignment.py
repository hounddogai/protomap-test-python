"""Primary training run assignments: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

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


class PrimaryTrainingRunAssignmentStatus(StrEnum):
    """Where a primary training run assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryTrainingRunAssignment:
    """A primary training run assignment as the training run team keeps it."""

    code: str
    name: str
    score: float
    batch_size: int
    budget: float
    floor_value: float
    channel: str
    status: PrimaryTrainingRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTrainingRunAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryTrainingRunAssignmentStatus) -> bool:
        match self.status:
            case PrimaryTrainingRunAssignmentStatus.CREATED:
                match next_:
                    case PrimaryTrainingRunAssignmentStatus.RETIRED:
                        return True
                return False
            case PrimaryTrainingRunAssignmentStatus.VALIDATED:
                return next_ == PrimaryTrainingRunAssignmentStatus.PUBLISHED or next_ == PrimaryTrainingRunAssignmentStatus.RETIRED
            case PrimaryTrainingRunAssignmentStatus.PUBLISHED:
                return next_ == PrimaryTrainingRunAssignmentStatus.RETIRED
        return False

    def move_to(self, next_: PrimaryTrainingRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary training run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary training run assignment'} {self.code}"

    def effective_total(self) -> float:
        return round(self.budget + self.score, 2)

    def copy(self) -> PrimaryTrainingRunAssignment:
        return PrimaryTrainingRunAssignment(
            code=self.code,
            name=self.name,
            score=self.score,
            batch_size=self.batch_size,
            budget=self.budget,
            floor_value=self.floor_value,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_training_run_assignment(code: str, name: str) -> PrimaryTrainingRunAssignment:
    """Starts a primary training run assignment in status created."""
    return PrimaryTrainingRunAssignment(
        code=code,
        name=name,
        score=0.0,
        batch_size=0,
        budget=0.0,
        floor_value=0.0,
        channel="",
        status=PrimaryTrainingRunAssignmentStatus.CREATED,
    )


class PrimaryTrainingRunAssignmentRule(Protocol):
    """A rule a primary training run assignment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryTrainingRunAssignment) -> list[str]: ...


@dataclass
class PrimaryTrainingRunAssignmentFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryTrainingRunAssignment) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryTrainingRunAssignmentRequiredCodeRule:
    message: str

    def check(self, item: PrimaryTrainingRunAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunAssignmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryTrainingRunAssignment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryTrainingRunAssignmentRequiredChannelRule:
    message: str

    def check(self, item: PrimaryTrainingRunAssignment) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryTrainingRunAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryTrainingRunAssignmentNameLengthRule:
    max_length: int

    def check(self, item: PrimaryTrainingRunAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTrainingRunAssignmentValidator:
    """Runs every rule of a primary training run assignment."""

    rules: list[PrimaryTrainingRunAssignmentRule]

    def validate(self, item: PrimaryTrainingRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryTrainingRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryTrainingRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_training_run_assignment_validator() -> PrimaryTrainingRunAssignmentValidator:
    return PrimaryTrainingRunAssignmentValidator(
        rules=[PrimaryTrainingRunAssignmentFloorValueRangeRule(min=9.6, max=4713.0), PrimaryTrainingRunAssignmentRequiredCodeRule(message="primary training run assignment needs an entry"), PrimaryTrainingRunAssignmentScoreRangeRule(min=1.3, max=3068.4), PrimaryTrainingRunAssignmentRequiredChannelRule(message="primary training run assignment needs an entry"), PrimaryTrainingRunAssignmentCodePrefixRule(prefix="X"), PrimaryTrainingRunAssignmentNameLengthRule(max_length=64)],
    )


class PrimaryTrainingRunAssignmentStore(Protocol):
    """Keeps primary training run assignments by code."""

    def find(self, code: str) -> PrimaryTrainingRunAssignment | None: ...

    def save(self, item: PrimaryTrainingRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryTrainingRunAssignment]: ...


@dataclass
class MemoryPrimaryTrainingRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryTrainingRunAssignment]
    order: list[str]

    def find(self, code: str) -> PrimaryTrainingRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryTrainingRunAssignment) -> None:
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

    def list(self) -> list[PrimaryTrainingRunAssignment]:
        out: list[PrimaryTrainingRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_training_run_assignment_store() -> PrimaryTrainingRunAssignmentStore:
    return MemoryPrimaryTrainingRunAssignmentStore(items={}, order=[])


@dataclass
class CachedPrimaryTrainingRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryTrainingRunAssignmentStore
    entries: dict[str, PrimaryTrainingRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryTrainingRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryTrainingRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryTrainingRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryTrainingRunAssignment]:
        return self.inner.list()


def new_cached_primary_training_run_assignment_store(
    inner: MemoryPrimaryTrainingRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryTrainingRunAssignmentStore:
    return CachedPrimaryTrainingRunAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryTrainingRunAssignmentQuery:
    """Selects primary training run assignments. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryTrainingRunAssignment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryTrainingRunAssignment]) -> list[PrimaryTrainingRunAssignment]:
        matched: list[PrimaryTrainingRunAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_training_run_assignments(
    store: PrimaryTrainingRunAssignmentStore,
    query: PrimaryTrainingRunAssignmentQuery,
) -> list[PrimaryTrainingRunAssignment]:
    return query.apply(store.list())


class PrimaryTrainingRunAssignmentAdjuster(Protocol):
    """One step of the primary training run assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryTrainingRunAssignment, value: float) -> float: ...


@dataclass
class TieredPrimaryTrainingRunAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryTrainingRunAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryTrainingRunAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryTrainingRunAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryTrainingRunAssignmentScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PrimaryTrainingRunAssignment, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class ChannelPrimaryTrainingRunAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PrimaryTrainingRunAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryTrainingRunAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryTrainingRunAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryTrainingRunAssignmentEngine:
    """Runs the primary training run assignment steps in order and keeps a trace of each."""

    steps: list[PrimaryTrainingRunAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryTrainingRunAssignment) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[PrimaryTrainingRunAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_training_run_assignment_engine() -> PrimaryTrainingRunAssignmentEngine:
    return PrimaryTrainingRunAssignmentEngine(
        steps=[TieredPrimaryTrainingRunAssignmentAdjuster(bounds=[3962.0, 8322.0], rates=[1.16, 0.96]), RoundingPrimaryTrainingRunAssignmentAdjuster(step=0.1), PrimaryTrainingRunAssignmentScoreOffsetAdjuster(weight=0.23), ChannelPrimaryTrainingRunAssignmentAdjuster(factors={"retail": 1.24}), PercentPrimaryTrainingRunAssignmentAdjuster(percent=-3.8)],
        trace=[],
        floor=1.7,
        ceiling=75819.4,
    )


@dataclass
class PrimaryTrainingRunAssignmentReport:
    """Totals of primary training run assignments by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_primary_training_run_assignment_report(
    title: str,
    items: list[PrimaryTrainingRunAssignment],
    clock: Clock,
) -> PrimaryTrainingRunAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryTrainingRunAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryTrainingRunAssignmentDesk:
    """Moves primary training run assignments through their life cycle and keeps a journal of what it did."""

    store: PrimaryTrainingRunAssignmentStore
    validator: PrimaryTrainingRunAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryTrainingRunAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryTrainingRunAssignmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryTrainingRunAssignmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run assignment {code} not found")
        result = self.engine.evaluate(item)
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


def new_primary_training_run_assignment_desk(
    store: PrimaryTrainingRunAssignmentStore,
    clock: Clock,
) -> PrimaryTrainingRunAssignmentDesk:
    return PrimaryTrainingRunAssignmentDesk(
        store=store,
        validator=default_primary_training_run_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_training_run_assignment_engine(),
    )


def primary_training_run_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58565.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58565.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_training_run_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-training-run-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
