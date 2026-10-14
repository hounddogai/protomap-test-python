"""Evaluation overrides: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationOverrideStatus(StrEnum):
    """Where a evaluation override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class EvaluationOverride:
    """The record of a evaluation override and its current status."""

    code: str
    name: str
    partition: str
    description: str
    label: str
    capacity: int
    minimum: float
    drift: float
    weight: float
    status: EvaluationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: EvaluationOverrideStatus) -> bool:
        match self.status:
            case EvaluationOverrideStatus.REQUESTED:
                match next_:
                    case EvaluationOverrideStatus.GRANTED | EvaluationOverrideStatus.EXPIRED:
                        return True
                return False
            case EvaluationOverrideStatus.GRANTED:
                match next_:
                    case EvaluationOverrideStatus.REVOKED | EvaluationOverrideStatus.EXPIRED:
                        return True
                return False
            case EvaluationOverrideStatus.REVOKED:
                return next_ == EvaluationOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: EvaluationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'evaluation override'} {self.code}"

    def projected_total(self) -> float:
        return round(self.drift - self.weight, 2)

    def copy(self) -> EvaluationOverride:
        return EvaluationOverride(
            code=self.code,
            name=self.name,
            partition=self.partition,
            description=self.description,
            label=self.label,
            capacity=self.capacity,
            minimum=self.minimum,
            drift=self.drift,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_evaluation_override(code: str, name: str) -> EvaluationOverride:
    """Starts a evaluation override in status requested."""
    return EvaluationOverride(
        code=code,
        name=name,
        partition="",
        description="",
        label="",
        capacity=0,
        minimum=0.0,
        drift=0.0,
        weight=0.0,
        status=EvaluationOverrideStatus.REQUESTED,
    )


class EvaluationOverrideRule(Protocol):
    """A rule a evaluation override must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationOverride) -> list[str]: ...


@dataclass
class EvaluationOverrideRequiredNameRule:
    message: str

    def check(self, item: EvaluationOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationOverridePartitionLengthRule:
    max_length: int

    def check(self, item: EvaluationOverride) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationOverrideRequiredCodeRule:
    message: str

    def check(self, item: EvaluationOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationOverrideCapacityRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationOverride) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationOverrideRequiredDescriptionRule:
    message: str

    def check(self, item: EvaluationOverride) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationOverrideValidator:
    """Runs every rule of a evaluation override."""

    rules: list[EvaluationOverrideRule]

    def validate(self, item: EvaluationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: EvaluationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_override_validator() -> EvaluationOverrideValidator:
    return EvaluationOverrideValidator(
        rules=[EvaluationOverrideRequiredNameRule(message="evaluation override needs an entry"), EvaluationOverridePartitionLengthRule(max_length=32), EvaluationOverrideRequiredCodeRule(message="evaluation override needs an entry"), EvaluationOverrideCapacityRangeRule(min=80, max=3600), EvaluationOverrideRequiredDescriptionRule(message="evaluation override needs a value")],
    )


class EvaluationOverrideStore(Protocol):
    """Keeps evaluation overrides by code."""

    def find(self, code: str) -> EvaluationOverride | None: ...

    def save(self, item: EvaluationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationOverride]: ...


@dataclass
class MemoryEvaluationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationOverride]
    order: list[str]

    def find(self, code: str) -> EvaluationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationOverride) -> None:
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

    def list(self) -> list[EvaluationOverride]:
        out: list[EvaluationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_override_store() -> EvaluationOverrideStore:
    return MemoryEvaluationOverrideStore(items={}, order=[])


@dataclass
class CachedEvaluationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationOverrideStore
    entries: dict[str, EvaluationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationOverride]:
        return self.inner.list()


def new_cached_evaluation_override_store(
    inner: MemoryEvaluationOverrideStore,
    ttl: int,
    clock: Clock,
) -> EvaluationOverrideStore:
    return CachedEvaluationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationOverrideQuery:
    """Selects evaluation overrides. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationOverride]) -> list[EvaluationOverride]:
        matched: list[EvaluationOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_overrides(
    store: EvaluationOverrideStore,
    query: EvaluationOverrideQuery,
) -> list[EvaluationOverride]:
    return query.apply(store.list())


class EvaluationOverrideAdjuster(Protocol):
    """One step of the evaluation override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationOverride, value: float) -> float: ...


@dataclass
class NameEvaluationOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: EvaluationOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentEvaluationOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: EvaluationOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumEvaluationOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingEvaluationOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapEvaluationOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class EvaluationOverrideEngine:
    """Runs the evaluation override steps in order and keeps a trace of each."""

    steps: list[EvaluationOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: EvaluationOverride) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[EvaluationOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_evaluation_override_engine() -> EvaluationOverrideEngine:
    return EvaluationOverrideEngine(
        steps=[NameEvaluationOverrideAdjuster(factors={"south": 1.15}), PercentEvaluationOverrideAdjuster(percent=-0.1), MinimumEvaluationOverrideAdjuster(minimum=43.5), RoundingEvaluationOverrideAdjuster(step=0.1), CapEvaluationOverrideAdjuster(cap=10967.0)],
        trace=[],
        floor=3.1,
        ceiling=28593.8,
    )


@dataclass
class EvaluationOverrideReport:
    """Totals of evaluation overrides by name."""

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


def build_evaluation_override_report(
    title: str,
    items: list[EvaluationOverride],
    clock: Clock,
) -> EvaluationOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class EvaluationOverrideCoordinator:
    """Moves evaluation overrides through their life cycle and keeps a journal of what it did."""

    store: EvaluationOverrideStore
    validator: EvaluationOverrideValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation override {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationOverrideStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationOverrideStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation override {code} not found")
        result = self.engine.run(item)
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


def new_evaluation_override_coordinator(
    store: EvaluationOverrideStore,
    clock: Clock,
) -> EvaluationOverrideCoordinator:
    return EvaluationOverrideCoordinator(
        store=store,
        validator=default_evaluation_override_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_override_engine(),
    )


def merge_evaluation_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def evaluation_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40488.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40488.0:
            break
        spent += amount
        accepted += 1
    return accepted


def evaluation_override_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_evaluation_override(score: float) -> str:
    """Names the band a evaluation override score falls in."""
    if score < 35.2:
        return "ok"
    if score < 45.6:
        return "watch"
    if score < 96.6:
        return "medium"
    return "critical"
