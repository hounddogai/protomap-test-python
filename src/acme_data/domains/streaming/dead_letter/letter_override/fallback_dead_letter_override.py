"""Fallback dead letter overrides: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackDeadLetterOverrideStatus(StrEnum):
    """Where a fallback dead letter override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackDeadLetterOverride:
    """The record of a fallback dead letter override and its current status."""

    code: str
    title: str
    model_id: str
    dataset_id: str
    budget: float
    attributes: dict[str, str]
    attempts: int
    description: str
    accuracy: float
    approved: bool
    margin: float
    status: FallbackDeadLetterOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDeadLetterOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackDeadLetterOverrideStatus) -> bool:
        match self.status:
            case FallbackDeadLetterOverrideStatus.NEW:
                return next_ == FallbackDeadLetterOverrideStatus.DONE
            case FallbackDeadLetterOverrideStatus.QUEUED:
                match next_:
                    case FallbackDeadLetterOverrideStatus.FAILED:
                        return True
                return False
            case FallbackDeadLetterOverrideStatus.RUNNING:
                match next_:
                    case FallbackDeadLetterOverrideStatus.FAILED:
                        return True
                return False
            case FallbackDeadLetterOverrideStatus.DONE:
                match next_:
                    case FallbackDeadLetterOverrideStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackDeadLetterOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback dead letter override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback dead letter override'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(self.margin - self.accuracy, 2)

    def copy(self) -> FallbackDeadLetterOverride:
        return FallbackDeadLetterOverride(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            dataset_id=self.dataset_id,
            budget=self.budget,
            attributes=self.attributes,
            attempts=self.attempts,
            description=self.description,
            accuracy=self.accuracy,
            approved=self.approved,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_dead_letter_override(code: str, title: str) -> FallbackDeadLetterOverride:
    """Starts a fallback dead letter override in status new."""
    return FallbackDeadLetterOverride(
        code=code,
        title=title,
        model_id="",
        dataset_id="",
        budget=0.0,
        attributes={},
        attempts=0,
        description="",
        accuracy=0.0,
        approved=False,
        margin=0.0,
        status=FallbackDeadLetterOverrideStatus.NEW,
    )


class FallbackDeadLetterOverrideRule(Protocol):
    """A rule a fallback dead letter override must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDeadLetterOverride) -> list[str]: ...


@dataclass
class FallbackDeadLetterOverrideMarginRangeRule:
    min: float
    max: float

    def check(self, item: FallbackDeadLetterOverride) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class FallbackDeadLetterOverrideAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: FallbackDeadLetterOverride) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class FallbackDeadLetterOverrideBudgetRangeRule:
    min: float
    max: float

    def check(self, item: FallbackDeadLetterOverride) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class FallbackDeadLetterOverrideApprovedGuardRule:
    limit: float

    def check(self, item: FallbackDeadLetterOverride) -> list[str]:
        if item.approved and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while approved"]
        return []


@dataclass
class FallbackDeadLetterOverrideRequiredTitleRule:
    message: str

    def check(self, item: FallbackDeadLetterOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterOverrideRequiredDatasetIdRule:
    message: str

    def check(self, item: FallbackDeadLetterOverride) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterOverrideValidator:
    """Runs every rule of a fallback dead letter override."""

    rules: list[FallbackDeadLetterOverrideRule]

    def validate(self, item: FallbackDeadLetterOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackDeadLetterOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDeadLetterOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_dead_letter_override_validator() -> FallbackDeadLetterOverrideValidator:
    return FallbackDeadLetterOverrideValidator(
        rules=[FallbackDeadLetterOverrideMarginRangeRule(min=4.5, max=3518.0), FallbackDeadLetterOverrideAttemptsRangeRule(min=120, max=1000), FallbackDeadLetterOverrideBudgetRangeRule(min=2.1, max=1252.0), FallbackDeadLetterOverrideApprovedGuardRule(limit=3.3), FallbackDeadLetterOverrideRequiredTitleRule(message="fallback dead letter override needs an entry"), FallbackDeadLetterOverrideRequiredDatasetIdRule(message="fallback dead letter override needs a value")],
    )


class FallbackDeadLetterOverrideStore(Protocol):
    """Keeps fallback dead letter overrides by code."""

    def find(self, code: str) -> FallbackDeadLetterOverride | None: ...

    def save(self, item: FallbackDeadLetterOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDeadLetterOverride]: ...


@dataclass
class MemoryFallbackDeadLetterOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDeadLetterOverride]
    order: list[str]

    def find(self, code: str) -> FallbackDeadLetterOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDeadLetterOverride) -> None:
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

    def list(self) -> list[FallbackDeadLetterOverride]:
        out: list[FallbackDeadLetterOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_dead_letter_override_store() -> FallbackDeadLetterOverrideStore:
    return MemoryFallbackDeadLetterOverrideStore(items={}, order=[])


@dataclass
class CachedFallbackDeadLetterOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDeadLetterOverrideStore
    entries: dict[str, FallbackDeadLetterOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDeadLetterOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDeadLetterOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDeadLetterOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDeadLetterOverride]:
        return self.inner.list()


def new_cached_fallback_dead_letter_override_store(
    inner: MemoryFallbackDeadLetterOverrideStore,
    ttl: int,
    clock: Clock,
) -> FallbackDeadLetterOverrideStore:
    return CachedFallbackDeadLetterOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDeadLetterOverrideQuery:
    """Selects fallback dead letter overrides. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDeadLetterOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDeadLetterOverride]) -> list[FallbackDeadLetterOverride]:
        matched: list[FallbackDeadLetterOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_dead_letter_overrides(
    store: FallbackDeadLetterOverrideStore,
    query: FallbackDeadLetterOverrideQuery,
) -> list[FallbackDeadLetterOverride]:
    return query.apply(store.list())


class FallbackDeadLetterOverrideModifier(Protocol):
    """One step of the fallback dead letter override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDeadLetterOverride, value: float) -> float: ...


@dataclass
class FlaggedFallbackDeadLetterOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackDeadLetterOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackDeadLetterOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackDeadLetterOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackDeadLetterOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackDeadLetterOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackDeadLetterOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackDeadLetterOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackDeadLetterOverrideAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: FallbackDeadLetterOverride, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class FallbackDeadLetterOverrideEngine:
    """Runs the fallback dead letter override steps in order and keeps a trace of each."""

    steps: list[FallbackDeadLetterOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackDeadLetterOverride) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[FallbackDeadLetterOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_dead_letter_override_engine(flags: Registry) -> FallbackDeadLetterOverrideEngine:
    return FallbackDeadLetterOverrideEngine(
        steps=[FlaggedFallbackDeadLetterOverrideAdjuster(flags=flags, flag="fallback-dead-letter-override-batched", percent=-9.2), RoundingFallbackDeadLetterOverrideAdjuster(step=1.0), PercentFallbackDeadLetterOverrideAdjuster(percent=10.8), MinimumFallbackDeadLetterOverrideAdjuster(minimum=10.6), FallbackDeadLetterOverrideAccuracyOffsetAdjuster(weight=0.28)],
        trace=[],
        floor=2.6,
        ceiling=7490.9,
    )


@dataclass
class FallbackDeadLetterOverrideReport:
    """Totals of fallback dead letter overrides by title."""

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


def build_fallback_dead_letter_override_report(
    title: str,
    items: list[FallbackDeadLetterOverride],
    clock: Clock,
) -> FallbackDeadLetterOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackDeadLetterOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackDeadLetterOverrideService:
    """Moves fallback dead letter overrides through their life cycle and keeps a journal of what it did."""

    store: FallbackDeadLetterOverrideStore
    validator: FallbackDeadLetterOverrideValidator
    clock: Clock
    journal: list[str]
    engine: FallbackDeadLetterOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter override {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDeadLetterOverrideStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDeadLetterOverrideStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter override {code} not found")
        result = self.engine.run(item)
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


def new_fallback_dead_letter_override_service(
    store: FallbackDeadLetterOverrideStore,
    clock: Clock,
    flags: Registry,
) -> FallbackDeadLetterOverrideService:
    return FallbackDeadLetterOverrideService(
        store=store,
        validator=default_fallback_dead_letter_override_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_dead_letter_override_engine(flags),
    )


def fallback_dead_letter_override_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_fallback_dead_letter_override_code(code: str) -> str:
    """Puts a fallback dead letter override code in its canonical FDLO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FDLO-"):
        return clean
    return f"FDLO-{clean.replace(' ', '-')}"


def fallback_dead_letter_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67064.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67064.0:
            break
        spent += amount
        accepted += 1
    return accepted
