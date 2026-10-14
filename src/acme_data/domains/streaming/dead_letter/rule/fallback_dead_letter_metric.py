"""Fallback dead letter metrics: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackDeadLetterMetricStatus(StrEnum):
    """Where a fallback dead letter metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackDeadLetterMetric:
    """A fallback dead letter metric. Its code is unique within a tenant."""

    code: str
    label: str
    approved: bool
    notes: str
    external_ref: str
    limit: int
    attempts: int
    active: bool
    status: FallbackDeadLetterMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDeadLetterMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackDeadLetterMetricStatus) -> bool:
        match self.status:
            case FallbackDeadLetterMetricStatus.REQUESTED:
                return next_ == FallbackDeadLetterMetricStatus.REVOKED
            case FallbackDeadLetterMetricStatus.GRANTED:
                match next_:
                    case FallbackDeadLetterMetricStatus.REVOKED | FallbackDeadLetterMetricStatus.EXPIRED:
                        return True
                return False
            case FallbackDeadLetterMetricStatus.REVOKED:
                return next_ == FallbackDeadLetterMetricStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackDeadLetterMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback dead letter metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback dead letter metric'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.attempts) + float(self.limit), 2)

    def copy(self) -> FallbackDeadLetterMetric:
        return FallbackDeadLetterMetric(
            code=self.code,
            label=self.label,
            approved=self.approved,
            notes=self.notes,
            external_ref=self.external_ref,
            limit=self.limit,
            attempts=self.attempts,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_dead_letter_metric(code: str, label: str) -> FallbackDeadLetterMetric:
    """Starts a fallback dead letter metric in status requested."""
    return FallbackDeadLetterMetric(
        code=code,
        label=label,
        approved=False,
        notes="",
        external_ref="",
        limit=0,
        attempts=0,
        active=False,
        status=FallbackDeadLetterMetricStatus.REQUESTED,
    )


class FallbackDeadLetterMetricRule(Protocol):
    """A rule a fallback dead letter metric must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDeadLetterMetric) -> list[str]: ...


@dataclass
class FallbackDeadLetterMetricLabelLengthRule:
    max_length: int

    def check(self, item: FallbackDeadLetterMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDeadLetterMetricCodeLengthRule:
    max_length: int

    def check(self, item: FallbackDeadLetterMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDeadLetterMetricRequiredExternalRefRule:
    message: str

    def check(self, item: FallbackDeadLetterMetric) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterMetricRequiredCodeRule:
    message: str

    def check(self, item: FallbackDeadLetterMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeadLetterMetricValidator:
    """Runs every rule of a fallback dead letter metric."""

    rules: list[FallbackDeadLetterMetricRule]

    def validate(self, item: FallbackDeadLetterMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackDeadLetterMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDeadLetterMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_dead_letter_metric_validator() -> FallbackDeadLetterMetricValidator:
    return FallbackDeadLetterMetricValidator(
        rules=[FallbackDeadLetterMetricLabelLengthRule(max_length=86400), FallbackDeadLetterMetricCodeLengthRule(max_length=3600), FallbackDeadLetterMetricRequiredExternalRefRule(message="fallback dead letter metric needs this field"), FallbackDeadLetterMetricRequiredCodeRule(message="fallback dead letter metric needs this field")],
    )


class FallbackDeadLetterMetricStore(Protocol):
    """Keeps fallback dead letter metrics by code."""

    def find(self, code: str) -> FallbackDeadLetterMetric | None: ...

    def save(self, item: FallbackDeadLetterMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDeadLetterMetric]: ...


@dataclass
class MemoryFallbackDeadLetterMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDeadLetterMetric]
    order: list[str]

    def find(self, code: str) -> FallbackDeadLetterMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDeadLetterMetric) -> None:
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

    def list(self) -> list[FallbackDeadLetterMetric]:
        out: list[FallbackDeadLetterMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_dead_letter_metric_store() -> FallbackDeadLetterMetricStore:
    return MemoryFallbackDeadLetterMetricStore(items={}, order=[])


@dataclass
class CachedFallbackDeadLetterMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDeadLetterMetricStore
    entries: dict[str, FallbackDeadLetterMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDeadLetterMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDeadLetterMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDeadLetterMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDeadLetterMetric]:
        return self.inner.list()


def new_cached_fallback_dead_letter_metric_store(
    inner: MemoryFallbackDeadLetterMetricStore,
    ttl: int,
    clock: Clock,
) -> FallbackDeadLetterMetricStore:
    return CachedFallbackDeadLetterMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDeadLetterMetricQuery:
    """Selects fallback dead letter metrics. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDeadLetterMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDeadLetterMetric]) -> list[FallbackDeadLetterMetric]:
        matched: list[FallbackDeadLetterMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_dead_letter_metrics(
    store: FallbackDeadLetterMetricStore,
    query: FallbackDeadLetterMetricQuery,
) -> list[FallbackDeadLetterMetric]:
    return query.apply(store.list())


class FallbackDeadLetterMetricModifier(Protocol):
    """One step of the fallback dead letter metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDeadLetterMetric, value: float) -> float: ...


@dataclass
class CapFallbackDeadLetterMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackDeadLetterMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackDeadLetterMetricAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: FallbackDeadLetterMetric, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class RoundingFallbackDeadLetterMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackDeadLetterMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredFallbackDeadLetterMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackDeadLetterMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFallbackDeadLetterMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackDeadLetterMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackDeadLetterMetricEngine:
    """Runs the fallback dead letter metric steps in order and keeps a trace of each."""

    steps: list[FallbackDeadLetterMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackDeadLetterMetric) -> float:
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

    def evaluate_all(self, items: list[FallbackDeadLetterMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_dead_letter_metric_engine() -> FallbackDeadLetterMetricEngine:
    return FallbackDeadLetterMetricEngine(
        steps=[CapFallbackDeadLetterMetricAdjuster(cap=32599.0), FallbackDeadLetterMetricAttemptsOffsetAdjuster(weight=1.85), RoundingFallbackDeadLetterMetricAdjuster(step=1.0), TieredFallbackDeadLetterMetricAdjuster(bounds=[2782.0, 7081.0], rates=[0.94, 1.09]), MinimumFallbackDeadLetterMetricAdjuster(minimum=4.3)],
        trace=[],
        floor=2.5,
        ceiling=17673.6,
    )


@dataclass
class FallbackDeadLetterMetricReport:
    """Totals of fallback dead letter metrics by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_fallback_dead_letter_metric_report(
    title: str,
    items: list[FallbackDeadLetterMetric],
    clock: Clock,
) -> FallbackDeadLetterMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackDeadLetterMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackDeadLetterMetricCoordinator:
    """Moves fallback dead letter metrics through their life cycle and keeps a journal of what it did."""

    store: FallbackDeadLetterMetricStore
    validator: FallbackDeadLetterMetricValidator
    clock: Clock
    journal: list[str]
    engine: FallbackDeadLetterMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDeadLetterMetricStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDeadLetterMetricStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback dead letter metric {code} not found")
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


def new_fallback_dead_letter_metric_coordinator(
    store: FallbackDeadLetterMetricStore,
    clock: Clock,
) -> FallbackDeadLetterMetricCoordinator:
    return FallbackDeadLetterMetricCoordinator(
        store=store,
        validator=default_fallback_dead_letter_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_dead_letter_metric_engine(),
    )


def probe_fallback_dead_letter_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-dead-letter-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_dead_letter_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_dead_letter_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75388.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75388.0:
            break
        spent += amount
        accepted += 1
    return accepted
