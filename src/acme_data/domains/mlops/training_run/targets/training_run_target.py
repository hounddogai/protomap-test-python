"""Training run targets: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TrainingRunTargetStatus(StrEnum):
    """Where a training run target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TrainingRunTarget:
    """A training run target. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    version: int
    null_ratio: float
    channel: str
    status: TrainingRunTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TrainingRunTargetStatus) -> bool:
        match self.status:
            case TrainingRunTargetStatus.PROPOSED:
                match next_:
                    case TrainingRunTargetStatus.REJECTED:
                        return True
                return False
            case TrainingRunTargetStatus.APPROVED:
                return next_ == TrainingRunTargetStatus.REJECTED or next_ == TrainingRunTargetStatus.WITHDRAWN
            case TrainingRunTargetStatus.REJECTED:
                return next_ == TrainingRunTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: TrainingRunTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'training run target'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.quantity) + float(self.version), 2)

    def copy(self) -> TrainingRunTarget:
        return TrainingRunTarget(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            version=self.version,
            null_ratio=self.null_ratio,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_training_run_target(code: str, name: str) -> TrainingRunTarget:
    """Starts a training run target in status proposed."""
    return TrainingRunTarget(
        code=code,
        name=name,
        quantity=0,
        version=0,
        null_ratio=0.0,
        channel="",
        status=TrainingRunTargetStatus.PROPOSED,
    )


class TrainingRunTargetRule(Protocol):
    """A rule a training run target must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunTarget) -> list[str]: ...


@dataclass
class TrainingRunTargetVersionRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunTarget) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunTargetRequiredNameRule:
    message: str

    def check(self, item: TrainingRunTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunTargetNameLengthRule:
    max_length: int

    def check(self, item: TrainingRunTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunTargetCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunTargetChannelLengthRule:
    max_length: int

    def check(self, item: TrainingRunTarget) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunTargetRequiredChannelRule:
    message: str

    def check(self, item: TrainingRunTarget) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunTargetValidator:
    """Runs every rule of a training run target."""

    rules: list[TrainingRunTargetRule]

    def validate(self, item: TrainingRunTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_target_validator() -> TrainingRunTargetValidator:
    return TrainingRunTargetValidator(
        rules=[TrainingRunTargetVersionRangeRule(min=80, max=120), TrainingRunTargetRequiredNameRule(message="training run target needs this field"), TrainingRunTargetNameLengthRule(max_length=3600), TrainingRunTargetCodeLengthRule(max_length=1000), TrainingRunTargetChannelLengthRule(max_length=120), TrainingRunTargetRequiredChannelRule(message="training run target needs a value")],
    )


class TrainingRunTargetStore(Protocol):
    """Keeps training run targets by code."""

    def find(self, code: str) -> TrainingRunTarget | None: ...

    def save(self, item: TrainingRunTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunTarget]: ...


@dataclass
class MemoryTrainingRunTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunTarget]
    order: list[str]

    def find(self, code: str) -> TrainingRunTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunTarget) -> None:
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

    def list(self) -> list[TrainingRunTarget]:
        out: list[TrainingRunTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_target_store() -> TrainingRunTargetStore:
    return MemoryTrainingRunTargetStore(items={}, order=[])


@dataclass
class CachedTrainingRunTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunTargetStore
    entries: dict[str, TrainingRunTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunTarget]:
        return self.inner.list()


def new_cached_training_run_target_store(
    inner: MemoryTrainingRunTargetStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunTargetStore:
    return CachedTrainingRunTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunTargetQuery:
    """Selects training run targets. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunTarget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunTarget]) -> list[TrainingRunTarget]:
        matched: list[TrainingRunTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_targets(
    store: TrainingRunTargetStore,
    query: TrainingRunTargetQuery,
) -> list[TrainingRunTarget]:
    return query.apply(store.list())


class TrainingRunTargetFactor(Protocol):
    """One step of the training run target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunTarget, value: float) -> float: ...


@dataclass
class PercentTrainingRunTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTrainingRunTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TrainingRunTargetVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: TrainingRunTarget, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class TieredTrainingRunTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelTrainingRunTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: TrainingRunTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TrainingRunTargetEngine:
    """Runs the training run target steps in order and keeps a trace of each."""

    steps: list[TrainingRunTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TrainingRunTarget) -> float:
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

    def evaluate_all(self, items: list[TrainingRunTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_training_run_target_engine() -> TrainingRunTargetEngine:
    return TrainingRunTargetEngine(
        steps=[PercentTrainingRunTargetAdjuster(percent=0.4), MinimumTrainingRunTargetAdjuster(minimum=8.2), TrainingRunTargetVersionOffsetAdjuster(weight=1.28), TieredTrainingRunTargetAdjuster(bounds=[2182.0, 3443.0, 4204.0, 9043.0], rates=[1.19, 0.99, 0.8, 0.95]), ChannelTrainingRunTargetAdjuster(factors={"retail": 1.31, "east": 1.36})],
        trace=[],
        floor=0.5,
        ceiling=67647.0,
    )


@dataclass
class TrainingRunTargetView:
    """How screens and exports show a training run target."""

    code: str
    name: str
    quantity: str
    version: str
    null_ratio: str
    channel: str
    status_label: str


def to_training_run_target_view(item: TrainingRunTarget) -> TrainingRunTargetView:
    return TrainingRunTargetView(
        code=truncate(item.code, 120),
        name=item.name,
        quantity=str(item.quantity),
        version=str(item.version),
        null_ratio=format(item.null_ratio, ".2f"),
        channel=truncate(item.channel, 64),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_target_views(items: list[TrainingRunTarget]) -> list[TrainingRunTargetView]:
    views: list[TrainingRunTargetView] = []
    for item in items:
        views.append(to_training_run_target_view(item))
    return views


def sum_training_run_target_view(view: TrainingRunTargetView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_version = int(view.version)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_quantity) + float(parsed_version) + parsed_null_ratio


@dataclass
class TrainingRunTargetService:
    """Moves training run targets through their life cycle and keeps a journal of what it did."""

    store: TrainingRunTargetStore
    validator: TrainingRunTargetValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run target {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run target {code} not found")
        result = self.engine.price(item)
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


def new_training_run_target_service(store: TrainingRunTargetStore, clock: Clock) -> TrainingRunTargetService:
    return TrainingRunTargetService(
        store=store,
        validator=default_training_run_target_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_target_engine(),
    )


def training_run_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def training_run_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
