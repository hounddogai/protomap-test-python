"""Training run checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TrainingRunCheckpointStatus(StrEnum):
    """Where a training run checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TrainingRunCheckpoint:
    """A training run checkpoint. Its code is unique within a tenant."""

    code: str
    name: str
    attempts: int
    amount: float
    batch_size: int
    status: TrainingRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunCheckpointStatus) -> bool:
        match self.status:
            case TrainingRunCheckpointStatus.REQUESTED:
                return next_ == TrainingRunCheckpointStatus.REVOKED
            case TrainingRunCheckpointStatus.GRANTED:
                match next_:
                    case TrainingRunCheckpointStatus.REVOKED:
                        return True
                return False
            case TrainingRunCheckpointStatus.REVOKED:
                return next_ == TrainingRunCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: TrainingRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(float(self.batch_size) * self.amount, 2)

    def copy(self) -> TrainingRunCheckpoint:
        return TrainingRunCheckpoint(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            amount=self.amount,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_checkpoint(code: str, name: str) -> TrainingRunCheckpoint:
    """Starts a training run checkpoint in status requested."""
    return TrainingRunCheckpoint(
        code=code,
        name=name,
        attempts=0,
        amount=0.0,
        batch_size=0,
        status=TrainingRunCheckpointStatus.REQUESTED,
    )


class TrainingRunCheckpointRule(Protocol):
    """A rule a training run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunCheckpoint) -> list[str]: ...


@dataclass
class TrainingRunCheckpointNameLengthRule:
    max_length: int

    def check(self, item: TrainingRunCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunCheckpointBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunCheckpoint) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunCheckpointAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunCheckpoint) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunCheckpointRequiredNameRule:
    message: str

    def check(self, item: TrainingRunCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunCheckpointValidator:
    """Runs every rule of a training run checkpoint."""

    rules: list[TrainingRunCheckpointRule]

    def validate(self, item: TrainingRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_checkpoint_validator() -> TrainingRunCheckpointValidator:
    return TrainingRunCheckpointValidator(
        rules=[TrainingRunCheckpointNameLengthRule(max_length=16), TrainingRunCheckpointBatchSizeRangeRule(min=120, max=120), TrainingRunCheckpointAttemptsRangeRule(min=255, max=1000), TrainingRunCheckpointRequiredNameRule(message="training run checkpoint needs this field")],
    )


class TrainingRunCheckpointStore(Protocol):
    """Keeps training run checkpoints by code."""

    def find(self, code: str) -> TrainingRunCheckpoint | None: ...

    def save(self, item: TrainingRunCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunCheckpoint]: ...


@dataclass
class MemoryTrainingRunCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunCheckpoint]
    order: list[str]

    def find(self, code: str) -> TrainingRunCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunCheckpoint) -> None:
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

    def list(self) -> list[TrainingRunCheckpoint]:
        out: list[TrainingRunCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_checkpoint_store() -> TrainingRunCheckpointStore:
    return MemoryTrainingRunCheckpointStore(items={}, order=[])


@dataclass
class CachedTrainingRunCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunCheckpointStore
    entries: dict[str, TrainingRunCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunCheckpoint]:
        return self.inner.list()


def new_cached_training_run_checkpoint_store(
    inner: MemoryTrainingRunCheckpointStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunCheckpointStore:
    return CachedTrainingRunCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunCheckpointQuery:
    """Selects training run checkpoints. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunCheckpoint]) -> list[TrainingRunCheckpoint]:
        matched: list[TrainingRunCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_checkpoints(
    store: TrainingRunCheckpointStore,
    query: TrainingRunCheckpointQuery,
) -> list[TrainingRunCheckpoint]:
    return query.apply(store.list())


class TrainingRunCheckpointModifier(Protocol):
    """One step of the training run checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunCheckpoint, value: float) -> float: ...


@dataclass
class CapTrainingRunCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTrainingRunCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTrainingRunCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTrainingRunCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTrainingRunCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TrainingRunCheckpointEngine:
    """Runs the training run checkpoint steps in order and keeps a trace of each."""

    steps: list[TrainingRunCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TrainingRunCheckpoint) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_training_run_checkpoint_engine(flags: Registry) -> TrainingRunCheckpointEngine:
    return TrainingRunCheckpointEngine(
        steps=[CapTrainingRunCheckpointAdjuster(cap=11411.0), PercentTrainingRunCheckpointAdjuster(percent=-4.1), TieredTrainingRunCheckpointAdjuster(bounds=[3880.0, 8741.0], rates=[0.82, 0.83]), FlaggedTrainingRunCheckpointAdjuster(flags=flags, flag="training-run-checkpoint-rolling", percent=4.8), MinimumTrainingRunCheckpointAdjuster(minimum=24.2)],
        trace=[],
        floor=3.7,
        ceiling=6159.5,
    )


@dataclass
class TrainingRunCheckpointView:
    """How screens and exports show a training run checkpoint."""

    code_text: str
    name: str
    attempts: str
    amount_text: str
    batch_size: str
    status_label: str


def to_training_run_checkpoint_view(item: TrainingRunCheckpoint) -> TrainingRunCheckpointView:
    return TrainingRunCheckpointView(
        code_text=truncate(item.code, 120),
        name=item.name,
        attempts=str(item.attempts),
        amount_text=format(item.amount, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_checkpoint_views(items: list[TrainingRunCheckpoint]) -> list[TrainingRunCheckpointView]:
    views: list[TrainingRunCheckpointView] = []
    for item in items:
        views.append(to_training_run_checkpoint_view(item))
    return views


def sum_training_run_checkpoint_view(view: TrainingRunCheckpointView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_amount = float(view.amount_text)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_attempts) + parsed_amount + float(parsed_batch_size)


@dataclass
class TrainingRunCheckpointReport:
    """Totals of training run checkpoints by name."""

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


def build_training_run_checkpoint_report(
    title: str,
    items: list[TrainingRunCheckpoint],
    clock: Clock,
) -> TrainingRunCheckpointReport:
    groups: dict[str, list[TrainingRunCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return TrainingRunCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunCheckpointWorkflow:
    """Moves training run checkpoints through their life cycle and keeps a journal of what it did."""

    store: TrainingRunCheckpointStore
    validator: TrainingRunCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunCheckpointStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunCheckpointStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run checkpoint {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_training_run_checkpoint_workflow(
    store: TrainingRunCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> TrainingRunCheckpointWorkflow:
    return TrainingRunCheckpointWorkflow(
        store=store,
        validator=default_training_run_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_checkpoint_engine(flags),
    )


def normalize_training_run_checkpoint_code(code: str) -> str:
    """Puts a training run checkpoint code in its canonical TRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRC-"):
        return clean
    return f"TRC-{clean.replace(' ', '-')}"


def probe_training_run_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def training_run_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2991.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2991.0:
            break
        spent += amount
        accepted += 1
    return accepted
