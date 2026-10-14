"""Default query cost drafts: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class DefaultQueryCostDraftStatus(StrEnum):
    """Where a default query cost draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultQueryCostDraft:
    """A default query cost draft as the query cost team keeps it."""

    code: str
    label: str
    category: str
    unit: str
    attempts: int
    threshold: float
    status: DefaultQueryCostDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryCostDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryCostDraftStatus) -> bool:
        match self.status:
            case DefaultQueryCostDraftStatus.OPEN:
                return next_ == DefaultQueryCostDraftStatus.IN_REVIEW or next_ == DefaultQueryCostDraftStatus.ARCHIVED
            case DefaultQueryCostDraftStatus.IN_REVIEW:
                match next_:
                    case DefaultQueryCostDraftStatus.RESOLVED | DefaultQueryCostDraftStatus.REOPENED:
                        return True
                return False
            case DefaultQueryCostDraftStatus.RESOLVED:
                return next_ == DefaultQueryCostDraftStatus.ARCHIVED
            case DefaultQueryCostDraftStatus.REOPENED:
                return next_ == DefaultQueryCostDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultQueryCostDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query cost draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default query cost draft'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.attempts) + self.threshold, 2)

    def copy(self) -> DefaultQueryCostDraft:
        return DefaultQueryCostDraft(
            code=self.code,
            label=self.label,
            category=self.category,
            unit=self.unit,
            attempts=self.attempts,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_query_cost_draft(code: str, label: str) -> DefaultQueryCostDraft:
    """Starts a default query cost draft in status open."""
    return DefaultQueryCostDraft(
        code=code,
        label=label,
        category="",
        unit="",
        attempts=0,
        threshold=0.0,
        status=DefaultQueryCostDraftStatus.OPEN,
    )


class DefaultQueryCostDraftRule(Protocol):
    """A rule a default query cost draft must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQueryCostDraft) -> list[str]: ...


@dataclass
class DefaultQueryCostDraftCodePrefixRule:
    prefix: str

    def check(self, item: DefaultQueryCostDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultQueryCostDraftRequiredUnitRule:
    message: str

    def check(self, item: DefaultQueryCostDraft) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryCostDraftUnitLengthRule:
    max_length: int

    def check(self, item: DefaultQueryCostDraft) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryCostDraftValidator:
    """Runs every rule of a default query cost draft."""

    rules: list[DefaultQueryCostDraftRule]

    def validate(self, item: DefaultQueryCostDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultQueryCostDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQueryCostDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_query_cost_draft_validator() -> DefaultQueryCostDraftValidator:
    return DefaultQueryCostDraftValidator(
        rules=[DefaultQueryCostDraftCodePrefixRule(prefix="ACM"), DefaultQueryCostDraftRequiredUnitRule(message="default query cost draft needs this field"), DefaultQueryCostDraftUnitLengthRule(max_length=1000)],
    )


class DefaultQueryCostDraftStore(Protocol):
    """Keeps default query cost drafts by code."""

    def find(self, code: str) -> DefaultQueryCostDraft | None: ...

    def save(self, item: DefaultQueryCostDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQueryCostDraft]: ...


@dataclass
class MemoryDefaultQueryCostDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQueryCostDraft]
    order: list[str]

    def find(self, code: str) -> DefaultQueryCostDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQueryCostDraft) -> None:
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

    def list(self) -> list[DefaultQueryCostDraft]:
        out: list[DefaultQueryCostDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_query_cost_draft_store() -> DefaultQueryCostDraftStore:
    return MemoryDefaultQueryCostDraftStore(items={}, order=[])


@dataclass
class CachedDefaultQueryCostDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQueryCostDraftStore
    entries: dict[str, DefaultQueryCostDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQueryCostDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQueryCostDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQueryCostDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQueryCostDraft]:
        return self.inner.list()


def new_cached_default_query_cost_draft_store(
    inner: MemoryDefaultQueryCostDraftStore,
    ttl: int,
    clock: Clock,
) -> DefaultQueryCostDraftStore:
    return CachedDefaultQueryCostDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQueryCostDraftQuery:
    """Selects default query cost drafts. Empty fields match all."""

    category: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQueryCostDraft) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQueryCostDraft]) -> list[DefaultQueryCostDraft]:
        matched: list[DefaultQueryCostDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_query_cost_drafts(
    store: DefaultQueryCostDraftStore,
    query: DefaultQueryCostDraftQuery,
) -> list[DefaultQueryCostDraft]:
    return query.apply(store.list())


class DefaultQueryCostDraftStep(Protocol):
    """One step of the default query cost draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQueryCostDraft, value: float) -> float: ...


@dataclass
class DefaultQueryCostDraftAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: DefaultQueryCostDraft, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class TieredDefaultQueryCostDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultQueryCostDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryDefaultQueryCostDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: DefaultQueryCostDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultQueryCostDraftEngine:
    """Runs the default query cost draft steps in order and keeps a trace of each."""

    steps: list[DefaultQueryCostDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultQueryCostDraft) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultQueryCostDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_query_cost_draft_engine() -> DefaultQueryCostDraftEngine:
    return DefaultQueryCostDraftEngine(
        steps=[DefaultQueryCostDraftAttemptsOffsetAdjuster(weight=1.67), TieredDefaultQueryCostDraftAdjuster(bounds=[1301.0, 4956.0], rates=[1.12, 1.03]), CategoryDefaultQueryCostDraftAdjuster(factors={"central": 1.38})],
        trace=[],
        floor=3.1,
        ceiling=37421.2,
    )


@dataclass
class DefaultQueryCostDraftView:
    """How screens and exports show a default query cost draft."""

    code: str
    label: str
    category_text: str
    unit_text: str
    attempts: str
    threshold: str
    status_label: str


def to_default_query_cost_draft_view(item: DefaultQueryCostDraft) -> DefaultQueryCostDraftView:
    return DefaultQueryCostDraftView(
        code=truncate(item.code, 80),
        label=item.label,
        category_text=truncate(item.category, 120),
        unit_text=item.unit,
        attempts=str(item.attempts),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_query_cost_draft_views(items: list[DefaultQueryCostDraft]) -> list[DefaultQueryCostDraftView]:
    views: list[DefaultQueryCostDraftView] = []
    for item in items:
        views.append(to_default_query_cost_draft_view(item))
    return views


def sum_default_query_cost_draft_view(view: DefaultQueryCostDraftView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_threshold = float(view.threshold)
    return float(parsed_attempts) + parsed_threshold


@dataclass
class DefaultQueryCostDraftManager:
    """Moves default query cost drafts through their life cycle and keeps a journal of what it did."""

    store: DefaultQueryCostDraftStore
    validator: DefaultQueryCostDraftValidator
    clock: Clock
    journal: list[str]
    engine: DefaultQueryCostDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultQueryCostDraftStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultQueryCostDraftStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost draft {code} not found")
        result = self.engine.run(item)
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


def new_default_query_cost_draft_manager(
    store: DefaultQueryCostDraftStore,
    clock: Clock,
) -> DefaultQueryCostDraftManager:
    return DefaultQueryCostDraftManager(
        store=store,
        validator=default_default_query_cost_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_default_query_cost_draft_engine(),
    )


def default_query_cost_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51576.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51576.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_query_cost_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_default_query_cost_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
