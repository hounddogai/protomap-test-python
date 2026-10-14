"""Classification cycles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ClassificationCycleStatus(StrEnum):
    """Where a classification cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ClassificationCycle:
    """A classification cycle. Its code is unique within a tenant."""

    code: str
    title: str
    country: str
    model_id: str
    visible: bool
    amount: float
    timezone: str
    score: float
    status: ClassificationCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ClassificationCycleStatus) -> bool:
        match self.status:
            case ClassificationCycleStatus.PROPOSED:
                return next_ == ClassificationCycleStatus.WITHDRAWN
            case ClassificationCycleStatus.APPROVED:
                return next_ == ClassificationCycleStatus.REJECTED
            case ClassificationCycleStatus.REJECTED:
                return next_ == ClassificationCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ClassificationCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'classification cycle'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.score * self.amount, 2)

    def copy(self) -> ClassificationCycle:
        return ClassificationCycle(
            code=self.code,
            title=self.title,
            country=self.country,
            model_id=self.model_id,
            visible=self.visible,
            amount=self.amount,
            timezone=self.timezone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_classification_cycle(code: str, title: str) -> ClassificationCycle:
    """Starts a classification cycle in status proposed."""
    return ClassificationCycle(
        code=code,
        title=title,
        country="",
        model_id="",
        visible=False,
        amount=0.0,
        timezone="",
        score=0.0,
        status=ClassificationCycleStatus.PROPOSED,
    )


class ClassificationCycleRule(Protocol):
    """A rule a classification cycle must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationCycle) -> list[str]: ...


@dataclass
class ClassificationCycleCountryLengthRule:
    max_length: int

    def check(self, item: ClassificationCycle) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationCycleRequiredTitleRule:
    message: str

    def check(self, item: ClassificationCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationCycleVisibleGuardRule:
    limit: float

    def check(self, item: ClassificationCycle) -> list[str]:
        if item.visible and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while visible"]
        return []


@dataclass
class ClassificationCycleRequiredModelIdRule:
    message: str

    def check(self, item: ClassificationCycle) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationCycleValidator:
    """Runs every rule of a classification cycle."""

    rules: list[ClassificationCycleRule]

    def validate(self, item: ClassificationCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_cycle_validator() -> ClassificationCycleValidator:
    return ClassificationCycleValidator(
        rules=[ClassificationCycleCountryLengthRule(max_length=86400), ClassificationCycleRequiredTitleRule(message="classification cycle needs an entry"), ClassificationCycleVisibleGuardRule(limit=5.0), ClassificationCycleRequiredModelIdRule(message="classification cycle needs an entry")],
    )


class ClassificationCycleStore(Protocol):
    """Keeps classification cycles by code."""

    def find(self, code: str) -> ClassificationCycle | None: ...

    def save(self, item: ClassificationCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationCycle]: ...


@dataclass
class MemoryClassificationCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationCycle]
    order: list[str]

    def find(self, code: str) -> ClassificationCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationCycle) -> None:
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

    def list(self) -> list[ClassificationCycle]:
        out: list[ClassificationCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_cycle_store() -> ClassificationCycleStore:
    return MemoryClassificationCycleStore(items={}, order=[])


@dataclass
class CachedClassificationCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationCycleStore
    entries: dict[str, ClassificationCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationCycle]:
        return self.inner.list()


def new_cached_classification_cycle_store(
    inner: MemoryClassificationCycleStore,
    ttl: int,
    clock: Clock,
) -> ClassificationCycleStore:
    return CachedClassificationCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationCycleQuery:
    """Selects classification cycles. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationCycle) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationCycle]) -> list[ClassificationCycle]:
        matched: list[ClassificationCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_cycles(
    store: ClassificationCycleStore,
    query: ClassificationCycleQuery,
) -> list[ClassificationCycle]:
    return query.apply(store.list())


@dataclass
class ClassificationCycleView:
    """How screens and exports show a classification cycle."""

    code: str
    title_text: str
    country: str
    model_id: str
    visible_text: str
    amount: str
    timezone: str
    score_text: str
    status_label: str


def to_classification_cycle_view(item: ClassificationCycle) -> ClassificationCycleView:
    return ClassificationCycleView(
        code=item.code,
        title_text=truncate(item.title, 120),
        country=truncate(item.country, 80),
        model_id=item.model_id,
        visible_text=f"{item.visible}",
        amount=format(item.amount, ".2f"),
        timezone=item.timezone,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_classification_cycle_views(items: list[ClassificationCycle]) -> list[ClassificationCycleView]:
    views: list[ClassificationCycleView] = []
    for item in items:
        views.append(to_classification_cycle_view(item))
    return views


def sum_classification_cycle_view(view: ClassificationCycleView) -> float:
    parsed_amount = float(view.amount)
    parsed_score = float(view.score_text)
    return parsed_amount + parsed_score


@dataclass
class ClassificationCycleDesk:
    """Moves classification cycles through their life cycle and keeps a journal of what it did."""

    store: ClassificationCycleStore
    validator: ClassificationCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationCycleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationCycleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_classification_cycle_desk(store: ClassificationCycleStore, clock: Clock) -> ClassificationCycleDesk:
    return ClassificationCycleDesk(
        store=store,
        validator=default_classification_cycle_validator(),
        clock=clock,
        journal=[],
    )


def classification_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39195.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39195.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_classification_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
