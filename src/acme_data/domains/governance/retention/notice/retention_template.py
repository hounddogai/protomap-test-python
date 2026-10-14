"""Retention templates: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionTemplateStatus(StrEnum):
    """Where a retention template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RetentionTemplate:
    """The record of a retention template and its current status."""

    code: str
    title: str
    label: str
    score: float
    sequence: int
    minimum: float
    threshold: float
    status: RetentionTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RetentionTemplateStatus) -> bool:
        match self.status:
            case RetentionTemplateStatus.PLANNED:
                match next_:
                    case RetentionTemplateStatus.SCHEDULED:
                        return True
                return False
            case RetentionTemplateStatus.SCHEDULED:
                return next_ == RetentionTemplateStatus.COMPLETED or next_ == RetentionTemplateStatus.CANCELLED
            case RetentionTemplateStatus.IN_PROGRESS:
                return next_ == RetentionTemplateStatus.COMPLETED
            case RetentionTemplateStatus.COMPLETED:
                match next_:
                    case RetentionTemplateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(self.minimum - float(self.sequence), 2)

    def copy(self) -> RetentionTemplate:
        return RetentionTemplate(
            code=self.code,
            title=self.title,
            label=self.label,
            score=self.score,
            sequence=self.sequence,
            minimum=self.minimum,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_retention_template(code: str, title: str) -> RetentionTemplate:
    """Starts a retention template in status planned."""
    return RetentionTemplate(
        code=code,
        title=title,
        label="",
        score=0.0,
        sequence=0,
        minimum=0.0,
        threshold=0.0,
        status=RetentionTemplateStatus.PLANNED,
    )


class RetentionTemplateRule(Protocol):
    """A rule a retention template must pass. Check returns its problems, or none."""

    def check(self, item: RetentionTemplate) -> list[str]: ...


@dataclass
class RetentionTemplateCodePrefixRule:
    prefix: str

    def check(self, item: RetentionTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionTemplateRequiredCodeRule:
    message: str

    def check(self, item: RetentionTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionTemplateLabelLengthRule:
    max_length: int

    def check(self, item: RetentionTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionTemplateRequiredTitleRule:
    message: str

    def check(self, item: RetentionTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionTemplateThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RetentionTemplate) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionTemplateAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RetentionTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class RetentionTemplateValidator:
    """Runs every rule of a retention template."""

    rules: list[RetentionTemplateRule]

    def validate(self, item: RetentionTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_template_validator() -> RetentionTemplateValidator:
    return RetentionTemplateValidator(
        rules=[RetentionTemplateCodePrefixRule(prefix="Q"), RetentionTemplateRequiredCodeRule(message="retention template needs a value"), RetentionTemplateLabelLengthRule(max_length=120), RetentionTemplateRequiredTitleRule(message="retention template needs this field"), RetentionTemplateThresholdRangeRule(min=4.9, max=1752.1), RetentionTemplateAllowedLabelRule(allowed=["default", "rolling", "tiered"])],
    )


class RetentionTemplateStore(Protocol):
    """Keeps retention templates by code."""

    def find(self, code: str) -> RetentionTemplate | None: ...

    def save(self, item: RetentionTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionTemplate]: ...


@dataclass
class MemoryRetentionTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionTemplate]
    order: list[str]

    def find(self, code: str) -> RetentionTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionTemplate) -> None:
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

    def list(self) -> list[RetentionTemplate]:
        out: list[RetentionTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_template_store() -> RetentionTemplateStore:
    return MemoryRetentionTemplateStore(items={}, order=[])


@dataclass
class CachedRetentionTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionTemplateStore
    entries: dict[str, RetentionTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionTemplate]:
        return self.inner.list()


def new_cached_retention_template_store(
    inner: MemoryRetentionTemplateStore,
    ttl: int,
    clock: Clock,
) -> RetentionTemplateStore:
    return CachedRetentionTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionTemplateQuery:
    """Selects retention templates. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionTemplate]) -> list[RetentionTemplate]:
        matched: list[RetentionTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_templates(
    store: RetentionTemplateStore,
    query: RetentionTemplateQuery,
) -> list[RetentionTemplate]:
    return query.apply(store.list())


@dataclass
class RetentionTemplateReport:
    """Totals of retention templates by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_retention_template_report(
    title: str,
    items: list[RetentionTemplate],
    clock: Clock,
) -> RetentionTemplateReport:
    groups: dict[str, list[RetentionTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return RetentionTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RetentionTemplateService:
    """Moves retention templates through their life cycle and keeps a journal of what it did."""

    store: RetentionTemplateStore
    validator: RetentionTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention template {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionTemplateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionTemplateStatus.CANCELLED)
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


def new_retention_template_service(store: RetentionTemplateStore, clock: Clock) -> RetentionTemplateService:
    return RetentionTemplateService(
        store=store,
        validator=default_retention_template_validator(),
        clock=clock,
        journal=[],
    )


def retention_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def retention_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42775.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42775.0:
            break
        spent += amount
        accepted += 1
    return accepted
