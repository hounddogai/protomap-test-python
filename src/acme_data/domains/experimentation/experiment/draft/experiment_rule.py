"""Experiment rules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ExperimentRuleStatus(StrEnum):
    """Where a experiment rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExperimentRule:
    """A experiment rule as the experiment team keeps it."""

    code: str
    label: str
    reviewer: str
    name: str
    duration_minutes: int
    watermark: int
    limit: int
    status: ExperimentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentRuleStatus) -> bool:
        match self.status:
            case ExperimentRuleStatus.REQUESTED:
                return next_ == ExperimentRuleStatus.REVOKED
            case ExperimentRuleStatus.GRANTED:
                return next_ == ExperimentRuleStatus.REVOKED or next_ == ExperimentRuleStatus.EXPIRED
            case ExperimentRuleStatus.REVOKED:
                match next_:
                    case ExperimentRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'experiment rule'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.watermark) - float(self.duration_minutes), 2)

    def copy(self) -> ExperimentRule:
        return ExperimentRule(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            name=self.name,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_experiment_rule(code: str, label: str) -> ExperimentRule:
    """Starts a experiment rule in status requested."""
    return ExperimentRule(
        code=code,
        label=label,
        reviewer="",
        name="",
        duration_minutes=0,
        watermark=0,
        limit=0,
        status=ExperimentRuleStatus.REQUESTED,
    )


class ExperimentRuleRule(Protocol):
    """A rule a experiment rule must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentRule) -> list[str]: ...


@dataclass
class ExperimentRuleLabelLengthRule:
    max_length: int

    def check(self, item: ExperimentRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentRuleLimitRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentRule) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentRuleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentRule) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentRuleCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentRuleValidator:
    """Runs every rule of a experiment rule."""

    rules: list[ExperimentRuleRule]

    def validate(self, item: ExperimentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_rule_validator() -> ExperimentRuleValidator:
    return ExperimentRuleValidator(
        rules=[ExperimentRuleLabelLengthRule(max_length=16), ExperimentRuleLimitRangeRule(min=1000, max=1000), ExperimentRuleWatermarkRangeRule(min=64, max=255), ExperimentRuleCodePrefixRule(prefix="Q")],
    )


class ExperimentRuleStore(Protocol):
    """Keeps experiment rules by code."""

    def find(self, code: str) -> ExperimentRule | None: ...

    def save(self, item: ExperimentRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentRule]: ...


@dataclass
class MemoryExperimentRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentRule]
    order: list[str]

    def find(self, code: str) -> ExperimentRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentRule) -> None:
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

    def list(self) -> list[ExperimentRule]:
        out: list[ExperimentRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_rule_store() -> ExperimentRuleStore:
    return MemoryExperimentRuleStore(items={}, order=[])


@dataclass
class CachedExperimentRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentRuleStore
    entries: dict[str, ExperimentRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentRule]:
        return self.inner.list()


def new_cached_experiment_rule_store(
    inner: MemoryExperimentRuleStore,
    ttl: int,
    clock: Clock,
) -> ExperimentRuleStore:
    return CachedExperimentRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentRuleQuery:
    """Selects experiment rules. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentRule]) -> list[ExperimentRule]:
        matched: list[ExperimentRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_rules(store: ExperimentRuleStore, query: ExperimentRuleQuery) -> list[ExperimentRule]:
    return query.apply(store.list())


@dataclass
class ExperimentRuleView:
    """How screens and exports show a experiment rule."""

    code: str
    label: str
    reviewer: str
    name: str
    duration_minutes: str
    watermark: str
    limit: str
    status_label: str


def to_experiment_rule_view(item: ExperimentRule) -> ExperimentRuleView:
    return ExperimentRuleView(
        code=item.code,
        label=item.label,
        reviewer=item.reviewer,
        name=item.name,
        duration_minutes=str(item.duration_minutes),
        watermark=str(item.watermark),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_rule_views(items: list[ExperimentRule]) -> list[ExperimentRuleView]:
    views: list[ExperimentRuleView] = []
    for item in items:
        views.append(to_experiment_rule_view(item))
    return views


def sum_experiment_rule_view(view: ExperimentRuleView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_watermark = int(view.watermark)
    parsed_limit = int(view.limit)
    return float(parsed_duration_minutes) + float(parsed_watermark) + float(parsed_limit)


@dataclass
class ExperimentRuleWorkflow:
    """Moves experiment rules through their life cycle and keeps a journal of what it did."""

    store: ExperimentRuleStore
    validator: ExperimentRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentRuleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentRuleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_experiment_rule_workflow(store: ExperimentRuleStore, clock: Clock) -> ExperimentRuleWorkflow:
    return ExperimentRuleWorkflow(
        store=store,
        validator=default_experiment_rule_validator(),
        clock=clock,
        journal=[],
    )


def experiment_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def experiment_rule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_experiment_rule_code(code: str) -> str:
    """Puts a experiment rule code in its canonical ER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ER-"):
        return clean
    return f"ER-{clean.replace(' ', '-')}"


def experiment_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52634.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52634.0:
            break
        spent += amount
        accepted += 1
    return accepted
