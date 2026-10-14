"""Experiment variances: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExperimentVarianceStatus(StrEnum):
    """Where a experiment variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentVariance:
    """A experiment variance. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    source: str
    attributes: dict[str, str]
    external_ref: str
    batch_size: int
    status: ExperimentVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentVarianceStatus) -> bool:
        match self.status:
            case ExperimentVarianceStatus.PLANNED:
                return next_ == ExperimentVarianceStatus.COMPLETED
            case ExperimentVarianceStatus.SCHEDULED:
                return next_ == ExperimentVarianceStatus.IN_PROGRESS or next_ == ExperimentVarianceStatus.CANCELLED
            case ExperimentVarianceStatus.IN_PROGRESS:
                match next_:
                    case ExperimentVarianceStatus.COMPLETED | ExperimentVarianceStatus.CANCELLED:
                        return True
                return False
            case ExperimentVarianceStatus.COMPLETED:
                match next_:
                    case ExperimentVarianceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'experiment variance'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(self.score - float(self.batch_size), 2)

    def copy(self) -> ExperimentVariance:
        return ExperimentVariance(
            code=self.code,
            label=self.label,
            score=self.score,
            source=self.source,
            attributes=self.attributes,
            external_ref=self.external_ref,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_experiment_variance(code: str, label: str) -> ExperimentVariance:
    """Starts a experiment variance in status planned."""
    return ExperimentVariance(
        code=code,
        label=label,
        score=0.0,
        source="",
        attributes={},
        external_ref="",
        batch_size=0,
        status=ExperimentVarianceStatus.PLANNED,
    )


class ExperimentVarianceRule(Protocol):
    """A rule a experiment variance must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentVariance) -> list[str]: ...


@dataclass
class ExperimentVarianceRequiredCodeRule:
    message: str

    def check(self, item: ExperimentVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentVarianceExternalRefLengthRule:
    max_length: int

    def check(self, item: ExperimentVariance) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentVarianceScoreRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentVariance) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentVarianceValidator:
    """Runs every rule of a experiment variance."""

    rules: list[ExperimentVarianceRule]

    def validate(self, item: ExperimentVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_variance_validator() -> ExperimentVarianceValidator:
    return ExperimentVarianceValidator(
        rules=[ExperimentVarianceRequiredCodeRule(message="experiment variance needs a value"), ExperimentVarianceExternalRefLengthRule(max_length=3600), ExperimentVarianceScoreRangeRule(min=8.2, max=434.8)],
    )


class ExperimentVarianceStore(Protocol):
    """Keeps experiment variances by code."""

    def find(self, code: str) -> ExperimentVariance | None: ...

    def save(self, item: ExperimentVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentVariance]: ...


@dataclass
class MemoryExperimentVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentVariance]
    order: list[str]

    def find(self, code: str) -> ExperimentVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentVariance) -> None:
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

    def list(self) -> list[ExperimentVariance]:
        out: list[ExperimentVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_variance_store() -> ExperimentVarianceStore:
    return MemoryExperimentVarianceStore(items={}, order=[])


@dataclass
class CachedExperimentVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentVarianceStore
    entries: dict[str, ExperimentVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentVariance]:
        return self.inner.list()


def new_cached_experiment_variance_store(
    inner: MemoryExperimentVarianceStore,
    ttl: int,
    clock: Clock,
) -> ExperimentVarianceStore:
    return CachedExperimentVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentVarianceQuery:
    """Selects experiment variances. Empty fields match all."""

    source: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentVariance) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentVariance]) -> list[ExperimentVariance]:
        matched: list[ExperimentVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_variances(
    store: ExperimentVarianceStore,
    query: ExperimentVarianceQuery,
) -> list[ExperimentVariance]:
    return query.apply(store.list())


@dataclass
class ExperimentVarianceReport:
    """Totals of experiment variances by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_experiment_variance_report(
    title: str,
    items: list[ExperimentVariance],
    clock: Clock,
) -> ExperimentVarianceReport:
    groups: dict[str, list[ExperimentVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return ExperimentVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExperimentVarianceDesk:
    """Moves experiment variances through their life cycle and keeps a journal of what it did."""

    store: ExperimentVarianceStore
    validator: ExperimentVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentVarianceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentVarianceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_experiment_variance_desk(store: ExperimentVarianceStore, clock: Clock) -> ExperimentVarianceDesk:
    return ExperimentVarianceDesk(
        store=store,
        validator=default_experiment_variance_validator(),
        clock=clock,
        journal=[],
    )


def experiment_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74022.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74022.0:
            break
        spent += amount
        accepted += 1
    return accepted


def experiment_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
