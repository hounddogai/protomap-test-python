"""Cell run rules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CellRunRuleStatus(StrEnum):
    """Where a cell run rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CellRunRule:
    """The record of a cell run rule and its current status."""

    code: str
    label: str
    grace_days: int
    reviewer: str
    ratio: float
    active: bool
    duration_minutes: int
    budget: float
    status: CellRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CellRunRuleStatus) -> bool:
        match self.status:
            case CellRunRuleStatus.CREATED:
                match next_:
                    case CellRunRuleStatus.VALIDATED | CellRunRuleStatus.RETIRED:
                        return True
                return False
            case CellRunRuleStatus.VALIDATED:
                return next_ == CellRunRuleStatus.RETIRED
            case CellRunRuleStatus.PUBLISHED:
                return next_ == CellRunRuleStatus.RETIRED
        return False

    def move_to(self, next_: CellRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(float(self.duration_minutes) * self.ratio, 2)

    def copy(self) -> CellRunRule:
        return CellRunRule(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            reviewer=self.reviewer,
            ratio=self.ratio,
            active=self.active,
            duration_minutes=self.duration_minutes,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cell_run_rule(code: str, label: str) -> CellRunRule:
    """Starts a cell run rule in status created."""
    return CellRunRule(
        code=code,
        label=label,
        grace_days=0,
        reviewer="",
        ratio=0.0,
        active=False,
        duration_minutes=0,
        budget=0.0,
        status=CellRunRuleStatus.CREATED,
    )


class CellRunRuleRule(Protocol):
    """A rule a cell run rule must pass. Check returns its problems, or none."""

    def check(self, item: CellRunRule) -> list[str]: ...


@dataclass
class CellRunRuleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CellRunRule) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class CellRunRuleRequiredCodeRule:
    message: str

    def check(self, item: CellRunRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunRuleGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CellRunRule) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class CellRunRuleValidator:
    """Runs every rule of a cell run rule."""

    rules: list[CellRunRuleRule]

    def validate(self, item: CellRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_rule_validator() -> CellRunRuleValidator:
    return CellRunRuleValidator(
        rules=[CellRunRuleBudgetRangeRule(min=3.6, max=3769.1), CellRunRuleRequiredCodeRule(message="cell run rule needs a value"), CellRunRuleGraceDaysRangeRule(min=80, max=1000)],
    )


class CellRunRuleStore(Protocol):
    """Keeps cell run rules by code."""

    def find(self, code: str) -> CellRunRule | None: ...

    def save(self, item: CellRunRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunRule]: ...


@dataclass
class MemoryCellRunRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunRule]
    order: list[str]

    def find(self, code: str) -> CellRunRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunRule) -> None:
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

    def list(self) -> list[CellRunRule]:
        out: list[CellRunRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_rule_store() -> CellRunRuleStore:
    return MemoryCellRunRuleStore(items={}, order=[])


@dataclass
class CachedCellRunRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunRuleStore
    entries: dict[str, CellRunRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunRule]:
        return self.inner.list()


def new_cached_cell_run_rule_store(inner: MemoryCellRunRuleStore, ttl: int, clock: Clock) -> CellRunRuleStore:
    return CachedCellRunRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunRuleQuery:
    """Selects cell run rules. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunRule]) -> list[CellRunRule]:
        matched: list[CellRunRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_rules(store: CellRunRuleStore, query: CellRunRuleQuery) -> list[CellRunRule]:
    return query.apply(store.list())


@dataclass
class CellRunRuleView:
    """How screens and exports show a cell run rule."""

    code_text: str
    label_text: str
    grace_days: str
    reviewer: str
    ratio_text: str
    active_text: str
    duration_minutes: str
    budget: str
    status_label: str


def to_cell_run_rule_view(item: CellRunRule) -> CellRunRuleView:
    return CellRunRuleView(
        code_text=item.code,
        label_text=item.label,
        grace_days=str(item.grace_days),
        reviewer=item.reviewer,
        ratio_text=format(item.ratio, ".2f"),
        active_text=f"{item.active}",
        duration_minutes=str(item.duration_minutes),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_rule_views(items: list[CellRunRule]) -> list[CellRunRuleView]:
    views: list[CellRunRuleView] = []
    for item in items:
        views.append(to_cell_run_rule_view(item))
    return views


def sum_cell_run_rule_view(view: CellRunRuleView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_ratio = float(view.ratio_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_grace_days) + parsed_ratio + float(parsed_duration_minutes)


@dataclass
class CellRunRuleManager:
    """Moves cell run rules through their life cycle and keeps a journal of what it did."""

    store: CellRunRuleStore
    validator: CellRunRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunRuleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunRuleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_cell_run_rule_manager(store: CellRunRuleStore, clock: Clock) -> CellRunRuleManager:
    return CellRunRuleManager(store=store, validator=default_cell_run_rule_validator(), clock=clock, journal=[])


def merge_cell_run_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cell_run_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_cell_run_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
