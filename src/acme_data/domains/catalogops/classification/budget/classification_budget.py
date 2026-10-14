"""Classification budgets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ClassificationBudgetStatus(StrEnum):
    """Where a classification budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ClassificationBudget:
    """A classification budget. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    currency: str
    label: str
    name: str
    tags: list[str]
    category: str
    schema_version: int
    sequence: int
    status: ClassificationBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ClassificationBudgetStatus) -> bool:
        match self.status:
            case ClassificationBudgetStatus.IDLE:
                match next_:
                    case ClassificationBudgetStatus.WARMING | ClassificationBudgetStatus.DRAINING:
                        return True
                return False
            case ClassificationBudgetStatus.WARMING:
                match next_:
                    case ClassificationBudgetStatus.READY:
                        return True
                return False
            case ClassificationBudgetStatus.READY:
                match next_:
                    case ClassificationBudgetStatus.DRAINING:
                        return True
                return False
            case ClassificationBudgetStatus.DRAINING:
                match next_:
                    case ClassificationBudgetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.schema_version) * self.accuracy, 2)

    def copy(self) -> ClassificationBudget:
        return ClassificationBudget(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            currency=self.currency,
            label=self.label,
            name=self.name,
            tags=self.tags,
            category=self.category,
            schema_version=self.schema_version,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_classification_budget(code: str, title: str) -> ClassificationBudget:
    """Starts a classification budget in status idle."""
    return ClassificationBudget(
        code=code,
        title=title,
        accuracy=0.0,
        currency="",
        label="",
        name="",
        tags=[],
        category="",
        schema_version=0,
        sequence=0,
        status=ClassificationBudgetStatus.IDLE,
    )


class ClassificationBudgetRule(Protocol):
    """A rule a classification budget must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationBudget) -> list[str]: ...


@dataclass
class ClassificationBudgetRequiredTitleRule:
    message: str

    def check(self, item: ClassificationBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationBudgetAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: ClassificationBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is out of range"]
        return []


@dataclass
class ClassificationBudgetSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationBudget) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationBudgetValidator:
    """Runs every rule of a classification budget."""

    rules: list[ClassificationBudgetRule]

    def validate(self, item: ClassificationBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_budget_validator() -> ClassificationBudgetValidator:
    return ClassificationBudgetValidator(
        rules=[ClassificationBudgetRequiredTitleRule(message="classification budget needs this field"), ClassificationBudgetAllowedCurrencyRule(allowed=["regional", "tiered", "strict"]), ClassificationBudgetSchemaVersionRangeRule(min=120, max=120)],
    )


class ClassificationBudgetStore(Protocol):
    """Keeps classification budgets by code."""

    def find(self, code: str) -> ClassificationBudget | None: ...

    def save(self, item: ClassificationBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationBudget]: ...


@dataclass
class MemoryClassificationBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationBudget]
    order: list[str]

    def find(self, code: str) -> ClassificationBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationBudget) -> None:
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

    def list(self) -> list[ClassificationBudget]:
        out: list[ClassificationBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_budget_store() -> ClassificationBudgetStore:
    return MemoryClassificationBudgetStore(items={}, order=[])


@dataclass
class CachedClassificationBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationBudgetStore
    entries: dict[str, ClassificationBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationBudget]:
        return self.inner.list()


def new_cached_classification_budget_store(
    inner: MemoryClassificationBudgetStore,
    ttl: int,
    clock: Clock,
) -> ClassificationBudgetStore:
    return CachedClassificationBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationBudgetQuery:
    """Selects classification budgets. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationBudget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationBudget]) -> list[ClassificationBudget]:
        matched: list[ClassificationBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_budgets(
    store: ClassificationBudgetStore,
    query: ClassificationBudgetQuery,
) -> list[ClassificationBudget]:
    return query.apply(store.list())


@dataclass
class ClassificationBudgetView:
    """How screens and exports show a classification budget."""

    code: str
    title: str
    accuracy: str
    currency_text: str
    label: str
    name: str
    category: str
    schema_version: str
    sequence_text: str
    status_label: str


def to_classification_budget_view(item: ClassificationBudget) -> ClassificationBudgetView:
    return ClassificationBudgetView(
        code=truncate(item.code, 80),
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        currency_text=item.currency,
        label=item.label,
        name=item.name,
        category=truncate(item.category, 40),
        schema_version=str(item.schema_version),
        sequence_text=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_classification_budget_views(items: list[ClassificationBudget]) -> list[ClassificationBudgetView]:
    views: list[ClassificationBudgetView] = []
    for item in items:
        views.append(to_classification_budget_view(item))
    return views


def sum_classification_budget_view(view: ClassificationBudgetView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_schema_version = int(view.schema_version)
    parsed_sequence = int(view.sequence_text)
    return parsed_accuracy + float(parsed_schema_version) + float(parsed_sequence)


@dataclass
class ClassificationBudgetReport:
    """Totals of classification budgets by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_classification_budget_report(
    title: str,
    items: list[ClassificationBudget],
    clock: Clock,
) -> ClassificationBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return ClassificationBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ClassificationBudgetDesk:
    """Moves classification budgets through their life cycle and keeps a journal of what it did."""

    store: ClassificationBudgetStore
    validator: ClassificationBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationBudgetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationBudgetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_classification_budget_desk(store: ClassificationBudgetStore, clock: Clock) -> ClassificationBudgetDesk:
    return ClassificationBudgetDesk(
        store=store,
        validator=default_classification_budget_validator(),
        clock=clock,
        journal=[],
    )


def classification_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_classification_budget(score: float) -> str:
    """Names the band a classification budget score falls in."""
    if score < 6.3:
        return "watch"
    if score < 19.0:
        return "elevated"
    if score < 24.0:
        return "critical"
    if score < 37.8:
        return "low"
    return "ok"


def merge_classification_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_classification_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
