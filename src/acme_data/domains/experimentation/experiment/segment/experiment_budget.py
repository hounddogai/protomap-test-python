"""Experiment budgets: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ExperimentBudgetStatus(StrEnum):
    """Where a experiment budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExperimentBudget:
    """A experiment budget as the experiment team keeps it."""

    code: str
    label: str
    locale: str
    version: int
    owner_id: str
    status: ExperimentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExperimentBudgetStatus) -> bool:
        match self.status:
            case ExperimentBudgetStatus.NEW:
                match next_:
                    case ExperimentBudgetStatus.RUNNING:
                        return True
                return False
            case ExperimentBudgetStatus.QUEUED:
                return next_ == ExperimentBudgetStatus.DONE
            case ExperimentBudgetStatus.RUNNING:
                return next_ == ExperimentBudgetStatus.DONE or next_ == ExperimentBudgetStatus.FAILED
            case ExperimentBudgetStatus.DONE:
                match next_:
                    case ExperimentBudgetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> ExperimentBudget:
        return ExperimentBudget(
            code=self.code,
            label=self.label,
            locale=self.locale,
            version=self.version,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_experiment_budget(code: str, label: str) -> ExperimentBudget:
    """Starts a experiment budget in status new."""
    return ExperimentBudget(
        code=code,
        label=label,
        locale="",
        version=0,
        owner_id="",
        status=ExperimentBudgetStatus.NEW,
    )


class ExperimentBudgetRule(Protocol):
    """A rule a experiment budget must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentBudget) -> list[str]: ...


@dataclass
class ExperimentBudgetRequiredLabelRule:
    message: str

    def check(self, item: ExperimentBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentBudgetRequiredLocaleRule:
    message: str

    def check(self, item: ExperimentBudget) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentBudgetCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentBudgetVersionRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentBudget) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ExperimentBudgetLabelLengthRule:
    max_length: int

    def check(self, item: ExperimentBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentBudgetRequiredOwnerIdRule:
    message: str

    def check(self, item: ExperimentBudget) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentBudgetValidator:
    """Runs every rule of a experiment budget."""

    rules: list[ExperimentBudgetRule]

    def validate(self, item: ExperimentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_budget_validator() -> ExperimentBudgetValidator:
    return ExperimentBudgetValidator(
        rules=[ExperimentBudgetRequiredLabelRule(message="experiment budget needs a value"), ExperimentBudgetRequiredLocaleRule(message="experiment budget needs this field"), ExperimentBudgetCodeLengthRule(max_length=32), ExperimentBudgetVersionRangeRule(min=64, max=3600), ExperimentBudgetLabelLengthRule(max_length=120), ExperimentBudgetRequiredOwnerIdRule(message="experiment budget needs this field")],
    )


class ExperimentBudgetStore(Protocol):
    """Keeps experiment budgets by code."""

    def find(self, code: str) -> ExperimentBudget | None: ...

    def save(self, item: ExperimentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentBudget]: ...


@dataclass
class MemoryExperimentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentBudget]
    order: list[str]

    def find(self, code: str) -> ExperimentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentBudget) -> None:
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

    def list(self) -> list[ExperimentBudget]:
        out: list[ExperimentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_budget_store() -> ExperimentBudgetStore:
    return MemoryExperimentBudgetStore(items={}, order=[])


@dataclass
class CachedExperimentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentBudgetStore
    entries: dict[str, ExperimentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentBudget]:
        return self.inner.list()


def new_cached_experiment_budget_store(
    inner: MemoryExperimentBudgetStore,
    ttl: int,
    clock: Clock,
) -> ExperimentBudgetStore:
    return CachedExperimentBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentBudgetQuery:
    """Selects experiment budgets. Empty fields match all."""

    locale: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentBudget]) -> list[ExperimentBudget]:
        matched: list[ExperimentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_budgets(store: ExperimentBudgetStore, query: ExperimentBudgetQuery) -> list[ExperimentBudget]:
    return query.apply(store.list())


@dataclass
class ExperimentBudgetCoordinator:
    """Moves experiment budgets through their life cycle and keeps a journal of what it did."""

    store: ExperimentBudgetStore
    validator: ExperimentBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentBudgetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentBudgetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_experiment_budget_coordinator(store: ExperimentBudgetStore, clock: Clock) -> ExperimentBudgetCoordinator:
    return ExperimentBudgetCoordinator(
        store=store,
        validator=default_experiment_budget_validator(),
        clock=clock,
        journal=[],
    )


def experiment_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def experiment_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def experiment_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90315.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90315.0:
            break
        spent += amount
        accepted += 1
    return accepted
