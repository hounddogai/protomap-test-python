"""Experiment checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentCheckpointStatus(StrEnum):
    """Where a experiment checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExperimentCheckpoint:
    """One experiment checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    feature_name: str
    minimum: float
    batch_size: int
    status: ExperimentCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentCheckpointStatus) -> bool:
        match self.status:
            case ExperimentCheckpointStatus.REQUESTED:
                return next_ == ExperimentCheckpointStatus.GRANTED
            case ExperimentCheckpointStatus.GRANTED:
                return next_ == ExperimentCheckpointStatus.REVOKED or next_ == ExperimentCheckpointStatus.EXPIRED
            case ExperimentCheckpointStatus.REVOKED:
                return next_ == ExperimentCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: ExperimentCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.minimum + float(self.batch_size), 2)

    def copy(self) -> ExperimentCheckpoint:
        return ExperimentCheckpoint(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            minimum=self.minimum,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_experiment_checkpoint(code: str, name: str) -> ExperimentCheckpoint:
    """Starts a experiment checkpoint in status requested."""
    return ExperimentCheckpoint(
        code=code,
        name=name,
        feature_name="",
        minimum=0.0,
        batch_size=0,
        status=ExperimentCheckpointStatus.REQUESTED,
    )


class ExperimentCheckpointRule(Protocol):
    """A rule a experiment checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentCheckpoint) -> list[str]: ...


@dataclass
class ExperimentCheckpointFeatureNameLengthRule:
    max_length: int

    def check(self, item: ExperimentCheckpoint) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentCheckpointRequiredCodeRule:
    message: str

    def check(self, item: ExperimentCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentCheckpointRequiredNameRule:
    message: str

    def check(self, item: ExperimentCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentCheckpointValidator:
    """Runs every rule of a experiment checkpoint."""

    rules: list[ExperimentCheckpointRule]

    def validate(self, item: ExperimentCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_checkpoint_validator() -> ExperimentCheckpointValidator:
    return ExperimentCheckpointValidator(
        rules=[ExperimentCheckpointFeatureNameLengthRule(max_length=3600), ExperimentCheckpointRequiredCodeRule(message="experiment checkpoint needs a value"), ExperimentCheckpointRequiredNameRule(message="experiment checkpoint needs a value")],
    )


class ExperimentCheckpointStore(Protocol):
    """Keeps experiment checkpoints by code."""

    def find(self, code: str) -> ExperimentCheckpoint | None: ...

    def save(self, item: ExperimentCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentCheckpoint]: ...


@dataclass
class MemoryExperimentCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentCheckpoint]
    order: list[str]

    def find(self, code: str) -> ExperimentCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentCheckpoint) -> None:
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

    def list(self) -> list[ExperimentCheckpoint]:
        out: list[ExperimentCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_checkpoint_store() -> ExperimentCheckpointStore:
    return MemoryExperimentCheckpointStore(items={}, order=[])


@dataclass
class CachedExperimentCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentCheckpointStore
    entries: dict[str, ExperimentCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentCheckpoint]:
        return self.inner.list()


def new_cached_experiment_checkpoint_store(
    inner: MemoryExperimentCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ExperimentCheckpointStore:
    return CachedExperimentCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentCheckpointQuery:
    """Selects experiment checkpoints. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentCheckpoint]) -> list[ExperimentCheckpoint]:
        matched: list[ExperimentCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_checkpoints(
    store: ExperimentCheckpointStore,
    query: ExperimentCheckpointQuery,
) -> list[ExperimentCheckpoint]:
    return query.apply(store.list())


class ExperimentCheckpointModifier(Protocol):
    """One step of the experiment checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentCheckpoint, value: float) -> float: ...


@dataclass
class TieredExperimentCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExperimentCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingExperimentCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedExperimentCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentCheckpointEngine:
    """Runs the experiment checkpoint steps in order and keeps a trace of each."""

    steps: list[ExperimentCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExperimentCheckpoint) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_experiment_checkpoint_engine(flags: Registry) -> ExperimentCheckpointEngine:
    return ExperimentCheckpointEngine(
        steps=[TieredExperimentCheckpointAdjuster(bounds=[20.0, 1898.0, 4633.0, 8627.0], rates=[1.02, 0.88, 1.17, 0.96]), CapExperimentCheckpointAdjuster(cap=42739.0), RoundingExperimentCheckpointAdjuster(step=0.5), FlaggedExperimentCheckpointAdjuster(flags=flags, flag="experiment-checkpoint-weighted", percent=-9.7)],
        trace=[],
        floor=4.9,
        ceiling=99804.1,
    )


@dataclass
class ExperimentCheckpointView:
    """How screens and exports show a experiment checkpoint."""

    code: str
    name: str
    feature_name: str
    minimum: str
    batch_size_text: str
    status_label: str


def to_experiment_checkpoint_view(item: ExperimentCheckpoint) -> ExperimentCheckpointView:
    return ExperimentCheckpointView(
        code=item.code,
        name=item.name,
        feature_name=truncate(item.feature_name, 64),
        minimum=format(item.minimum, ".2f"),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_checkpoint_views(items: list[ExperimentCheckpoint]) -> list[ExperimentCheckpointView]:
    views: list[ExperimentCheckpointView] = []
    for item in items:
        views.append(to_experiment_checkpoint_view(item))
    return views


def sum_experiment_checkpoint_view(view: ExperimentCheckpointView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_minimum + float(parsed_batch_size)


@dataclass
class ExperimentCheckpointReport:
    """Totals of experiment checkpoints by name."""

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


def build_experiment_checkpoint_report(
    title: str,
    items: list[ExperimentCheckpoint],
    clock: Clock,
) -> ExperimentCheckpointReport:
    groups: dict[str, list[ExperimentCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return ExperimentCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExperimentCheckpointManager:
    """Moves experiment checkpoints through their life cycle and keeps a journal of what it did."""

    store: ExperimentCheckpointStore
    validator: ExperimentCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentCheckpointStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentCheckpointStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment checkpoint {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_experiment_checkpoint_manager(
    store: ExperimentCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> ExperimentCheckpointManager:
    return ExperimentCheckpointManager(
        store=store,
        validator=default_experiment_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_checkpoint_engine(flags),
    )


def experiment_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def experiment_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83769.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83769.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_experiment_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
