"""Training run ledgers: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunLedgerStatus(StrEnum):
    """Where a training run ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TrainingRunLedger:
    """The record of a training run ledger and its current status."""

    code: str
    name: str
    retries: int
    partition: str
    attributes: dict[str, str]
    limit: int
    status: TrainingRunLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunLedgerStatus) -> bool:
        match self.status:
            case TrainingRunLedgerStatus.CREATED:
                return next_ == TrainingRunLedgerStatus.VALIDATED or next_ == TrainingRunLedgerStatus.RETIRED
            case TrainingRunLedgerStatus.VALIDATED:
                match next_:
                    case TrainingRunLedgerStatus.RETIRED:
                        return True
                return False
            case TrainingRunLedgerStatus.PUBLISHED:
                return next_ == TrainingRunLedgerStatus.RETIRED
        return False

    def move_to(self, next_: TrainingRunLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.limit) + float(self.retries), 2)

    def copy(self) -> TrainingRunLedger:
        return TrainingRunLedger(
            code=self.code,
            name=self.name,
            retries=self.retries,
            partition=self.partition,
            attributes=self.attributes,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_ledger(code: str, name: str) -> TrainingRunLedger:
    """Starts a training run ledger in status created."""
    return TrainingRunLedger(
        code=code,
        name=name,
        retries=0,
        partition="",
        attributes={},
        limit=0,
        status=TrainingRunLedgerStatus.CREATED,
    )


class TrainingRunLedgerRule(Protocol):
    """A rule a training run ledger must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunLedger) -> list[str]: ...


@dataclass
class TrainingRunLedgerPartitionLengthRule:
    max_length: int

    def check(self, item: TrainingRunLedger) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunLedgerRequiredNameRule:
    message: str

    def check(self, item: TrainingRunLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunLedgerRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunLedgerLimitRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunLedger) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunLedgerCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunLedgerNameLengthRule:
    max_length: int

    def check(self, item: TrainingRunLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunLedgerValidator:
    """Runs every rule of a training run ledger."""

    rules: list[TrainingRunLedgerRule]

    def validate(self, item: TrainingRunLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_ledger_validator() -> TrainingRunLedgerValidator:
    return TrainingRunLedgerValidator(
        rules=[TrainingRunLedgerPartitionLengthRule(max_length=255), TrainingRunLedgerRequiredNameRule(message="training run ledger needs this field"), TrainingRunLedgerRequiredCodeRule(message="training run ledger needs an entry"), TrainingRunLedgerLimitRangeRule(min=80, max=3600), TrainingRunLedgerCodePrefixRule(prefix="Q"), TrainingRunLedgerNameLengthRule(max_length=255)],
    )


class TrainingRunLedgerStore(Protocol):
    """Keeps training run ledgers by code."""

    def find(self, code: str) -> TrainingRunLedger | None: ...

    def save(self, item: TrainingRunLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunLedger]: ...


@dataclass
class MemoryTrainingRunLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunLedger]
    order: list[str]

    def find(self, code: str) -> TrainingRunLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunLedger) -> None:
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

    def list(self) -> list[TrainingRunLedger]:
        out: list[TrainingRunLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_ledger_store() -> TrainingRunLedgerStore:
    return MemoryTrainingRunLedgerStore(items={}, order=[])


@dataclass
class CachedTrainingRunLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunLedgerStore
    entries: dict[str, TrainingRunLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunLedger]:
        return self.inner.list()


def new_cached_training_run_ledger_store(
    inner: MemoryTrainingRunLedgerStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunLedgerStore:
    return CachedTrainingRunLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunLedgerQuery:
    """Selects training run ledgers. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunLedger]) -> list[TrainingRunLedger]:
        matched: list[TrainingRunLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_ledgers(
    store: TrainingRunLedgerStore,
    query: TrainingRunLedgerQuery,
) -> list[TrainingRunLedger]:
    return query.apply(store.list())


class TrainingRunLedgerStep(Protocol):
    """One step of the training run ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunLedger, value: float) -> float: ...


@dataclass
class NameTrainingRunLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TrainingRunLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTrainingRunLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTrainingRunLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TrainingRunLedgerRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: TrainingRunLedger, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PercentTrainingRunLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TrainingRunLedgerEngine:
    """Runs the training run ledger steps in order and keeps a trace of each."""

    steps: list[TrainingRunLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunLedger) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_ledger_engine() -> TrainingRunLedgerEngine:
    return TrainingRunLedgerEngine(
        steps=[NameTrainingRunLedgerAdjuster(factors={"central": 1.06}), RoundingTrainingRunLedgerAdjuster(step=0.05), TieredTrainingRunLedgerAdjuster(bounds=[4431.0, 6983.0, 7565.0, 8349.0], rates=[1.0, 1.11, 1.07, 1.18]), TrainingRunLedgerRetriesOffsetAdjuster(weight=0.38), PercentTrainingRunLedgerAdjuster(percent=-14.4)],
        trace=[],
        floor=0.5,
        ceiling=23082.1,
    )


@dataclass
class TrainingRunLedgerView:
    """How screens and exports show a training run ledger."""

    code: str
    name_text: str
    retries: str
    partition: str
    limit: str
    status_label: str


def to_training_run_ledger_view(item: TrainingRunLedger) -> TrainingRunLedgerView:
    return TrainingRunLedgerView(
        code=item.code,
        name_text=item.name,
        retries=str(item.retries),
        partition=item.partition,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_ledger_views(items: list[TrainingRunLedger]) -> list[TrainingRunLedgerView]:
    views: list[TrainingRunLedgerView] = []
    for item in items:
        views.append(to_training_run_ledger_view(item))
    return views


def sum_training_run_ledger_view(view: TrainingRunLedgerView) -> float:
    parsed_retries = int(view.retries)
    parsed_limit = int(view.limit)
    return float(parsed_retries) + float(parsed_limit)


@dataclass
class TrainingRunLedgerReport:
    """Totals of training run ledgers by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_training_run_ledger_report(
    title: str,
    items: list[TrainingRunLedger],
    clock: Clock,
) -> TrainingRunLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def training_run_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65641.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65641.0:
            break
        spent += amount
        accepted += 1
    return accepted


def training_run_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_training_run_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
