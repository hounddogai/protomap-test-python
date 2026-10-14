"""Experiment tiers: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExperimentTierStatus(StrEnum):
    """Where a experiment tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentTier:
    """A experiment tier. Its code is unique within a tenant."""

    code: str
    name: str
    ratio: float
    dataset_id: str
    partition: str
    model_id: str
    limit: int
    bytes_scanned: int
    amount: float
    status: ExperimentTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentTierStatus) -> bool:
        match self.status:
            case ExperimentTierStatus.PLANNED:
                match next_:
                    case ExperimentTierStatus.IN_PROGRESS | ExperimentTierStatus.CANCELLED:
                        return True
                return False
            case ExperimentTierStatus.SCHEDULED:
                match next_:
                    case ExperimentTierStatus.IN_PROGRESS | ExperimentTierStatus.CANCELLED:
                        return True
                return False
            case ExperimentTierStatus.IN_PROGRESS:
                match next_:
                    case ExperimentTierStatus.COMPLETED | ExperimentTierStatus.CANCELLED:
                        return True
                return False
            case ExperimentTierStatus.COMPLETED:
                return next_ == ExperimentTierStatus.CANCELLED
        return False

    def move_to(self, next_: ExperimentTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'experiment tier'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.ratio - float(self.bytes_scanned), 2)

    def copy(self) -> ExperimentTier:
        return ExperimentTier(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            dataset_id=self.dataset_id,
            partition=self.partition,
            model_id=self.model_id,
            limit=self.limit,
            bytes_scanned=self.bytes_scanned,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_experiment_tier(code: str, name: str) -> ExperimentTier:
    """Starts a experiment tier in status planned."""
    return ExperimentTier(
        code=code,
        name=name,
        ratio=0.0,
        dataset_id="",
        partition="",
        model_id="",
        limit=0,
        bytes_scanned=0,
        amount=0.0,
        status=ExperimentTierStatus.PLANNED,
    )


class ExperimentTierRule(Protocol):
    """A rule a experiment tier must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentTier) -> list[str]: ...


@dataclass
class ExperimentTierRequiredCodeRule:
    message: str

    def check(self, item: ExperimentTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentTierAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: ExperimentTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is too long"]
        return []


@dataclass
class ExperimentTierCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentTierRequiredNameRule:
    message: str

    def check(self, item: ExperimentTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentTierBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentTier) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ExperimentTierRatioRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentTier) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ExperimentTierValidator:
    """Runs every rule of a experiment tier."""

    rules: list[ExperimentTierRule]

    def validate(self, item: ExperimentTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_tier_validator() -> ExperimentTierValidator:
    return ExperimentTierValidator(
        rules=[ExperimentTierRequiredCodeRule(message="experiment tier needs an entry"), ExperimentTierAllowedModelIdRule(allowed=[]), ExperimentTierCodePrefixRule(prefix="REF"), ExperimentTierRequiredNameRule(message="experiment tier needs this field"), ExperimentTierBytesScannedRangeRule(min=16, max=1000), ExperimentTierRatioRangeRule(min=8.9, max=1760.9)],
    )


class ExperimentTierStore(Protocol):
    """Keeps experiment tiers by code."""

    def find(self, code: str) -> ExperimentTier | None: ...

    def save(self, item: ExperimentTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentTier]: ...


@dataclass
class MemoryExperimentTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentTier]
    order: list[str]

    def find(self, code: str) -> ExperimentTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentTier) -> None:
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

    def list(self) -> list[ExperimentTier]:
        out: list[ExperimentTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_tier_store() -> ExperimentTierStore:
    return MemoryExperimentTierStore(items={}, order=[])


@dataclass
class CachedExperimentTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentTierStore
    entries: dict[str, ExperimentTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentTier]:
        return self.inner.list()


def new_cached_experiment_tier_store(
    inner: MemoryExperimentTierStore,
    ttl: int,
    clock: Clock,
) -> ExperimentTierStore:
    return CachedExperimentTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentTierQuery:
    """Selects experiment tiers. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentTier]) -> list[ExperimentTier]:
        matched: list[ExperimentTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_tiers(store: ExperimentTierStore, query: ExperimentTierQuery) -> list[ExperimentTier]:
    return query.apply(store.list())


class ExperimentTierModifier(Protocol):
    """One step of the experiment tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentTier, value: float) -> float: ...


@dataclass
class TieredExperimentTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingExperimentTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameExperimentTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ExperimentTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExperimentTierEngine:
    """Runs the experiment tier steps in order and keeps a trace of each."""

    steps: list[ExperimentTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExperimentTier) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_experiment_tier_engine() -> ExperimentTierEngine:
    return ExperimentTierEngine(
        steps=[TieredExperimentTierAdjuster(bounds=[5803.0, 7014.0], rates=[1.11, 0.84]), RoundingExperimentTierAdjuster(step=5.0), NameExperimentTierAdjuster(factors={"south": 0.71, "east": 0.83, "north": 1.25})],
        trace=[],
        floor=4.4,
        ceiling=31837.4,
    )


@dataclass
class ExperimentTierReport:
    """Totals of experiment tiers by name."""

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


def build_experiment_tier_report(title: str, items: list[ExperimentTier], clock: Clock) -> ExperimentTierReport:
    groups: dict[str, list[ExperimentTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return ExperimentTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExperimentTierCoordinator:
    """Moves experiment tiers through their life cycle and keeps a journal of what it did."""

    store: ExperimentTierStore
    validator: ExperimentTierValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentTierStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentTierStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment tier {code} not found")
        result = self.engine.run(item)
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


def new_experiment_tier_coordinator(store: ExperimentTierStore, clock: Clock) -> ExperimentTierCoordinator:
    return ExperimentTierCoordinator(
        store=store,
        validator=default_experiment_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_tier_engine(),
    )


def normalize_experiment_tier_code(code: str) -> str:
    """Puts a experiment tier code in its canonical ET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ET-"):
        return clean
    return f"ET-{clean.replace(' ', '-')}"


def merge_experiment_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_experiment_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
