"""Primary rule set batches: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryRuleSetBatchStatus(StrEnum):
    """Where a primary rule set batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryRuleSetBatch:
    """A primary rule set batch as the rule set team keeps it."""

    code: str
    name: str
    budget: float
    source: str
    retries: int
    amount: float
    threshold: float
    locale: str
    phone: str
    status: PrimaryRuleSetBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRuleSetBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRuleSetBatchStatus) -> bool:
        match self.status:
            case PrimaryRuleSetBatchStatus.OPEN:
                match next_:
                    case PrimaryRuleSetBatchStatus.ARCHIVED:
                        return True
                return False
            case PrimaryRuleSetBatchStatus.IN_REVIEW:
                match next_:
                    case PrimaryRuleSetBatchStatus.RESOLVED:
                        return True
                return False
            case PrimaryRuleSetBatchStatus.RESOLVED:
                return next_ == PrimaryRuleSetBatchStatus.REOPENED
            case PrimaryRuleSetBatchStatus.REOPENED:
                return next_ == PrimaryRuleSetBatchStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryRuleSetBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rule set batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_exposure(self) -> float:
        return round(self.amount - float(self.retries), 2)

    def copy(self) -> PrimaryRuleSetBatch:
        return PrimaryRuleSetBatch(
            code=self.code,
            name=self.name,
            budget=self.budget,
            source=self.source,
            retries=self.retries,
            amount=self.amount,
            threshold=self.threshold,
            locale=self.locale,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_rule_set_batch(code: str, name: str) -> PrimaryRuleSetBatch:
    """Starts a primary rule set batch in status open."""
    return PrimaryRuleSetBatch(
        code=code,
        name=name,
        budget=0.0,
        source="",
        retries=0,
        amount=0.0,
        threshold=0.0,
        locale="",
        phone="",
        status=PrimaryRuleSetBatchStatus.OPEN,
    )


class PrimaryRuleSetBatchRule(Protocol):
    """A rule a primary rule set batch must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRuleSetBatch) -> list[str]: ...


@dataclass
class PrimaryRuleSetBatchNameLengthRule:
    max_length: int

    def check(self, item: PrimaryRuleSetBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRuleSetBatchRequiredSourceRule:
    message: str

    def check(self, item: PrimaryRuleSetBatch) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRuleSetBatchAmountRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryRuleSetBatch) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRuleSetBatchThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryRuleSetBatch) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class PrimaryRuleSetBatchValidator:
    """Runs every rule of a primary rule set batch."""

    rules: list[PrimaryRuleSetBatchRule]

    def validate(self, item: PrimaryRuleSetBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryRuleSetBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRuleSetBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_rule_set_batch_validator() -> PrimaryRuleSetBatchValidator:
    return PrimaryRuleSetBatchValidator(
        rules=[PrimaryRuleSetBatchNameLengthRule(max_length=64), PrimaryRuleSetBatchRequiredSourceRule(message="primary rule set batch needs an entry"), PrimaryRuleSetBatchAmountRangeRule(min=4.8, max=4043.5), PrimaryRuleSetBatchThresholdRangeRule(min=2.8, max=4580.7)],
    )


class PrimaryRuleSetBatchStore(Protocol):
    """Keeps primary rule set batches by code."""

    def find(self, code: str) -> PrimaryRuleSetBatch | None: ...

    def save(self, item: PrimaryRuleSetBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRuleSetBatch]: ...


@dataclass
class MemoryPrimaryRuleSetBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRuleSetBatch]
    order: list[str]

    def find(self, code: str) -> PrimaryRuleSetBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRuleSetBatch) -> None:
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

    def list(self) -> list[PrimaryRuleSetBatch]:
        out: list[PrimaryRuleSetBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_rule_set_batch_store() -> PrimaryRuleSetBatchStore:
    return MemoryPrimaryRuleSetBatchStore(items={}, order=[])


@dataclass
class CachedPrimaryRuleSetBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRuleSetBatchStore
    entries: dict[str, PrimaryRuleSetBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRuleSetBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRuleSetBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRuleSetBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRuleSetBatch]:
        return self.inner.list()


def new_cached_primary_rule_set_batch_store(
    inner: MemoryPrimaryRuleSetBatchStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRuleSetBatchStore:
    return CachedPrimaryRuleSetBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRuleSetBatchQuery:
    """Selects primary rule set batches. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRuleSetBatch) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRuleSetBatch]) -> list[PrimaryRuleSetBatch]:
        matched: list[PrimaryRuleSetBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_rule_set_batches(
    store: PrimaryRuleSetBatchStore,
    query: PrimaryRuleSetBatchQuery,
) -> list[PrimaryRuleSetBatch]:
    return query.apply(store.list())


@dataclass
class PrimaryRuleSetBatchView:
    """How screens and exports show a primary rule set batch."""

    code_text: str
    name_text: str
    budget: str
    source: str
    retries: str
    amount_text: str
    threshold: str
    locale: str
    phone_text: str
    status_label: str


def to_primary_rule_set_batch_view(item: PrimaryRuleSetBatch) -> PrimaryRuleSetBatchView:
    return PrimaryRuleSetBatchView(
        code_text=item.code,
        name_text=item.name,
        budget=format(item.budget, ".2f"),
        source=truncate(item.source, 120),
        retries=str(item.retries),
        amount_text=format(item.amount, ".2f"),
        threshold=format(item.threshold, ".2f"),
        locale=truncate(item.locale, 40),
        phone_text=truncate(item.phone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_primary_rule_set_batch_views(items: list[PrimaryRuleSetBatch]) -> list[PrimaryRuleSetBatchView]:
    views: list[PrimaryRuleSetBatchView] = []
    for item in items:
        views.append(to_primary_rule_set_batch_view(item))
    return views


def sum_primary_rule_set_batch_view(view: PrimaryRuleSetBatchView) -> float:
    parsed_budget = float(view.budget)
    parsed_retries = int(view.retries)
    parsed_amount = float(view.amount_text)
    return parsed_budget + float(parsed_retries) + parsed_amount


@dataclass
class PrimaryRuleSetBatchCoordinator:
    """Moves primary rule set batches through their life cycle and keeps a journal of what it did."""

    store: PrimaryRuleSetBatchStore
    validator: PrimaryRuleSetBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rule set batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryRuleSetBatchStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rule set batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryRuleSetBatchStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_primary_rule_set_batch_coordinator(
    store: PrimaryRuleSetBatchStore,
    clock: Clock,
) -> PrimaryRuleSetBatchCoordinator:
    return PrimaryRuleSetBatchCoordinator(
        store=store,
        validator=default_primary_rule_set_batch_validator(),
        clock=clock,
        journal=[],
    )


def primary_rule_set_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_primary_rule_set_batch(score: float) -> str:
    """Names the band a primary rule set batch score falls in."""
    if score < 51.9:
        return "medium"
    if score < 53.0:
        return "watch"
    if score < 53.7:
        return "elevated"
    if score < 70.2:
        return "ok"
    return "high"
