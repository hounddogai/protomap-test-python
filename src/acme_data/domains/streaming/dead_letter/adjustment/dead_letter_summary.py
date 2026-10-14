"""Dead letter summaries: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.override_item.partition_plan_checkpoint import (
    partition_plan_checkpoint_weight,
)
from acme_data.domains.streaming.partition_plan.override_item.partition_plan_override import PartitionPlanOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeadLetterSummaryStatus(StrEnum):
    """Where a dead letter summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeadLetterSummary:
    """A dead letter summary. Its code is unique within a tenant."""

    code: str
    title: str
    ratio: float
    capacity: int
    schema_version: int
    name: str
    grace_days: int
    approved: bool
    minimum: float
    budget: float
    status: DeadLetterSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeadLetterSummaryStatus) -> bool:
        match self.status:
            case DeadLetterSummaryStatus.PROPOSED:
                match next_:
                    case DeadLetterSummaryStatus.REJECTED:
                        return True
                return False
            case DeadLetterSummaryStatus.APPROVED:
                return next_ == DeadLetterSummaryStatus.WITHDRAWN
            case DeadLetterSummaryStatus.REJECTED:
                return next_ == DeadLetterSummaryStatus.WITHDRAWN
        return False

    def move_to(self, next_: DeadLetterSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(self.minimum * float(self.schema_version), 2)

    def copy(self) -> DeadLetterSummary:
        return DeadLetterSummary(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            capacity=self.capacity,
            schema_version=self.schema_version,
            name=self.name,
            grace_days=self.grace_days,
            approved=self.approved,
            minimum=self.minimum,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_summary(code: str, title: str) -> DeadLetterSummary:
    """Starts a dead letter summary in status proposed."""
    return DeadLetterSummary(
        code=code,
        title=title,
        ratio=0.0,
        capacity=0,
        schema_version=0,
        name="",
        grace_days=0,
        approved=False,
        minimum=0.0,
        budget=0.0,
        status=DeadLetterSummaryStatus.PROPOSED,
    )


class DeadLetterSummaryRule(Protocol):
    """A rule a dead letter summary must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterSummary) -> list[str]: ...


@dataclass
class DeadLetterSummaryNameLengthRule:
    max_length: int

    def check(self, item: DeadLetterSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterSummaryTitleLengthRule:
    max_length: int

    def check(self, item: DeadLetterSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterSummaryRequiredTitleRule:
    message: str

    def check(self, item: DeadLetterSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterSummaryGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterSummary) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterSummaryValidator:
    """Runs every rule of a dead letter summary."""

    rules: list[DeadLetterSummaryRule]

    def validate(self, item: DeadLetterSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_summary_validator() -> DeadLetterSummaryValidator:
    return DeadLetterSummaryValidator(
        rules=[DeadLetterSummaryNameLengthRule(max_length=3600), DeadLetterSummaryTitleLengthRule(max_length=120), DeadLetterSummaryRequiredTitleRule(message="dead letter summary needs this field"), DeadLetterSummaryGraceDaysRangeRule(min=1000, max=3600)],
    )


class DeadLetterSummaryStore(Protocol):
    """Keeps dead letter summaries by code."""

    def find(self, code: str) -> DeadLetterSummary | None: ...

    def save(self, item: DeadLetterSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterSummary]: ...


@dataclass
class MemoryDeadLetterSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterSummary]
    order: list[str]

    def find(self, code: str) -> DeadLetterSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterSummary) -> None:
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

    def list(self) -> list[DeadLetterSummary]:
        out: list[DeadLetterSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_summary_store() -> DeadLetterSummaryStore:
    return MemoryDeadLetterSummaryStore(items={}, order=[])


@dataclass
class CachedDeadLetterSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterSummaryStore
    entries: dict[str, DeadLetterSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterSummary]:
        return self.inner.list()


def new_cached_dead_letter_summary_store(
    inner: MemoryDeadLetterSummaryStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterSummaryStore:
    return CachedDeadLetterSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterSummaryQuery:
    """Selects dead letter summaries. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterSummary]) -> list[DeadLetterSummary]:
        matched: list[DeadLetterSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_summaries(
    store: DeadLetterSummaryStore,
    query: DeadLetterSummaryQuery,
) -> list[DeadLetterSummary]:
    return query.apply(store.list())


@dataclass
class DeadLetterSummaryView:
    """How screens and exports show a dead letter summary."""

    code: str
    title: str
    ratio_text: str
    capacity: str
    schema_version: str
    name: str
    grace_days_text: str
    approved_text: str
    minimum: str
    budget_text: str
    status_label: str


def to_dead_letter_summary_view(item: DeadLetterSummary) -> DeadLetterSummaryView:
    return DeadLetterSummaryView(
        code=item.code,
        title=truncate(item.title, 120),
        ratio_text=format(item.ratio, ".2f"),
        capacity=str(item.capacity),
        schema_version=str(item.schema_version),
        name=item.name,
        grace_days_text=str(item.grace_days),
        approved_text=f"{item.approved}",
        minimum=format(item.minimum, ".2f"),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_summary_views(items: list[DeadLetterSummary]) -> list[DeadLetterSummaryView]:
    views: list[DeadLetterSummaryView] = []
    for item in items:
        views.append(to_dead_letter_summary_view(item))
    return views


def sum_dead_letter_summary_view(view: DeadLetterSummaryView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_capacity = int(view.capacity)
    parsed_schema_version = int(view.schema_version)
    return parsed_ratio + float(parsed_capacity) + float(parsed_schema_version)


@dataclass
class DeadLetterSummaryReport:
    """Totals of dead letter summaries by title."""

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


def build_dead_letter_summary_report(
    title: str,
    items: list[DeadLetterSummary],
    clock: Clock,
) -> DeadLetterSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return DeadLetterSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeadLetterSummaryService:
    """Moves dead letter summaries through their life cycle and keeps a journal of what it did."""

    store: DeadLetterSummaryStore
    validator: DeadLetterSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterSummaryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterSummaryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_dead_letter_summary_service(store: DeadLetterSummaryStore, clock: Clock) -> DeadLetterSummaryService:
    return DeadLetterSummaryService(
        store=store,
        validator=default_dead_letter_summary_validator(),
        clock=clock,
        journal=[],
    )


def merge_dead_letter_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_dead_letter_summary(score: float) -> str:
    """Names the band a dead letter summary score falls in."""
    if score < 50.7:
        return "low"
    if score < 90.2:
        return "minimal"
    return "elevated"


def summarize_partition_plan_overrides_for_summary(items: list[PartitionPlanOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_dead_letter_summaries_from_override(items: list[PartitionPlanOverride]) -> list[DeadLetterSummary]:
    out: list[DeadLetterSummary] = []
    for item in items:
        derived = new_dead_letter_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_dead_letter_summary(item: DeadLetterSummary) -> float:
    return partition_plan_checkpoint_weight(3, True)
