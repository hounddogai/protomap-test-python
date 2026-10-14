"""Backfill rules: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BackfillRuleStatus(StrEnum):
    """Where a backfill rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BackfillRule:
    """A backfill rule. Its code is unique within a tenant."""

    code: str
    title: str
    priority: int
    grace_days: int
    sample_rate: float
    attempts: int
    floor_value: float
    dataset_id: str
    status: BackfillRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BackfillRuleStatus) -> bool:
        match self.status:
            case BackfillRuleStatus.OPEN:
                return next_ == BackfillRuleStatus.REOPENED or next_ == BackfillRuleStatus.ARCHIVED
            case BackfillRuleStatus.IN_REVIEW:
                match next_:
                    case BackfillRuleStatus.ARCHIVED:
                        return True
                return False
            case BackfillRuleStatus.RESOLVED:
                return next_ == BackfillRuleStatus.REOPENED or next_ == BackfillRuleStatus.ARCHIVED
            case BackfillRuleStatus.REOPENED:
                match next_:
                    case BackfillRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(self.sample_rate - float(self.attempts), 2)

    def copy(self) -> BackfillRule:
        return BackfillRule(
            code=self.code,
            title=self.title,
            priority=self.priority,
            grace_days=self.grace_days,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            floor_value=self.floor_value,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_backfill_rule(code: str, title: str) -> BackfillRule:
    """Starts a backfill rule in status open."""
    return BackfillRule(
        code=code,
        title=title,
        priority=0,
        grace_days=0,
        sample_rate=0.0,
        attempts=0,
        floor_value=0.0,
        dataset_id="",
        status=BackfillRuleStatus.OPEN,
    )


class BackfillRuleRule(Protocol):
    """A rule a backfill rule must pass. Check returns its problems, or none."""

    def check(self, item: BackfillRule) -> list[str]: ...


@dataclass
class BackfillRuleRequiredTitleRule:
    message: str

    def check(self, item: BackfillRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillRuleTitleLengthRule:
    max_length: int

    def check(self, item: BackfillRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillRuleDatasetIdLengthRule:
    max_length: int

    def check(self, item: BackfillRule) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillRuleValidator:
    """Runs every rule of a backfill rule."""

    rules: list[BackfillRuleRule]

    def validate(self, item: BackfillRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_rule_validator() -> BackfillRuleValidator:
    return BackfillRuleValidator(
        rules=[BackfillRuleRequiredTitleRule(message="backfill rule needs a value"), BackfillRuleTitleLengthRule(max_length=80), BackfillRuleDatasetIdLengthRule(max_length=86400)],
    )


class BackfillRuleStore(Protocol):
    """Keeps backfill rules by code."""

    def find(self, code: str) -> BackfillRule | None: ...

    def save(self, item: BackfillRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillRule]: ...


@dataclass
class MemoryBackfillRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillRule]
    order: list[str]

    def find(self, code: str) -> BackfillRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillRule) -> None:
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

    def list(self) -> list[BackfillRule]:
        out: list[BackfillRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_rule_store() -> BackfillRuleStore:
    return MemoryBackfillRuleStore(items={}, order=[])


@dataclass
class CachedBackfillRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillRuleStore
    entries: dict[str, BackfillRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillRule]:
        return self.inner.list()


def new_cached_backfill_rule_store(inner: MemoryBackfillRuleStore, ttl: int, clock: Clock) -> BackfillRuleStore:
    return CachedBackfillRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillRuleQuery:
    """Selects backfill rules. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillRule]) -> list[BackfillRule]:
        matched: list[BackfillRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_rules(store: BackfillRuleStore, query: BackfillRuleQuery) -> list[BackfillRule]:
    return query.apply(store.list())


class BackfillRuleStep(Protocol):
    """One step of the backfill rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillRule, value: float) -> float: ...


@dataclass
class TitleBackfillRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BackfillRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBackfillRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBackfillRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBackfillRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBackfillRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBackfillRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BackfillRuleEngine:
    """Runs the backfill rule steps in order and keeps a trace of each."""

    steps: list[BackfillRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BackfillRule) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[BackfillRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_backfill_rule_engine(flags: Registry) -> BackfillRuleEngine:
    return BackfillRuleEngine(
        steps=[TitleBackfillRuleAdjuster(factors={"west": 0.78}), CapBackfillRuleAdjuster(cap=9293.0), FlaggedBackfillRuleAdjuster(flags=flags, flag="backfill-rule-capped", percent=7.4), MinimumBackfillRuleAdjuster(minimum=17.4), PercentBackfillRuleAdjuster(percent=17.5), RoundingBackfillRuleAdjuster(step=0.5)],
        trace=[],
        floor=4.6,
        ceiling=83132.9,
    )


@dataclass
class BackfillRuleView:
    """How screens and exports show a backfill rule."""

    code_text: str
    title: str
    priority: str
    grace_days: str
    sample_rate: str
    attempts: str
    floor_value: str
    dataset_id_text: str
    status_label: str


def to_backfill_rule_view(item: BackfillRule) -> BackfillRuleView:
    return BackfillRuleView(
        code_text=item.code,
        title=item.title,
        priority=str(item.priority),
        grace_days=str(item.grace_days),
        sample_rate=format(item.sample_rate, ".2f"),
        attempts=str(item.attempts),
        floor_value=format(item.floor_value, ".2f"),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_backfill_rule_views(items: list[BackfillRule]) -> list[BackfillRuleView]:
    views: list[BackfillRuleView] = []
    for item in items:
        views.append(to_backfill_rule_view(item))
    return views


def sum_backfill_rule_view(view: BackfillRuleView) -> float:
    parsed_priority = int(view.priority)
    parsed_grace_days = int(view.grace_days)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_priority) + float(parsed_grace_days) + parsed_sample_rate


@dataclass
class BackfillRuleManager:
    """Moves backfill rules through their life cycle and keeps a journal of what it did."""

    store: BackfillRuleStore
    validator: BackfillRuleValidator
    clock: Clock
    journal: list[str]
    engine: BackfillRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill rule {code} not found")
        result = self.engine.price(item)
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


def new_backfill_rule_manager(store: BackfillRuleStore, clock: Clock, flags: Registry) -> BackfillRuleManager:
    return BackfillRuleManager(
        store=store,
        validator=default_backfill_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_rule_engine(flags),
    )


def backfill_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def backfill_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87300.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87300.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_backfill_rule_code(code: str) -> str:
    """Puts a backfill rule code in its canonical BR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BR-"):
        return clean
    return f"BR-{clean.replace(' ', '-')}"
