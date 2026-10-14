"""Training run rules: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunRuleStatus(StrEnum):
    """Where a training run rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TrainingRunRule:
    """One training run rule, with what the planners need to act on it."""

    code: str
    label: str
    sequence: int
    owner_id: str
    grace_days: int
    notes: str
    watermark: int
    batch_size: int
    column: str
    updated_at: int
    source: str
    status: TrainingRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunRuleStatus) -> bool:
        match self.status:
            case TrainingRunRuleStatus.NEW:
                return next_ == TrainingRunRuleStatus.RUNNING or next_ == TrainingRunRuleStatus.FAILED
            case TrainingRunRuleStatus.QUEUED:
                match next_:
                    case TrainingRunRuleStatus.FAILED:
                        return True
                return False
            case TrainingRunRuleStatus.RUNNING:
                return next_ == TrainingRunRuleStatus.FAILED
            case TrainingRunRuleStatus.DONE:
                return next_ == TrainingRunRuleStatus.FAILED
        return False

    def move_to(self, next_: TrainingRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.batch_size) + float(self.grace_days), 2)

    def copy(self) -> TrainingRunRule:
        return TrainingRunRule(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            owner_id=self.owner_id,
            grace_days=self.grace_days,
            notes=self.notes,
            watermark=self.watermark,
            batch_size=self.batch_size,
            column=self.column,
            updated_at=self.updated_at,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_training_run_rule(code: str, label: str) -> TrainingRunRule:
    """Starts a training run rule in status new."""
    return TrainingRunRule(
        code=code,
        label=label,
        sequence=0,
        owner_id="",
        grace_days=0,
        notes="",
        watermark=0,
        batch_size=0,
        column="",
        updated_at=0,
        source="",
        status=TrainingRunRuleStatus.NEW,
    )


class TrainingRunRuleRule(Protocol):
    """A rule a training run rule must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunRule) -> list[str]: ...


@dataclass
class TrainingRunRuleRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunRuleGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunRule) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunRuleSequenceRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunRule) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunRuleRequiredOwnerIdRule:
    message: str

    def check(self, item: TrainingRunRule) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunRuleValidator:
    """Runs every rule of a training run rule."""

    rules: list[TrainingRunRuleRule]

    def validate(self, item: TrainingRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_rule_validator() -> TrainingRunRuleValidator:
    return TrainingRunRuleValidator(
        rules=[TrainingRunRuleRequiredCodeRule(message="training run rule needs an entry"), TrainingRunRuleGraceDaysRangeRule(min=32, max=3600), TrainingRunRuleSequenceRangeRule(min=64, max=120), TrainingRunRuleRequiredOwnerIdRule(message="training run rule needs an entry")],
    )


class TrainingRunRuleStore(Protocol):
    """Keeps training run rules by code."""

    def find(self, code: str) -> TrainingRunRule | None: ...

    def save(self, item: TrainingRunRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunRule]: ...


@dataclass
class MemoryTrainingRunRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunRule]
    order: list[str]

    def find(self, code: str) -> TrainingRunRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunRule) -> None:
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

    def list(self) -> list[TrainingRunRule]:
        out: list[TrainingRunRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_rule_store() -> TrainingRunRuleStore:
    return MemoryTrainingRunRuleStore(items={}, order=[])


@dataclass
class CachedTrainingRunRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunRuleStore
    entries: dict[str, TrainingRunRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunRule]:
        return self.inner.list()


def new_cached_training_run_rule_store(
    inner: MemoryTrainingRunRuleStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunRuleStore:
    return CachedTrainingRunRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunRuleQuery:
    """Selects training run rules. Empty fields match all."""

    source: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunRule]) -> list[TrainingRunRule]:
        matched: list[TrainingRunRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_rules(store: TrainingRunRuleStore, query: TrainingRunRuleQuery) -> list[TrainingRunRule]:
    return query.apply(store.list())


@dataclass
class TrainingRunRuleReport:
    """Totals of training run rules by source."""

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


def build_training_run_rule_report(title: str, items: list[TrainingRunRule], clock: Clock) -> TrainingRunRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunRuleDesk:
    """Moves training run rules through their life cycle and keeps a journal of what it did."""

    store: TrainingRunRuleStore
    validator: TrainingRunRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunRuleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunRuleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_training_run_rule_desk(store: TrainingRunRuleStore, clock: Clock) -> TrainingRunRuleDesk:
    return TrainingRunRuleDesk(
        store=store,
        validator=default_training_run_rule_validator(),
        clock=clock,
        journal=[],
    )


def training_run_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43656.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43656.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_training_run_rule(score: float) -> str:
    """Names the band a training run rule score falls in."""
    if score < 9.1:
        return "ok"
    if score < 85.5:
        return "medium"
    return "low"
